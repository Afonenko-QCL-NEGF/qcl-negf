"""Воспроизведение хода нейтрального потенциала по сохранённым профилям."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _EPS, _require, _same
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_matsubara import _poisson

_FIELDS = {"j", "U", "D", "profile", "mu", "rP", "mean", "delta_U", "move", "rank", "factor"}
_FLOOR = 1e-10
_LIMIT = 20


def trace_header(t, *, plan):
    if "potential_trace" in t:
        op = t["causal"]
        _require(not plan and op["mode"] == "neutral" and "area_order" in op and "nodes" in t
                 and "contour_charge" not in op and "potential_factors" not in t,
                 "BDD potential trace outside neutral quadrature")


def _evaluation(p, row, j):
    def finite(x):
        return type(x) is float and math.isfinite(x)

    z = sum(p["cells"])
    _require(type(row) is dict and row.keys() == _FIELDS and identical(row["j"], j)
             and all(finite(row[k]) for k in ("mu", "rP", "mean", "delta_U", "factor"))
             and type(row["rank"]) is int and 0 <= row["rank"] <= min(5, z, max(0, j-2))
             and row["move"] in ("initial", "direct", "scalar", "vector")
             and 0 < row["factor"] <= 1. and row["rP"] >= 0.
             and all(type(row[k]) is list and len(row[k]) == z and all(map(finite, row[k]))
                     for k in ("U", "D", "profile")), "BDD potential trace row")
    u, d = np.asarray(row["U"]), np.asarray(row["D"])
    _require(row["delta_U"] == np.max(abs(d)) and abs(math.fsum(row["profile"])-1.) <= _FLOOR,
             "BDD potential trace full correction or number")
    delta, gauss = _poisson(p, u, row["profile"])
    _same(delta, d, "BDD potential trace Poisson", atol=_FLOOR)
    _same(gauss["r_P"], row["rP"], "BDD potential trace Gauss", atol=gauss["r_P_roundoff_bound"])
    _same(gauss["mean"], row["mean"], "BDD potential trace gauge", atol=16*z*_EPS*max(abs(u)))
    return u, d, max(row["rP"], row["delta_U"], abs(row["mean"]))


def _vector(us, ds, start):
    """Решаем прямоугольную задачу по пяти последним разностям без нормальных уравнений."""
    first = max(start, len(us)-6)
    y = np.diff(ds[first:], axis=0).T
    s = np.diff(us[first:], axis=0).T
    d = ds[-1]
    direct = ("direct", 0, 1., d)
    if not np.any(y) or not np.isfinite(y).all() or not np.isfinite(s).all():
        return direct
    coeff, _, rank, _ = np.linalg.lstsq(y, d, rcond=math.sqrt(_EPS))
    if not rank:
        return direct
    step = d-(s+y)@coeff
    length = np.linalg.norm(step)
    limit = 4*np.linalg.norm(d)
    if not 0 < length < math.inf or not 0 < limit < math.inf:
        return direct
    factor = min(1., limit/length)
    trial = us[-1]+step*factor
    if not np.isfinite(trial).all() or np.array_equal(trial, us[-1]):
        return direct
    return "vector", int(rank), float(factor), step*factor


def _transition(us, ds, errors, prior_move, scalar, vector, start):
    j = len(us)
    d = ds[-1]
    direct = ("direct", 0, 1., d)
    if j == 1:
        return direct, scalar, vector, start
    if prior_move == "vector" and errors[-1] > errors[-2]:
        return direct, scalar, True, j-1
    previous = ds[-2]
    if not vector:
        first_scalar = not scalar and d@previous < -.5*(previous@previous)
        scalar = scalar or first_scalar
        slow = errors[-1]/errors[-2] > (_FLOOR/errors[-1])**(1/(_LIMIT-j))
        vector = not first_scalar and slow
    if vector:
        return _vector(us, ds, start), scalar, True, start
    if scalar:
        y = d-previous
        if y@y > 0:
            factor = float(np.clip(-((us[-1]-us[-2])@y)/(y@y), .05, 1.))
            if factor < 1:
                return ("scalar", 0, factor, d*factor), scalar, False, start
    return direct, scalar, False, start


def verify_trace(p, trace, roots, mu, used, fresh, profile):
    """Сверить правило переключения, полную поправку, перенос и итоговый прямой профиль."""
    _require(type(roots) is int and 3 <= roots <= _LIMIT and type(trace) is list and len(trace) == roots,
             "BDD potential trace length")
    us, ds, errors = [], [], []
    scalar = vector = False
    start = 0
    move, rank, factor = "initial", 0, 1.
    expected = None
    for j, row in enumerate(trace, 1):
        u, d, error = _evaluation(p, row, j)
        _require(row["move"] == move and row["rank"] == rank and (row["factor"] == 1.) == (factor == 1.)
                 and abs(row["factor"]-factor) <= _FLOOR*factor, "BDD potential trace direction")
        if expected is not None:
            _same(expected, u, "BDD potential trace step", atol=_FLOOR*max(np.linalg.norm(ds[-1]), _EPS))
        _require((error <= _FLOOR) == (j == roots), "BDD potential trace stopping rule")
        us.append(u)
        ds.append(d)
        errors.append(error)
        if j != roots:
            step, scalar, vector, start = _transition(us, ds, errors, move, scalar, vector, start)
            move, rank, factor, correction = step
            expected = u+correction
    _require(any(row["move"] == "vector" for row in trace), "BDD potential trace without vector step")
    _require(identical(trace[-1]["mu"], mu) and np.array_equal(us[-1], used)
             and np.max(abs(us[-1]+ds[-1]-fresh)) <= _FLOOR
             and np.sum(abs(np.asarray(trace[-1]["profile"])-profile)) <= _FLOOR,
             "BDD potential trace endpoint")
