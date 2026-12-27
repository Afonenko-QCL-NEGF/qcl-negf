"""Две меры LA на общей тонкой оси БДД и контроль единственной замены ядра."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _require, _same
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_energy_groups import _components

_PROJECTION_LIMIT = 1.e-8
_CONFLICT = {"group_start", "phase_start", "phase_power", "start_fraction", "save_history", "anderson",
             "radial_rule", "radial_nodes", "radial_order", "radial_rank", "radial_inertia", "mass_near",
             "cell_level", "guard_order", "cell_rule", "cell_moments"}
_CHANGED = {"wn", "wp", "width", "psd", "psd_relative", "kms", "collision_fresh", "fresh", "field_plus_fresh"}
_COMMON = ("number", "profile", "current", "potential", "G", "L", "P", "used_n", "used_p")


def paired_la(t):
    """Версия 1 включает одновременно пары до группировки и четвёртую опору."""
    plan = t.get("plan", {}).get("la_sampling", {})
    on = "pair_version" in plan
    fields = t.get("offgrid", {})
    _require(on == ("la_pairs" in t) == ("retained" in t.get("offgrid_files", {}))
             == ("retained" in t.get("offgrid_controls", {})) == ("exchange_actual" in fields)
             == ("sources_inherited" in fields) and "pair_version" not in t
             and (not on or (identical(plan["pair_version"], 1) and "la_sampling" in t["request"])),
             "modular LA pair version or markers")
    return on


def resolved_la(t):
    """Отсутствие опции означает старый оператор даже при наличии подцентров."""
    req, op, plan = (t.get(k, {}) for k in ("request", "operator", "plan"))
    on = "la_sampling" in req
    _require(on == ("la_sampling" in op) == ("la_sampling" in plan) == ("inherited_kernels" in t)
             and not any("la_sampling" in part for part in (t, t.get("iteration", {}), t.get("storage", {}))),
             "modular LA sampling markers")
    if on:
        _require(req["la_sampling"] == op["la_sampling"] == "resolved" and req.get("offgrid") in (3, 5)
                 and type(req.get("offgrid")) is int and "kernel_witness" in t, "modular LA sampling option")
    paired_la(t)
    return on


def resolved_shifts(t):
    """Число положительных сдвигов определяется физической отсечкой."""
    a, la = t["axes"], t["passport"]["acoustic"]
    step, cap = a["step"], la["cutoff"]
    _require(all(type(x) is float and 0. < x < math.inf for x in (step, cap))
             and 0. < cap/step <= a["ne"]-1, "modular LA resolved cutoff")
    count = math.ceil(cap/step)
    _require(identical(t["plan"]["la_sampling"]["fine_shifts"], count), "modular LA resolved shifts")
    return count


def verify_resolved_plan(t, coarse, base_disk):
    """Стоимость новой опоры, второго набора ядер и построения обеих мер."""
    req, op, it, p, env = (t[k] for k in ("request", "operator", "iteration", "plan", "environment"))
    a, model, la = t["axes"], t["model"], t["passport"]["acoustic"]
    _require(resolved_la(t) and model["id"] == req["model"] in ("M5", "M8")
             and model["representation"] == "bdd_coordinates" and model["covariance"] == "D"
             and model["groups"] == "two_lo_one_elsewhere" and model["la"] == "inelastic_paired"
             and model["lo"] == "bulk_single_mode" and op["backend"] == req.get("backend", "band") == "band"
             and it.get("accelerator", "none") == req.get("accelerator", "none") in ("none", "diagonal")
             and it["prepare"] in ("none", "thermal", "damped", "charge", "transfer")
             and not _CONFLICT.intersection(req) and not {"phase_power", "group_start", "history_window",
                 "mass_near", "radial", "cell", "anderson"}.intersection(p)
             and not {"fill_start", "group_start", "phase_start", "phase_power", "history_window"}.intersection(t),
             "modular LA resolved operator")
    _require(la["model"] == "inelastic" and la["elastic"] is False
             and t["passport"]["voltage_per_period_V"] == 0.
             and t["passport"]["lattice_K"] == t["passport"]["lo_K"] == la["temperature_K"] > 0.
             and la["vertex"] == "cell" and type(la["nangle"]) is int and la["nangle"] > 0
             and type(la["order"]) is int and 2 <= la["order"] <= 128 and 0. < la["phase_limit"] < math.inf
             and identical(la["step"], coarse["step"]) and identical(la["kT"], a["kT"]),
             "modular LA resolved passport")
    _same(la["cutoff_meV"], la["cutoff"]*1.e3*a["energy_scale_eV"], "modular LA cutoff units")
    c, n = math.ceil(la["cutoff"]/coarse["step"]), resolved_shifts(t)
    _require(identical(la["shifts"], c) and 0 < c < coarse["ne"] and c <= n, "modular LA inherited shifts")
    z, e, k = (a[x] for x in ("nz", "ne", "nk"))
    pairs, f = k*(k+1)//2, n+1
    extra = 12*p["matrix"]+8*z*(z+256+8*f*(pairs+1))+(8192+512*pairs)*f+128*e+2**21
    added_disk = 8*z*(f+6)+4096*f+2**20
    expected = dict(coarse_shifts=c, fine_shifts=n, step=a["step"], extra_bytes=extra, disk_bytes=added_disk)
    record = 7*p["matrix"]+8*(z+1)*e*k+32*z+2**16
    if paired_la(t):
        raw = 8*z*pairs*(c+n+2)
        metadata = (4096+512*pairs)*(c+n+2)+2**20
        extra += 12*p["matrix"]+2*(raw+metadata)
        added_disk += raw+metadata
        expected.update(pair_version=1, extra_bytes=extra, disk_bytes=added_disk)
        record *= 2
    memory, disk = p["required_bytes"]+extra, base_disk+record+added_disk
    _require(identical(p["la_sampling"], expected) and 0 < memory < 2**63 and 0 < disk < 2**63
             and identical(env["required_memory_bytes"], memory) and identical(env["required_disk_bytes"], disk)
             and type(env.get("additional_safe_bytes")) is int and env["additional_safe_bytes"] >= memory
             and type(env.get("available_disk_bytes")) is int and env["available_disk_bytes"] >= disk,
             "modular LA resolved budget")


def _same_bits(x, y):
    """Порционные сравнения, в том числе знак нуля. Энергия предпоследняя."""
    if x.ndim == 1:
        return np.array_equal(x.view(np.uint64), y.view(np.uint64))
    chunk = max(1, 2**16//math.prod(x.shape[:-2]))
    for k in range(x.shape[-1]):
        for start in range(0, x.shape[-2], chunk):
            u, v = x[..., start:start+chunk, k], y[..., start:start+chunk, k]
            for a, b in ((u.real, v.real), (u.imag, v.imag)) if np.iscomplexobj(u) else ((u, v),):
                if not np.array_equal(a.view(np.uint64), b.view(np.uint64)):
                    return False
    return True


def check_rebuilt(t, transfer, rebuilt, *, actual=False):
    """При одних used, G, L, P меняются только две свежие инжекции и их производные."""
    if actual:
        left, right = t["offgrid_files"]["retained"], t["mode_files"]
        a, b = t["offgrid_controls"]["retained"], t
    else:
        left, right = (t["offgrid_files"][key] for key in ("transfer", "rebuilt"))
        a, b = (t["offgrid_controls"][key] for key in ("transfer", "rebuilt"))
    same = {"used_n", "used_p", "used_U", "G", "L", "P", "face_current", "profile", "current", "fresh_U"}
    _require(left.keys() == right.keys() == transfer.keys() == rebuilt.keys() == same | {"fresh_n", "fresh_p"},
             "modular LA rebuilt file set")
    # SHA каждого файла уже сверены в _arrays. На входе без диска также
    # проверяем побитовое равенство, не выделяя копий всего набора.
    for key in sorted(same):
        x, y = transfer[key], rebuilt[key]
        _require(identical(left[key], right[key]) and x.dtype == y.dtype and x.shape == y.shape,
                 "modular LA rebuilt record "+key)
        _require(_same_bits(x, y), "modular LA rebuilt "+key)
    _require(identical(a["window"], b["window"])
             and a["channels"].keys() == b["channels"].keys() == t["channels"].keys()
             and all(identical(a["channels"][k], b["channels"][k]) for k in a["channels"] if k != "acoustic")
             and a["metrics"].keys() == b["metrics"].keys()
             and all(identical(a["metrics"][k], b["metrics"][k]) for k in a["metrics"].keys()-_CHANGED),
             "modular LA rebuilt common outputs")
    gaps = t["offgrid"]
    exchange = gaps["exchange_actual" if actual else "exchange"]
    _require(all(identical(exchange[k], 0.) for k in _COMMON), "modular LA exchange of unchanged observables")
    if paired_la(t):
        _require(identical(exchange["power"], abs(b["metrics"]["fresh"]-a["metrics"]["fresh"])),
                 "modular LA exchange power on fixed electronic input")
    if actual:
        _require(all(identical(gaps["sources"][k], gaps["sources_inherited"][k]) for k in _COMMON),
                 "modular LA sources common observables")


def _projection(coarse, fine, s):
    """Грубая шляпка как сумма тонких, до умножения на тепловые факторы.

    Верхний узел при неполном последнем интервале учитывается в обеих
    мерах. Две независимые квадратуры q_z дают только приближённое равенство.
    """
    _require(all(np.isfinite(c).all() and (c >= 0.).all() for c in (coarse, fine)),
             "modular LA positive covariance")
    scale = max(float(coarse.max()), float(fine.max()), np.finfo(float).tiny)
    base = coarse/scale
    projected = np.zeros_like(base)
    for r in range(fine.shape[1]):
        m, j = divmod(r, s)
        term = fine[:, r]/scale
        projected[:, m] += (1.-j/s)*term
        if j and m+1 < base.shape[1]:
            projected[:, m+1] += (j/s)*term
    diff = abs(projected-base)
    norm = max(float(np.linalg.norm(base)), float(np.linalg.norm(projected)), np.finfo(float).tiny)
    relative = float(np.linalg.norm(diff)/norm)
    mismatch = int(np.count_nonzero(coarse.any(axis=0) != projected.any(axis=0)))
    verified = relative <= _PROJECTION_LIMIT and mismatch == 0
    max_abs = float(diff.max())*scale
    _require(math.isfinite(max_abs), "modular LA covariance projection")
    return dict(relative=relative, max_abs=max_abs, limit=_PROJECTION_LIMIT,
                support_mismatches=mismatch, verified=verified)


def _graph(t, kernels):
    ne, s = t["axes"]["ne"], t["request"]["offgrid"]
    offsets, la = set(), []
    if t["shift"]:
        offsets.add(abs(t["shift"]))
    for name in ("LO", "acoustic"):
        op = kernels[name]
        for i, shift in enumerate(op.shifts):
            if shift and op.covariance[:, :, i].any() and (op.emission[i] or op.absorption[i]):
                offsets.add(shift)
                if name == "acoustic":
                    la.append(shift)
    _, groups = _components(ne, offsets)
    return dict(energy_groups=groups, active_positive=len(la), cross_shifts=sum(m % s != 0 for m in la))


def read_inherited(root, t, kernels):
    """Прочитать подписанные обе меры, проверить, что замена касается только LA."""
    from .modular_kernels import read_kernels

    area = root/"inherited"
    _require(area.is_dir() and not area.is_symlink() and {p.name for p in area.iterdir()} == {"kernels"},
             "modular LA inherited directory")
    before, after = t["inherited_kernels"], t["kernel_witness"]
    _require(before.keys() == after.keys() == kernels.keys()
             and all(identical(before[k], after[k]) for k in before if k != "acoustic"),
             "modular LA inherited common kernels")
    inherited = read_kernels(area, t, inherited=True)
    s = t["request"]["offgrid"]
    old, new = inherited["acoustic"], kernels["acoustic"]
    _require(old.group == new.group == [1]*t["axes"]["nk"]
             and all(op.probes is None and op.covariance.shape[1::2] == (1, 1) for op in (old, new)),
             "modular LA covariance axes")
    gap = _projection(old.covariance[:, 0, :, 0], new.covariance[:, 0, :, 0], s)
    plan = t["plan"]["la_sampling"]
    info = dict(mode="resolved", coarse_shifts=plan["coarse_shifts"], fine_shifts=plan["fine_shifts"],
                step_E0=plan["step"], inherited=_graph(t, inherited), resolved=_graph(t, kernels),
                inherited_arrays=len(inherited), hat_projection=gap, material_rebuilt=False,
                diagnostic_failures=[] if gap["verified"] else ["la_hat_projection"])
    if paired_la(t):
        from .modular_resolved_pairs import verify_pairs

        info["pairs"] = verify_pairs(root, t, old, new)
        info["diagnostic_failures"].extend(info["pairs"]["diagnostic_failures"])
    return inherited, info
