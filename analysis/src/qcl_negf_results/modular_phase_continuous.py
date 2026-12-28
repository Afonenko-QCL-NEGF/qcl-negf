"""Интегралы Коши для непрерывной неотрицательной Γ на равномерной оси."""
from __future__ import annotations

from functools import lru_cache
from math import comb

import numpy as np
from numpy.polynomial.legendre import leggauss

_TAU = 2*np.pi


def degree_of(rule, nodes, weights, ne):
    degree = rule.get("gamma_degree", 0)
    if type(degree) is not int or degree not in (0, 1, 3, 7, 11):
        raise ValueError("phase Gamma degree")
    if degree:
        n = len(nodes)
        if not (rule.get("gamma_interpolation") == "positive_bernstein_v1" and n*ne > degree
                and np.max(np.abs(nodes-((np.arange(n)+.5)/n-.5))) <= 4*np.spacing(1.)
                and np.max(np.abs(weights-1/n)) <= 4*np.spacing(1.)/n):
            raise ValueError("phase Gamma interpolation grid")
    elif "gamma_interpolation" in rule or "gamma_degree" in rule:
        raise ValueError("inconsistent phase Gamma interpolation")
    return degree


def _basis(t, d):
    t = np.asarray(t)[..., None]
    k = np.arange(d+1)
    return t**k*(1-t)**(d-k)*[comb(d, j) for j in k]


@lru_cache(maxsize=4)
def _stencil(d):
    # Восстановить коэффициенты из значений интерполянта в d+1 точках.
    x = np.arange(d+1)-d//2
    u = np.linspace(0, 1, d+1)
    lagrange = np.ones((d+1, d+1))
    for j in range(len(x)):
        for k in range(len(x)):
            if j != k:
                lagrange[:, j] *= (u-x[k])/(x[j]-x[k])
    return np.linalg.solve(_basis(u, d), lagrange)


def coefficients(width, degree):
    """Матрица коэффициентов на сегментах. Внешние полушаги постоянны."""
    n = len(width)
    if width.ndim != 2 or degree not in (1, 3, 7, 11) or n <= degree:
        raise ValueError("Gamma shape or stencil degree")
    if not np.isfinite(width).all() or np.min(width) < 0:
        raise ValueError("nonpositive spectral input")
    h = degree//2
    alpha = np.linspace(0, 1, degree+1)[:, None]
    linear = width[:-1, None, :]*(1-alpha)+width[1:, None, :]*alpha
    out = linear.copy()
    data = np.lib.stride_tricks.sliding_window_view(width, degree+1, axis=0)
    out[h:n-h-1] = np.einsum("ab,ezb->eaz", _stencil(degree), data)
    out[:, 0], out[:, -1] = width[:-1], width[1:]
    return np.where((out.min(axis=1) < 0)[:, None, :], linear, out)


def _kernel(lags, d, offset):
    # Для ближних интервалов вычитаем полином в точке обращения.
    # Конечные части логарифмов при попадании в узел складываются
    # с логарифмами соседей, включая внешние полушаги.
    u, w = leggauss(20)
    t = (1+u)/2
    values = _basis(t, d)
    r = lags+offset
    near = np.abs(r-.5) <= 1.
    out = np.empty((len(r), d+1), dtype=np.result_type(r, float))
    out[~near] = (.5*w/(r[~near, None]-t))@values
    for i in np.flatnonzero(near):
        x = r[i]
        p = _basis(x, d)
        factors = np.divide(.5*w, x-t, out=np.zeros_like(t, dtype=out.dtype), where=x != t)
        out[i] = factors@(values-p)
        if np.any(x == t):
            b = _basis(x, d-1)
            out[i] -= .5*w[x == t].item()*d*(np.r_[0., b]-np.r_[b, 0.])
        if x != 0 and x != 1:
            out[i] += p*(np.log(x)-np.log(x-1) if np.iscomplexobj(x)
                         else np.log(abs(x/(x-1))))
    return out


class Cauchy:
    """Равномерные наблюдения j+offset относительно первого узла в шагах оси."""

    def __init__(self, width, degree, pad=0):
        self.n = n = len(width)
        self.d = degree
        self.width = width
        self.pad = pad
        self.grid = np.arange(-pad, n+pad)
        self.lags = np.arange(1-n-pad, n+pad)
        self.size = 1 << (len(self.lags)-1).bit_length()
        self.c = coefficients(width, degree)
        self.frequency = np.fft.rfft(self.c, n=self.size, axis=0)

    def evaluate(self, offset):
        if not (-.5 < np.real(offset) < .5 and np.imag(offset) >= 0):
            raise ValueError("Gamma offset")
        real = np.imag(offset) == 0
        if real:
            offset = float(np.real(offset))
        kernel = np.zeros((self.size, self.d+1), dtype=float if real else complex)
        kernel[self.lags] = _kernel(self.lags, self.d, offset)

        def product(values):
            fft = np.fft.rfft(values, axis=0)
            out = np.einsum("fa,faz->fz", fft, self.frequency)
            return np.fft.irfft(out, n=self.size, axis=0)[self.grid]

        rho = product(kernel.real)
        if not real:
            rho = rho+1j*product(kernel.imag)
        x = self.grid+offset
        y = x-(self.n-1)

        def log(v):
            return np.log(np.where(v == 0, 1., np.abs(v))) if real else np.log(v)

        rho += (log(x+.5)-log(x))[:, None]*self.width[0]
        rho += (log(y)-log(y-.5))[:, None]*self.width[-1]
        if not real:
            return rho/_TAU
        gamma = np.zeros_like(rho)
        block = gamma[self.pad:self.pad+self.n]
        if offset >= 0:
            block[:-1] = np.einsum("a,eaz->ez", _basis(offset, self.d), self.c)
            block[-1] = self.width[-1]
        else:
            block[1:] = np.einsum("a,eaz->ez", _basis(1+offset, self.d), self.c)
            block[0] = self.width[0]
        return rho/_TAU-.5j*gamma


def _pair_origins(n, p):
    """Индекс первого побитово совпадающего источника. Ось колец третья."""
    if n.shape != p.shape or n.ndim != 4 or n.dtype != np.float64 or p.dtype != np.float64:
        raise ValueError("expected two Float64 ring sources")
    a, b = n.view(np.uint64), p.view(np.uint64)
    first, indices = [], []
    for k in range(n.shape[2]):
        for j in first:
            if np.array_equal(a[:, :, j], a[:, :, k]) and np.array_equal(b[:, :, j], b[:, :, k]):
                indices.append(j)
                break
        else:
            first.append(k)
            indices.append(k)
    return tuple(indices)


def continuous_sigma(n, p, degree, *, reuse_pairs=False):
    result = np.empty_like(n, dtype=complex)
    nz, ne, nk, na = n.shape
    origins = _pair_origins(n, p) if reuse_pairs else range(nk)
    for k, j in enumerate(origins):
        if j != k:
            result[:, :, k] = result[:, :, j]
            continue
        width = (n[:, :, k]+p[:, :, k]).transpose(1, 2, 0).reshape(ne*na, nz)
        sigma = Cauchy(width, degree).evaluate(0.)
        result[:, :, k] = sigma.reshape(ne, na, nz).transpose(2, 0, 1)
    return result
