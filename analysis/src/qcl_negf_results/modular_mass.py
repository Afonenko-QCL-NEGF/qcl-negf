"""Контроль двух порядков спектральной массы при нулевом поле."""
import math

import numpy as np

from .commits import safe_path
from .equilibrium import _measure, _require
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_measurement import _array
from .equilibrium_bdd_replay import _MATRIX
from .equilibrium_matsubara import _bdd
from .modular_observables import projector

_BLOCKS = ("node", "inner", "left", "right")
_EXTREMA = ("radius", "window", "node_inner", "spectral", "closure", "minimum_psd", "dyson", "mismatch")


def _check(actual, expected, name):
    _require(type(actual) in (float, int) and math.isfinite(actual)
             and math.isclose(actual, expected, rel_tol=1.e-11, abs_tol=1.e-13), "modular mass "+name)


def _read(root, name, saved, a, reference):
    folder = safe_path(root, "mass/"+name)
    _require(isinstance(saved, dict) and saved.keys() == {"metrics", "by_ring", "fileset"},
             "modular mass level "+name)
    records = saved["fileset"]
    _require(folder.is_dir() and isinstance(records, dict) and set(records) == {*_BLOCKS, "projector"}
             and {p.name for p in folder.iterdir()} == {key+".bin" for key in records},
             "modular mass fileset "+name)
    nz, nk = a["nz"], a["nk"]
    arrays = {}
    for key, record in records.items():
        shape = [nz, nz] if key == "projector" else [nz, nz, nk]
        _require((folder/(key+".bin")).is_file() and identical(record["shape"], shape)
                 and record["element"] == "ComplexF64",
                 "modular mass shape or type "+key)
        arrays[key] = _array(folder, key, record, "little")
    error = float(np.linalg.norm(arrays.pop("projector")-reference)/np.linalg.norm(reference))
    _require(error <= _MATRIX, "modular mass projector "+name)
    _require(isinstance(saved["by_ring"], list) and len(saved["by_ring"]) == nk, "modular mass rings")
    return arrays, dict(projector_error=error, node_error=0., by_ring=[])


