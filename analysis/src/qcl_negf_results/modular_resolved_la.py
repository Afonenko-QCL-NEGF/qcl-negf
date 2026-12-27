"""Две меры LA на общей тонкой оси БДД и контроль единственной замены ядра."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _require, _same
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_energy_groups import _components
from .modular_exchange_start import exchange_cost
from .modular_models import INELASTIC_BDD_IDS, model as _model

_PROJECTION_LIMIT = 1.e-8
_CONFLICT = {"group_start", "phase_start", "phase_power", "start_fraction", "save_history", "anderson",
             "radial_rule", "radial_nodes", "radial_order", "radial_rank", "radial_inertia", "mass_near"}
_CELL_OPTIONS = {"cell_level", "guard_order", "cell_rule", "cell_moments", "cell_support", "cell_candidate_limit"}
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


def joint_la(t):
    """Полная запись совместного контроля LA и адаптивных подъячеек."""
    req, op, it, plan = (t.get(k, {}) for k in ("request", "operator", "iteration", "plan"))
    fields = t.get("offgrid", {})
    on = resolved_la(t) and req.get("quadrature") == "adaptive"
    _require(on == ("joint_la" in plan) == ("held" in t.get("offgrid_files", {}))
             == ("held" in t.get("offgrid_controls", {})) == ("exchange_integrated" in fields)
             == ("within_inherited" in fields)
             and not any("joint_la" in part for part in (req, op, it, t, t.get("storage", {}))),
             "modular joint LA markers")
    if on:
        matrix = plan.get("matrix")
        _require(paired_la(t) and op.get("quadrature") == it.get("quadrature") == "adaptive"
                 and "cell" in plan and "within" in fields and "cell_files" in t
                 and type(matrix) is int and matrix > 0 and 12*matrix+2**20 < 2**63
                 and identical(plan["joint_la"], {"version": 1, "extra_bytes": 12*matrix+2**20}),
                 "modular joint LA plan or controls")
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


def resolved_cost(t, coarse):
    """Байты рабочих массивов и файлов LA сверх основной задачи и её квадратуры."""
    a, p, la = t["axes"], t["plan"], t["passport"]["acoustic"]
    joint = joint_la(t)
    z, e, k = (a[x] for x in ("nz", "ne", "nk"))
    s = t["request"]["offgrid"]
    _require(all(type(i) is int and i > 0 for i in (z, e, k, coarse["ne"]))
             and k >= 2 and e == s*coarse["ne"] and identical(p["matrix"], 16*z*z*e*k)
             and type(coarse["step"]) is float and 0. < coarse["step"] < math.inf
             and identical(a["step"], coarse["step"]/s), "modular LA budget axes")
    n = resolved_shifts(t)
    c = math.ceil(la["cutoff"]/coarse["step"])
    _require(identical(la["shifts"], c) and 0 < c < coarse["ne"] and c <= n, "modular LA inherited shifts")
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
        # rebuilt и retained сохраняются только на последнем шаге.
        # Третья запись held соответствует уже усреднённым G,L,P.
        record *= 3 if joint else 2
    _require(identical(p["la_sampling"], expected), "modular LA resolved budget")
    if joint:
        extra += p["joint_la"]["extra_bytes"]
        added_disk += 2**20
    # Обе проверки лимитов среды используют одну полную надбавку.
    # Обмен F→C однократен и не входит ни в plan.required_bytes, ни в цену LA.
    exchange_ram, exchange_disk = exchange_cost(t)
    return extra+exchange_ram, record+added_disk+exchange_disk


def verify_resolved_plan(t, coarse, base_disk):
    """Стоимость новой опоры, второго набора ядер и построения обеих мер."""
    req, op, it, p, env = (t[k] for k in ("request", "operator", "iteration", "plan", "environment"))
    a, model, la = t["axes"], t["model"], t["passport"]["acoustic"]
    joint = joint_la(t)
    _require(resolved_la(t) and model["id"] == req["model"] in INELASTIC_BDD_IDS
             and model["representation"] == "bdd_coordinates"
             and identical(model, _model(req["model"], req.get("representation")))
             and op["backend"] == req.get("backend", "band") == "band"
             and it.get("accelerator", "none") == req.get("accelerator", "none") in ("none", "diagonal")
             and it["prepare"] in ("none", "thermal", "damped", "charge", "transfer")
             and not _CONFLICT.intersection(req) and not {"phase_power", "group_start", "history_window",
                 "mass_near", "radial", "anderson"}.intersection(p)
             and not {"fill_start", "group_start", "phase_start", "phase_power", "history_window"}.intersection(t)
             and joint == ("cell" in p) == ("cell_files" in t)
             and (joint or (not any(_CELL_OPTIONS.intersection(x) for x in (req, op, it))
                            and op["quadrature"] == req.get("quadrature", "centres") == "centres")),
             "modular LA resolved operator")
    _require(la["model"] == "inelastic" and la["elastic"] is False
             and t["passport"]["voltage_per_period_V"] == 0.
             and t["passport"]["lattice_K"] == t["passport"]["lo_K"] == la["temperature_K"] > 0.
             and la["vertex"] == "cell" and type(la["nangle"]) is int and la["nangle"] > 0
             and type(la["order"]) is int and 2 <= la["order"] <= 128 and 0. < la["phase_limit"] < math.inf
             and identical(la["step"], coarse["step"]) and identical(la["kT"], a["kT"]),
             "modular LA resolved passport")
    _same(la["cutoff_meV"], la["cutoff"]*1.e3*a["energy_scale_eV"], "modular LA cutoff units")
    extra, added = resolved_cost(t, coarse)
    memory, disk = p["required_bytes"]+extra, base_disk+added
    _require(0 < memory < 2**63 and 0 < disk < 2**63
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


def check_rebuilt(t, transfer, rebuilt, *, actual=False, integrated=False):
    """Замена LA на перенесённом входе, фактическом центре или средних по фазе.

    На каждой из трёх опор фиксированы обе инжекции, G, L, P и геометрия.
    Абсолютная разность свежих мощностей указана в Вт/см². Для средних
    это мощность от произведений средних, отдельно от журнала фаз.
    """
    joint = joint_la(t)
    _require(not (actual and integrated) and (not integrated or joint), "modular LA rebuilt comparison")
    if integrated:
        key, reference = "exchange_integrated", "held"
        b = t
    elif actual:
        key, reference = "exchange_actual", "retained"
        b = t["cell_files"][-1] if joint else t
        _require(not joint or identical(b["step"], t["iteration"]["free"]), "modular LA final centre")
    else:
        key, reference = "exchange", "transfer"
        b = t["offgrid_controls"]["rebuilt"]
    a = t["offgrid_controls"][reference]
    left = t["offgrid_files"][reference]
    right = b["mode_files"] if actual or integrated else t["offgrid_files"]["rebuilt"]
    same = {"used_n", "used_p", "used_U", "G", "L", "P", "face_current", "profile", "current", "fresh_U"}
    _require(left.keys() == right.keys() == transfer.keys() == rebuilt.keys() == same | {"fresh_n", "fresh_p"},
             "modular LA rebuilt file set")
    # SHA каждого файла уже сверены в _arrays. На входе без диска также
    # проверяем побитовое равенство, не выделяя копий всего набора.
    for name in sorted(same):
        x, y = transfer[name], rebuilt[name]
        _require(identical(left[name], right[name]) and x.dtype == y.dtype and x.shape == y.shape,
                 "modular LA rebuilt record "+name)
        _require(_same_bits(x, y), "modular LA rebuilt "+name)
    _require(identical(a["window"], b["window"])
             and a["channels"].keys() == b["channels"].keys() == t["channels"].keys()
             and all(identical(a["channels"][k], b["channels"][k]) for k in a["channels"] if k != "acoustic")
             and a["metrics"].keys() == b["metrics"].keys()
             and all(identical(a["metrics"][k], b["metrics"][k]) for k in a["metrics"].keys()-_CHANGED),
             "modular LA rebuilt common outputs")
    gaps = t["offgrid"]
    exchange = gaps[key]
    _require(all(identical(exchange[k], 0.) for k in _COMMON), "modular LA exchange of unchanged observables")
    if paired_la(t):
        _require(identical(exchange["power"], abs(b["metrics"]["fresh"]-a["metrics"]["fresh"])),
                 "modular LA exchange power on fixed electronic input")
    if actual:
        _require(all(identical(gaps["sources"][k], gaps["sources_inherited"][k]) for k in _COMMON),
                 "modular LA sources common observables")
    if integrated:
        _require(all(identical(gaps["within"][k], gaps["within_inherited"][k]) for k in _COMMON)
                 and all(identical(gaps["within"][k], 0.) for k in ("used_n", "used_p")),
                 "modular LA within common observables")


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
    for name in ("LO", "acoustic") if t["model"]["lo"] != "off" else ("acoustic",):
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
