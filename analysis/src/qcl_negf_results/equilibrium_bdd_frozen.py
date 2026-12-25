"""Два интеграла fA при фиксированных Γ, μ и U до повторного замыкания."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _require, _values
from .equilibrium_bdd_area import _derivatives, _kernel, _line, _width, area_nodes
from .equilibrium_bdd_chain import _adj, _central, _fermi, _geometry
from .equilibrium_bdd_replay import _NUMBER, _gap


def _samples(t, h, k):
    """От узла кольца к узлам GL на той же площади. Общий вес кольца применяется снаружи."""
    if "radial" not in t:
        yield h, 1.
        return
    radial = t["bdd_applied"]["radial"]
    left, right = radial["faces"][k:k+2]
    node = radial["nodes"][k]
    slope = _values(radial["slope"], (len(h),))
    _require(0 <= left < right and np.all(slope > 0), "BDD frozen radial cell")
    x, w = np.polynomial.legendre.leggauss(t["radial"]["order"])
    for point, weight in zip(x, w/2, strict=True):
        t2 = (left+right+(right-left)*point)/2
        yield h+np.diag(slope*(t2-node**2)), weight


def _injection_sum(state, k, f, fb):
    # Обе инжекции из предыдущего fresh. Проверяем KMS до сложения.
    # Порядок при развёртке по энергии совпадает с порядком узлов midpoint.
    def ring(key):
        a = state[key][:, :, :, k]
        return a.transpose(2, 3, 0, 1).reshape(len(f), *a.shape[:2])

    a, b = ring("n"), ring("p")
    w = a+b

    def norm(x):
        return np.linalg.norm(x, axis=(1, 2))

    peak = 0.
    for start in range(0, len(w), 256):
        sl = slice(start, start+256)
        full = w[sl]
        _require(np.isfinite(full).all(), "BDD frozen input")
        defect = np.maximum(norm(a[sl]-f[sl, None, None]*full), norm(b[sl]-fb[sl, None, None]*full))
        peak = max(peak, float(np.max(defect/np.maximum(1., norm(full)))))
    _require(math.isfinite(peak) and peak <= 1e-10, "BDD frozen input KMS")
    return w[:, None], peak


def _integral(z, h, q, ends, radius, sigma, step, f):
    # При нулевом сдвиге торцы зависят лишь от той же энергии. Отрезки
    # можно обращать независимо без внешних полос и пересчёта источников.
    result = np.zeros(len(h))
    error = 0.
    for start in range(0, len(z), 512):
        sl = slice(start, start+512)
        for part, g, _, gap in _central(z[sl], h, q, sigma[sl], ends, radius, 0, step):
            result -= f[sl][part] @ g.diagonal(axis1=1, axis2=2).imag
            error = max(error, gap)
    return result, error


def verify_frozen(src, t, measure, files, state):
    """Повторно построить сплайн, обе нижние линии и два профиля в единицах N₀."""
    rule, op, frozen = t["rule"], t["causal"], t["frozen"]
    _require(op["compare_refinement"] is True and op["area_refine"] is True
             and op["area_rule"] == "midpoint" and rule["phase"] == .5, "BDD frozen measure")
    count = len(area_nodes(t))//2
    n, step = rule["length"], rule["step"]
    cfg, p = src["configuration"], src["passport"]
    shape = (cfg["rank"], cfg["rank"], n, cfg["rings"], count)
    _require(state["n"].shape == state["p"].shape == shape and frozen["mu"] == state["mu"]
             and np.array_equal(frozen["U"], state["U"]), "BDD frozen input")
    field = dict(rule=rule, shift=0, voltage=0., potential=state["U"])
    b = dict(src["matsubara"], continuation=field)
    q, ends, radius, _, _, _, live = _geometry(b, cfg, measure, files, state)
    dose = p["sheet_cm2"]*1e4*p["L0_m"]**2
    source = np.array([0.])
    # Исходные узлы и два сдвига в единицах шага объединённой оси.
    # На каждом сдвиге решается тот же гамильтониан при одном и том же U.
    shifts = (0., -.25, .25)
    cells = np.arange(rule["first"], rule["first"]+n)[:, None]
    energy = [((cells+(np.arange(count)+.5+d)/count)*step).ravel().astype(complex) for d in shifts]
    f = [_fermi((z.real-state["mu"])/b["kT"]) for z in energy]
    fb = _fermi((state["mu"]-energy[0].real)/b["kT"])
    kernels = [_kernel(n*count, source, np.array([d]), 0.) for d in shifts]
    profiles = np.zeros((2, len(q)))
    kms = error = 0.
    for k, h in enumerate(live):
        w, defect = _injection_sum(state, k, f[0], fb)
        kms = max(kms, defect)
        parts, _ = _derivatives(w, source, op["area_stencil"], op.get("limiter", "dyadic"))
        scale = p["spin"]*measure[3][k]*step/(np.pi*dose*count)
        for i, d in enumerate(shifts):
            sigma = _line(parts, kernels[i])[:, 0]
            width = w[:, 0] if not i else _width(parts, np.array([d]))[:, 0]
            for start in range(0, len(sigma), 256):
                sl = slice(start, start+256)
                sigma[sl] = .5*(sigma[sl]+_adj(sigma[sl]))-.5j*width[sl]
            for ham, weight in _samples(t, h, k):
                value, gap = _integral(energy[i], ham, q, ends, radius, sigma, step/count, f[i])
                profiles[int(i > 0)] += scale*weight*(.5 if i else 1.)*value
                error = max(error, gap)
            del sigma, width
        del parts, w
    coarse, fine = profiles
    change = float(np.sum(abs(fine-coarse)))
    errors = {name: _gap(frozen[name], a, "frozen "+name, _NUMBER, summed=True)
              for name, a in zip(("coarse", "fine"), profiles, strict=True)}
    errors["L1"] = _gap(frozen["L1"], change, "frozen difference", _NUMBER)
    return dict(coarse=coarse.tolist(), fine=fine.tolist(), L1=change,
                profile_errors=errors, inverse=error, input_kms=kms)
