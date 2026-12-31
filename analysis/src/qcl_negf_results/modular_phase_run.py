"""Проверка фазовой диагональной БДД по компактным независимым линиям."""
from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .equilibrium import _E, _HBAR, _KB, _measure, _require, _same
from .equilibrium_bdd_charge import _document
from .equilibrium_bdd_checkpoint import _PACKAGES, identical, source_identity
from .equilibrium_bdd_measurement import _array
from .equilibrium_matsubara import _poisson
from .modular import _base_inputs, _check_discretization_sources, _check_execution_route
from .modular_kernels import Kernel, _groups
from .modular_models import DIAGONAL_BDD_IDS, II_IDS, _UNITS, request_model
from .modular_observables import step_checks
from .modular_phase_continuous import continuous_sigma, degree_of
from .modular_phase_balance import check_phase_audit, phase_collision, phase_transport
from .modular_phase_charge import _DERIVATIVES, _METHODS, charge_parent, charge_report, charge_usage
from .modular_phase_products import continuity, ring_rates, split_power, transferred_pair
from .modular_phase_reference import series_base, series_measure, series_profile
from .modular_usage import verify_method_usage


def _digest(p):
    _require(p.is_file() and not p.is_symlink(), "phase file")
    with p.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _phase_document(path):
    """Разобрать ровно те байты, от которых взят SHA-256."""
    _require(path.is_file() and not path.is_symlink(), "phase file")
    return _document(path.parent, path.name)


def _phase_header(t, *, replay=False, expected_packages=None):
    """Проверить смысл заголовка до чтения ядер и массивов, в том числе у предков."""
    schema = "qcl-modular-phase-replay/v1" if replay else "qcl-modular-phases/v1"
    op, req = t["operator"], t["request"]
    _require(t["schema"] == schema and t["process"] == "completed" and t["mode_endian"] == "little"
             and t["physical_validation"] == "pending" and t["full_mass_verified"] is False
             and t["diagnostic_only"] is True and ("replay" in t) == replay, "phase format")
    _require(op.get("backend") == req.get("backend", "band") == "band"
             and op.get("dispersion") == req.get("dispersion", "causal") == "causal"
             and op.get("quadrature") == "fixed_phases"
             and op["rule"]["transfer"] in ("resolved", "mean", "fixed_width"), "phase operator")
    _require(t.get("measure") == "spin dE/(2pi) k dk/(2pi)" and t.get("energy_origin") == "Eref"
             and identical(t.get("units"), _UNITS), "phase units or measure")
    _require(isinstance(t.get("source_identity"), dict), "phase source identity")
    source_identity(t)
    v, src = t["versions"], t["source_identity"]
    runner = v.get("runner", {})

    def valid_version(s):
        return isinstance(s, str) and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:[-+][0-9A-Za-z.+-]+)?", s)

    _require(v.get("tree_verified") is True and runner.get("uuid") == _PACKAGES["runner"]
             and runner.get("version") == src["runner"]["version"]
             and all(valid_version(s) for s in (v.get("julia"), src["runner"]["version"], src["core"]["version"]))
             and all(isinstance(s, str) and re.fullmatch("[0-9a-f]{40}", s)
                     for s in (v.get("core_revision"), v.get("core_git_tree_sha1")))
             and ("commit" not in runner or (isinstance(runner["commit"], str)
                  and re.fullmatch("[0-9a-fA-F]{40}", runner["commit"])))
             and ("toolchain" not in t or v["julia"] == t["toolchain"].get("julia_version")), "phase versions")
    if expected_packages is not None:
        _require(all(identical(t[k], expected_packages.get(k)) for k in ("versions", "source_identity")),
                 "phase packages differ from plan")
    _phase_card(t)
    _preparation(t)
    if "series" in t:
        _require("method_usage" in t and all(("maximum_current" in row["metrics"]) == (t["shift"] == 0)
                 for row in t["checks"]), "phase series counters or zero current")
    for row in t["checks"]:
        _phase_extrema(row, t["shift"])


