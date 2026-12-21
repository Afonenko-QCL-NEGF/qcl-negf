"""Прямое независимое измерение кольца с постоянной Σ на заданной площади."""
from __future__ import annotations

from functools import lru_cache

import numpy as np

from .equilibrium import _EPS, _require, _same, _values
from .equilibrium_bdd_chain import _adj, _backward, _commutator, _project


@lru_cache(maxsize=8)
def _rule(order):
    x, w = np.polynomial.legendre.leggauss(order)
    return (x+1)/2, w/2


def _panels(a, d, left, right):
    """Собственные значения используются только для разбиения интервала."""
    roots = np.linalg.eigvals(a/d[:, None])
    _require(np.all(np.isfinite(roots)), "BDD annular poles")
    pending = [(left, right, 0)]
    while pending:
        lo, hi, depth = pending.pop()
        centre = (lo+hi)/2
        if np.min(abs(roots-centre)) >= hi-lo:
            yield lo, hi
            continue
        _require(depth < 52 and lo < centre < hi, "BDD annular unresolved real pole")
        pending.extend(((centre, hi, depth+1), (lo, centre, depth+1)))


def _integral(a, d, rates, frame, left, right):
    """Строки полной цепи. Все четыре инжекции вводятся до интегрирования."""
    m = len(frame)
    periods = len(a)//m
    start = (periods//2)*m
    pick = np.eye(len(a))[:, start-1:start+m+1]
    diag = np.arange(len(a))
    result = np.zeros((5, m+2, m+2), complex)
    # Ограничиваем число одновременных плотных решений.
    batch = max(1, (8 << 20)//a.nbytes)
    err = 0.
    panels = list(_panels(a, d, left, right))
    limits = np.array(panels)
    for order in (12, 21, 32):
        x, w = _rule(order)
        delta = np.diff(limits, axis=1)
        nodes = (limits[:, :1]+delta*x).ravel()
        weights = (delta/(right-left)*w).ravel()
        _require(np.all(weights > 0) and abs(weights.sum()-1.) <= 64*_EPS,
                 "BDD annular weights")
        current = np.zeros_like(result)
        for offset in range(0, len(nodes), batch):
            sl = slice(offset, offset+batch)
            sample = np.broadcast_to(a.T, (len(nodes[sl]), *a.shape)).copy()
            sample[:, diag, diag] -= nodes[sl, None]*d
            solved = np.linalg.solve(sample, pick)
            err = max(err, _backward(sample, solved, pick))
            rows = solved.swapaxes(1, 2)
            b = rows.reshape(len(rows), m+2, periods, m).swapaxes(1, 2) @ frame
            current[0] += np.einsum("i,ijk->jk", weights[sl], rows[:, :, start-1:start+m+1])
            for index, src in enumerate(rates, 1):
                kinetic = (b @ src) @ _adj(b)
                current[index] += np.einsum("i,ipjk->jk", weights[sl], kinetic)
        _require(np.all(np.isfinite(current)), "BDD annular integral")
        if order > 12:
            norm = lambda v: np.linalg.norm(v, axis=(1, 2))
            if np.all(norm(current-result) <= 1e-13+2e-11*norm(current)):
                return current, err
        result = current
    raise ValueError("BDD annular quadrature mismatch")


def _lower(z, h, slope, q, ends, radius, shift, step, used, fresh, out, left, right, source, spectral):
    hop, wall1, wall2 = ends
    m, rank = q.shape
    periods = 2*radius+1
    sigma = used["r"]-.5j*(used["n"]+used["p"])
    pad = (len(z)-len(sigma))//2
    bare = np.kron(np.eye(periods), -h.astype(complex))
    bare[0, 0] -= wall1
    bare[-1, -1] -= wall2
    links = np.arange(m, len(bare), m)
    bare[links, links-1] = bare[links-1, links] = -hop
    d = np.tile(slope, periods)
    diag = np.empty((2, len(z), m))
    flow = np.empty((2, len(z), m-1))
    seam = np.empty((len(z), 2))
    residual = np.zeros((2, 2))
    err = 0.
    for e, value in enumerate(z):
        a = bare.copy()
        rates = np.zeros((4, periods, rank, rank), complex)
        for j in range(periods):
            shift_j = (j-radius)*shift
            block = slice(j*m, (j+1)*m)
            a[block, block] += (value+shift_j*step)*np.eye(m)
            i = e-pad+shift_j
            if 0 <= i < len(sigma):
                a[block, block] -= q @ sigma[i] @ q.T
                rates[:, j] = [s[key][i] for s in (used, fresh) for key in ("n", "p")]
        matrices, gap = _integral(a, d, rates, q, left, right)
        err = max(err, gap)
        g = matrices[0, 1:-1, 1:-1]
        out["G"][e] = q.T @ g @ q
        if spectral is not None:
            spectral[e] = -2*g.diagonal().imag
        inside = pad <= e < pad+len(sigma)
        for i, key in enumerate(("L", "P")):
            y = matrices[i+1]
            local = y[1:-1, 1:-1]
            diag[i, e] = local.diagonal().real
            flow[i, e] = local.diagonal(1).imag
            out[key][e] = q.T @ local @ q
            if inside:
                actual = q.T @ matrices[i+3, 1:-1, 1:-1] @ q
                old = out[key][e]
                residual[i] += np.linalg.norm(old-actual)**2, np.linalg.norm(old)**2
        lesser = matrices[1]
        seam[e] = 2*hop*np.imag([lesser[0, 1], lesser[-2, -1]])
        if inside and source is not None:
            i = e-pad
            v = g @ q
            sq, comm = _commutator(q, sigma[i:i+1], g[None], v[None])
            source[1, i] = comm[0]
            scattering = sq[0]*(lesser[1:-1, 1:-1] @ q).conj()+(q @ used["n"][i])*v.conj()
            source[0, i] = scattering.sum(1).imag
    return diag, flow, seam, residual, err


def _upper(y, h, slope, q, ends, radius, shift, step, used, out, left, right, source):
    # Та же сдвинутая линия на всех радиусах. Кинетик на ней нет.
    err = 0.
    previous = None
    for order in (41, 79, 127):
        x, weights = _rule(order)
        dest = out["Y"]
        dest.fill(0.)
        diag = np.zeros((len(y), len(h)), complex)
        anti = np.zeros((len(y), len(h)-1), complex)
        if source is not None:
            source[2].fill(0.)
        for t, w in zip(left+(right-left)*x, weights, strict=True):
            g = np.empty_like(dest)
            scratch = None if source is None else np.empty_like(source)
            a, b, delta = _project(y, h+np.diag(slope*t), q, used["h"], ends, radius, shift,
                                   step, g, upper=True, source=scratch)
            err = max(err, delta)
            dest += w*g
            diag += w*a
            anti += w*b
            if source is not None:
                source[2] += w*scratch[2]
        now = dest, diag, anti
        if previous is not None and all(np.all(abs(a-b) <= 1.e-11+1.e-10*abs(a))
                                        for a, b in zip(now, previous, strict=True)):
            return diag, anti, err
        previous = dest.copy(), diag, anti
    raise ValueError("BDD annular upper quadrature mismatch")


def _validate_report(t, data, shape, dimension):
    a = t["annular"]
    plan = t["replay"]["annular_plan"]
    limit = plan["max_dimension"]
    _require(plan["method"] == "annular" and plan["source"] == "constant_in_ring"
             and plan["reference"] == "nodes" and type(limit) is int and limit > 0
             and plan["full"] is (dimension <= limit), "BDD annular plan")
    _require(all(type(plan[k]) is int and plan[k] > 0
                 for k in ("workers", "lines_bytes", "work_bytes", "required_bytes"))
             and plan["lines_bytes"]+plan["work_bytes"] == plan["required_bytes"]
             and t["replay"]["required_memory_bytes"] >= plan["required_bytes"],
             "BDD annular workspace")
    _require(a["methods"] == ["contacts", "positive", "full"]
             and a["reasons"] == ["none", "small", "order", "breakdown", "dimension",
                                  "decomposition", "kinetic_skew"], "BDD annular methods")

    def array(key, kind):
        x = data.pop("annular_"+key)
        _require(x.shape == shape and x.dtype.kind == kind, "BDD annular "+key)
        return x

    method, order, fallback = (array(k, "i") for k in ("method", "order", "fallback"))
    closure = array("closure", "f")
    allowed = ((method == 1) & (fallback == 1) & np.isin(order, [12, 16, 24, 32, 48, 64])
               | (method == 2) & (fallback == 7) & np.isin(order, [16, 32, 64])
               | (method == 3) & plan["full"] & (fallback >= 2) & (fallback <= 7)
               & np.isin(order, [0, 12, 16, 24, 32, 48, 64]))
    _require(np.all(allowed) and np.all((0 <= closure) & (closure <= 1.e-8)),
             "BDD annular lower checks")
    upper = a["upper"]
    _require(1 <= len(upper) <= 2, "BDD annular upper orders")
    for i, row in enumerate(upper):
        limits = np.array([1., 1.e-8, 1.e-5, 1.e-6])
        errors = _values([row[key] for key in ("green", "profile", "current", "power")], (4,))
        _require(row["previous"] == 32 << i and row["order"] == 64 << i
                 and np.all(errors >= 0) and row["passed"] is bool(np.all(errors <= limits))
                 and row["passed"] is (i == len(upper)-1), "BDD annular upper checks")


def annular_measurement(t, src, files, measure, data):
    """Восстанавливаем площадь из весов, наклон по κ² из исходной цепи."""
    p = src["passport"]
    wk = measure[3]
    nodes = _values(p["k_nm_inv"], (len(wk),))*(p["L0_m"]*1.e9)
    edges = np.r_[0., 4*np.pi*np.cumsum(wk)]
    tol = 128*_EPS*max(1., edges[-1])
    _same(t["replay"]["annular_plan"]["edges_k2"], edges, "BDD annular edges", atol=tol)
    _require(len(nodes)>1 and nodes[0] == 0. and np.all(np.diff(edges)>0)
             and np.all(edges[:-1]-tol <= nodes**2) and np.all(nodes**2 <= edges[1:]+tol),
             "BDD annular nodes")
    diag = files["bdd_diagonal"]
    slope = (diag[:, -1]-diag[:, 0])/nodes[-1]**2
    _require(np.all(slope>0), "BDD annular effective mass")
    _same(diag, diag[:, :1]+slope[:, None]*nodes**2, "BDD annular dispersion",
          atol=128*_EPS*max(1., abs(diag).max()))
    n = t["rule"]["length"]+2*t["rule"]["pad"]
    _validate_report(t, data, (n, len(wk)), src["matsubara"]["periods"]*len(slope))

    def integrate(k, z, y, h, q, ends, radius, shift, step, used, fresh, out, source, spectral):
        left, right = edges[k:k+2]
        base = h-np.diag(slope*nodes[k]**2)
        hi = _upper(y, base, slope, q, ends, radius, shift, step, used, out, left, right, source)
        lo = _lower(z, base, slope, q, ends, radius, shift, step, used, fresh, out,
                    left, right, source, spectral)
        return hi, lo

    return integrate
