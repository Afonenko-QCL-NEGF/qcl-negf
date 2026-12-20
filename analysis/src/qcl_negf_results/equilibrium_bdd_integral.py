"""Доказуемая арифметика только для интегралов по сохранённой конечной мере.

Нет модели остатка за окном, ошибки интерполяции и погрешности самих
записанных чисел. Входные Float64 считаются точными двоичными числами.
"""
from __future__ import annotations

from fractions import Fraction as Q
from functools import lru_cache

import numpy as np

from .equilibrium import _require
from .equilibrium_bdd_bounds import _norm_bounds, _out, _q
from .equilibrium_bdd_replay import _MATRIX, _NUMBER


def _atan_reciprocal(n, count):
    # Две соседние частичные суммы знакочередующегося ряда охватывают arctg(1/n).
    series = (Q((-1)**i, (2*i+1)*n**(2*i+1)) for i in range(count+1))
    value = sum(next(series) for _ in range(count))
    return sorted((value, value+next(series)))


@lru_cache(maxsize=1)
def _scale():
    a, b = _atan_reciprocal(5, 28)
    c, d = _atan_reciprocal(239, 10)
    # π = 16 arctg(1/5) − 4 arctg(1/239).
    return 1/(32*b-8*c), 1/(32*a-8*d)


def _dyadic_sum(v):
    _require(v.dtype.kind == "f" and v.dtype.itemsize == 8 and np.isfinite(v).all(), "BDD binary64 samples")
    total = 0
    for value in np.asarray(v).flat:
        n, d = float(value).as_integer_ratio()
        total += n << (1075-d.bit_length())
    return Q(total, 1 << 1074)


def _scaled(value):
    a, b = _scale()
    return (value*a, value*b) if value >= 0 else (value*b, value*a)


def _magnitude(lower, upper):
    return (max(Q(0), lower, -upper), max(abs(lower), abs(upper)))


def _bounds(lo, hi):
    return [_out(lo, -1), _out(hi, 1)]


def _criterion(lo, hi, tolerance):
    _require(0 <= lo <= hi and type(tolerance) is Q, "BDD finite-measure criterion")
    result = "within" if hi <= tolerance else "outside" if lo > tolerance else "undetermined"
    return dict(interval=_bounds(lo, hi), threshold=float(tolerance), comparison=result)


def _density_factor(measure):
    dose = _q(measure["sheet_cm2"])*10000*_q(measure["L0_m"])**2
    step, spin = _q(measure["step"]), measure["spin"]
    _require(dose > 0 and step > 0 and type(spin) is int and spin > 0, "BDD density scale")
    return step*spin/dose


def _charge(by_ring, expected, direct):
    cells = tuple(sum(col) for col in zip(*by_ring, strict=True))
    a, b = _scaled(sum(cells))
    _require(max(abs(_q(expected)-x) for x in (a, b)) <= _q(_NUMBER), "BDD independent direct charge")
    result = dict(number_N0=_bounds(a, b), direct_number=_criterion(*_magnitude(a-1, b-1), Q("1e-10")),
                  profile_N0=[_bounds(*_scaled(x)) for x in cells])
    if direct is not None:
        # Поле хранит профиль по кольцам, адаптивный нуль только общую сумму.
        targets = np.asarray(direct)
        data = np.asarray(by_ring if targets.ndim == 2 else cells, dtype=object)
        _require(data.shape == targets.shape, "BDD direct profile axes")
        error = sum(max(abs(_q(y)-t) for t in _scaled(x)) for x, y in zip(data.flat, targets.flat, strict=True))
        _require(error <= _q(_NUMBER), "BDD independent direct profile")
        result["profile_comparison_L1_N0"] = _out(error, 1)
    return result


def direct_diagonal(occupied, wk, measure, expected):
    _require(occupied.shape == (measure["cells"], measure["length"], len(wk)), "BDD occupation shape")
    scale = _density_factor(measure)
    rings = [[_dyadic_sum(row)*_q(weight)*scale for row in occupied[:, :, k]]
             for k, weight in enumerate(wk)]
    return _charge(rings, expected, None)


