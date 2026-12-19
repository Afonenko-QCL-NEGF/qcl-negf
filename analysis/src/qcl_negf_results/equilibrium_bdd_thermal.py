"""Условная граница для теплового окна БДД при нулевом поле.

Предполагаем общую положительную спектральную меру единичной массы на
каждой физической диагонали. Внутренние массы считаем заданными в узлах.
Оценка не включает изменение G, ошибку решения или округление матриц.
Вывод и область применимости приведены в README пакета Analysis.
"""
from __future__ import annotations

import math

from .equilibrium import _require


def _envelope(height, width):
    # Минимум |1 + r exp(iφ)| при r ≥ 0 даёт общую оценку для f
    # и для f с вынесенной убывающей экспонентой на дальнем крыле.
    phase = height/width
    return 1. if phase <= math.pi/2 else 1./math.sin(phase)


def _bounds(rule, mu, kt):
    """На единицу массы. Все длины в шагах оси, a и b — грани крайних ячеек."""
    h, n, eta = rule["step"], rule["length"], rule["y"]
    _require(h > 0 and type(n) is int and n > 0, "BDD thermal step")
    a = rule["first"]+rule["phase"]-.5
    b = a+n
    cut, tau, mu, theta = rule["cut"]/h, rule["tau"]/h, mu/h, kt/h
    pole = math.pi*min(theta, tau)
    _require(0 < eta < pole and a <= cut <= b and a <= mu <= b, "BDD thermal strip")
    left, right = math.exp((a-cut)/tau), math.exp((mu-b)/theta)

    def envelope(y):
        return _envelope(y, tau)*_envelope(y, theta)

    def strip(low, high, distance):
        # Резольвента одного атома. Интеграл модуля на отрезке длины n
        # максимален при атоме в центре. Снаружи используем 1/low.
        norm = 2*math.asinh(n/(2*low))+(left*tau+right*theta)/low
        return envelope(high)*norm/(math.pi*math.expm1(2*math.pi*distance))

    # Сдвиги от линии Im z = eta, с запасом до вещественной оси
    # и до ближайшего полюса Ферми. Одна конструкция для всех колец.
    bottom = min(1/32, eta/2)
    top = pole-min(1/4, (pole-eta)/2)
    lower = strip(bottom, eta, eta-bottom)
    upper = strip(eta, top, top-eta)
    # Суммы двух геометрических прогрессий за гранями полуцелых ячеек.
    truncated = envelope(eta)*(left/(2*math.sinh(.5/tau)) +
                               right/(2*math.sinh(.5/theta)))/(math.pi*eta)
    return dict(real_exterior=max(left, right), upper_truncation=truncated,
                strip_lower=lower, strip_upper=upper)


def thermal_window(t, cfg):
    """Сопоставить T и FA на опоре. Отчёт не изменяет критерии приёмки."""
    p, b = t["passport"], t["matsubara"]
    f = b["continuation"]
    start = f["bridge"]["free_zero"]["initial"]["integrals"]
    nz, nk = sum(cfg["cells"]), cfg["rings"]
    weights = p["radial_weights"]
    dose = p["sheet_cm2"]*1e4*p["L0_m"]**2
    _require(len(weights) == nk and dose > 0 and p["spin"] > 0 and
             all(math.isfinite(w) and w > 0 for w in weights), "BDD thermal measure")
    scale = nz*p["spin"]*math.fsum(weights)/dose
    bounds = _bounds(f["rule"], f["mu"], b["kT"])
    terms = {key: scale*value for key, value in bounds.items()}
    delta = [a-c for a, c in zip(start["T"], start["FA"], strict=True)]
    _require(len(delta) == nz*nk, "BDD thermal profile shape")
    rings = [math.fsum(delta[i:i+nz]) for i in range(0, len(delta), nz)]
    return dict(assumption="normalized_positive_measure_fixed_interior_nodes",
                diagnostic_only=True, step=0, unit="N0", scale=scale,
                terms=terms, conditional_bound=math.fsum(terms.values()),
                signed_by_ring=rings, signed=math.fsum(rings), L1=math.fsum(map(abs, delta)))
