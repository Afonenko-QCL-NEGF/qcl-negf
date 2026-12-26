"""Замкнутый интеграл заряда при V=0. Вертикали вычисляются прямо по сплайну Γ."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _require, _values
from .equilibrium_bdd_area import _basis
from .equilibrium_bdd_chain import _central, _fermi, _geometry
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_replay import _MATRIX, _NUMBER, _gap
from .equilibrium_contour import _grid
from .equilibrium_matsubara import _poisson


def _half_plane(v, x, basis):
    """∫₀¹ B(t)/(v−t) dt. Рядом с полюсом используем точные моменты."""
    near = abs(v-.5) < 1.5
    out = np.empty((len(v), 3), complex)
    if near.any():
        a = v[near]
        moments = [np.log(a)-np.log(a-1.)]
        for j in range(1, 6):
            moments.append(a*moments[-1]-1./j)
        out[near] = np.stack(moments, axis=1) @ np.array(
            [[1, 0, 0], [0, 1, 0], [0, 0, .5], [-10, -6, -1.5], [15, 8, 1.5], [-6, -3, -.5]])
    out[~near] = (1./(v[~near, None]-x)) @ basis
    return out


def _side_kernel(n, ordinate):
    """Обе стороны считаются независимо, включая выступающие крайние полубазисы."""
    x, w = np.polynomial.legendre.leggauss(20)
    x = (1+x)/2
    basis = _basis(x)*(w[:, None]/2)
    z = np.concatenate((1j*ordinate, n+1j*ordinate))
    out = np.empty((len(z), n, 3), complex)
    for first in range(0, n, 512):
        stop = min(first+512, n)
        v = (z[:, None]-(np.arange(first, stop)+.5)).ravel()
        val = _half_plane(v, x, basis)+_half_plane(-v, x, basis)*[-1., 1., -1.]
        out[:, first:stop] = val.reshape(len(z), -1, 3)/(2*np.pi)
    return out


def _radial(t, k, h):
    if "radial" not in t:
        yield 1., h
        return
    b = t["bdd_applied"]["radial"]
    a, d = b["faces"][k:k+2]
    points, weights = np.polynomial.legendre.leggauss(t["radial"]["order"])
    for point, weight in zip(points, weights/2, strict=True):
        t2 = (a+d+(d-a)*point)/2
        yield weight, h+np.diag(np.asarray(b["slope"])*(t2-b["nodes"][k]**2))


def side_observer(src, t, measure, files, used):
    """Принять три массива ширины одного кольца и вернуть вклад вертикалей."""
    rule, mu, p = t["rule"], t["used_mu"], src["passport"]
    step, length = rule["step"], rule["length"]
    q, height, tau = len(t["nodes"]), step*rule["y"], rule["tau"]
    kt = _grid(src, measure)[-1]
    _require(rule["phase"] == .5 and 0 < height < np.pi*min(kt, tau), "BDD contour poles")
    field = dict(rule=rule, shift=0, voltage=0., potential=used["U"])
    frame, ends, radius, _, _, _, live = _geometry(
        dict(src["matsubara"], continuation=field), src["configuration"], measure, files, used)
    edges = np.array([rule["first"], rule["first"]+length])*step
    x, w = np.polynomial.legendre.leggauss(8)
    nodes = (x+1.)/2
    z = (edges[:, None]+1j*height*nodes).ravel()
    dz = 1j*height*np.r_[w, -w]/2
    factor = dz*_fermi((z-mu)/kt)*_fermi((rule["cut"]-z)/tau)
    kernel = _side_kernel(length*q, q*rule["y"]*nodes)
    wk = np.asarray(measure[3])
    scale = p["spin"]/(np.pi*p["sheet_cm2"]*1e4*p["L0_m"]**2)
    columns = np.zeros((2, len(frame), len(wk)))
    seen = set()

    def observe(k, parts):
        _require(k not in seen and len(parts) == 3, "BDD contour repeated ring")
        seen.add(k)
        sigma = np.zeros((len(z), frame.shape[1], frame.shape[1]), complex)
        for j, part in enumerate(parts):
            sigma += (kernel[:, :, j] @ part.reshape(len(kernel[0]), -1)).reshape(sigma.shape)
        diagonal = np.zeros((len(z), len(frame)), complex)
        for weight, h in _radial(t, k, live[k]):
            for sl, g, _, err in _central(z, h, frame, sigma, ends, radius, 0, step):
                _require(err <= _MATRIX, "BDD contour inverse")
                diagonal[sl] += weight*np.diagonal(g, axis1=1, axis2=2)
        values = (factor[:, None]*diagonal).imag.reshape(2, len(w), -1)
        columns[:, :, k] = -scale*wk[k]*values.sum(1)

    def finish():
        _require(len(seen) == len(wk), "BDD contour missing ring")
        a, b = 1/math.cos(height/(2*kt)), 1/math.cos(height/(2*tau))
        f = _fermi((edges-mu)/kt)*_fermi((rule["cut"]-edges)/tau)
        bound = scale*len(frame)*wk.sum()*f.sum()*(np.pi/2+height*a*b*(a/kt+b/tau))
        return columns, float(bound+abs(columns).sum())

    return observe, finish


def verify_sides(t, sides, top, correction, used, fresh):
    """Сверить столбцы, заряд, потенциал и остатки, не подменяя прямое число."""
    row = t["contour"]
    scalars = {"Q", "side_bound", "rP", "mean", "dU", "direct_rP", "direct_mean", "direct_dU"}
    _require(set(row) == scalars | {"left", "right", "profile", "direct_U", "side_order"}
             and identical(row["side_order"], 8)
             and all(type(row[k]) is float and math.isfinite(row[k]) for k in scalars)
             and min(row[k] for k in ("side_bound", "rP", "dU", "direct_rP", "direct_dU")) >= 0
             and all(identical(t["metrics"][k], row["direct_"+k]) for k in ("rP", "mean", "dU")),
             "BDD contour report")
    (left, right), bound = sides
    profile = (top+correction+left+right).sum(1)
    number = float(profile.sum())
    _gap(row["left"], left.T, "left column", _NUMBER, summed=True)
    _gap(row["right"], right.T, "right column", _NUMBER, summed=True)
    _gap(row["side_bound"], bound, "contour side bound", _NUMBER)
    _gap(row["profile"], profile, "contour profile", _NUMBER, summed=True)
    _gap(row["Q"], number, "contour number", _NUMBER)
    delta, gauss = _poisson(t["passport"], used["U"], profile)
    _gap(row["rP"], gauss["r_P"], "contour residual", _MATRIX+gauss["r_P_roundoff_bound"])
    _gap(row["mean"], gauss["mean"], "contour mean", _MATRIX)
    _gap(row["dU"], gauss["delta_U"], "contour potential step", _MATRIX)
    error = _gap(fresh["U"], used["U"]+delta, "contour potential", _MATRIX)
    direct = _values(row["direct_U"], profile.shape)
    return direct, dict(Q=number, profile=profile.tolist(), left=float(left.sum()), right=float(right.sum()),
                        side_bound=bound, rP=gauss["r_P"], dU=gauss["delta_U"], potential_error_E0=error)
