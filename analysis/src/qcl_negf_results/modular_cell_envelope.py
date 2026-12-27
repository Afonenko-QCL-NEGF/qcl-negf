"""Достижимость массы на основной и объединённой опорах реальной ячейки."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _EPS, _require
from .modular_cell_mass import _inputs
from .modular_cell_panels import check_panel_measure, panel_rules
from .modular_cell_support import EXTREMA

_ELEMENTS = 2**14
_COUNTS = ("invalid_low", "invalid_high", "invalid_values", "gaps", "unreachable")


def _tol(x):
    return 128*_EPS*np.maximum(1., abs(x))


def _invalid(m):
    """Моменты положительной меры на [−1,1] после деления на общий масштаб."""
    m0, m1, m2 = m
    r = _tol(np.max(abs(m), axis=0))
    return ((m0 < -r) | (m2 < -r) | (m2-m0 > r)
            | (abs(m1) > np.sqrt(np.maximum(m0+r, 0.))*np.sqrt(np.maximum(m2+r, 0.))))


def _trace(x):
    # Последнее значение — след данной фазы, сложенный в порядке координат.
    return np.column_stack((x, np.add.accumulate(x, axis=1)[:, -1]))


def _interval(lo, hi, label):
    """В фазе экстремума любой диагонали остальные тоже лежат в своих границах."""
    _require(np.all(lo <= hi), "cell support reversed "+label)
    a, b = lo[:, :-1], hi[:, :-1]
    d = (b-a).max(axis=1)
    total = np.maximum(abs(a), abs(b)).sum(axis=1)
    tol = (8+4*a.shape[1])*_EPS*total
    left, right = a.sum(axis=1), b.sum(axis=1)
    _require(np.all((left-tol <= lo[:, -1]) & (lo[:, -1] <= right-d+tol)
                    & (left+d-tol <= hi[:, -1]) & (hi[:, -1] <= right+tol)),
             "cell support simultaneous trace "+label)


def _fits(x, a, b, tol, label):
    _require(np.all((a-tol <= x) & (x <= b+tol)), "cell support "+label)


def _observed(peaks, name, start, k, x, lo, hi):
    """Максимальное знаковое отклонение с исходными границами без нормировки."""
    excess = np.maximum(x-hi, lo-x)
    i = int(excess.argmax())
    value = float(excess.flat[i])
    if name in peaks and value <= peaks[name]["value"]:
        return
    e, z = divmod(i, x.shape[1])
    actual = float(x.flat[i])
    side = "above" if actual > hi.flat[i] else "below" if actual < lo.flat[i] else "none"
    peaks[name] = {"e": start+e+1, "k": k+1, "component": (z+1) % x.shape[1],
                   "value": value, "side": side, "actual": actual,
                   "minimum": float(lo.flat[i]), "maximum": float(hi.flat[i])}


def _real_moments(nodes, weights, centre, mean, m1, m2, lo, hi):
    """Независимые необходимые условия на сохранённые вещественные интегралы.

    Из суммы исключаем известный отклик при φ=0, если он входит в high.
    Для M₀ каждый экстремум достигнут хотя бы с весом самого лёгкого узла.
    Для M₁ разделяем отрицательные и положительные коэффициенты.
    """
    t, w = 2*np.asarray(nodes), np.asarray(weights)
    size = np.maximum(abs(lo), abs(hi))
    tol = (8+4*(len(t)+mean.shape[1]))*_EPS*size
    if 0. in nodes:
        _fits(centre, lo, hi, 0., "centre outside high")
    tail = w[t != 0.]
    rest = mean-math.fsum(w[t == 0.])*centre
    c0, c1, c2 = math.fsum(tail), math.fsum(w*t), math.fsum(w*t*t)
    reserve = min(tail)*(hi-lo)
    lower = c0*lo+np.where((0. in nodes) & (centre == hi), 0., reserve)
    upper = c0*hi-np.where((0. in nodes) & (centre == lo), 0., reserve)
    _fits(rest, lower, upper, tol, "weighted mass or missing extremum")
    for label, p, x in (("M1", t, m1), ("M2", t*t, m2),
                        ("M0-M2", 1.-t*t, mean-m2), ("M0+M1", 1.+t, mean+m1), ("M0-M1", 1.-t, mean-m1)):
        coeff = w*p
        contribution = math.fsum(coeff[t == 0.])*centre
        tail = coeff[t != 0.]
        plus, minus = math.fsum(tail[tail > 0.]), math.fsum(tail[tail < 0.])
        _fits(x-contribution, plus*lo+minus*hi, plus*hi+minus*lo, 2*tol, "weighted "+label)
    # У двух неотрицательных мер w·(A−lo) и w·(hi−A) после исключения
    # центра должны согласовываться все три момента одной и той же ячейки.
    for sign, bound in ((1., lo), (-1., hi)):
        r0, r1, r2 = sign*(rest-c0*bound), sign*(m1-c1*bound), sign*(m2-c2*bound)
        limit = np.sqrt(np.maximum(r0+4*tol, 0.))*np.sqrt(np.maximum(r2+4*tol, 0.))
        _require(np.all(abs(r1) <= limit), "cell support joint weighted moments")


def _rules(info):
    p = info["refinement"]["decision"] if "refinement" in info else info["panels"]
    rules = panel_rules(p["bounds"], p["orders"], info["level"])
    nodes, weights = info["nodes"], info["weights"]
    _require(len(nodes) == len(weights) == len(rules.high) and all(type(x) is float for x in nodes+weights),
             "cell support high rule")
    check_panel_measure(p, rules.high, nodes, weights)
    # Для high есть точные записанные фазы. Нулевая фаза входит в
    # объединение ровно один раз. Вспомогательные узлы Гаусса восстанавливаем
    # независимо, с погрешностью отображения в пределах конкретной панели.
    delta = dict.fromkeys([-.5, *nodes, 0., .5], 0.)
    widths = np.repeat(np.diff(p["bounds"]), np.add(p["orders"], 1))
    for (x, _), width in zip(rules.shifted, widths, strict=True):
        if x != 0.:
            _require(x not in delta, "cell support colliding phases")
            delta[x] = 16*_EPS*width+2*math.ulp(x)
    grid = np.array(sorted(delta))
    _require(len(grid)-2 == rules.distinct == p["distinct"], "cell support union length")
    primary = np.array([-.5, *nodes, .5])
    return ((primary, np.zeros_like(primary), weights),
            (grid, np.array([delta[x] for x in grid]), [1./rules.distinct]*rules.distinct))


def _same_number(a, b):
    return type(a) is float and math.isfinite(a) and math.isclose(a, b, rel_tol=16*_EPS)


def _peak(claim, expected, label):
    _require(claim.keys() == expected.keys() and all(
        _same_number(claim[k], v) if type(v) is float else type(claim[k]) is type(v) and claim[k] == v
        for k, v in expected.items()), "cell support signed "+label)


def _gap(h, d, grid, radius):
    """Ближайшие фазы по обе стороны среднего t с включением граней."""
    m0, m1, m2 = h
    # Ограничиваем числитель до деления даже для невалидного малого M₀.
    limit = np.maximum(m0, 0.)
    mean = np.divide(np.clip(m1, -limit, limit), m0, out=np.zeros_like(m0), where=m0 > 0.)
    j = np.maximum(1, np.searchsorted(grid, .5*mean, side="left"))
    left, right = grid[j-1], grid[j]
    a, b = 2*left, 2*right
    value = (a+b)*m1-m2-a*b*m0
    uncertainty = d[2]+abs(a+b)*d[1]+abs(a*b)*d[0]+4*_tol(np.max(abs(h), axis=0))
    length = right-left
    margin = value-uncertainty
    # Знак не округляем до положительного, если он зависит от последних
    # разрядов восстановленных границ. Учитываем изменения S и его ошибки.
    da, db = 2*radius[j-1], 2*radius[j]
    r = .5*(da+db)
    error = (da*(abs(m1-b*m0)+d[1]+abs(b)*d[0]) + db*(abs(m1-a*m0)+d[1]+abs(a)*d[0])
             + da*db*(abs(m0)+d[0]))
    error += np.where(r > 0., 8*_EPS*(abs(m2)+abs(m1)+abs(a*b*m0)+uncertainty), 0.)
    fields = {"value": value, "uncertainty": uncertainty, "left": left, "right": right}
    return fields, length, margin, r, error


class _Report:
    """Ограниченная память. Храним только счётчики и две худшие тройки."""

    def __init__(self, plan, claim, shape):
        self.grid, self.radius, weights = plan
        self.claim = claim
        self.nz, ne, nk = shape
        self.counts = dict.fromkeys(_COUNTS, 0)
        self.definite = self.possible = 0
        self.can_overtake = False
        self.worst = {}
        self.requested = None
        self.total = (self.nz+1)*ne*nk
        total = 0.
        for w in sorted(weights):
            total += w
        self.drift = abs(total-1.)
        _require(self.drift < 2.e-13 and claim["coverage_verified"] is False
                 and type(claim["nodes"]) is int and claim["nodes"] == len(self.grid)-2
                 and type(claim["components"]) is int and claim["components"] == self.total,
                 "cell support dimensions")
        # У худшего зазора в журнале сохранены обе фактические границы.
        # Сверяем привязку к узлам, затем используем их точные значения для
        # проверки знака и нижней оценки даже на очень узких панелях.
        gap = claim["gap"]
        left, right = gap["left"], gap["right"]
        i = int(np.argmin(abs(self.grid-left)))
        _require(i+1 < len(self.grid) and abs(self.grid[i]-left) <= self.radius[i]
                 and abs(self.grid[i+1]-right) <= self.radius[i+1], "cell support gap endpoints")
        self.grid[i:i+2] = left, right
        _require(np.all(np.diff(self.grid) > 0.), "cell support gap order")

    def _record(self, label, start, k, lower, flag, fields, above=None):
        def point(i):
            e, z = divmod(i, self.nz+1)
            out = {"e": start+e+1, "k": k+1, "component": (z+1) % (self.nz+1),
                   "flag": bool(flag.flat[i]), "lower": float(lower.flat[i])}
            out.update({key: float(x.flat[i]) for key, x in fields.items()})
            if above is not None:
                out["side"] = ("above" if above.flat[i] else "below") if out["flag"] else "none"
            return out

        i = int(lower.argmax())
        if label not in self.worst or lower.flat[i] > self.worst[label]["lower"]:
            self.worst[label] = point(i)
        if label == "gap":
            claim = self.claim["gap"]
            e, c = claim["e"]-1-start, claim["component"]
            if claim["k"] == k+1 and 0 <= e < lower.shape[0] and 0 <= c <= self.nz:
                self.requested = point(e*(self.nz+1)+(c-1) % (self.nz+1))

    def _ranking(self, start, k, fields, valid, length, margin, r, err, lower):
        # Для записанной пары известны точные границы. В частности, равенство
        # в одном зазоре нельзя оправдать округлением соседней панели Гаусса.
        peak = self.claim["gap"]
        known = (r == 0.) | ((fields["left"] == peak["left"]) & (fields["right"] == peak["right"]))
        a = np.where(valid, np.maximum(margin-err, 0.), 0.)
        b = np.where(valid, np.maximum(margin+err, 0.), 0.)
        floor = np.where(known, lower, a/(length+r)**2)
        ceiling = np.divide(b, np.maximum(length-r, 0.)**2, out=np.full_like(b, np.inf), where=length > r)
        ceiling = np.where(known, lower, np.where(b > 0., ceiling, 0.))

        def precedes(bound):
            i = int(bound.argmax())
            e, z = divmod(i, self.nz+1)
            first = (k+1, start+e+1, z+1)
            location = (peak["k"], peak["e"], peak["component"] or self.nz+1)
            return bound.flat[i] > peak["lower"] or (bound.flat[i] == peak["lower"] and first < location)

        _require(not precedes(floor), "cell support worst gap")
        self.can_overtake |= bool(peak["flag"] and precedes(ceiling))

    def add(self, start, k, invalid_low, invalid_high, h, d, lo, hi):
        invalid_values = lo < -_tol(lo)
        valid = ~(invalid_low | invalid_high | invalid_values)
        fields, length, margin, r, err = _gap(h, d, self.grid, self.radius)
        flag = valid & (margin > 0.) & (length**2 > 0.)
        lower = np.divide(margin, length**2, out=np.zeros_like(margin), where=flag)
        _require(np.isfinite(lower).all(), "cell support gap overflow")
        self._record("gap", start, k, lower, flag, fields)
        sure = valid & (margin > err) & (length > r)
        self.definite += int(sure.sum())
        self.possible += int((valid & (margin+err > 0.)).sum())
        self._ranking(start, k, fields, valid, length, margin, r, err, lower)

        m0 = h[0]
        above = m0-hi >= lo-m0
        value = np.maximum(m0-hi, lo-m0)
        extreme = abs(np.where(above, hi, lo))
        uncertainty = d[0]+_tol(np.maximum(abs(m0), extreme))+self.drift*extreme
        unreachable = valid & (value > uncertainty)
        fields = {"value": value, "uncertainty": uncertainty, "minimum": lo, "maximum": hi}
        self._record("mass", start, k, np.where(unreachable, value-uncertainty, 0.), unreachable, fields, above)
        for key, mask in zip(_COUNTS, (invalid_low, invalid_high, invalid_values, flag, unreachable), strict=True):
            self.counts[key] += int(mask.sum())

    def finish(self):
        c = self.claim
        _require(c.keys() == set(_COUNTS) | {"nodes", "components", "gap", "mass", "coverage_verified"}
                 and all(type(c[k]) is int and (self.definite <= c[k] <= self.possible if k == "gaps"
                         else c[k] == n) for k, n in self.counts.items()), "cell support count")
        _peak(c["mass"], self.worst["mass"], "mass")
        g = self.requested
        _require(g is not None and g["flag"] == (c["gaps"] > 0)
                 and (g["flag"] or (g["e"], g["k"], g["component"]) == (1, 1, 1)),
                 "cell support gap position")
        _peak(c["gap"], g, "gap")
        _require(self.can_overtake or c["gaps"] == 0 or self.worst["gap"] == g, "cell support worst gap")
        report = dict(self.counts, nodes=len(self.grid)-2, components=self.total, coverage_verified=False,
                      gaps=self.definite, possible_gaps=self.possible, uncertain_peak=self.can_overtake,
                      gap=g, mass=self.worst["mass"])
        return report


def _measure(t, files, low, high, moments, direct, arrays, info):
    values = {"low": low, "high": high, "L": files["L"], "P": files["P"],
              "centre_L": direct["L"], "centre_P": direct["P"]}
    for key in ("low_m", "high_m", "real_L", "real_P"):
        for j in ("1", "2"):
            values[key+j] = moments[key+j]
    expected, step = _inputs(t, values)
    scale = info["guard"]["scale"]
    nz, _, ne, nk = high.shape
    _require(type(scale) is float and scale > 0. and math.isclose(scale, expected, rel_tol=64*nz*_EPS),
             "cell support scale")
    _require(arrays.keys() == EXTREMA and all(isinstance(a, np.ndarray) and a.dtype == np.float64 and
             a.shape == (nz+1, ne, nk) for a in arrays.values()), "cell support arrays")
    names = ("high", "combined")
    support = info["support"]
    _require(support.keys() == set(names), "cell support rules")
    reports = [_Report(plan, support[key], (nz, ne, nk)) for key, plan in zip(names, _rules(info), strict=True)]
    width = max(1, _ELEMENTS//(nz+1))
    weight = step/(2*math.pi)
    observed = {}
    for k in range(nk):
        for start in range(0, ne, width):
            block = slice(start, min(start+width, ne))

            def diagonal(name, block=block, k=k):
                x = values[name][:, :, block, k].diagonal(axis1=0, axis2=1)
                _require(np.isfinite(x).all() and np.all(abs(x.imag) <= _tol(x.real)),
                         "cell support nonreal diagonal "+name)
                return x.real

            def mass(prefix, order=""):
                return _trace((diagonal(prefix+"L"+order)+diagonal(prefix+"P"+order))*(1. if order else weight))

            def arc(prefix):
                return np.stack([_trace(diagonal(prefix+s)) for s in ("", "_m1", "_m2")])/scale

            x = {name: a[:, block, k].T for name, a in arrays.items()}
            _require(all(np.isfinite(a).all() for a in x.values()), "cell support nonfinite extrema")
            a, b, u, v = (x[key] for key in ("high_min", "high_max", "union_min", "union_max"))
            _interval(a, b, "high")
            _interval(u, v, "union")
            _require(np.all((u <= a) & (b <= v)), "cell support nonnested extrema")
            centre, mean = mass("centre_"), mass("")
            _fits(centre, u, v, 0., "centre outside union")
            _real_moments(info["nodes"], info["weights"], centre, mean, mass("real_", "1"),
                          mass("real_", "2"), a, b)
            _observed(observed, "centre", start, k, centre, u, v)
            _observed(observed, "mean", start, k, mean, a, b)
            l, h = arc("low"), arc("high")
            il, ih, difference = _invalid(l), _invalid(h), abs(l-h)
            for report, lo, hi in ((reports[0], a, b), (reports[1], u, v)):
                report.add(start, k, il, ih, h, difference, lo/scale, hi/scale)

    result = {key: report.finish() for key, report in zip(names, reports, strict=True)}
    reasons = [reason for reason, active in (
        ("shifted_threshold", reports[1].possible != reports[1].definite),
        ("shifted_peak", result["combined"]["uncertain_peak"])) if active]
    return dict(result, observed=observed, verification=not reasons, rounding=reasons, coverage_verified=False,
                unverified=["individual_phase_responses", "extrema_from_all_phases"])


def verify_cell_envelope(t, files, low, high, moments, direct, arrays, info):
    """Пересчитать оба сигнала по всем (z,e,k), включая след при z=0.

    Проверяем записанные границы по центру, действительной взвешенной
    массе и её моментам. Полные отклики отдельных фаз не сохранялись,
    поэтому независимо воспроизвести сами экстремумы нельзя. Для
    объединения gaps и possible_gaps ограничивают число срабатываний
    с учётом округления восстановленных узлов сдвинутого правила.

    В observed.centre сравниваются прямой центр и границы объединения,
    в observed.mean — среднее основной меры и её собственные границы.
    Все четыре значения actual, minimum, maximum, value здесь в единицах
    ΔE·(L+P)/(2π) без деления на норму проектора. Выбирается максимум
    value = max(actual−maximum, minimum−actual) по координатам и следу.
    Отрицательное значение означает запас до ближайшей границы, ноль
    означает касание, положительное показывает выход выше (above) или
    ниже (below) интервала. Для среднего сохраняется и выход в пределах
    погрешности суммирования. Больший выход вызывает ValueError.
    """
    try:
        with np.errstate(divide="raise", over="raise", invalid="raise", under="ignore"):
            return _measure(t, files, low, high, moments, direct, arrays, info)
    except (KeyError, AttributeError, IndexError, TypeError, ArithmeticError, np.linalg.LinAlgError) as exc:
        raise ValueError(f"invalid modular cell support {exc}") from exc
