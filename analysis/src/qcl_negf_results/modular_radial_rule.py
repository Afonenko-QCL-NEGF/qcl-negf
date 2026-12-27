"""Независимые моменты положительной меры по t=(k L₀)² одного кольца."""
from __future__ import annotations

from collections import Counter
from functools import lru_cache
import math

import numpy as np

from .equilibrium import _EPS, _require
from .equilibrium_bdd_checkpoint import identical

_LIMIT = 1.e-9
_REPLAY = 1.e-12
_MASS = 2.e-13
_RULE = {"nodes", "weights", "poles", "mode", "reason", "check", "panels"}
_PANEL = {"lo", "hi", "first", "last", "poles", "degree", "check"}
_FALLBACKS = {"incomplete_poles", "budget", "moments", "invalid_poles", "resolution"}


def _real(x):
    return type(x) is float and math.isfinite(x)


def _mode(rule, method):
    mode, why = rule["mode"], rule["reason"]
    count, poles = len(rule["panels"]), rule["poles"]
    if method == "gauss":
        valid = mode == "gauss" and why == "requested" and count == 1 and not poles
    elif mode == "direct":
        valid = why in _FALLBACKS and count == 1 and not poles
    elif mode == "gauss":
        valid = why == "no_poles" and not poles
    else:
        valid = mode == "rational" and why == "ok" and bool(poles)
    _require(valid, "modular radial mode or reason")


@lru_cache(maxsize=63)
def _legendre(order):
    x, w = np.polynomial.legendre.leggauss(order)
    return tuple(zip(.5*(1.+x), .5*w, strict=True))


def _gauss(nodes, weights, a, h):
    # Мономы высокой степени плохо различают почти одинаковые меры.
    # Для обычного Гаусса известны также все сами узлы и веса.
    for (x, w), t, v in zip(_legendre(len(nodes)), nodes, weights, strict=True):
        _require(abs(a+h*x-t) <= 64*_EPS*h+4*math.ulp(t) and abs(w-v) <= 256*_EPS,
                 "modular radial Gauss nodes or weights")


def _poles(records, a, h):
    result = []
    for p in records:
        _require(type(p) is list and len(p) == 2 and all(map(_real, p)) and p[1] > 0.,
                 "modular radial pole or sign")
        x, y = (p[0]-a)/h, p[1]/h
        distance = math.hypot(max(0., -x, x-1.), y)
        _require(y > 0. and 128*_EPS <= distance < math.inf, "modular radial pole resolution")
        result.append(complex(x, y))
    _require(records == sorted(records), "modular radial pole order")
    return result


def _coverage(panels, nodes, weights, lo, hi):
    """Полюс внутри двух эллипсов обязан появиться с той же кратностью."""
    spectrum = {}
    for panel in panels:
        for pole, count in Counter(map(tuple, panel["poles"])).items():
            re, im = pole
            distance = math.hypot(max(0., lo-re, re-hi), im)
            _require(distance/(hi-lo) >= 128*_EPS, "modular radial ring pole resolution")
            _require(spectrum.setdefault(pole, count) == count, "modular radial pole multiplicity")
    checks, error = 0, 0.
    for panel in panels:
        a, b = panel["lo"], panel["hi"]
        selected = set(map(tuple, panel["poles"]))
        boundary = 1.45*(b-a)
        tol = 8*math.ulp(boundary)
        part = slice(panel["first"]-1, panel["last"])
        x = (np.array(nodes[part])-a)/(b-a)
        w = np.array(weights[part])*((hi-lo)/(b-a))
        for (re, im), count in spectrum.items():
            length = math.hypot(re-a, im)+math.hypot(re-b, im)
            if (re, im) in selected:
                _require(length <= boundary+tol, "modular radial pole selection")
                continue
            _require(length >= boundary-tol, "modular radial pole selection")
            # По соседней панели известен полюс, отсутствующий в данной.
            # Здесь даже обычный GL должен разрешать его дальний вклад.
            z = complex((re-a)/(b-a), im/(b-a))
            error = max(error, _tail(z, count, x, w))
            checks += 1
    return checks, error


def _resolvent(z):
    """Интеграл 1/(z−x) от 0 до 1. Для Im z > 0 угол лежит в (−π,0)."""
    a, b = z.real, z.imag
    left, right = abs(z), abs(z-1.)
    if .5*right < left < 2.*right:
        real = .5*math.log1p((a/right+(a-1.)/right)/right)
    else:
        real = math.log(left)-math.log(right)
    scale = max(left, right)
    angle = math.atan2(-b/scale, (a/scale)*(a-1.)+(b/scale)*b)
    return complex(real, angle)


