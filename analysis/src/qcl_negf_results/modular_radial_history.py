"""Опции, стоимость и журнал общей квадратуры по площади кольца."""
from __future__ import annotations

import math

from .equilibrium import _EPS, _require
from .equilibrium_bdd_checkpoint import identical
from .modular_cell_history import _agree
from .modular_models import representation_modes

_DEFAULTS = dict(radial_order=8, radial_nodes=256, radial_rank=256)
_OPTIONS = {"radial_rule", "radial_inertia", *_DEFAULTS}
_INFO = {"evaluations", "fallback", "change", "gates", "coverage_verified"}
_MAX = 2**63-1


def _integer(x, lo=1, hi=_MAX):
    return type(x) is int and lo <= x <= hi


def _options(t):
    req = t.get("request", {})
    op, it, plan = (t.get(k, {}) for k in ("operator", "iteration", "plan"))
    if "radial_rule" not in req:
        _require(all(not _OPTIONS.intersection(r) for r in (req, op, it))
                 and not {"radial_faces", "radial_files"}.intersection(t) and "radial" not in plan
                 and all("radial" not in row for key in ("preparation", "checks") for row in t.get(key, ())),
                 "modular unexpected radial witness")
        return {}
    opts = {k: req.get(k, v) for k, v in _DEFAULTS.items()}
    opts["radial_rule"] = req["radial_rule"]
    _require(opts["radial_rule"] in ("gauss", "rational") and _integer(opts["radial_order"], 2, 32)
             and _integer(opts["radial_nodes"], opts["radial_order"], 1024)
             and _integer(opts["radial_rank"], 1, 4096), "modular radial options")
    _require(all(identical(r.get(k), v) for r in (op, it) for k, v in opts.items()),
             "modular radial expanded options")
    if any("radial_inertia" in r for r in (req, op, it)):
        _require(all(r.get("radial_inertia") is True for r in (req, op, it)), "modular inertia option")
        opts["radial_inertia"] = True
    witness = t.get("kernel_witness")
    _require(type(witness) is dict and witness and witness.keys() == t["channels"].keys(),
             "modular radial kernel witness")
    _require(req.get("quadrature", "centres") == op["quadrature"] == "centres"
             and req.get("accelerator", "none") == it.get("accelerator", "none") == "none"
             and req.get("prepare", "none") == it["prepare"] != "transfer_newton"
             and req.get("offset", False) is False and identical(req.get("mass_order", 0), 0)
             and not {"cell_level", "guard_order", "cell_rule", "cell_moments", "cell_candidate_limit"}.intersection(req)
             and not {"cell_files", "newton", "offset", "mass"}.intersection(t) and "cell" not in plan,
             "modular incompatible radial options")
    return opts


def _faces(t, nk):
    faces, wk = t["radial_faces"], t["axes"]["wk"]
    _require(type(faces) is list and type(wk) is list and len(faces) == nk+1 and len(wk) == nk
             and faces[0] == 0. and all(type(v) is float and math.isfinite(v) for v in (*faces, *wk)),
             "modular radial faces")
    for lo, hi, weight in zip(faces[:-1], faces[1:], wk, strict=True):
        area = 4*math.pi*weight
        _require(lo < hi and weight > 0. and abs(hi-lo-area) <= 128*_EPS*hi
                 and math.isclose(hi-lo, area, rel_tol=1.e-11), "modular radial area")
    if "passport" in t:
        p = t["passport"]
        k, scale = p["k_nm_inv"], p["L0_m"]
        tol = 128*_EPS*max(1., faces[-1])
        _require(type(scale) is float and 0. < scale < math.inf and type(k) is list and len(k) == nk
                 and all(type(r) is float and 0. <= r < math.inf and (i == 0 or r > k[i-1])
                         and faces[i]-tol <= (r*1.e9*scale)**2 <= faces[i+1]+tol for i, r in enumerate(k)),
                 "modular radial original radii")


def _plan(t, opts):
    p, a = t["plan"], t["axes"]
    z, e, k = a["nz"], a["ne"], a["nk"]
    periods, shift = t["configuration"]["bdd_periods"], t["shift"]
    modes = representation_modes(t["model"]["representation"])
    _require(all(_integer(n, 2) for n in (z, e, k)) and _integer(periods, 3) and periods % 2 == 1
             and _integer(shift, 1-e, e-1) and modes <= z and identical(t["operator"]["periods"], periods),
             "modular radial dimensions")
    matrix, face = 16*z*z*e*k, 8*(z+1)*e*k
    # При нуле каждая энергия образует отдельный класс. При поле
    # добавочные периоды учитываются на обоих концах каждого класса.
    classes = abs(shift) or e
    short, remainder = divmod(e, classes)
    lengths = [short, short+1] if remainder else [short]
    axis = dict(nz=z, ne=e, nk=k, modes=modes, periods=periods, shift=shift, matrix=matrix,
                classes=classes, lengths=lengths)
    _require(all(identical(p[name], v) for name, v in axis.items()), "modular radial plan axes")
    _faces(t, k)
    length = periods-1+lengths[-1]
    width = modes or z
    rank = length*width
    candidates = (e+(periods-1)*classes)*width
    use = opts["radial_rule"] == "rational" and rank <= opts["radial_rank"]
    order = opts["radial_order"]
    cap = opts["radial_nodes"] if use else order
    pole = 0
    if use:
        pole = 16*(candidates+3*z*z*length+2*z*length*rank+20*rank**2+256*rank+8*z*z+256*z)
    scalar = 1024*cap*k+16*order**2*4096+(256*candidates if use else 0)
    extra = 28*(matrix+face)+8*z*k+pole+scalar+2**20
    radial = dict(opts, rank=rank, candidates=candidates, use_poles=use, pole_bytes=pole,
                  extra_bytes=extra, max_real=1+cap+2*order, control_order=2*order)
    if opts.get("radial_inertia"):
        work = 16*(3*z*z*length+8*z*length+32*z*z+256*z)
        if modes:
            size = length if rank <= opts["radial_rank"] else length-1
            r = size*modes
            if size >= 3 and r <= opts["radial_rank"]:
                work = max(work, 16*(3*z*z*size+2*z*size*r+20*r*r+256*r+8*z*z+256*z))
        inertia = 64*classes*(1+k)+work
        extra += inertia+14*(matrix+face)+4096*k*order
        radial.update(inertia_bytes=inertia, classes=classes, subdivided_order=4*order,
                      extra_bytes=extra, max_real=1+cap+6*order)
    _require(max(rank, candidates, extra) <= _MAX and identical(p["radial"], radial),
             "modular radial resource plan")
    return radial


