"""Независимые узловые значения ширины и дисперсия сплайна Эрмита."""
from __future__ import annotations

import numpy as np

from .equilibrium import _require
from .equilibrium_bdd_replay import _MATRIX
from .equilibrium_matsubara import _relative


def _continuous_factor(a, d, f, left, right):
    """Граница положительности по собственным значениям, без бисекции."""
    eig, vectors = np.linalg.eigh(a)
    if eig[0] <= 0:
        return 0.
    # В этих координатах Γ равна единичной матрице.
    normal = vectors/np.sqrt(eig)
    edge = 1.
    for h in (-left, right):
        slope = (h/5)*d
        for change in (slope, 2*slope+(h*h/20)*f):
            lowest = np.linalg.eigvalsh(normal.conj().T @ change @ normal)[0]
            if lowest < -1:
                edge = min(edge, -1/lowest)
    return edge*(1-1.e-10)


def _positive_slopes(a, limiter="dyadic"):
    _require(limiter in ("dyadic", "continuous"), "BDD Hermite limiter")
    # Γ равна нулю за обоими краями. Ограничиваем один параметр
    # узла для соседей с обеих сторон по спектру матриц Безье.
    z = np.pad(a, ((2, 2), (0, 0), (0, 0)))
    d = (z[:-4]-z[4:]+8*(z[3:-1]-z[1:-3]))/12
    f = (16*(z[1:-3]+z[3:-1])-30*a-z[:-4]-z[4:])/12
    ids = np.arange(len(a))
    factors = np.zeros(len(a))
    for scale in 2.**(-np.arange(7)):
        if len(ids) == 0:
            break
        good = np.ones(len(ids), dtype=bool)
        for side in (-1, 1):
            for e in (side*d[ids]/5, side*(2*d[ids]/5)+f[ids]/20):
                v = a[ids]+scale*e
                good &= np.linalg.eigvalsh(v)[:, 0] > 0
        factors[ids[good]] = scale
        ids = ids[~good]
        if limiter == "continuous":
            for j in ids:
                factors[j] = _continuous_factor(a[j], d[j], f[j], 1., 1.)
            break
    return d*factors[:, None, None], f*factors[:, None, None], factors


def _hermite_kernels(n, height, order=40):
    """Интегралы трёх производных базиса, от источника к цели."""
    nodes, weights = np.polynomial.legendre.leggauss(order)
    u = (nodes+1)/2
    b = np.array([1-10*u**3+15*u**4-6*u**5,
                  u-6*u**3+8*u**4-3*u**5, (u**2-3*u**3+3*u**4-u**5)/2])
    x = np.arange(1-n, n)[:, None]+1j*height
    values = np.zeros((len(x), 3), dtype=complex)
    for sign in (-1, 1):
        values += (weights/(x-sign*u)) @ (b.T*np.array([1, sign, 1]))/(4*np.pi)
    return values


def hermite_lines(a, y, limiter="dyadic"):
    """Отдельная свёртка от первых принципов на одном кольце."""
    _require(a.ndim == 3 and a.shape[0] >= 2 and a.shape[1] == a.shape[2] > 0
             and np.isfinite(a).all() and type(y) is float and np.isfinite(y) and y > 0,
             "BDD Hermite axes")
    size = 1 << (3*len(a)-3).bit_length()
    d, f, factors = _positive_slopes(a, limiter)
    out = []
    for height in (0., y):
        kernel = _hermite_kernels(len(a), height)
        s = np.zeros_like(a, dtype=complex)
        for k, values in enumerate((a, d, f)):
            full = np.fft.fft(values, n=size, axis=0)
            full *= np.fft.fft(kernel[:, k], n=size)[:, None, None]
            s += np.fft.ifft(full, axis=0)[len(a)-1:2*len(a)-1]
        out.append(s)
    return (*out, factors)


def smooth_line_errors(width, state, y, limiter="dyadic"):
    """На рестарте новая дисперсия должна сохранить Γ в каждом узле."""
    r, h, factors = hermite_lines(width, y, limiter)
    errors = {}
    for key, x, ref in (("width", state["n"]+state["p"], width), ("lower", state["r"], r),
                        ("upper", state["h"], h)):
        diff = _relative(np.moveaxis(x, 0, -1), np.moveaxis(ref, 0, -1))
        errors[key] = float(diff.max())
    _require(max(errors.values()) <= _MATRIX, "BDD causal Hermite transform or width")
    values, counts = np.unique(factors, return_counts=True)
    return errors, {str(float(v)): int(c) for v, c in zip(values, counts, strict=True)}