def _pair(z, other, g, other_g):
    """Интеграл прямой резольвенты и сопряжённой на той же вещественной оси."""
    w = other.conjugate()
    delta = w-z
    if (z.real < 0. and w.real < 0.) or (z.real > 1. and w.real > 1.):
        # У близких внешних полюсов вычитание логарифмов теряет цифры.
        # Интеграл равен c log(1+r)/r. Здесь нет пересечения разреза.
        c = (1./(z-1.))/w
        r = delta*c
        if abs(r) < .5:
            total = term = 1.
            for j in range(2, 65):
                term *= -r
                total += term/j
                if abs(term) < _EPS:
                    break
            return c*total
    return (g-other_g.conjugate())/delta


def _outside(d, s, q, power):
    """Положительный ряд для кратного внешнего полюса с d ≥ Im(z)/4."""
    # После замены y=s/|z−x| знаменатель равен sqrt(1−q y²).
    # Разлагаем его обратную величину, q≤16/17. log отношения расстояний
    # до концов и expm1 сохраняют длину даже для далёкого полюса.
    log_ratio = -.5*math.log1p((2.*(d/s)+1./s)/s)
    coefficient = 1.
    terms = []
    for k in range(768):
        n = 2*(power+k)-1
        term = coefficient*(-math.expm1(n*log_ratio))/n
        terms.append(term)
        if term <= _EPS*(1.-q)*terms[0]:
            break
        coefficient *= q*(2*k+1)/(2*k+2)
    return s*math.fsum(terms)


def _repeated(z, multiplicity, x, weights, g):
    """Положительные моменты |z−x|^(−2r) для r от 2 до кратности полюса."""
    a, b = z.real, z.imag
    d = max(0., -a, a-1.)
    s = math.hypot(d, b)
    # Внутри интеграла домножаем на s^(2r), чтобы не возводить
    # обратную ширину узкой линии в высокую степень.
    ratio2 = (s/np.hypot(x-a, b))**2
    if d < .25*b:
        exact = -g.imag*s*(s/b)
    error = 0.
    for r in range(2, multiplicity+1):
        if d >= .25*b:
            exact = _outside(d, s, (b/s)**2, r)
        else:
            # Интегрирование по частям. Вблизи панели s²/b² ≤ 17/16.
            if d:
                delta = -(r-1)*math.log1p((2.*(d/s)+1./s)/s)
                edge = math.exp(delta)+d*math.expm1(delta)
            else:
                edge = a*(s/abs(z))**(2*r-2)+(1.-a)*(s/abs(z-1.))**(2*r-2)
            exact = (s/b)**2*((2*r-3)*exact+edge)/(2*r-2)
        _require(0. < exact < math.inf, "modular radial repeated pole moment")
        gap = abs(math.fsum(weights*ratio2**r)-exact)
        error = max(error, gap/exact)
    return error


def _mean(values, weights):
    terms = weights*values
    return complex(math.fsum(terms.real), math.fsum(terms.imag))


def _tail(z, count, x, weights):
    g = _resolvent(z)
    h = _pair(z, z, g, g).real
    _require(0. < abs(g) < math.inf and 0. < h < math.inf, "modular radial tail support")
    v = 1./(z-x)
    error = max(abs(_mean(v, weights)-g)/abs(g), abs(math.fsum(weights*abs(v)**2)-h)/h)
    if count > 1:
        error = max(error, _repeated(z, count, x, weights, g))
    _require(error <= _LIMIT, "modular radial tail moments")
    return error


def _moments(x, weights, poles, degree):
    polynomial = max(abs(math.fsum(weights*x**j)-1./(j+1)) for j in range(degree+1))
    single = pair = repeated = 0.
    previous = []
    for z, count in Counter(poles).items():
        g = _resolvent(z)
        v = 1./(z-x)
        single = max(single, abs(_mean(v, weights)-g)/max(1., abs(g)))
        if count > 1:
            repeated = max(repeated, _repeated(z, count, x, weights, g))
        previous.append((z, g, v))
        # Сопряжённая половина матрицы избыточна. Нормируем каждую пару
        # отдельно, иначе сильная узкая линия может скрыть ошибку другой.
        for w, gw, vw in previous:
            exact = _pair(z, w, g, gw)
            gap = abs(_mean(v*vw.conj(), weights)-exact)/max(1., abs(exact))
            _require(math.isfinite(gap), "modular radial nonfinite pair")
            pair = max(pair, gap)
    return polynomial, single, pair, repeated


