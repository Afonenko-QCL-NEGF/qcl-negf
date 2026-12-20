"""Арифметика границ при чтении БДД. Побитный повтор, точное суммирование и полная ошибка различны."""
from __future__ import annotations

import math
from fractions import Fraction

import numpy as np

from .equilibrium import _require
from .equilibrium_bdd_faces import face_metrics
from .equilibrium_bdd_replay import _NUMBER
from .resolution import _number


def _q(x):
    return Fraction(_number(x.item() if isinstance(x, np.floating) else x, False))


def _out(x, direction):
    """Внешнее округление точной суммы двоичных чисел при записи в JSON."""
    v = float(x)
    if direction*(Fraction(v)-x) < 0:
        v = math.nextafter(v, math.copysign(math.inf, direction))
    _require(math.isfinite(v), "BDD arithmetic bound overflow")
    return v


def interval(value, error):
    _require(value >= 0 and error >= 0, "BDD negative bound")
    return max(0, value-error), value+error


def replay_interval(item):
    return interval(_q(item["value"]), _q(item["replay_guard"]))


def _bounds(item):
    low, high = replay_interval(item)
    return [_out(low, -1), _out(high, 1)]


def _charge(row, rings):
    """Строгая граница для суммы уже округлённых вкладов, без ошибки решения цепи."""
    parts = row["profile_terms"]
    _require(set(parts) == {"direct", "contour"}, "BDD charge terms")
    n = len(row["face_trace"]["bdd"])-1

    def load(values):
        _require(isinstance(values, list) and len(values) == rings and
                 all(isinstance(a, list) and len(a) == n for a in values), "BDD charge axes")
        return tuple(_q(v) for a in values for v in a)

    x, y = load(parts["contour"]), load(parts["direct"])
    return _charge_intervals(x, y, row["charge"])


def _charge_intervals(x, y, charge):
    a, b = sum(x), sum(y)
    delta = sum(abs(i-j) for i, j in zip(x, y, strict=True))
    for k, v in (("number", a), ("direct_number", b), ("direct_difference", delta)):
        _require(abs(v-_q(charge[k])) <= _NUMBER, "BDD changed charge terms")
    return {k: [_out(v, -1), _out(v, 1)] for k, v in
            (("number", abs(a-1)), ("direct_number", abs(b-1)),
             ("number_difference", abs(a-b)), ("profile_L1", delta))}


def _norm_bounds(square):
    """Корень суммы квадратов ограничиваем целочисленной арифметикой."""
    bits = 64 + max(0, (square.denominator.bit_length()-square.numerator.bit_length()+1)//2)
    lo = math.isqrt((square.numerator << (2*bits))//square.denominator)
    inc = int(lo*lo*square.denominator != square.numerator << (2*bits))
    return [_out(Fraction(lo, 1 << bits), -1), _out(Fraction(lo+inc, 1 << bits), 1)]


def _sampled(ring, rank):
    """Норма Фробениуса полной матрицы и оценка Гершгорина её эрмитовой части."""
    def load(values):
        _require(len(values) == rank and all(len(row) == rank for row in values), "BDD sampled matrix")
        return [[_q(x) for x in row] for row in values]
    re, im = load(ring["real"]), load(ring["imag"])
    defect, lower = Fraction(0), []
    for i in range(rank):
        radius = Fraction(0)
        for j in range(rank):
            defect += (re[i][j]-int(i == j))**2 + im[i][j]**2
            if i != j:
                radius += (abs(re[i][j]+re[j][i])+abs(im[i][j]-im[j][i]))/2
        lower.append(re[i][i]-radius)
    return dict(relative_frobenius=_norm_bounds(defect/rank),
                hermitian_eigenvalue_lower=_out(min(lower), -1))


def zero_array_bounds(summary):
    """Точная арифметика T + D и I, без утверждения о матрицах свободного нуля."""
    zero = summary["matsubara"]["continuation"]["bridge"]["free_zero"]
    rows = []
    for row in (zero["initial"], *zero["history"]):
        q = row["integrals"]
        a = tuple(_q(x)+_q(y) for x, y in zip(q["T"], q["D"], strict=True))
        b = tuple(map(_q, q["I"]))
        terms = _charge_intervals(a, b, row)
        rows.append(dict(step=row["step"], fixed_array_intervals_N0=terms))
    return rows


def arithmetic_audit(report):
    """Дополнение к решению. Оно не принимает внешние границы за результат пересборки."""
    decision = report["physical_decision"]
    metrics = decision.get("metrics", {})
    rows = {}
    for reading in report["readings"]:
        chain = reading.get("free_chain")
        if not chain or reading["role"] not in ("original", "restart"):
            continue
        measured = []
        for row in chain["rows"]:
            if "face_trace" not in row:
                _require("profile_terms" not in row, "BDD incomplete arithmetic trace")
                continue
            rings = [_sampled(ring, chain["rank"]) for ring in row["spectral_rings"]]
            _require(len(rings) == chain["rings"], "BDD sampled ring count")
            measured.append(dict(step=row["step"], faces=face_metrics(row), sampled_spectrum=rings,
                                 fixed_array_intervals_N0=_charge(row, chain["rings"])))
        _require(not measured or len(measured) == len(chain["rows"]), "BDD partial arithmetic trace")
        if measured:
            rows[reading["role"]] = measured
    return dict(schema="bdd-arithmetic/v1", scope="rounded_discrete_contributions",
                replay_intervals={k: _bounds(m) for k, m in metrics.items()},
                free=rows, mean_current_grid_error="not_assessed")
