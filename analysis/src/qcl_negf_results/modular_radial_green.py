"""Независимое обращение БДД с усреднением по t=(k∥ L₀)² внутри каждого кольца."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _E, _EPS, _HBAR, _M0, _measure, _require, _same, _unit, _values
from .equilibrium_matsubara import _bdd
from .modular_cell_green import _accumulate, _result
from .modular_green import _LIMIT, _centre, _layout, _sigma, _surfaces


def _counts(rules, nk):
    _require(isinstance(rules, (list, tuple)) and len(rules) == nk, "modular radial Green ring count")
    result = []
    for rule in rules:
        _require(isinstance(rule, dict) and {"nodes", "weights"} <= rule.keys(), "modular radial Green rule")
        for key in ("nodes", "weights"):
            x = rule[key]
            _require(isinstance(x, (list, tuple)) or isinstance(x, np.ndarray) and x.ndim == 1,
                     "modular radial Green vector")
        count = len(rule["nodes"])
        _require(0 < count == len(rule["weights"]), "modular radial Green node count")
        result.append(count)
    return result


def _rule(rule, lo, hi):
    # Полюса и точность моментов проверяет modular_radial_rule. Для
    # подстановки необходима положительная мера на родительском кольце.
    for key in ("nodes", "weights"):
        x = rule[key]
        valid = x.dtype == np.dtype(float) if isinstance(x, np.ndarray) else all(
            type(v) in (float, np.float64) for v in x)
        _require(valid, "modular radial Green Float64 rule")
    t, w = np.asarray(rule["nodes"]), np.asarray(rule["weights"])
    _require(0. <= lo < hi < math.inf and lo <= t[0] and t[-1] <= hi and np.all(t[:-1] < t[1:]),
             "modular radial Green nodes outside ring")
    _require(np.all((w > 0.) & (w <= 1.+2e-13)) and abs(math.fsum(w)-1.) <= 2e-13,
             "modular radial Green weights")
    return t, w


def _plan(t, files, samples, counts, max_bytes, max_work):
    op, a = t["operator"], t["axes"]
    _require(t["model"]["id"] in ("E0", "M3", "M4", "M5", "M6", "M7", "M8", "M9", "M10")
             and op.get("radial_rule") in ("rational", "gauss") and 0 < a["step"] < math.inf,
             "modular radial Green BDD model or rule")
    layout = _layout(t, files, samples, max_bytes, max_work, "centres")
    points, classes, pad, size, blocks, longest, fixed, column, work = layout
    nz, ne, h = a["nz"], a["ne"], op["periods"]//2
    groups = {}
    solves = targets = 0
    for (k, origin, count), cuts in classes.items():
        groups.setdefault(k, []).append((origin, count, cuts))
        solves += counts[k]*(max(cuts)-min(cuts)+count+2*h-1+len(cuts))
        targets += counts[k]*len(cuts)
    # Базовая оценка modular_green резервирует БПФ на каждый класс.
    # Фактически одну и ту же Σ используем во всех классах кольца.
    work += (solves-blocks+4*targets)*nz**3 + (solves+16*targets+4*len(groups)*ne)*nz**2
    work += 8*sum(counts)
    _require(work <= max_work, "modular radial Green work budget")

    # Одно кольцо за раз. Все торцевые строки его Σ живут одновременно.
    # На каждом узле меняется только диагональ обращаемого блока.
    rows = max(sum(count+2*h for _, count, _ in group) for group in groups.values())
    fixed += 16*(rows-longest)*(nz*nz+12)+rows*nz*nz
    column += 16*8*(rows-longest)
    fixed += 64*sum(counts)+16*len(points)*(12*nz**2+32*nz+32)
    per_node = 16*(32*nz**2+24*len(points)+32*nz)
    room = max_bytes-fixed-column
    _require(room >= per_node, "modular radial Green memory budget")
    nodes = min(32, max(counts[k] for k in groups), max(1, room//(2*per_node)))
    batch = min(64, nz*(nz+1)//2, (max_bytes-fixed-nodes*per_node)//column)
    cost = dict(node_batch=nodes, column_batch=batch, estimated_bytes=fixed+nodes*per_node+batch*column,
                estimated_work=work, blocks_solved=solves, dispersion_rings=len(groups))
    return points, groups, pad, size, cost


def _geometry(t, files):
    p, a, cfg = t["passport"], t["axes"], t["configuration"]
    _require(sum(p["cells"]) == a["nz"] and len(p["energy_meV"]) == a["ne"]
             and cfg["rings"] == len(a["wk"]) == a["nk"], "modular radial Green dimension mismatch")
    measure = _measure(cfg, p, planned=True)
    faces, _, step, wk = measure
    base, _, links, ends = _bdd(p, measure)
    energy = np.asarray(p["energy_meV"])/(1e3*p["E0_eV"])
    _same(a["en"], energy, "modular radial Green energies", atol=64*_EPS*max(abs(energy)))
    _same(a["step"], step, "modular radial Green energy step")
    _same(a["wk"], wk, "modular radial Green ring areas", rtol=32*a["nk"]*_EPS)
    _same(a["faces_nm"], faces, "modular radial Green faces", rtol=0., atol=16*_EPS*faces[-1])
    _same(a["links"], links, "modular radial Green links", rtol=16*a["nz"]*_EPS)
    _same(a["spin"], p["spin"], "modular radial Green spin")
    scale = _E**2*p["E0_eV"]/(_HBAR*p["L0_m"]**2*1e4)
    _same(a["current_scale"], scale, "modular radial Green current scale")
    physical = p["resolved_physics"]["physical"]
    z0 = _unit(physical["position_origin"], "m")
    x = (.5*(faces[1:]+faces[:-1])-1e9*z0)/faces[-1]
    u = _values(files["used_U"], (a["nz"],))
    masses = np.repeat([row["transverse_relative_mass"] for row in physical["layers"]], p["cells"])
    slope = _HBAR**2/(2*_M0*_E*p["E0_eV"]*p["L0_m"]**2)/masses
    _require(np.isrealobj(u) and np.all(np.isfinite(slope) & (slope > 0.)), "modular radial Green H(t)")
    return base+u+t["voltage"]*(.5-x), slope, links, ends


def _solve(geometry, voltage, energy, offsets, rows, cuts, sigma, n, p, nodes):
    base, slope, links, (hop, wall_l, wall_r) = geometry
    nz, _, ne = n.shape
    diagonal = base+nodes[:, None]*slope
    hopping = np.diag(links, 1)+np.diag(links, -1)
    idx = np.arange(nz)
    zero = np.zeros((nz, nz), complex)

    def block(j):
        # Во всех периодах меняется одно и то же t. Стенки относятся
        # к физическим концам общего класса, включая оба запаса.
        b = np.broadcast_to(-hopping-sigma[j], (len(nodes), nz, nz)).copy()
        b[:, idx, idx] += energy-(diagonal-offsets[j]*voltage)
        if j == 0:
            b[:, 0, 0] -= wall_l
        if j == len(rows)-1:
            b[:, -1, -1] -= wall_r
        return b

    def rates(j):
        e = rows[j]
        return (n[:, :, e], p[:, :, e]) if 0 <= e < ne else (zero, zero)

    first, last = (_surfaces(block, rates, hop, cuts, len(rows), nz, side) for side in (True, False))
    for j, e in cuts.items():
        yield e, _centre(block(j), rates(j), hop, first[j], last[j])


def _ring(t, files, geometry, k, jobs, rule, pad, size, cost):
    h, shift = t["operator"]["periods"]//2, t["shift"]
    nodes, weights = rule
    width = cost["node_batch"]
    n, p = (files[name][:, :, :, k] for name in ("used_n", "used_p"))
    offsets = [np.arange(count+2*h)-count//2-h for _, count, _ in jobs]
    rows = np.concatenate([origin+m*shift for (origin, _, _), m in zip(jobs, offsets, strict=True)])
    sigma = _sigma(n, p, rows, pad, size, cost["column_batch"])
    checked = {}
    position = 0
    for (origin, _, cuts), offset in zip(jobs, offsets, strict=True):
        span = slice(position, position+len(offset))
        position += len(offset)
        sums = {e: {} for e in cuts.values()}
        for start in range(0, len(nodes), width):
            part = slice(start, start+width)
            data = _solve(geometry, t["voltage"], t["axes"]["en"][origin], offset, rows[span], cuts,
                          sigma[span], n, p, nodes[part])
            for e, response in data:
                _accumulate(sums[e], response, geometry[2], weights[part])
        for j, e in cuts.items():
            row = _result(t, files, e, k, sums[e])
            checked[e, k] = dict(row, origin=origin, offset=int(offset[j]), periods=len(offset),
                                 node_count=len(nodes), weight_sum=math.fsum(weights))
    return checked


def verify_radial_green(t, files, rules, *, samples=None, max_bytes=128 << 20, max_work=1 << 32):
    """Сверить G, L, P и все грани до восьми выбранных (e, k) в координатной БДД.

    Узлы выражены в t=(k∥ L₀)² с весами, нормированными на одно кольцо.
    Считаем общий интеграл Коши из used_n + used_p на каждое выбранное
    кольцо. При обращении на разных t обе инжекции и used_U неизменны.
    Бюджеты в тех же единицах, что у verify_green, без отображённых файлов.
    Проверка применения правила не подтверждает полноту выборки полюсов.
    """
    counts = _counts(rules, t["axes"]["nk"])
    points, groups, pad, size, cost = _plan(t, files, samples, counts, max_bytes, max_work)
    geometry = _geometry(t, files)
    faces = 4*np.pi*np.r_[0., np.cumsum(t["axes"]["wk"])]
    quadratures = [_rule(rule, faces[k], faces[k+1]) for k, rule in enumerate(rules)]
    checked = {}
    for k, jobs in groups.items():
        checked.update(_ring(t, files, geometry, k, jobs, quadratures[k], pad, size, cost))
    return dict(status="checked", index_base=0, limit=_LIMIT, samples=[checked[pair] for pair in points],
                max_error=max(max(row["errors"].values()) for row in checked.values()),
                dispersion=t["operator"]["dispersion"], quadrature="centres",
                radial_rule=t["operator"]["radial_rule"], node_counts=counts, coverage_verified=False, **cost)