def _panel(panel, order, a, upper, width, start, nodes, weights):
    _require(type(panel) is dict and panel.keys() == _PANEL and _real(panel["lo"]) and _real(panel["hi"])
             and panel["lo"] == a < panel["hi"] <= upper, "modular radial panel boundaries")
    b = panel["hi"]
    h = b-a
    records = panel["poles"]
    _require(type(records) is list and len(records) < order
             and identical(panel["first"], start+1) and identical(panel["last"], start+order)
             and identical(panel["degree"], 2*(order-len(records))-1), "modular radial panel indices or degree")
    poles = _poles(records, a, h)
    part = slice(start, start+order)
    t = nodes[part]
    _require(a < t[0] and t[-1] < b and h/width > 0., "modular radial panel support")
    _require(abs(math.fsum(weights[part])-h/width) <= _MASS, "modular radial panel mass")
    x = (np.array(t)-a)/h
    w = np.array(weights[part])*(width/h)
    _require(np.all((x > 0.) & (x < 1.)) and np.all(np.diff(x) > 0.), "modular radial panel resolution")
    if not poles:
        _gauss(t, w, a, h)
    errors = _moments(x, w, poles, panel["degree"])
    check = panel["check"]
    _require(max(errors[:3]) <= _LIMIT, "modular radial moments")
    _require(errors[3] <= _LIMIT, "modular radial repeated pole")
    _require(_real(check) and 0. <= check <= _LIMIT and abs(check-max(errors[:3])) <= _REPLAY,
             "modular radial panel check")
    return errors


def verify_radial_rule(rule, lo, hi, order, method, max_nodes):
    """Проверить меру dt/(4π) до умножения на площадь исходного кольца.

    Узлы выражены в t=(k L₀)². Веса всего правила суммируются в 1.
    Сверка условна по предъявленному списку полюсов. Она не устанавливает
    полноту этого списка или сходимость наблюдаемых на такой сетке.
    """
    try:
        _require(all(type(v) in (int, float, np.float64) for v in (lo, hi)) and 0. <= lo < hi < math.inf
                 and type(order) is int and type(max_nodes) is int and 2 <= order <= 64 and order <= max_nodes
                 and type(method) is str and method in ("gauss", "rational"), "modular radial request")
        lo, hi = float(lo), float(hi)
        _require(type(rule) is dict and rule.keys() == _RULE and type(rule["mode"]) is str
                 and type(rule["reason"]) is str and _real(rule["check"])
                 and all(type(rule[k]) is list for k in ("nodes", "weights", "poles", "panels")),
                 "modular radial fields")
        panels, nodes, weights = rule["panels"], rule["nodes"], rule["weights"]
        _require(0 < len(panels)*order == len(nodes) == len(weights) <= max_nodes
                 and len(rule["poles"]) <= len(nodes)-len(panels), "modular radial node budget")
        _mode(rule, method)
        _require(all(map(_real, nodes)) and all(x < y for x, y in zip(nodes, nodes[1:]))
                 and all(_real(w) and w > 0. for w in weights) and abs(math.fsum(weights)-1.) <= _MASS,
                 "modular radial positive measure")
        a = lo
        largest = (0.,)*4
        offset = 0
        with np.errstate(over="raise", divide="raise", invalid="raise", under="ignore"):
            for i, panel in enumerate(panels):
                errors = _panel(panel, order, a, hi, hi-lo, i*order, nodes, weights)
                largest = tuple(map(max, largest, errors))
                stop = offset+len(panel["poles"])
                _require(identical(panel["poles"], rule["poles"][offset:stop]), "modular radial pole order")
                a, offset = panel["hi"], stop
            _require(a == hi and offset == len(rule["poles"]), "modular radial panel coverage or pole count")
            tails, tail_error = _coverage(panels, nodes, weights, lo, hi)
        _require(rule["check"] == max(p["check"] for p in panels), "modular radial maximum check")
        return dict(status="checked", mode=rule["mode"], reason=rule["reason"], nodes=len(nodes),
                    panels=len(panels), poles=offset, check=max(largest[:3]), polynomial_error=largest[0],
                    resolvent_error=largest[1], pair_error=largest[2], repetition_error=largest[3],
                    known_tail_checks=tails, known_tail_error=tail_error,
                    measure=(hi-lo)/(4*math.pi), coverage_verified=False, direct_required=rule["mode"] == "direct")
    except (ArithmeticError, KeyError, TypeError, IndexError, np.linalg.LinAlgError) as exc:
        raise ValueError(f"invalid modular radial rule {exc}") from exc
