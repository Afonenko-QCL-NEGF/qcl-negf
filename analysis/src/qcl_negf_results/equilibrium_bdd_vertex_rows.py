"""Физические строки в обеих ориентациях для токовой вершины БДД."""
from __future__ import annotations

import numpy as np

from .equilibrium import _require
from .equilibrium_bdd_chain import _adj, _central
from .equilibrium_bdd_direct import _band, _cauchy
from .equilibrium_contour import _regular_pair


def _projection(actual, expected):
    norm = lambda x: np.linalg.norm(x, axis=(-2, -1))
    gap = float(np.max(norm(actual-expected)/np.maximum(1., norm(expected))))
    _require(gap <= 1e-8, "BDD vertex projection")
    return gap


def _rows(k, b, files, used, geometry, green):
    """Физические GQ и G†Q одного кольца. Кинетики включают оба контакта."""
    q, ends, radius, z, y, zero, live = geometry
    f = b["continuation"]
    shift, step = f["shift"], f["rule"]["step"]
    omega = np.asarray(b["omega"])
    poles = f["mu"]+1j*omega
    result = {}
    gap = inverse = 0.

    def reference(axis, sigma, expected, *, reflected=None):
        nonlocal gap, inverse
        out = np.empty((len(axis), *q.shape), complex)
        for sl, g, _, err in _central(axis, zero[k], q, sigma, ends, radius, 0, step):
            out[sl] = g @ q
            if reflected is not None:
                reflected[sl] = _adj(g) @ q
            # Только в нуле второй ориентации соответствует сопряжение.
            gap = max(gap, _projection(out[sl], g.swapaxes(1, 2) @ q),
                      _projection(q.T @ out[sl], expected[sl]))
            inverse = max(inverse, err)
        return out

    def ring(a):
        return a[:, :, :, k].transpose(2, 0, 1)

    result["G0"] = reference(z, ring(files["bdd_lower"]), green["G0"][k])
    result["Y0"] = reference(y, ring(files["contour_1_used"]), green["Y0"][k])
    sm = files["matsubara_used"][:, :, :, k].sum(axis=-1).transpose(2, 0, 1)
    result["MA"] = np.empty((len(poles), *q.shape), complex)
    result["M"] = reference(poles, sm, ring(files["matsubara_G"]), reflected=result["MA"])

    rates = ring(used["n"]), ring(used["p"])
    sigma = ring(used["r"])-.5j*(rates[0]+rates[1])
    pad = (len(z)-len(sigma))//2
    for name in ("G", "A", "Y", "YA", "L", "P"):
        result[name] = np.empty((len(z), *q.shape), complex)
    lines = (("G", "A", z, sigma, rates), ("Y", "YA", y, ring(used["h"]), ()))
    for name, adjoint, axis, s, injection in lines:
        for sl, g, feeds, err in _central(axis, live[k], q, s, ends, radius, shift, step, injection):
            inverse = max(inverse, err)
            v = result[name][sl] = g @ q
            a = result[adjoint][sl] = _adj(g) @ q
            expected = green[name][k, sl]
            gap = max(gap, _projection(q.T @ v, expected), _projection(q.T @ a, _adj(expected)))
            if not injection:
                continue
            index = np.arange(sl.start, sl.stop)-pad
            inside = (index >= 0) & (index < len(sigma))
            ends_g = g[:, :, [0, -1]]
            for i, key in enumerate(("L", "P")):
                # GQ Σ (QᵀGQ)† и оба краевых источника. Произведение
                # сразу разрешено по координатным строкам левого G.
                w = (ends_g*feeds[i, :, None, :]) @ _adj(q.T @ ends_g)
                w[inside] += (v[inside] @ rates[i][index[inside]]) @ _adj(q.T @ v[inside])
                result[key][sl] = w
                gap = max(gap, _projection(q.T @ w, green[key][k, sl]))
    return result, gap, inverse


def _kernels(m, y, height, cutoff):
    """Оператор скачка и оба берега в прямом порядке по энергиям."""
    lag = np.arange(2*m)
    lag[m:] -= 2*m
    a = _band(lag, y-height, cutoff)
    b = _band(lag, y+height, cutoff).conj()
    d = _cauchy(lag, height)

    def spectrum(*terms):
        return tuple(np.fft.fft(v)[:, None, None] for v in terms)

    return spectrum(a, b, d), spectrum(b.conj(), a.conj(), d.conj())


def _thermal_rows(rule, mu, omega, moment, weights, rows):
    """Порциями по координате строим WQ и W†Q. Умножение на Fy комплексное.

    Несимметричная резольвента в поле требует двух независимых X и X†.
    На полюсах и обеих опорных линиях симметрия проверена в _rows.
    """
    lower, upper, fb, cutoff = weights
    left, f, fy = (v[:, None, None] for v in (lower[1], lower[2], upper[2]))
    m, nz, r = rows["G"].shape
    y = rule["y"]
    low = _kernels(m, y, 0., cutoff)
    high = _kernels(m, y, y, cutoff)
    block = min(8, max(1, 2**21//(16*m*r)))
    for i in range(0, nz, block):
        sl = slice(i, i+block)

        def transform(a):
            return np.fft.fft(a, 2*m, axis=0)

        x = transform(fy*(rows["Y"][:, sl]-rows["Y0"][:, sl]))
        xa = transform(fy.conj()*(rows["YA"][:, sl]-rows["Y0"][:, sl].conj()))
        jump = transform((fb[:, None, None]+left)*rows["L"][:, sl]-f*rows["P"][:, sl]
                         +2*left*rows["G0"][:, sl].imag)

        def apply(kernels):
            a, b, d = kernels
            return np.fft.ifft(d*jump-a*x-b*xa, axis=0)[:m]

        for line, direct, adjoint, reference, kernels in (
                (lower, "G", "A", "G0", low), (upper, "Y", "YA", "Y0", high)):
            axis, base, factor = line
            ref = _regular_pair(axis, mu, omega, moment, rows["M"][None, :, sl],
                                rows["MA"][None, :, sl])[0]
            ref = ref+base[:, None, None]*rows[reference][:, sl]
            c = (factor-.5)[:, None, None]
            w = ref+c*rows[direct][:, sl]+apply(kernels[0])
            wa = ref.conj()+c.conj()*rows[adjoint][:, sl]+apply(kernels[1])
            yield direct, sl, w, wa