def _resources(t, radial):
    p, req, it = t["plan"], t["request"], t["iteration"]
    z, e, k, matrix = p["nz"], p["ne"], p["nk"], p["matrix"]
    save = req.get("save_free", False)
    steps, free = it["steps"], it["free"]
    _require(type(save) is bool and _integer(steps, 0, 1049) and _integer(free, 1, 1050-steps)
             and identical(req.get("steps", 0), steps) and identical(req.get("free", 1), free),
             "modular radial schedule")
    copies = free if save else 1
    expected = list(range(1, free+1)) if save else [free]
    records = t["radial_files"]
    _require(type(records) is list and len(records) == copies
             and identical([r["step"] for r in records], expected), "modular radial recorded steps")
    # По три комплекта массивов на сохранённый шаг. Обе копии описи
    # включают панели, кратности и численные журналы каждого шага.
    env = t["environment"]
    memory, disk = env["required_memory_bytes"], env["required_disk_bytes"]
    storage, required, kernel = t["storage"]["required_bytes"], p["required_bytes"], p["kernel_bytes"]
    _require(all(_integer(v) for v in (memory, disk, storage, required, kernel)), "modular radial resource types")
    logs = copies*k*(2**14+1024*radial["max_real"])+(steps+free)*2**14
    record = 7*matrix+8*(z+1)*e*k+32*z+2**16
    split = radial.get("radial_inertia", False)
    if split:
        logs += copies*k*radial["classes"]*256
    size = (3+int(split))*copies*record+kernel+2**24+2048*(e+z*z)+(steps+free)*(2**15+128*z)+2*logs
    fill = 2*matrix+8*z if "start_fraction" in req else 0
    _require(required >= storage+radial["extra_bytes"]+3*logs and memory >= required+fill,
             "modular radial memory budget")
    _require(disk >= size+(fill+2**16 if fill else 0), "modular radial disk budget")


def radial_controls(t):
    """Вернуть раскрытые опции для operator и iteration. У старых точек они отсутствуют."""
    try:
        opts = _options(t)
        if opts:
            _resources(t, _plan(t, opts))
        return opts
    except (ArithmeticError, KeyError, TypeError, IndexError, AttributeError) as exc:
        raise ValueError(f"invalid modular radial controls {exc}") from exc


def _inertia_history(info, plan, nk, free, gates):
    r = info["inertia"]
    keys = ("classes", "ambiguous", "finite_width", "hits", "poles", "zero_hits")
    _require(type(r) is dict and r.keys() == {*keys, "change"} and all(_integer(r[k], 0) for k in keys),
             "modular inertia counters")
    total, errors, width, hits, poles, zero = (r[k] for k in keys)
    _require(total == nk*plan["classes"] and errors <= total and width <= total and zero <= total-width
             and zero <= hits <= total-errors and hits-zero <= width and hits <= poles <= hits*plan["rank"],
             "modular inertia counts")
    if errors or zero:
        gates.append("radial_inertia")
    if not _agree(r["change"], compact=not free):
        gates.append("radial_subdivided")


def radial_history(t, row, *, free):
    """Проверить строку после radial_controls. Возвращает причины в порядке Solver."""
    try:
        _require(type(free) is bool, "modular radial step type")
        if "radial_rule" not in t.get("request", {}):
            _require("radial" not in row, "modular unexpected radial step")
            return []
        p, nk = t["plan"]["radial"], t["axes"]["nk"]
        info, order = row["radial"], p["radial_order"]
        fields = _INFO | {"direct"} if free else _INFO
        split = p.get("subdivided_order", 0)
        if split:
            fields = fields | {"inertia"}
        _require(type(info) is dict and info.keys() == fields and info["coverage_verified"] is False,
                 "modular radial step fields")
        fallback, count = info["fallback"], info["evaluations"]
        rational = p["radial_rule"] == "rational"
        _require(_integer(fallback, 0, nk) and (rational or fallback == 0)
                 and (not rational or p["use_poles"] or fallback == nk), "modular radial fallback")
        # Кольца идут параллельно. Стоимость задаёт самая длинная
        # последовательность панелей. Исходные радиусы есть только в free.
        _require(_integer(count, 3*order+int(free)+split, p["max_real"]-1+int(free)),
                 "modular radial evaluations")
        primary = count-p["control_order"]-int(free)-split
        _require(primary % order == 0 and (fallback < nk or primary == order),
                 "modular radial panel count")
        gates = ["radial_fallback"] if rational and fallback else []
        if not _agree(info["change"], compact=not free):
            gates.append("radial_order")
        if split:
            _inertia_history(info, p, nk, free, gates)
        if free:
            _agree(info["direct"], compact=False)
        _require(identical(info["gates"], gates), "modular radial gates")
        return gates
    except (KeyError, TypeError, ValueError, IndexError, AttributeError) as exc:
        raise ValueError(f"invalid modular radial history {exc}") from exc
