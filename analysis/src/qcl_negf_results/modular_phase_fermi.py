"""Абсолютный профиль нуля по цепной дроби Ферми на том же U и Γ."""
from __future__ import annotations

from functools import lru_cache

import numpy as np
from numpy.polynomial.legendre import leggauss

from .equilibrium_matsubara import _open_chain
from .modular_green import _geometry
from .modular_phase_continuous import _basis, coefficients, degree_of


@lru_cache(maxsize=8)
def _poles(order):
    """Положительные мнимые полюса в kT, коэффициенты при kT Re G."""
    if type(order) is not int or order < 8 or order % 2:
        raise ValueError("even Fermi order")
    j = np.arange(1, order, dtype=float)
    a = 1/np.sqrt(4*j*j-1)
    u, s, _ = np.linalg.svd(np.diag(a[::2])+np.diag(a[1::2], -1))
    return 2/s, (u[0]/s)**2


def _truncation(order, y):
    # Оценка разностью соседних приближений. y = |E−μ|/(2 kT).
    if y == 0:
        return 0.
    logy = np.log(y)
    d, prev = 0., 0.
    product = 0.
    for j in range(1, order):
        c = 2*logy-np.log(4*j*j-1)
        product += c
        d, prev = np.logaddexp(d, c+prev), d
    return float(.5*np.exp(logy+product-d-prev))


def _panels(rate, lo, step, rule, degree, count=8):
    """Моменты Γ dE/(2π) относительно середины каждого интервала."""
    ne, na, nz = rate.shape
    if not np.isfinite(rate).all() or rate.min() < 0:
        raise ValueError("invalid Fermi bath")
    y = rate.reshape(ne*na, nz)
    if degree:
        dy = step/na
        middle = lo+dy*np.r_[.25, np.arange(1, len(y)), len(y)-.25]
        widths = np.full(len(middle), dy)
        widths[[0, -1]] *= .5
        c = coefficients(y, degree)
        u, w = leggauss((degree+count+1)//2)
        basis = _basis(.5+.5*u, degree)
    else:
        mid = .5+.5*(rule[2][1:]+rule[2][:-1])
        middle = lo+step*(np.arange(ne)[:, None]+mid).ravel()
        widths = step*np.tile(rule[1], ne)
    moments = []
    for i in range(count):
        constant = 0. if i % 2 else .5**i/(i+1)
        if degree:
            scale = (.5*w*(.5*u)**i)@basis
            inside = np.einsum("a,eaz->ez", scale, c)
            val = np.vstack((constant*y[0], inside, constant*y[-1]))
        else:
            val = constant*y
        moments.append(val*(widths**(i+1)/(2*np.pi))[:, None])
    return middle, widths.max(), moments


def _dispersion(points, panels):
    """Аналитическое продолжение с оценкой остатка геометрического ряда."""
    middle, width, moments = panels
    ratio = .5*width/points.imag
    if not np.all((ratio > 0) & (ratio < .2)):
        raise ValueError("Fermi pole too close to panel")
    area = moments[0].sum(axis=0).max()
    err = area*ratio**len(moments)/(points.imag*(1-ratio))
    sigma = np.empty((len(points), moments[0].shape[1]), complex)
    for start in range(0, len(points), 12):
        batch = slice(start, start+12)
        inv = 1./(points[batch, None]-middle)
        power = inv.copy()
        sigma[batch] = inv@moments[0]
        for m in moments[1:]:
            power *= inv
            sigma[batch] += power@m
    return sigma, err


def _project(matrix, nz, mu, kt, points, weights, sigma):
    # Точно возвращаем заполнение при Γ=0. В поправке используем
    # G−G₀ = G₀ Σ G, что устраняет вычитание двух чисел порядка 1/2.
    size = len(matrix)
    if size % nz or (size//nz) % 2 != 1 or sigma.shape != (len(points), nz):
        raise ValueError("Fermi chain geometry")
    at = (size-nz)//2+np.arange(nz)
    rhs = np.eye(size)[:, at]
    en, vec = np.linalg.eigh(matrix)
    bare = vec[at]**2@np.exp(-np.logaddexp(0., (en-mu)/kt))
    m = np.eye(size)*points[:, None, None]-matrix
    s = np.tile(sigma, (1, size//nz))
    g0 = np.linalg.solve(m, np.broadcast_to(rhs, (len(points), size, nz)))
    ix = np.arange(size)
    m[:, ix, ix] -= s
    g = np.linalg.solve(m, np.broadcast_to(rhs, g0.shape))
    correction = np.einsum("tei,te,tei->ti", g0, s, g).real
    raw = .5+weights@g[:, at, np.arange(nz)].real
    return bare+weights@correction, raw


def equilibrium_profile(t, v, rule, orders=(72, 104)):
    """Сравнить интегралы в каждой координате и на каждом кольце до суммирования."""
    a, op = t["axes"], t["operator"]
    if (t["shift"] or t["voltage"] or t["configuration"]["eta_meV"] or op["tails"]
            or op["dispersion"] != "causal" or t["model"]["covariance"] != "D"
            or len(orders) != 2 or orders[0] >= orders[1]):
        raise ValueError("requires thermal causal BDD and two increasing orders")
    mu, kt, step = t["mu"], a["kT"], a["step"]
    ne, nz = a["ne"], a["nz"]
    lo = a["en"][0]-step/2
    degree = degree_of(op["rule"], rule[0], rule[1], ne)
    d, links, ends = _geometry(t, v)
    measures = np.asarray(a["wk"])*a["spin"]/a["target_dimless"]
    node = step/(2*np.pi)*np.einsum("zeka,a,k->kz", v["L"], rule[1], measures)
    rows = []
    for k, scale in enumerate(measures):
        matrix = _open_chain(d[:, k], links, ends, op["periods"])
        rate = (v["used_n"][:, :, k]+v["used_p"][:, :, k]).transpose(1, 2, 0)
        panels = _panels(rate, lo, step, rule, degree)
        radius = max(np.linalg.norm(matrix-mu*np.eye(len(matrix)), np.inf),
                     abs(lo-mu), abs(lo+ne*step-mu))+np.sqrt(panels[-1][0].sum(0).max())
        trials = []
        for order in orders:
            poles, weights = _poles(order)
            points = mu+1j*kt*poles
            sigma, err = _dispersion(points, panels)
            weights = kt*weights
            y, raw = _project(matrix, nz, mu, kt, points, weights, sigma)
            bound = 2*_truncation(order, radius/(2*kt))+weights@(err/points.imag**2)
            trials.append((scale*y, scale*raw, float(scale*nz*bound)))
        coarse, _, _ = trials[0]
        fine, raw, truncation = trials[1]
        rows.append(dict(k=k+1, full=fine.tolist(), direct=node[k].tolist(), truncation=truncation,
                         order_L1=float(abs(fine-coarse).sum()), raw_L1=float(abs(fine-raw).sum()),
                         delta_L1=float(abs(fine-node[k]).sum()), radius_kT=float(radius/kt)))
    full = np.asarray([r["full"] for r in rows])
    return dict(orders=list(orders), rings=rows, number=float(full.sum()), node=float(node.sum()),
                delta=float((full-node).sum()), **{key: sum(r[key] for r in rows)
                for key in ("truncation", "order_L1", "raw_L1", "delta_L1")})
