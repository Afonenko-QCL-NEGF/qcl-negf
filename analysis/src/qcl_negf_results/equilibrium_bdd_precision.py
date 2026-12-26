"""Уточнение функции Грина узкого резонанса при нулевом сдвиге."""
from __future__ import annotations

import warnings

import numpy as np

from .equilibrium import _EPS, _require


_WIDE_EPS = np.finfo(np.longdouble).eps
# Одна десятая допуска 1e-10 на матрицу. Это порог включения уточнения,
# а не критерий приёмки. Выбор зависит только от текущей системы Дайсона.
_ROUNDING_BUDGET = 1.e-11


def _solve(a, rhs):
    """Два уточнения по исходной расширенной матрице с обратной в binary64."""
    preconditioner = np.linalg.inv(a.astype(complex)).astype(np.clongdouble)
    if rhs is None:
        rhs = np.eye(len(a), dtype=np.clongdouble)
        x = preconditioner.copy()
    else:
        x = preconditioner @ rhs
    for _ in range(2):
        x += preconditioner @ (rhs-a @ x)
    norm = np.linalg.norm
    error = norm(rhs-a @ x)/(norm(a)*norm(x)+norm(rhs))
    _require(error <= 64*_WIDE_EPS*len(a), "BDD extended inverse")
    return x, float(error)


def _period(energy, h, q, dispersion, rates, ends, radius, injection):
    """Общая энергия во всех периодах. Инжекции обеих стенок считаем заново."""
    wide = np.clongdouble
    sigma = dispersion.astype(wide)-.5j*(rates[0].astype(wide)+rates[1].astype(wide))
    frame = q.astype(wide)
    a = wide(energy)*np.eye(len(h), dtype=wide)-h-frame @ sigma @ frame.T
    pick = np.eye(len(h), dtype=wide)[:, [0, -1]]
    feed = np.zeros((len(rates), 2), dtype=np.longdouble)
    error = 0.
    if radius:
        x, error = _solve(a.T, pick)
        rows = x.T @ np.column_stack((pick, frame))
    hop2 = wide(ends[0])**2
    for i, edge in enumerate((0, -1)):
        j = 1-i
        wall = wide(ends[i+1])
        for _ in range(radius):
            ratio = rows[j, i]*wall/(1.-rows[i, i]*wall)
            toward = rows[j]+ratio*rows[i]
            wall = hop2*toward[j]
            feed[:, i] *= abs(toward[i])**2
            # Сохраняем отдельную проверку слабых квадратичных форм.
            for b, rate in enumerate(rates):
                feed[b, i] += injection(toward[None, 2:], rate[None])[0]
            feed[:, i] *= hop2.real
        a[edge, edge] -= wall
    g, residual = _solve(a, None)
    return g, feed, max(error, residual)


def refine_unshifted(a, g, energies, h, q, dispersion, ends, radius, rates, feed, first, injection):
    """Обновить G и источники контактов до округления проекций в обычный формат."""
    cond = np.linalg.norm(a, np.inf, axis=(-2, -1))*np.linalg.norm(g, np.inf, axis=(-2, -1))
    indices = first+np.arange(len(a))
    inside = (indices >= 0) & (indices < len(dispersion)) & (energies.imag == 0)
    selected = np.flatnonzero(inside & (cond*_EPS > _ROUNDING_BUDGET))
    if len(selected) and _WIDE_EPS >= _EPS:
        warnings.warn("BDD extended precision unavailable, keeping binary64 checks", RuntimeWarning,
                      stacklevel=2)
        return 0.
    error = 0.
    for i in selected:
        j = indices[i]
        refined, sources, residual = _period(
            energies[i], h, q, dispersion[j], [r[j] for r in rates], ends, radius, injection)
        g[i] = refined
        feed[:, i] = sources
        _require(np.isfinite(g[i]).all() and np.isfinite(feed[:, i]).all(), "BDD extended response")
        error = max(error, residual)
    return error