def _spectrum(gr, gi, step, saved):
    # M = i h Σφ wφ Σj (G-G†)/(2π). Сначала матричная сумма, затем ||M-I||F/√r.
    r = len(gr)
    low = high = Q(0)
    minimum = None
    for i in range(r):
        radius, diagonal = Q(0), None
        for j in range(r):
            real = -gi[j][i]-gi[i][j]
            imag = gr[i][j]-gr[j][i]
            for part, x in (("real", real), ("imag", imag)):
                a, b = _scaled(x*step)
                if saved is not None:
                    y = _q(saved[part][i][j])
                    _require(max(abs(y-a), abs(y-b)) <= _q(_MATRIX), "BDD spectral sample")
                if i == j and part == "real":
                    diagonal = a
                    a -= 1
                    b -= 1
                elif i != j:
                    radius += max(abs(a), abs(b))
                l, h = _magnitude(a, b)
                low += l*l
                high += h*h
        value = diagonal-radius
        minimum = value if minimum is None else min(minimum, value)
    lo, hi = _norm_bounds(low/r)[0], _norm_bounds(high/r)[1]
    result = _criterion(Q(lo), Q(hi), Q("1e-3"))
    result["hermitian_eigenvalue_lower"] = _out(minimum, -1)
    return result


def _sum_grid(terms, k, rank):
    # Размер временных аккумуляторов зависит от ранга, а не от числа энергий.
    mats = [np.full((rank, rank), Q(0), dtype=object) for _ in range(3)]
    for w, g, l in terms:
        for acc, a in zip(mats, (g.real, g.imag, l.real), strict=True):
            for i, j in np.ndindex(rank, rank):
                acc[i, j] += w*_dyadic_sum(a[i, j, :, k])
    return mats


def projected(samples, wk, measure, frame, expected, *, direct=None, spectral=None):
    """Проверить интеграл непосредственно по G и L при полном вещественном Q."""
    r, z = measure["rank"], measure["cells"]
    _require(r == z and frame.shape == (z, r) and np.isrealobj(frame) and
             np.allclose(frame.T @ frame, np.eye(r), atol=1e-12, rtol=0), "BDD full frame required")
    shape = (r, r, measure["length"], len(wk))
    terms = [(_q(w), g, l) for w, g, l in samples]
    _require(terms and all(w > 0 and g.shape == l.shape == shape and
                           all(v.dtype.kind == "c" and v.dtype.itemsize == 16 for v in (g, l))
                           for w, g, l in terms)
             and abs(sum(w for w, _, _ in terms)-1) <= Q(64, 2**52)
             and all(_q(w) > 0 for w in wk), "BDD finite rule")
    scale = _density_factor(measure)
    q = np.array([[_q(x) for x in row] for row in frame], dtype=object)
    rings, masses = [], []
    for k, weight in enumerate(wk):
        gr, gi, occupied = _sum_grid(terms, k, r)
        rings.append([v*scale*_q(weight) for v in (q @ occupied @ q.T).diagonal()])
        masses.append(_spectrum(gr, gi, _q(measure["step"]), None if spectral is None else spectral[k]))
    return dict(**_charge(rings, expected, direct), sampled_spectrum=masses)


def held_terms(rows):
    """Границы отношений уже записанных квадратов. Матрицы в архиве отсутствуют."""
    result = {}
    _require(rows, "BDD held-out term coverage")
    for key in ("n", "p", "width", "K_n", "K_p"):
        values = [tuple(_q(row["terms"][key][name]) for name in ("old", "new", "delta")) for row in rows]
        _require(all(min(row) >= 0 for row in values), "BDD held-out negative square")
        a, b, delta = map(sum, zip(*values, strict=True))
        scale = a if key.startswith("K_") else max(a, b)
        _require(min(a, b, delta) >= 0 and (scale > 0 or delta == 0), "BDD held-out term scale")
        lo, hi = _norm_bounds(delta/scale if delta else Q(0))
        result[key] = _criterion(Q(lo), Q(hi), Q("1e-8"))
    return result
