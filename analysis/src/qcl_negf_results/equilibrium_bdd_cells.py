"""Необходимое условие для спектральных масс ячеек при заданной верхней G.

Две оценки на каждой физической диагонали независимо допускают любое
расположение массы внутри ячеек. См. вывод в thermal-window.md.
"""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _require

_ALLOWANCE = 1e-10


def _prefix(values):
    return np.vstack((np.zeros((1, values.shape[1])), np.cumsum(values, axis=0)))


def _interval(start, end):
    """Максимум start[a] + end[b] при a ≤ b отдельно в каждом столбце."""
    high = np.maximum.accumulate(start, axis=0) + end
    last = high.argmax(axis=0)
    first = np.array([start[:b+1, i].argmax() for i, b in enumerate(last)])
    return high[last, np.arange(len(last))], first, last


def cell_mass_bounds(mass, hg, height, first, weight):
    """Один k. По строкам энергия, по столбцам ячейки z. hg = hG на верхней линии."""
    _require(mass.ndim == 2 and mass.shape == hg.shape and np.isrealobj(mass) and
             np.isfinite(mass).all() and np.isfinite(hg).all(), "BDD spectral cell arrays")
    n, nz = mass.shape
    _require(n >= 3 and nz and math.isfinite(height) and height >= 1 and
             math.isfinite(weight) and weight > 0, "BDD spectral cell rule")
    y = height

    def kernel(x):
        return 2*y*(y*y+1) / (((x-1)**2+y*y)*((x+1)**2+y*y))

    cap = math.pi/math.tanh(math.pi*y)
    span = 4*math.pi*math.exp(-2*math.pi*y)/(-math.expm1(-4*math.pi*y))
    # Проекция на неотрицательную полуось может только уменьшить расстояние
    # до любой положительной меры. Суммы по всем узлам, без замыкания краёв.
    positive = np.maximum(0., mass)
    lag = kernel(np.arange(1-n, n)+.5)
    sent = _prefix(np.column_stack([np.convolve(lag, v, "valid") for v in positive.T]))
    i = np.arange(1, n-1)
    # Вся единичная масса снаружи на наиболее выгодном краю для каждого i.
    edge = _prefix(np.maximum(kernel(i+.5), kernel(n-i-.5))[:, None])
    target = _prefix(.5*(-(hg[:-2]+hg[2:]).imag+y*(hg[2:]-hg[:-2]).real))
    total = positive.sum(axis=0)
    guard = 2*span*total + 128*np.finfo(float).eps*cap*np.maximum(1., total)
    slack = _ALLOWANCE*np.arange(n-1)[:, None]
    # На [a,b] нижняя сумма включает a…b−1, верхняя a−1…b.
    remove = target+slack
    add = target-slack-edge
    cases = {
        "remove": _interval(remove[:-1]-sent[i], sent[i]-remove[1:]),
        "insert": _interval(sent[i-1]-add[:-1], add[1:]-sent[i+1]),
    }
    bounds = {}
    worst = None
    for direction, (gap, left, right) in cases.items():
        bounds[direction] = np.maximum(0., gap-guard)*weight/cap
        z = int(bounds[direction].argmax())
        value = float(bounds[direction][z])
        if value > 0 and (worst is None or value > worst["bound"]):
            worst = dict(direction=direction, cell=z, bound=value,
                         first=int(first+1+left[z]), last=int(first+1+right[z]))
    need = bounds["remove"]+bounds["insert"]
    return dict(bound=float(need.sum()), violated=int(np.count_nonzero(need)), cells=nz,
                remove=float(bounds["remove"].sum()), insert=float(bounds["insert"].sum()),
                worst=worst)


def cell_mass_report(rings, rule):
    return dict(diagnostic_only=True, step=0, unit="N0", quantity="spectral_mass",
                assumption="positive_unit_measure_fixed_upper_G", allowance=_ALLOWANCE,
                height=rule["y"], lag=1, first=rule["first"]+1,
                last=rule["first"]+rule["length"]-2,
                bound=math.fsum(r["bound"] for r in rings),
                violated=sum(r["violated"] for r in rings), rings=rings)