def _nodes(t, files, edge):
    """Мера dE/(2π) без спина и суммирования по кольцам. Держим один срез по k."""
    p, a = t["passport"], t["axes"]
    nz, ne, step = a["nz"], a["ne"], a["step"]
    _, diagonal, links, ends = _bdd(p, _measure(t["configuration"], p, planned=True))
    hop, left, right = ends
    bonds = np.abs(np.r_[hop, links, hop])
    block = max(1, 2**16//(nz*nz))
    for k in range(a["nk"]):
        # Максимум сумм по строкам включает целый период в середине и оба торца.
        d = diagonal[:, k]+files["used_U"]
        h = max(np.max(abs(d)+bonds[:-1]+bonds[1:]), abs(d[0]+left)+abs(links[0]),
                abs(d[-1]+right)+abs(links[-1]))
        node = np.zeros((nz, nz), complex)
        weight = np.zeros_like(node)
        for start in range(0, ne, block):
            part = np.s_[:, :, start:min(ne, start+block), k]
            g = files["G"][part]
            node += (1j*step/(2*np.pi)*(g-g.conj().swapaxes(0, 1))).sum(axis=2)
            w = files["used_n"][part]+files["used_p"][part]
            weight += (.5*(w+w.conj().swapaxes(0, 1))).sum(axis=2)
        radius = max(h, edge)+math.sqrt(np.linalg.norm(weight, np.inf)*step/(2*np.pi))
        yield k, node, float(radius)


def _row(saved, k, matrices, node, reference, scale, radius):
    _require(identical(saved["k"], k+1), "modular mass ring index")
    for key in ("dyson", "mismatch"):
        x = saved[key]
        _require(type(x) in (float, int) and math.isfinite(x) and x >= 0, "modular mass "+key)
    row = dict(k=k+1, radius=radius, dyson=saved["dyson"], mismatch=saved["mismatch"])
    minimum = math.inf
    for key, m in matrices.items():
        _require(np.linalg.norm(m-m.conj().T) <= 1.e-12*max(1., np.linalg.norm(m)),
                 "modular mass Hermitian "+key)
        minimum = min(minimum, float(np.linalg.eigvalsh(m, UPLO="U")[0]))
        row[key+"_trace"] = float(np.trace(m).real)

    def norm(m):
        return float(np.linalg.norm(m)/scale)

    n, inner, left, right = (matrices[key] for key in _BLOCKS)
    error = norm(n-node)
    _require(error <= _MATRIX, "modular mass node from G")
    row.update(window=norm(n-reference), node_inner=norm(n-inner), minimum_psd=minimum,
               spectral=norm(n+left+right-reference), closure=norm(inner+left+right-reference))
    for key, value in row.items():
        _check(saved[key], value, key)
    return row, error


def _plan(t, order, bound, slots):
    """Число панелей контура и байтов его рабочих массивов по сохранённому плану."""
    a = t["axes"]
    nz, ne, nk = a["nz"], a["ne"], a["nk"]
    ratio = bound/a["step"]
    _require(type(slots) is int and 1 <= slots <= nk and math.isfinite(ratio) and ratio > 0,
             "modular mass contour dimensions")
    if "environment" in t:
        threads = t["environment"]["julia_threads"]
        _require(type(threads) is int and slots == min(threads, nk), "modular mass workers")
    inner, outer = 16, 1
    y = 0.
    while y < ne/16:
        inner += 2
        y = .25 if not y else y*4
    y = 0.
    while y < ratio:
        outer += 1
        y = .125 if not y else y*3
    points = (inner+4*outer)*order
    capacity = (20+2*math.ceil(math.log2(ne))+4*(6+math.ceil(math.log2(ratio))))*order
    buffers = nz**2*(4*nk+1)+slots*(nz**2*(ne+t["operator"]["periods"]+40)+ne*16)
    storage = t["storage"]["required_bytes"]
    _require(type(storage) is int and storage > 0, "modular mass storage")
    required = storage+16*buffers+256*nk+192*capacity+64*order**2
    if "environment" in t:
        _require(required <= t["environment"]["additional_safe_bytes"], "modular mass memory budget")
    return dict(inside=order, outside=order, slots=slots, points=points, required_bytes=required)


def _summary(t, saved, report, order, lo, hi, slots):
    metrics = saved["metrics"]
    rows = report["by_ring"]
    worst = {}
    measured = {}
    for key in _EXTREMA:
        extreme = min if key == "minimum_psd" else max
        worst[key] = extreme(rows, key=lambda row: row[key])["k"]
        measured[key] = rows[worst[key]-1][key]
        _check(metrics[key], measured[key], key+" aggregate")
    _check(t["metrics"]["window"], measured["window"], "window maximum")
    _check(metrics["lo"], lo, "lo")
    _check(metrics["hi"], hi, "hi")
    bound = metrics["bound"]
    _check(bound, 2*measured["radius"], "bound")
    _require(bound > measured["radius"], "modular mass external bound")
    plan = _plan(t, order, bound, slots)
    for key, value in plan.items():
        _require(identical(metrics[key], value), "modular mass "+key)
    report.update(metrics=dict(plan, **measured, lo=lo, hi=hi, bound=bound), worst_ring=worst)


def verify_mass(root, t, files):
    """Сверить сохранённые интегралы. Разности квадратур дают эмпирическую меру изменения."""
    request, mass, a = t["request"], t["mass"], t["axes"]
    order, periods = request.get("mass_order"), t["operator"]["periods"]
    folder = safe_path(root, "mass")
    _require(type(order) is int and 2 <= order <= 64 and isinstance(mass, dict) and folder.is_dir()
             and set(mass) == {p.name for p in folder.iterdir()} == {"low", "high"}, "modular mass order")
    _require(identical(request["shift"], 0) and identical(t["shift"], 0) and identical(t["voltage"], 0.)
             and "kms" in t["metrics"], "modular mass zero field")
    plan = t["plan"]
    _require(type(periods) is int and periods >= 3 and periods % 2 and t["operator"]["quadrature"] == "centres"
             and identical(plan["pad"], 0) and identical(plan["lengths"], [1]) and identical(plan["classes"], a["ne"])
             and identical(periods, t["configuration"]["bdd_periods"]), "modular mass geometry")
    reference = projector(t)
    _require(reference is not None, "modular mass projector missing")
    scale = np.linalg.norm(reference)
    _check(t["window"]["trace"], float(np.trace(reference).real), "projector trace")
    lo = a["en"][0]-a["step"]/2
    hi = lo+a["ne"]*a["step"]
    low, coarse = _read(root, "low", mass["low"], a, reference)
    high, fine = _read(root, "high", mass["high"], a, reference)
    changes = []
    for k, node, radius in _nodes(t, files, max(abs(lo), abs(hi))):
        for label, blocks, report in (("low", low, coarse), ("high", high, fine)):
            matrices = {key: m[:, :, k] for key, m in blocks.items()}
            saved = mass[label]["by_ring"][k]
            row, error = _row(saved, k, matrices, node, reference, scale, radius)
            _check(t["window"]["by_ring"][k], row["window"], "window ring")
            report["by_ring"].append(row)
            report["node_error"] = max(report["node_error"], error)
        first, second = coarse["by_ring"][k], fine["by_ring"][k]
        _check(first["mismatch"], second["mismatch"], "mismatch between orders")
        delta = {key: float(np.linalg.norm(high[key][:, :, k]-low[key][:, :, k])/scale) for key in _BLOCKS}
        _require(delta["node"] <= _MATRIX, "modular mass node between orders")
        outside = delta["left"]+delta["right"]
        changes.append(dict(k=k+1, **delta, quadrature=max(delta[key] for key in ("inner", "left", "right")),
                            minimum_psd=min(first["minimum_psd"], second["minimum_psd"]),
                            spectral_plus_change=second["spectral"]+outside,
                            closure_plus_change=second["closure"]+outside+delta["inner"]))
    slots = mass["low"]["metrics"]["slots"]
    _summary(t, mass["low"], coarse, order, lo, hi, slots)
    _summary(t, mass["high"], fine, 2*order, lo, hi, slots)
    _require(identical(coarse["metrics"]["bound"], fine["metrics"]["bound"]), "modular mass common bound")
    worst = max(changes, key=lambda row: row["spectral_plus_change"])
    spectral = worst["spectral_plus_change"]
    closure = max(row["closure_plus_change"] for row in changes)
    minimum = min(row["minimum_psd"] for row in changes)
    failures = [name for name, failed in (
        ("mass_mismatch", fine["metrics"]["mismatch"] > 1.e-10),
        ("mass_dyson", max(r["metrics"]["dyson"] for r in (coarse, fine)) > 1.e-8),
        ("mass_psd", minimum < -1.e-10), ("mass_closure", closure > 1.e-3),
        ("mass_spectral", spectral > 1.e-3)) if failed]
    return dict(status="checked", low=coarse, high=fine, by_ring=changes, worst_ring=worst["k"],
                spectral_plus_change=spectral, closure_plus_change=closure, minimum_psd=minimum,
                quadrature=max(row["quadrature"] for row in changes), diagnostic_failures=failures,
                external_rays_recomputed=False, unverified=["inner_contour_integration", "outer_ray_integration",
                                                          "contour_dyson", "direct_cauchy_mismatch"])
