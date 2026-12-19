"""Независимая мера передачи импульса между двумя равномерными кольцами."""
from __future__ import annotations

import math
from functools import lru_cache

import numpy as np

from .equilibrium import _EPS, _require, _values


def annular_faces(k, wk):
    """Радиусы безразмерные. Вес включает κ dκ/(2π), без спина."""
    k = _values(k)
    w = _values(wk, k.shape)
    _require(k.ndim == 1 and len(k) and k[0] >= 0 and np.all(np.diff(k) > 0) and np.all(w > 0),
             "impurity radial nodes or weights")
    faces = np.sqrt(4*math.pi*np.r_[0., np.cumsum(w)])
    tol = 64*_EPS*max(1., faces[-1])
    _require(np.all(np.diff(faces) > 0) and np.all(faces[:-1]-tol <= k)
             and np.all(k <= faces[1:]+tol), "impurity radial cells")
    return faces


def _chord(radius, start, stop):
    """Интеграл длины вертикальной хорды от start до stop в одном круге."""
    # x = r cos(θ). Выделяем θ − sin(θ) в формуле для короткого интервала.
    u = np.arccos(np.clip(start/radius, -1., 1.))
    v = np.arccos(np.clip(stop/radius, -1., 1.))
    angle = u-v
    sine = np.sin(angle)
    a2 = angle*angle
    small = angle*a2*(1/6-a2*(1/120-a2*(1/5040-a2/362880)))
    delta = np.where(angle < .05, small, angle-sine)
    return radius**2*(delta+2*sine*np.sin(.5*(u+v))**2)


def _overlap(a, b, c, d, q):
    """Площадь общих точек a < |r| < b и c < |r−q| < d.

    Интегрируем длину общих вертикальных отрезков. Смена активной
    границы возможна на конце внутреннего диаметра или на пересечении
    двух окружностей. Между такими точками выбор дуг постоянен.
    """
    left, right = np.maximum(-b, q-d), np.minimum(b, q+d)
    crossings = [.5*(q+(r-s)*(r+s)/q) for r in (a, b) for s in (c, d)]
    knots = np.stack((left, right, np.full_like(q, -a), np.full_like(q, a), q-c, q+c, *crossings))
    knots = np.sort(np.clip(knots, left, right), axis=0)
    x0, x1 = knots[:-1], knots[1:]
    x = .5*(x0+x1)
    y = q-x
    outer, shifted = (b-x)*(b+x), (d-y)*(d+y)
    inner, hole = (a-x)*(a+x), (c-y)*(c+y)
    high = np.minimum(outer, shifted)
    low = np.maximum(inner, hole)
    active = (x1 > x0) & (high > np.maximum(0., low))

    def integral(r, s, first, mask):
        result = np.zeros_like(x0)
        centre = np.where(first, 0., q)[mask]
        radius = np.where(first, r, s)[mask]
        result[mask] = _chord(radius, x0[mask]-centre, x1[mask]-centre)
        return result

    top = integral(b, d, outer <= shifted, active)
    bottom = integral(a, c, inner >= hole, active & (low > 0))
    return np.sum(top-bottom, axis=0)


@lru_cache(maxsize=1)
def _gauss48():
    # q = q₀ + Δq t²(3−2t) разрешает касания на обоих концах панели.
    # Запоминаются лишь неизменяемые коэффициенты единичного интервала.
    z, w = np.polynomial.legendre.leggauss(48)
    t = (.5*(z+1)).astype(np.longdouble)
    rule = t*t*(3-2*t), 3*w*t*(1-t)
    for array in rule:
        array.setflags(write=False)
    return rule


def annular_transfer(faces, i, j):
    """Нормированная мера |κ−κ′| при равномерном распределении по площадям."""
    i, j = sorted((i, j))
    _require(0 <= i <= j < len(faces)-1, "impurity radial pair")
    a, b, c, d = np.asarray(faces, dtype=np.longdouble)[[i, i+1, j, j+1]]
    _require(0 <= a < b <= d and a <= c < d < np.inf, "impurity radial bounds")
    lo, hi = max(0., c-b), b+d
    marks = {lo, hi}
    for r in (a, b):
        for s in (c, d):
            marks.update(v for v in (abs(r-s), r+s) if lo < v < hi)
    # Возле краёв широких панелей сохраняем масштаб узкого кольца.
    step = min(b-a, d-c)
    while 2*step < hi-lo:
        marks.update((lo+step, hi-step))
        step *= 4
    cuts = np.array(sorted(marks))
    width = np.diff(cuts)
    keep = width > 16*_EPS*hi
    nodes, gauss = _gauss48()
    q = (cuts[:-1][keep, None]+width[keep, None]*nodes).ravel()
    weight = (width[keep, None]*gauss).ravel()
    _require(np.all((lo < q) & (q < hi)), "impurity transfer support")
    # Интегрирование ориентации q даёт 2πq, делитель — площади обоих колец.
    weight *= 2*q*_overlap(a, b, c, d, q)/(math.pi*(b-a)*(b+a)*(d-c)*(d+c))
    _require(np.all(weight > 0), "positive impurity transfer")
    s, t, u, v = a*a, b*b, c*c, d*d
    second = .5*(s+t+u+v)
    fourth = (s*s+s*t+t*t+u*u+u*v+v*v)/3+(s+t)*(u+v)
    for power, expected in ((0, 1.), (2, second), (4, fourth)):
        _require(abs((weight @ (q**power))/expected-1.) <= 1e-12, "impurity transfer moments")
    return q.astype(float), weight.astype(float)