def _series_entry(cards, stage, t, *, marked):
    """Восстановить маршрут V843 по номеру поля независимо от записанного родителя."""
    spec, req = cards.get(stage), t["request"]
    _require(isinstance(spec, dict) and req.get("series_stage") == (stage if marked else None)
             and req.get("schema") == "qcl-modular-phase-input/v1" and req.get("base") == "expanded.toml"
             and spec.get("sha256") == t["input_sha256"], "phase series card")
    h, n = spec.get("index"), t["configuration"]["lo_steps"]
    _require(type(h) is int and -1 <= h <= 136 and type(n) is int and n > 0 and n % 64 == 0,
             "phase series axis")
    prefix = ("m" if h < 0 else "p") + f"{abs(h):02d}-" if h else ""
    # У H и C одна физическая точка. C получает F.used после обмена в C0.
    parents = {"Z": "", "Zr": "Z"} if not h else {
        "F": "Z", "Fr": prefix+"F", "D2": prefix+"F", "C0": prefix+"F",
        "H": prefix+"F", "C": prefix+"C0", "Hr": prefix+"H", "Cr": prefix+"C",
    }
    role = stage.removeprefix(prefix)
    _require(stage.startswith(prefix) and role in parents, "phase series stage")
    parent = parents[role]
    mode = "fresh" if role in ("Z", "F", "D2") else "used"
    repeat = role.endswith("r")
    shift, mv = h*(n//64), h*0.5734375
    expected = {"index": h, "shift": shift, "mV": mv, "parent": parent,
                "from": mode, "repeat": repeat, "sha256": t["input_sha256"]}
    _require(identical(spec, expected) and identical(req.get("shift"), shift)
             and identical(t["shift"], shift*req.get("offgrid", 1)), "phase series index")
    _same(t["voltage"]*t["axes"]["energy_scale_eV"]*1.e3, mv, "phase series voltage", rtol=1.e-12)
    prepare = "thermal" if role == "Z" else "transfer" if role in ("H", "C") else "none"
    free = {"Z": 5, "H": 8, "C": 8, "D2": 2}.get(role, 1)
    _require(req.get("prepare") == prepare and (req.get("steps", 0) > 0) == (prepare != "none")
             and identical(req.get("free"), free) and len(t["checks"]) == free
             and ("exchange" in req["phase_rule"]) == ("exchange" in t) == (role == "C0")
             and (role != "C0" or req["phase_rule"]["exchange"] == t["exchange"]["fraction"] == .01)
             and t.get("restart_mode") == (mode if parent else None)
             and ("replay" in t) == repeat, "phase series operation")
    return parent, repeat


def _series_settings(plan, t):
    s, req = plan.get("settings"), t["request"]
    v = req["phase_rule"]
    counts = {"positive_flux_steps", "transfer_steps", "thermal_steps", "thermal_history",
              "field_history", "lo_steps", "midpoints"}
    _require(isinstance(s, dict) and set(s) == counts | {"phase_la", "balance_flux", "charge_method"}
             and all(type(s[k]) is int and s[k] > 0 for k in counts)
             and type(s["balance_flux"]) is bool and s["phase_la"] in ("aligned", "overlap")
             and isinstance(s["charge_method"], str), "phase series settings")
    m, n = s["midpoints"], s["lo_steps"]
    field = req["prepare"] == "transfer"
    steps = s["transfer_steps"] if field else s["thermal_steps"] if req["prepare"] == "thermal" else 0
    flux = s["positive_flux_steps"] if field and s["balance_flux"] and 0 < req["shift"] <= n else 0
    _require(n == t["configuration"]["lo_steps"] and m == len(v["nodes"]) and identical(req.get("offgrid"), 3)
             and identical(req.get("steps"), steps) and identical(req.get("blend"), .5)
             and identical(req.get("history"), s["field_history" if field else "thermal_history"])
             and req.get("check_pairs") is True and req.get("save_free") is True
             and req.get("la_sampling") == "resolved" and v.get("transfer") == "resolved"
             and identical(v.get("gamma_degree"), 7) and v.get("phase_la") == s["phase_la"]
             and identical(v.get("flux_steps"), flux)
             and v.get("charge_method") == (s["charge_method"] if field else None)
             and v.get("number_metric", False) is (field and s["charge_method"] == "metric")
             and identical(v["nodes"], [(j+.5)/m-.5 for j in range(m)])
             and identical(v["weights"], [1./m]*m), "phase series preparation")
    if "series_version" in plan:
        _require(identical(req.get("seed_factor", 1.), 1.), "phase series seed factor")
        # Дополнительная коррекция числа меняла бы метод без изменения штампа.
        flags = dict(real_history=steps > 0, reduce_la=steps > 0, regularize=field, grouped_free_la=True)
        keys = {"nodes", "weights", "gamma_degree", "transfer", "phase_la", "flux_steps", *flags}
        if field:
            keys.add("charge_method")
            if s["charge_method"] == "metric":
                keys.add("number_metric")
        if "exchange" in v:  # Роль и долю обмена проверяет _series_entry.
            keys.add("exchange")
        _require(s["charge_method"] in ("legacy", *_METHODS)
                 and (s["phase_la"] == "aligned" or s["charge_method"] not in _DERIVATIVES)
                 and v.keys() == keys and all(v[k] is b for k, b in flags.items()), "phase series rule")


def _series_card(card, t, old):
    """У старых карточек роль определяется именем файла в соседнем индексе."""
    index = card.with_name("index.toml")
    marked = "series_stage" in t["request"]
    _require(marked or "series" not in t, "phase series stamp without stage")
    if not marked and not index.exists() and not index.is_symlink():
        return None
    plan, signature = _phase_document(index)
    cards, stage = plan.get("cards", {}), card.stem
    if not marked and isinstance(cards, dict) and stage not in cards:
        return None
    _require(isinstance(cards, dict) and card.name == stage+".toml"
             and plan.get("schema") == "qcl-v843-phase-cards/v1"
             and plan.get("model") == t["request"]["model"] == t["model"]["id"]
             and (marked or "series_version" not in plan)
             and plan.get("base_sha256") == t["base_sha256"], "phase series manifest")
    if marked:
        series_measure(plan, t)
        _series_settings(plan, t)
        src, profile_sha = _phase_document(card.with_name("profile.toml"))
        _require(profile_sha == plan.get("profile_sha256"), "phase series profile")
        series_profile(plan, src)
        base, base_sha = _phase_document(card.with_name("expanded.toml"))
        _require(base_sha == t["base_sha256"]
                 and all(identical(t["configuration"].get(k), v) for k, v in base.items()), "phase series base")
        series_base(plan, t)
        # При добавлении точек индекс меняется, профиль и выбранные параметры остаются.
        if "series_version" in plan or "series" in t:
            stamp = {key: plan[key] for key in ("profile_sha256", "preview", "settings")}
            _require(identical(plan.get("series_version"), 1) and identical(t.get("series"), stamp),
                     "phase series stamp")
    parent, repeat = _series_entry(cards, stage, t, marked=marked)
    _require(bool(parent) == (old is not None), "phase series restart")
    if parent:
        prior, prior_sha = _phase_document(card.with_name(parent+".toml"))
        _require(prior_sha == old["input_sha256"] and identical(prior, old["request"])
                 and old["request"]["model"] == plan["model"]
                 and identical(old.get("series"), t.get("series")), "phase series parent")
        _series_entry(cards, parent, old, marked=marked)
        if marked:
            _require(all(identical(old[k], t[k]) for k in ("model", "configuration", "base_sha256", "passport")),
                     "phase series parent measure")
            _series_settings(plan, old)
        if repeat:
            _require(identical(t["replay"], [dict(summary_sha256=t["previous_sha256"], step=len(old["checks"]))]),
                     "phase series replay")
    return signature


def _rule(t):
    a, r = t["axes"], t["operator"]["rule"]
    x, w = np.asarray(r["nodes"]), np.asarray(r["weights"])
    b = np.r_[-.5, np.cumsum(w)-.5]
    _require(x.ndim == 1 and x.size and w.shape == x.shape and np.all(w > 0) and
             abs(w.sum()-1) < 2.e-13 and np.all((b[:-1] < x) & (x < b[1:])), "phase rule")
    _same(r["bounds"], b, "phase edges", atol=2.e-13)
    degree_of(r, x, w, a["ne"])
    faces, _, step, wk = _measure(t["configuration"], t["passport"], planned=True)
    s = t["request"].get("offgrid", 1)
    _require(s == t["operator"].get("offgrid", 1) and t["shift"] == s*t["request"]["shift"],
             "phase subdivision")
    _same(a["step"], step/s, "phase spacing")
    _same(a["wk"], wk, "phase radial weights")
    _same(a["faces_nm"], faces, "phase faces", rtol=0., atol=16*np.finfo(float).eps*faces[-1])
    p = t["passport"]
    en = np.asarray(p["energy_meV"])/(1.e3*p["E0_eV"])
    grid = (en[:, None] + (np.arange(s)-s//2)*step/s).ravel()
    _same(a["en"], grid, "phase centres", atol=64*np.spacing(abs(grid).max()))
    _same(t["voltage"], t["shift"]*a["step"], "phase voltage")
    _same(a["target_dimless"], p["sheet_cm2"]*1.e4*p["L0_m"]**2, "phase sheet")
    _same(a["energy_scale_eV"], p["E0_eV"], "phase E0")
    _same(a["current_scale"], _E**2*p["E0_eV"]/(_HBAR*p["L0_m"]**2*1.e4), "phase current scale")
    _same(a["kT"], _KB*p["lattice_K"]/(_E*p["E0_eV"]), "phase temperature")
    _require((a["nz"], a["ne"], a["nk"]) == (len(faces)-1, len(grid), len(wk))
             and a["spin"] == p["spin"], "phase dimensions")
    return x, w, np.asarray(r["bounds"])


@dataclass(frozen=True)
class OverlapKernel(Kernel):
    """LA измерена в долях шага, остальные каналы на исходных фазах."""
    phases: int


def _overlap_count(t):
    r, a = t["operator"]["rule"], t["axes"]
    if "phase_la" not in r:
        _require("variant_id" not in r and "phase_la_plan" not in r, "unlabelled phase LA")
        return 1
    n = len(r["nodes"])
    _require(n > 1 and r["phase_la"] == "overlap_v1" and r["transfer"] == "resolved" and
             t["request"].get("la_sampling") == "resolved" and
             r["variant_id"] == t["model"]["id"]+"+LA-overlap-v1", "overlap variant")
    _same(r["nodes"], (np.arange(n)+.5)/n-.5, "phase LA midpoints", atol=0., rtol=0.)
    _same(r["weights"], np.full(n, 1./n), "phase LA widths", atol=0., rtol=0.)
    plan = r["phase_la_plan"]
    step = a["step"]/n
    cutoff = t["passport"]["acoustic"]["cutoff"]
    _require(plan["count"] == n and plan["step"] == step and
             0 < plan["shifts"] == math.ceil(cutoff/step) < a["ne"]*n, "phase LA shifts")
    return n


def _kernels(root, t):
    p, a, r = t["passport"], t["axes"], t["request"]
    terms = {}
    s = r.get("offgrid", 1)
    m = request_model(r)
    count = _overlap_count(t)
    _require(identical(m, t["model"]) and m["id"] in DIAGONAL_BDD_IDS
             and m["covariance"] == "D" and m["representation"] == "bdd_coordinates",
             "phase model")
    active = {"LO": m["lo"] != "off", "acoustic": True, "impurity": m["impurity"], "IFR": m["ifr"], "alloy": m["alloy"]}
    _require(set(t["kernel_witness"]) == {k for k, v in active.items() if v}, "phase channels")
    for name, row in t["kernel_witness"].items():
        group, pairs = _groups(m, name, a["nk"])
        if name == "LO":
            shifts, em, ab = [s*p["lo_steps"]], [1+p["bose"]], [p["bose"]]
        elif name == "acoustic" and m["la"] == "inelastic_paired":
            if r.get("la_sampling") == "resolved":
                shifts = list(range(1+math.ceil(p["acoustic"]["cutoff"]/(a["step"]/count))))
            else:
                shifts = [s*i for i in range(1+p["acoustic"]["shifts"])]
            e = np.asarray(shifts[1:])*(a["step"]/count)/a["kT"]
            em = np.r_[.5, -.5*e/np.expm1(-e)]
            ab = em*np.exp(-np.r_[0., e])
        else:
            shifts, em, ab = [0], [.5], [.5]
        witness = shifts if name == "acoustic" else [count*j for j in shifts]
        _require(identical(row["group"], group) and identical(row["shifts"], witness), "phase shifts")
        _same(row["emission"], em, "phase emission")
        _same(row["absorption"], ab, "phase absorption")
        c = _array(root/"kernels", name+"_covariance", row["covariance"], "little")
        _require(c.shape == (a["nz"], 1, len(shifts), pairs) and c.dtype == np.dtype("<f8")
                 and np.all(c >= 0), "phase covariance")
        if count > 1 and name == "acoustic":
            _require(m["la"] == "inelastic_paired" and pairs == 1, "overlap acoustic groups")
            terms[name] = OverlapKernel(group, shifts, em, ab, c, None, count)
        else:
            terms[name] = Kernel(group, shifts, em, ab, c, None)
    return terms


def _sigma(n, p, x, b):
    # Двусторонняя линейная свёртка. Значения за окном равны нулю.
    ne = n.shape[1]
    lag = np.arange(1-ne, ne)
    length = 1 << (2*ne-2).bit_length()
    fft = np.fft.rfft(n+p, n=length, axis=1)
    result = np.empty(n.shape, dtype=complex)
    for i, t in enumerate(x):
        kernel = np.zeros((length, len(x)))
        u = lag[:, None]+t
        kernel[lag] = np.log(np.abs((u-b[:-1])/(u-b[1:])))/(2*np.pi)
        a = np.fft.rfft(kernel, axis=0)
        v = np.einsum("zelf,ef->zel", fft, a)
        result[..., i] = np.fft.irfft(v, n=length, axis=1)[:, :ne]
    result.imag = -.5*(n+p)
    return result


def _between_phases(kernel, l, p, wk, apply):
    nz, ne, nk, na = l.shape
    _require(na == kernel.phases and p.shape == l.shape, "overlap kinetic axes")
    inner = Kernel(kernel.group, kernel.shifts, kernel.emission, kernel.absorption, kernel.covariance, None)

    def flat(v):
        return v.transpose(0, 1, 3, 2).reshape(nz, ne*na, nk, 1)

    return tuple(v.reshape(nz, ne, na, nk).transpose(0, 1, 3, 2)
                 for v in apply(inner, flat(l), flat(p), wk))


def _scatter(kernel, L, P, wk):
    if isinstance(kernel, OverlapKernel):
        return _between_phases(kernel, L, P, wk, _scatter)
    # Сначала складываем входы с одним и тем же коэффициентом C_ij.
    n, p = np.zeros_like(L), np.zeros_like(P)
    groups = [np.flatnonzero(np.asarray(kernel.group) == g) for g in sorted(set(kernel.group))]
    for src in groups:
        l, h = (np.einsum("zeka,k->zea", v[:, :, src, :], wk[src]) for v in (L, P))
        for dst in groups:
            pair = kernel.pair(dst[0], src[0])
            a, b = np.zeros_like(l), np.zeros_like(h)
            for i, m in enumerate(kernel.shifts):
                c = kernel.covariance[:, 0, i, pair, None, None]
                if not m:
                    a += c*l
                    b += c*h
                else:
                    em, ab = kernel.emission[i], kernel.absorption[i]
                    a[:, :-m] += c*em*l[:, m:]
                    a[:, m:] += c*ab*l[:, :-m]
                    b[:, :-m] += c*ab*h[:, m:]
                    b[:, m:] += c*em*h[:, :-m]
            n[:, :, dst, :] += a[:, :, None, :]
            p[:, :, dst, :] += b[:, :, None, :]
    return n, p


def _common_rates(kernel, l, p, wk):
    """Фиксированная полоса по энергии и одна группа колец. Без заворота."""
    if isinstance(kernel, OverlapKernel):
        return _between_phases(kernel, l, p, wk, _common_rates)
    if len(set(kernel.group)) != 1 or len(kernel.shifts) < 3:
        return _scatter(kernel, l, p, wk)
    nz, ne, nk, na = l.shape
    radius = min(ne-1, max(kernel.shifts))
    bands = np.zeros((nz, 2*radius+1))
    for j, m in enumerate(kernel.shifts):
        if m > radius:
            continue
        c = kernel.covariance[:, 0, j, 0]
        if m:
            bands[:, radius-m] += c*kernel.emission[j]
            bands[:, radius+m] += c*kernel.absorption[j]
        else:
            bands[:, radius] += c
    out = []
    for line, kernel_line in ((l, bands), (p, bands[:, ::-1])):
        x = np.einsum("zeka,k->zae", line, wk, order="C")
        y = np.empty_like(x)
        for z in range(nz):
            for a in range(na):
                y[z, a] = np.convolve(x[z, a], kernel_line[z])[radius:radius+ne]
        out.append(np.broadcast_to(y.transpose(0, 2, 1)[:, :, None, :], l.shape))
    return tuple(out)


def _arrays(root, row, shape):
    z, e, k, f = shape
    sizes = dict.fromkeys(("used_n", "used_p", "fresh_n", "fresh_p", "sigma", "L", "P"), shape)
    sizes.update(used_U=(z,), fresh_U=(z,), mass=(z, z, k), face_current=(z+1, e, k, f))
    _require(set(row["files"]) == set(sizes), "phase array set")
    values = {}
    for key, dims in sizes.items():
        meta = row["files"][key]
        dtype = "ComplexF64" if key in ("mass", "sigma") else "Float64"
        _require(tuple(meta["shape"]) == dims and meta["element"] == dtype, "phase array "+key)
        values[key] = _array(root, key, meta, "little")
    return values


def _line_errors(n, p, u, h, wk):
    def norm2(x):
        return np.einsum("zek,k->", x*x, wk)

    def residual(a, b):
        return np.sqrt(norm2(a-b)/max(norm2(a), norm2(b), np.finfo(float).tiny))

    return [residual(n, u), residual(p, h), residual(n+p, u+h)]


def _kms(n, p, energies, mu, kT):
    x = (energies-mu)/kT
    small = np.exp(-abs(x))
    f = np.where(x >= 0, small, 1.)/(1+small)
    fb = np.where(x >= 0, 1., small)/(1+small)
    width = n+p
    scale = np.maximum(1., np.linalg.norm(width, axis=0))
    return max(float((np.linalg.norm(v-g[None, :, None, :]*width, axis=0)/scale).max())
               for v, g in ((n, f), (p, fb)))


_LINES = ("wn", "wp", "width")


def _phase_extrema(row, shift):
    """Максимумы выбираются из тех же записанных чисел без дополнительного округления."""
    metrics = row["metrics"]
    rings = row["window"]["by_ring"]
    _require(isinstance(rings, list) and rings
             and all(type(z) in (float, int) and math.isfinite(z) and z >= 0 for z in rings)
             and identical(metrics["window"], max(rings)), "phase window maximum")
    if not shift and "maximum_current" in metrics:
        faces = row["current"]
        _require(isinstance(faces, list) and faces
                 and all(type(j) in (float, int) and math.isfinite(j) for j in faces)
                 and identical(metrics["maximum_current"], max(map(abs, faces))), "phase zero current maximum")


def _phase_decision(row, shift, measured):
    """Сверить решение Solver по его данным и отдельно применить пороги к измерениям.

    measured содержит величины уже в соглашении step_checks (например |I−1|).
    Разность двух измерений у порога не задаёт новый допуск.
    """
    metrics = row["metrics"]
    _phase_extrema(row, shift)
    if "window" in measured:
        _same(measured["window"], metrics["window"], "phase window maximum", atol=1e-10, rtol=0.)
    checks = step_checks(metrics, shift)
    checks.extend(("phase_"+k, max(r[k] for r in row["rows"]), 1.e-8) for k in _LINES)
    energy = row["energy"]
    b = energy["balance"]
    checks.extend(("phase_"+k, abs(b[k]), 5.e-5) for k in
                  ("field_plus_used", "field_plus_fresh", "energy_continuity", "seam_power"))
    checks.append(("phase_channel", max(energy["channel_gap"], energy["pair_error"]), 5.e-5))
    checks.append(("phase_continuity", max(b["seam_L1"], b["continuity_L1"]), .05))
    _require(all(math.isfinite(x) for _, x, _ in checks), "nonfinite phase decision")
    expected = [k for k, x, limit in checks if x > limit]
    _require(row["failures"] == expected, f"phase failures at step {row['i']}, expected {expected}")

    failed, unchecked, differences = [], [], {}
    for k, original, limit in checks:
        if k not in measured:
            unchecked.append(k)
            continue
        x = float(measured[k])
        _require(math.isfinite(x), "nonfinite phase measurement "+k)
        if x > limit:
            failed.append(k)
        if (x > limit) != (original > limit):
            differences[k] = dict(reported=original, measured=x, limit=limit,
                                  difference=abs(x-original))
    return dict(failed=failed, unchecked=unchecked, disagreements=differences,
                unchecked_failures=[k for k in expected if k in unchecked],
                independent_passed=not (failed or unchecked or differences))


def _check_step(t, row, v, terms, rule, *, convolve_la=False, reuse_pairs=False):
    a = t["axes"]
    x, w, b = rule
    wk = np.asarray(a["wk"])
    L, P = v["L"], v["P"]
    n, p = v["used_n"], v["used_p"]
    _require(min(n.min(), p.min()) >= 0, "phase sign")
    degree = degree_of(t["operator"]["rule"], x, w, a["ne"])
    sigma = continuous_sigma(n, p, degree, reuse_pairs=reuse_pairs) if degree else _sigma(n, p, x, b)
    _same(v["sigma"], sigma, "phase dispersion", atol=1e-12, rtol=2e-10)
    en = np.asarray(a["en"])
    coeff = a["spin"]*a["step"]/(2*np.pi)
    profile = coeff*np.einsum("zeka,k,a->z", L, wk, w)/a["target_dimless"]
    _same(profile, row["profile"], "phase profile", atol=1.e-11)
    _same(profile.sum(), row["metrics"]["I"], "phase number", atol=1.e-10)
    du, gauss = _poisson(t["passport"], v["used_U"], profile)
    _same(v["fresh_U"], v["used_U"]+du, "phase U", atol=1.e-10)
    _same(row["metrics"]["rP"], gauss["r_P"], "phase rP", atol=1.e-10)
    j = coeff*a["current_scale"]*np.einsum("zeka,k,a->z", v["face_current"], wk, w)
    _same(j, row["current"], "phase current", atol=1.e-7, rtol=1.e-10)
    widths = np.diff(a["faces_nm"])
    mean_j = .5*widths@(j[:-1]+j[1:])/widths.sum()
    _same(mean_j, row["metrics"]["current_mean"], "phase mean current", atol=1.e-7)
    field = a["energy_scale_eV"]*t["voltage"]*j[0]
    scale = coeff*a["current_scale"]*a["energy_scale_eV"]
    energy = en-t["voltage"]/2
    node_energy = energy[:, None]+x*a["step"]
    def avg(v):
        return np.einsum("zeka,a->zek", v, w)

    left, right = avg(L), avg(P)
    splits, rates = {}, []

    def power(name, u, h, *, total=False):
        pair = ring_rates(u, h, L, P, wk, w)
        if total:
            rates.append(pair)
        result, splits[name] = split_power(*pair, energy, x*a["step"], w, scale)
        return result

    total_n, total_p = np.zeros_like(n), np.zeros_like(p)
    audit = check_phase_audit(t, row, v, x, w, terms)
    collisions = {}
    channels = {}
    thermal = {}
    for key, kernel in terms.items():
        apply = _common_rates if convolve_la and key == "acoustic" else _scatter
        u, h = apply(kernel, L, P, wk)
        reported = [r["collisions"][key] for r in row["rows"]] if "phase_audit_version" in t else None
        collisions[key] = phase_collision(u, h, L, P, a, w, reported=reported,
                                          coupled=key == "acoustic" and isinstance(kernel, OverlapKernel))
        if not t["shift"]:
            thermal["channel_"+key] = _kms(u, h, node_energy, t["mu"], a["kT"])
        total_n += u
        total_p += h
        b0, bp = power(key, u, h)
        _same([b0, bp], [row["powers"][key], row["energy"]["powers"][key]],
              "phase power "+key, atol=1e-9, rtol=1e-9)
        channels[key] = [float(b0), float(bp)]
    mode = t["operator"]["rule"]["transfer"]
    next_pair = transferred_pair(total_n, total_p, w, mode)
    for name, value in zip(("n", "p"), next_pair, strict=True):
        _same(v["fresh_"+name], value, "phase scatter "+name, atol=1e-14, rtol=1e-10)
    if mode == "fixed_width":
        _same(v["fresh_n"]+v["fresh_p"], total_n+total_p, "phase conserved width", atol=1e-14, rtol=1e-10)
        for key, value in (("fresh_n", total_n), ("fresh_p", total_p)):
            _same(avg(v[key]), avg(value), "phase transfer mean "+key, atol=1e-14, rtol=1e-10)
    del next_pair
    lines = (n, p, total_n, total_p)
    worst = np.zeros(len(_LINES))
    for i, record in enumerate(row["rows"]):
        errors = _line_errors(*(v[..., i] for v in lines), wk)
        _same(errors, [record[k] for k in _LINES], "phase residual", atol=1e-11, rtol=1e-9)
        worst = np.maximum(worst, errors)
    mean_errors = _line_errors(*map(avg, lines), wk)
    _same(mean_errors, [row["metrics"][k] for k in _LINES], "mean residual", atol=1e-11, rtol=1e-9)
    measured = dict(direct_number=abs(profile.sum()-1.), poisson=gauss["r_P"], mean=abs(gauss["mean"]),
                    dU=gauss["delta_U"], spread=np.ptp(j))
    for k, avg_error, worst_error in zip(_LINES, mean_errors, worst, strict=True):
        measured[k] = avg_error
        measured["phase_"+k] = worst_error
    if not t["shift"]:
        for label, inputs in (("used", (n, p)), ("fresh", (v["fresh_n"], v["fresh_p"])), ("diag", (L, P))):
            thermal[label] = _kms(*inputs, node_energy, t["mu"], a["kT"])
    for name, values in (("used", (n, p)), ("fresh", (total_n, total_p))):
        b0, bp = power(name, *values, total=True)
        key = "field_plus_"+name
        _same([field+b0, field+bp], [row["balance"][key], row["energy"]["balance"][key]],
              "phase balance "+name, atol=1e-9, rtol=1e-9)
        measured[key], measured["phase_"+key] = abs(field+b0), abs(field+bp)
    base, phases = continuity(t, v["face_current"], rates, x, w)
    for label, totals, reported in (("cell", base, row["balance"]), ("phase", phases, row["energy"]["balance"])):
        for k, value in totals.items():
            current = k in ("spread", "seam_L1", "continuity_L1", "collision_used", "collision_fresh")
            _same(value, reported[k], label+" "+k, atol=1e-7 if current else 1e-9, rtol=1e-9)
            if label == "cell":
                _same(value, row["metrics"][k], "phase metric "+k, atol=1e-7 if current else 1e-9, rtol=1e-9)
                measured[k] = abs(value)
    measured["phase_continuity"] = max(phases["seam_L1"], phases["continuity_L1"])
    for k in ("energy_continuity", "seam_power"):
        measured["phase_"+k] = abs(phases[k])
    if not t["shift"]:
        measured["maximum_current"] = max(abs(j))
        if "maximum_current" in row["metrics"]:
            _same(measured["maximum_current"], row["metrics"]["maximum_current"], "phase zero current", atol=1e-7)
    mass = v["mass"]
    diag = np.einsum("iik->ik", mass)
    _same(diag, (left+right).sum(1)*a["step"]/(2*np.pi), "phase spectral diagonal", atol=1e-9)
    window = np.linalg.norm(mass-np.eye(len(mass))[:, :, None], axis=(0, 1))/np.sqrt(len(mass))
    _same(window, row["window"]["by_ring"], "phase window", atol=1e-10)
    measured["window"] = max(window)
    decision = _phase_decision(row, t["shift"], measured)
    if not t["shift"] and "maximum_current" not in row["metrics"] and measured["maximum_current"] > .05:
        decision["failed"].append("maximum_current")
        decision["independent_passed"] = False
    transport = phase_transport(v, a, row["rows"], collisions)
    return {"number": float(profile.sum()), "current": float(mean_j), "spread": float(np.ptp(j)),
                "face_current_A_cm2": j.tolist(), "max_abs_current_A_cm2": float(max(abs(j))),
                "rP": float(gauss["r_P"]), "window": window.tolist(), "channels": channels,
                "B0": float(field+b0), "Bphi": float(field+bp), "kms": thermal, "failures": row["failures"],
                "power_split": splits, "balances": {"cell": base, "phase": phases},
                "direct_checks": decision, "phase_audit": audit, "collisions": collisions,
                "transport": transport, "wn": float(worst[0]), "wp": float(worst[1])}


def _phase_card(t):
    """Сохранённые ключи алгоритма должны описывать ровно ту же схему, что вход."""
    req, op = t["request"], t["operator"]
    iteration = t["iteration"]
    blend, history = req.get("blend", .5), req.get("history", 0)
    _require(type(blend) in (float, int) and 0 < blend <= 1
             and identical(iteration.get("blend"), float(blend)), "phase iteration blend")
    _require(req.get("check_pairs", True) is True and iteration.get("check_pairs") is True,
             "phase iteration check_pairs")
    # В плане полной матрицы history=0. Диагональная подготовка учитывается отдельно.
    _require(type(history) is int and (history == 0 or 2 <= history <= 24)
             and identical(t["phase_budget"].get("history"), history if req.get("steps", 0) else 0),
             "phase budget history")
    if req["schema"] == "qcl-modular-input/v1":
        _require("phase_rule" not in req, "ambiguous legacy phase input")
        return
    _require(req["schema"] == "qcl-modular-phase-input/v1" and isinstance(req.get("phase_rule"), dict),
             "unknown phase input")
    r, v = op["rule"], req["phase_rule"]
    _require(op.get("grouped_free_la", False) is ("grouped_free_la" in op)
             and ("phase_la" not in r or r["phase_la"] == "overlap_v1"), "phase algorithm")
    expected = dict(nodes=r["nodes"], weights=r["weights"], gamma_degree=r.get("gamma_degree", 0),
                    transfer=r["transfer"], phase_la="overlap" if "phase_la" in r else "aligned",
                    grouped_free_la="grouped_free_la" in op, flux_steps=t.get("flux_steps", 0),
                    reduce_la="preparation_scatter" in t, regularize="history_policy" in t,
                    real_history="history_storage" in t)
    if "spaced_history" in v or "history_spacing" in t:
        expected["spaced_history"] = "history_spacing" in t
    if "reuse_pairs" in v or "preparation_sigma" in t:
        expected["reuse_pairs"] = "preparation_sigma" in t
    if "charge_method" in v or "charge_method" in t:
        expected["charge_method"] = t.get("charge_method", "legacy")
    if "number_metric" in v or ("number_metric" in t and t.get("charge_method") != "metric"):
        expected["number_metric"] = "number_metric" in t
    if "number_transfer" in v or "number_transfer" in t:
        expected["number_transfer"] = t.get("number_transfer", "original")
    if "blocked_la" in v or t.get("preparation_scatter") == "blocked_common_la_128":
        expected["blocked_la"] = t.get("preparation_scatter") == "blocked_common_la_128"
    if "exchange" in t:
        fraction = t["exchange"]["fraction"]
        _require(type(fraction) is float and 0 < fraction < 1, "invalid exchange fraction")
        expected["exchange"] = fraction
    _require(identical(v, expected) and type(v["gamma_degree"]) is int and type(v["flux_steps"]) is int
             and v["flux_steps"] >= 0 and (not v["flux_steps"] or 0 < req["shift"] <= t["passport"]["lo_steps"])
             and all(type(x) is float for k in ("nodes", "weights") for x in v[k]), "phase_rule differs from execution")
    _require(req.get("prepare", "none") == t["iteration"]["prepare"]
             and req.get("save_free") is True
             and req.get("steps", 0) == t["iteration"]["steps"], "phase input schedule")


def _phase_usage(t):
    """Проверить числа вызовов по журналу шагов и группам фактического ядра."""
    prep = t.get("preparation", [])
    have = sum("usage" in row for row in prep)
    if "method_usage" not in t:
        _require(not have, "missing phase usage summary")
        return
    phase = verify_method_usage(t, phase=True)["phase"]
    keys = ("common_la_calls", "blocked_la_calls", "reused_pairs")
    if not have:
        _require(phase["operator_counts"] == ("unavailable" if prep else "no_preparation")
                 and not any(k in phase for k in keys), "unmeasured phase counters")
        return
    _require(have == len(prep) and phase["operator_counts"] == "recorded", "partial operator counts")
    rule = t["operator"]["rule"]
    kernel = t["kernel_witness"].get("acoustic")
    common = kernel is not None and set(kernel["group"]) == {1}
    calls = (1 if "phase_la" in rule else len(rule["nodes"])) if common else 0
    scatter = t.get("preparation_scatter")
    for row in prep:
        m = row["usage"]
        _require(all(type(m[k]) is int and m[k] >= 0 for k in keys)
                 and m["common_la_calls"] == (calls if scatter == "sum_common_la" else 0)
                 and m["blocked_la_calls"] == (calls if scatter == "blocked_common_la_128" else 0)
                 and m["reused_pairs"] < t["axes"]["nk"]
                 and (not m["reused_pairs"] or "preparation_sigma" in t), "phase operator counts")
    _require(all(type(phase[k]) is int and phase[k] == sum(row["usage"][k] for row in prep)
                 for k in keys), "phase usage totals")


def _preparation(t):
    """Сверить разделение начальной коррекции и свободной цепочки."""
    plan = t["request"].get("steps", 0)
    prep = t.get("preparation", [])
    mode = t["iteration"]["prepare"]
    flux = t.get("flux_steps", 0)
    _require(len(prep) <= plan and bool(prep) == bool(plan) and type(flux) is int and
             ("flux_steps" not in t or (mode == "transfer" and t["shift"] > 0 and
              0 < flux < len(prep))), "phase flux schedule")
    if "preparation_sigma" in t:
        _require(t["preparation_sigma"] == "identical_pairs" and prep and
                 t["operator"]["rule"].get("gamma_degree", 0) > 0, "phase reuse without continuous preparation")
    spaced = "history_spacing" in t
    if spaced:
        _require(t["history_spacing"] == "alternate_old" and mode == "transfer" and t["shift"] != 0
                 and prep and t.get("history_storage") == "real_diagonal" and 3 <= t["request"]["history"] <= 24,
                 "phase history spacing")
    selected = []
    numbered = "number_metric" in t
    if numbered:
        _require(t["number_metric"] == "before" and mode == "transfer" and t["shift"] != 0 and prep
                 and t.get("history_storage") == "real_diagonal", "phase number metric")
    odds = "number_transfer" in t
    if odds:
        _require(t["number_transfer"] == "odds" and mode == "transfer" and prep and t["shift"] != 0,
                 "phase number transfer")
    if "preparation_scatter" in t:
        _require(prep and t["preparation_scatter"] in ("sum_common_la", "blocked_common_la_128"),
                 "phase preparation scatter")
    block = t.get("preparation_scatter") == "blocked_common_la_128"
    _require(block == ("la_block_bytes" in t.get("phase_budget", {})), "phase LA block budget")
    if block:
        a, kernel = t["axes"], t["kernel_witness"]["acoustic"]
        nz = a["nz"]
        ne = a["ne"]*_overlap_count(t)
        radius = max(kernel["shifts"])
        workers = min(nz, t["environment"]["julia_threads"])
        per_slot = (128+2*radius)*(128+64+1)+128*64+ne
        _require(t["request"].get("la_sampling") == "resolved" and set(kernel["group"]) == {1}
                 and 0 <= radius < ne and t["phase_budget"]["la_block_bytes"] == workers*(8*per_slot+4096),
                 "phase LA block dimensions")
    if "history_policy" in t:
        _require(prep and t["history_policy"] == "retry_peak" and t["request"]["history"] >= 2,
                 "phase history policy")
    if "history_storage" in t:
        _require(prep and t["history_storage"] == "real_diagonal" and t["request"]["history"] >= 2,
                 "phase history storage")
    for j, p in enumerate(prep, 1):
        m = p["metrics"]
        _require(p["step"] == j and p["mode"] == mode and np.isfinite(p["mu"])
                 and (mode == "thermal" or p["mu"] == t["mu"])
                 and all(np.isfinite(v) for v in m.values()), "phase preparation entry")
        if mode in ("thermal", "transfer"):
            _require(abs(m["after"]-1.) <= 1.e-10, "phase preparation normalization")
        mix = p.get("mixing", {})
        if spaced and j > flux:
            depth = t["request"]["history"]
            if len(selected) == depth:
                del selected[depth//2 if (j-flux-depth) % 2 else 0]
            selected.append(j)
            _require(mix.get("history_steps") == selected and all(type(i) is int for i in mix["history_steps"])
                     and len(mix["coeff"]) == len(selected) and abs(math.fsum(mix["coeff"])-1.) <= 1.e-12,
                     "phase history indices")
        else:
            _require("history_steps" not in mix, "unexpected phase history indices")
        if numbered and j > flux:
            coeff = mix["coeff"]
            size = min(t["request"]["history"], j-flux)
            _require(len(coeff) == size and abs(math.fsum(coeff)-1.) <= 1.e-12
                     and m["before"] == m["I"] and "number_prediction" in mix, "phase number history")
            active = [prep[i-1] for i in selected] if spaced else prep[j-size:j]
            terms = [a*(q["metrics"]["before"]-1.) for a, q in zip(coeff, active, strict=True)]
            error = 64*np.spacing(1.)*max(math.fsum(map(abs, terms)), np.finfo(float).tiny)
            _same(mix["number_prediction"], math.fsum(terms), "phase number prediction", atol=error)
        else:
            _require("number_prediction" not in mix, "unexpected phase number prediction")
        charge = {k for k in m if k.startswith("odds_")}
        if odds and j > flux:
            _require(charge == {"odds_offset", "odds_iterations"} and "amount" not in m and "extension" not in m
                     and type(m["odds_iterations"]) is int and 0 <= m["odds_iterations"] <= 80
                     and m["before"] == m["I"] and abs(m["odds_offset"]) <= 300
                     and ((abs(m["before"]-1) <= 1.e-14 and m["odds_offset"] == 0 and m["odds_iterations"] == 0)
                          or (abs(m["before"]-1) > 1.e-14 and m["odds_iterations"] > 0
                              and (m["before"]-1)*m["odds_offset"] <= 0)), "phase common odds")
        else:
            _require(not charge, "unexpected phase odds")
        keys = {k for k in m if k.startswith("flux_")}
        if j <= flux:
            _require(keys == {"flux_up", "flux_down", "flux_offset", "flux_peak", "flux_skipped"}
                     and min(m["flux_up"], m["flux_down"], m["flux_peak"], m["flux_skipped"]) >= 0
                     and type(m["flux_skipped"]) is int and abs(m["flux_offset"]) <= 300
                     and p["mixing"]["coeff"] == [1.] and p["mixing"]["clipped"] == 0,
                     "phase flux step")
        else:
            _require(not keys, "phase flux outside preparation")
        if mode == "thermal":
            _require(type(m.get("dmu")) in (float, int) and m["dmu"] >= 0 and m.get("I") == m["after"] and
                     (j == 1 or m["dmu"] == abs(p["mu"]-prep[j-2]["mu"])), "phase thermal dmu")
        else:
            _require("dmu" not in m, "unexpected phase dmu")
        # Участок flux всегда продолжается, а исчерпание бюджета всегда завершает цикл.
        # При выборе метода заряда действует отдельная проверка в charge_usage.
        if "charge_method" not in t and flux < j < plan:
            _require("I" in m, "phase preparation number")
            ready = abs(m["I"]-1.) <= 1.e-11 and max(
                m["wn"], m["wp"], m["width"], m["dU"], m["rP"], m.get("dmu", 0.)) <= 1.e-11
            _require((j == len(prep)) == ready, "phase preparation stop")
    if prep:
        _require(prep[-1]["mu"] == t["mu"], "phase preparation mu")
    _phase_usage(t)
    charge_usage(t)


def _exchange_witness(ex, base, axes, weights, changed=None):
    """Проверить оба коэффициента по отклику исходной пары на том же поле."""
    frac = ex["fraction"]
    _require(type(frac) is float and 0 < frac < 1, "phase exchange fraction")
    scale = axes["spin"]*axes["step"]/(2*np.pi*axes["target_dimless"])

    def sheet(x):
        return scale*np.einsum("zeka,k,a->", x, axes["wk"], weights)

    n, h = sheet(base["L"]), sheet(base["P"])
    _require(0 < n < np.inf and 0 < h < np.inf, "phase exchange populations")
    a, b = frac*(h/(n+h)), frac*(n/(n+h))
    _same([ex["number"], ex["holes"]], [n, h], "phase exchange populations", atol=1e-12, rtol=1e-11)
    _same([ex["a"], ex["b"]], [a, b], "phase exchange coefficients", atol=1e-15, rtol=1e-11)
    if changed is None:
        return
    a, b = ex["a"], ex["b"]
    u, p = base["used_n"], base["used_p"]
    _require(np.array_equal(u+p, changed["used_n"]+changed["used_p"]), "phase exchange width")
    for key, x, y, depart, arrive in (("n", u, p, a, b), ("p", p, u, b, a)):
        new = changed["used_"+key]
        _same(new, x*(1-depart)+y*arrive, "phase exchange "+key, atol=1e-14)
        delta = np.linalg.norm(new-x)/max(np.linalg.norm(x), np.linalg.norm(new), np.finfo(float).tiny)
        _require(delta > 128*np.spacing(1.), "indistinct phase start "+key)
        _same(delta, ex["delta_"+key], "phase exchange delta "+key, atol=1e-14, rtol=1e-10)
    _same(sheet(changed["L"]), n, "phase exchange sheet", atol=1e-10, rtol=0.)


def _restart_files(parent, old, mode, shape):
    """Проверить сами переданные линии, в том числе перед подготовкой."""
    rows = old["checks"]
    _require(mode in ("fresh", "used") and parent.is_dir() and not parent.is_symlink()
             and old["process"] == "completed" and old["physical_validation"] == "pending"
             and old["diagnostic_only"] is True and old["mode_endian"] == "little"
             and np.isfinite(old["mu"]) and 0 < len(rows) == old["iteration"]["free"]
             and rows[-1]["i"] == len(rows), "phase restart parent state")
    root = parent/f"step_{len(rows)}"
    _require(root.is_dir() and not root.is_symlink(), "phase restart directory")
    files = rows[-1]["files"]
    for key in ("n", "p", "U"):
        name = mode+"_"+key
        dims = shape[:1] if key == "U" else shape
        _require(name in files and files[name]["element"] == "Float64"
                 and tuple(files[name]["shape"]) == dims, "phase restart shape "+name)
        _array(root, name, files[name], "little")
    return files


def _replay_source(t, i, ref):
    root, digest, j = ref
    root = Path(root)
    summary = root/"summary.toml"
    _require(not root.is_symlink() and type(j) is int and
             t["replay"][i-1] == dict(summary_sha256=digest, step=j), "phase replay digest")
    old, signature = _phase_document(summary)
    _require(signature == digest, "phase replay digest")
    _phase_header(old, expected_packages=t)
    _check_discretization_sources(t, old)
    charge_parent(t, old, reference=True)
    _require(old["schema"] == "qcl-modular-phases/v1" and old["process"] == "completed"
             and old["diagnostic_only"] and old["physical_validation"] == "pending"
             and 1 <= j <= len(old["checks"]), "phase replay reference")
    for key in ("operator", "versions", "model", "configuration", "base_sha256", "measure",
                "axes", "passport", "kernel_witness", "source_identity", "shift", "mu", "units"):
        _require(identical(old[key], t[key]), "phase replay "+key)
    step = root/f"step_{j}"
    _require(step.is_dir() and not step.is_symlink() and old["checks"][j-1]["files"] ==
             t["checks"][i-1]["files"], "phase replay arrays")
    _require(identical(old["checks"][j-1] | {"i": i}, t["checks"][i-1]), "phase replay diagnostics")
    return step


def verify_modular_phases(card, directory, *, restart=None, digest=None, replay=None, convolve_la=False,
                          reuse_pairs=False, expected_packages=None):
    """Пересчитать свободные шаги. Для квитанции повтора передайте список
    троек из каталога, хеша сводки и номера шага исходной цепочки.
    При convolve_la=True для общей группы LA с тремя и более лагами
    применяется свёртка без заворота. Прямой обход остаётся исходным путём.
    В expected_packages можно передать сохранённый до запуска план с versions и source_identity.
    Без него происхождение правильно оформленных ревизий остаётся непроверенным.
    """
    _require(type(convolve_la) is bool, "phase LA convolution flag")
    _require(type(reuse_pairs) is bool, "phase pair reuse flag")
    card, root = Path(card), Path(directory)
    source = root/"summary.toml"
    t, signature = _phase_document(source)
    request, input_sha = _phase_document(card)
    _require(identical(t["request"], request) and t["input_sha256"] == input_sha
             and t["base_sha256"] == _digest(card.parent/t["request"]["base"]), "phase input")
    _require(("previous_sha256" in t) == ("restart_mode" in t) == (restart is not None) == (digest is not None),
             "phase parent")
    old = None
    if restart is not None:
        path = Path(restart)/"summary.toml"
        old, prior_sha = _phase_document(path)
        _require(prior_sha == t["previous_sha256"] == digest, "phase restart signature")
        _require(old["schema"] == "qcl-modular-phases/v1", "phase restart parent")
    series = _series_card(card, t, old)
    _phase_header(t, replay=replay is not None, expected_packages=expected_packages)
    if old is not None:
        _phase_header(old, expected_packages=t)
        charge_parent(t, old)
        for key in ("operator", "model", "configuration", "base_sha256", "axes", "passport", "kernel_witness"):
            _require(identical(t[key], old[key]), "phase restart "+key)
    if replay is not None:
        _require(restart is not None and t["restart_mode"] == "used" and "exchange" not in t
                 and not t.get("preparation") and t["iteration"]["prepare"] == "none"
                 and len(t["checks"]) == len(replay) == len(t["replay"]), "phase replay schedule")
        locations = [_replay_source(t, i, ref) for i, ref in enumerate(replay, 1)]
    _check_execution_route(t, old)
    _base_inputs(card, t, t["request"])
    rule, terms = _rule(t), _kernels(root, t)
    if t["model"]["id"] in II_IDS:
        from .modular_impurity import impurity_coefficients

        impurity = impurity_coefficients(t, terms["impurity"])
    la = terms.get("acoustic")
    use_band = (convolve_la and la is not None and len(set(la.group)) == 1 and len(la.shifts) >= 3)
    a = t["axes"]
    shape = (a["nz"], a["ne"], a["nk"], len(rule[0]))
    _require(len(t["checks"]) == t["request"].get("free", 1) == t["iteration"]["free"] and
             bool(t.get("preparation")) == bool(t["request"].get("steps", 0)), "phase schedule")
    _require("charge_origin" not in t or (restart is not None and t["iteration"]["prepare"] == "none"),
             "unexpected phase charge origin")
    _require("exchange" not in t or (restart is not None and t["restart_mode"] == "used" and t["shift"] != 0),
             "phase exchange parent")
    previous, mode = None, "fresh"
    if restart is not None:
        mode = t["restart_mode"]
        _require(mode in ("fresh", "used") and (old["shift"] == t["shift"] or
                 (old["shift"] == 0 and mode == "fresh")), "phase parent voltage")
        if t["iteration"]["prepare"] != "thermal":
            _require(t["mu"] == old["mu"], "phase parent mu")
        else:
            first = t["preparation"][0]
            _require(first["metrics"]["dmu"] == abs(first["mu"]-old["mu"]), "phase parent dmu")
        _require(old["shift"] == old["request"]["shift"]*old["request"].get("offgrid", 1),
                 "phase requested restart shift")
        files = _restart_files(path.parent, old, mode, shape)
        if "exchange" in t:
            _require("exchange" not in old, "repeated phase exchange")
            if t.get("preparation"):
                base = _arrays(path.parent/f"step_{len(old['checks'])}", old["checks"][-1], shape)
                _exchange_witness(t["exchange"], base, a, rule[1])
                del base
        if not t.get("preparation"):
            previous = files
    measurements = []
    for i, row in enumerate(t["checks"], 1):
        _require(row["i"] == i and len(row["rows"]) == shape[-1], "phase step index")
        for r, node, weight in zip(row["rows"], *rule[:2], strict=True):
            _require(r["phase"] == node and r["weight"] == weight, "phase row measure")
        location = root/f"step_{i}"
        if replay is not None:
            _require(not location.exists() and not location.is_symlink(), "unexpected phase replay files")
            location = locations[i-1]
        v = _arrays(location, row, shape)
        if replay is not None:
            _require(_digest(Path(replay[i-1][0])/"summary.toml") == replay[i-1][1],
                     "changed phase replay reference")
        if previous is not None:
            if i == 1 and "exchange" in t:
                ex = t["exchange"]
                _require(mode == "used" and 0 < ex["fraction"] < 1 and
                         row["files"]["used_U"] == previous["used_U"], "phase exchange start")
                base = _arrays(Path(restart)/f"step_{len(old['checks'])}", old["checks"][-1], shape)
                _exchange_witness(ex, base, a, rule[1], v)
                del base
            else:
                for key in ("n", "p", "U"):
                    _require(row["files"]["used_"+key] == previous[mode+"_"+key], "phase chain "+key)
        measurements.append(_check_step(t, row, v, terms, rule, convolve_la=use_band, reuse_pairs=reuse_pairs))
        previous, mode = row["files"], "fresh"
    if restart is not None:
        _require(_digest(path) == digest, "changed phase parent summary")
    _require(signature == _digest(source), "changed phase summary")
    report = {"steps": measurements, "summary_sha256": signature, "diagnostic_only": True,
                "packages_matched_to_plan": expected_packages is not None, "method_usage": t.get("method_usage"),
                "variant": t["operator"]["rule"].get("variant_id", t["model"]["id"]),
                "pair_reuse": "bitwise" if reuse_pairs else "direct",
                "la_check": "convolution" if use_band else "direct" if la is not None else "absent",
                "physical_validation": "pending", "full_mass_verified": False}
    report["solver_first_failure"] = next(([i, m["failures"][0]] for i, m in enumerate(measurements, 1)
                                          if m["failures"]), None)
    report["independent_passed"] = all(m["direct_checks"]["independent_passed"] for m in measurements)
    report["preparation_stop"] = ("none" if not t.get("preparation") else
                                  "budget" if len(t["preparation"]) == t["request"]["steps"] else "ready")
    report["first_failure"] = next(([i, m["direct_checks"]["failed"][0]] for i, m in enumerate(measurements, 1)
                                   if m["direct_checks"]["failed"]), None)
    if "charge_method" in t:
        report["charge"] = charge_report(t, measurements)
    if t["model"]["id"] in II_IDS:
        report["impurity_coefficients"] = impurity
    if "charge_origin" in t:
        report["charge_origin"] = t["charge_origin"]
    if series is not None:
        _require(series == _series_card(card, t, old) and _digest(card) == t["input_sha256"],
                 "changed phase series")
        report.update(series_stage=card.stem, series_index_sha256=series)
        if "series" in t:
            report["series"] = t["series"]
    return report
