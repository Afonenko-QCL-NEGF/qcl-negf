"""Предел веса по остаточной мере и пропуск в первоначальном правиле high."""
from __future__ import annotations

import math
from itertools import pairwise

import numpy as np

from .equilibrium import _EPS, _require
from .modular_cell_envelope import _gap, _invalid, _tol, _trace
from .modular_cell_mass import _inputs
from .modular_cell_panels import PanelRules

_ELEMENTS = 2**14
_LOCATION = {"e", "k", "component"}


def _plan(rules):
    """Восстановить ширины панелей из сумм весов между разрывами low_index."""
    _require(isinstance(rules, PanelRules), "cell limits panel rules")
    for rule in (rules.low, rules.high):
        _require(len(rule) > 0 and all(type(x) in (float, np.float64) and type(w) in (float, np.float64)
                 and -.5 < x < .5 and w > 0. for x, w in rule)
                 and all(a[0] < b[0] for a, b in pairwise(rule))
                 and abs(math.fsum(w for _, w in rule)-1.) < 2.e-13, "cell limits positive measure")
    idx = rules.low_index
    _require(len(idx) == len(rules.low) and all(type(i) is int and 0 <= i < len(rules.high) and
             rules.high[i][0] == rules.low[j][0] for j, i in enumerate(idx)), "cell limits pilot nesting")
    starts = [0, *(i+2 for i, j in pairwise(idx) if j-i == 3), len(rules.high)]
    spans = list(pairwise(starts))
    _require(all((b-a) % 4 == 3 and b > a for a, b in spans)
             and sum(b-a+1 for a, b in spans) <= 256
             and tuple(i for a, b in spans for i in range(a+1, b, 2)) == idx, "cell limits panel indices")
    grid = np.array([-.5, *(x for x, _ in rules.high), .5], dtype=float)
    radius = np.zeros_like(grid)
    for a, b in spans:
        width = math.fsum(w for _, w in rules.high[a:b])
        pilot = math.fsum(w for (_, w), q in zip(rules.low, idx, strict=True) if a <= q < b)
        _require(math.isclose(width, pilot, rel_tol=64*_EPS*(b-a+1)), "cell limits panel width")
        for i in range(a, b):
            # В середине панели обе реализации используют (left+right)/2.
            if i != (a+b)//2 and grid[i+1] != 0.:
                radius[i+1] = 8*_EPS*width+2*math.ulp(grid[i+1])
    return grid, radius


def _location(i, nz, ne):
    cell, z = divmod(i, nz+1)
    k, e = divmod(cell, ne)
    return {"k": k+1, "e": e+1, "component": (z+1) % (nz+1)}


def _index(row, nz, ne, nk):
    e, k, z = row["e"], row["k"], row["component"]
    _require(all(type(i) is int for i in (e, k, z)) and 1 <= e <= ne and 1 <= k <= nk and 0 <= z <= nz,
             "cell limits witness location")
    return ((k-1)*ne+e-1)*(nz+1)+(z-1) % (nz+1)


def _summary(saved, grid, radius, count, shape):
    def fields(row, numbers, other):
        _require(type(row) is dict and row.keys() == _LOCATION | numbers | other
                 and all(type(row[k]) is float and math.isfinite(row[k]) for k in numbers),
                 "cell limits witness fields")
        _index(row, *shape)

    _require(type(saved) is dict and saved.keys() == {"limits", "gap", "invalid"}
             and type(saved["invalid"]) is int and saved["invalid"] >= 0
             and type(saved["limits"]) is list and len(saved["limits"]) == count, "cell limits summary")
    for row in saved["limits"]:
        fields(row, {"cap", "value"}, set())
        _require(0. < row["cap"] <= 1., "cell limits cap")
    gap = saved["gap"]
    fields(gap, {"left", "right", "phase", "lower"}, {"flag"})
    a, b = gap["left"], gap["right"]
    i = int(abs(grid-a).argmin())
    _require(gap["flag"] is (gap["lower"] > 0.) and gap["lower"] >= 0. and a <= gap["phase"] <= b
             and i+1 < len(grid) and abs(grid[i]-a) <= radius[i] and abs(grid[i+1]-b) <= radius[i+1],
             "cell limits high gap")
    # Фактические границы этого зазора известны. Для сравнения с другими
    # ячейками используем их записанные значения, проверенные по геометрии.
    grid[i:i+2] = a, b
    radius[i:i+2] = 0.
    _require(np.all(np.diff(grid) > 0.), "cell limits open high rule")


def _arcs(data, block, k, scale):
    def moment(name):
        v = data[name][:, :, block, k].diagonal(axis1=0, axis2=1)
        _require(np.isfinite(v).all() and np.all(abs(v.imag) <= _tol(v.real)), "cell limits real arc")
        return _trace(v.real)

    return tuple(np.stack([moment(name+suffix) for suffix in ("", "_m1", "_m2")])/scale
                 for name in ("low", "high"))


def _centre(data, block, k, step):
    a, b = (data[key][:, :, block, k].diagonal(axis1=0, axis2=1) for key in ("L", "P"))
    _require(all(np.isfinite(x).all() and np.all(abs(x.imag) <= _tol(x.real)) for x in (a, b)),
             "cell limits real centre")
    return _trace((step/(2*math.pi))*(a.real+b.real))


def _schur(h, d):
    """Верхняя матрица Ханкеля и запас для интеграла 1−t²."""
    tau = 4*_tol(np.max(abs(h), axis=0))
    delta = np.maximum(d[0]+d[1], d[1]+d[2])+tau
    x = h[0]+delta
    r = np.divide(h[1], x, out=np.zeros_like(x), where=x > 0.)
    complement = h[2]+delta-r*h[1]
    beta = h[0]-h[2]+(d[0]+d[2])+tau
    return x, r, complement, beta


def _cap(params, valid, f, t, radius):
    """Верхняя граница w из H−wF·qqᵀ ⪰ 0 и второго неравенства."""
    x, r, complement, beta = params
    eligible = valid & (f > _tol(f)) & (x > 0.) & (complement > 0.) & (beta > 0.)

    def limit(distance, magnitude):
        with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
            hankel = x/(1.+x*(distance**2/complement))/f
            edge = (beta/(1.-magnitude*magnitude))/f
            cap = np.minimum(1., np.minimum(hankel, edge))
        return np.where(eligible & (cap > 0.), cap, 1.)

    cap = limit(abs(t-r), abs(t))
    if radius == 0.:
        return cap, cap, cap
    # Огибаем обе функции на интервале допустимого сдвига фазы.
    # Максимум первого ограничения находится при t=r, второго при |t|=1.
    edge = math.nextafter(1., 0.)
    a, b = max(-edge, t-radius), min(edge, t+radius)
    far = np.maximum(abs(a-r), abs(b-r))
    near = np.maximum(0., np.maximum(a-r, r-b))
    floor = limit(far, max(0., a, -b))
    ceiling = limit(near, max(abs(a), abs(b)))
    return cap, np.minimum(cap, floor), np.maximum(cap, ceiling)


def _minimum(best, score, lower, upper, start, claim, shape, rounding, key):
    """Учитывать порядок k,e,z в точных ничьих и отделять неопределённые."""
    i = int(score.argmin())
    if claim is not None:
        position = _index(claim, *shape)-start
        target = claim["cap"] if key == "cap" else -claim["lower"]
        if 0 <= position < score.size:
            _require(lower.flat[position] <= target <= upper.flat[position], "cell limits "+key+" at witness")

        def precedes(bound):
            j = int(bound.argmin())
            return bound.flat[j] < target or (bound.flat[j] == target and j < position)

        _require(not precedes(upper), "cell limits stronger "+key)
        if precedes(lower):
            rounding.add(key)
    if best is None or score.flat[i] < best:
        return i
    return None


def _gap_block(h, d, valid, grid, radius, best, start, shape, claim, rounding):
    fields, length, margin, r, err = _gap(h, d, grid, radius)
    lower = np.where(valid, np.maximum(margin, 0.)/length**2, 0.)
    floor = np.where(valid, np.maximum(margin-err, 0.)/(length+r)**2, 0.)
    possible = np.where(valid, np.maximum(margin+err, 0.), 0.)
    ceiling = np.divide(possible, (length-r)**2, out=np.full_like(possible, np.inf), where=length > r)
    ceiling = np.where(possible > 0., ceiling, 0.)
    current = None if best is None else -best["lower"]
    i = _minimum(current, -lower, -ceiling, -floor, start, claim, shape, rounding, "gap")

    def witness(j):
        a, b = float(fields["left"].flat[j]), float(fields["right"].flat[j])
        m0, m1 = float(h[0].flat[j]), float(h[1].flat[j])
        phase = min(b, max(a, .5*(m1/m0) if m0 > 0. else 0.))
        v = float(lower.flat[j])
        return dict(_location(start+j, *shape[:2]), flag=v > 0., left=a, right=b, phase=phase, lower=v)

    if claim is not None:
        j = _index(claim, *shape)-start
        if 0 <= j < lower.size:
            _require(claim == witness(j), "cell limits signed gap")
    return best if i is None else witness(i)


def _sweep(t, low, high, moments, direct, values, rules, scale, saved):
    grid, radius = _plan(rules)
    centre = any(x == 0. for x, _ in rules.low)
    data = {"low": low, "high": high}
    for key in ("low_m1", "high_m1", "low_m2", "high_m2"):
        data[key] = moments[key]
    if centre:
        data.update(L=direct["L"], P=direct["P"])
    expected, step = _inputs(t, data)
    nz, _, ne, nk = high.shape
    shape = nz, ne, nk
    count = len(rules.low)
    _require(type(scale) in (int, float, np.float64) and scale > 0. and math.isclose(scale, expected, rel_tol=64*nz*_EPS)
             and isinstance(values, np.ndarray) and values.dtype == np.float64 and values.shape == (nz+1, ne, nk, count),
             "cell limits scale or pilot shape")
    claims, gap_claim, signatures = [None]*count, None, []
    if saved is not None:
        _summary(saved, grid, radius, count, shape)
        claims, gap_claim = saved["limits"], saved["gap"]
        for row in claims:
            # Одинаковые скалярные функции на разных тройках дают точную
            # ничью при любой фазе. Проверяем приоритет первой тройки.
            e, k, z = row["e"]-1, row["k"]-1, row["component"]-1
            l, h = _arcs(data, slice(e, e+1), k, scale)
            smallest = float(values[z, e, k].min())/scale
            bad = _invalid(l)[0, z] or _invalid(h)[0, z] or smallest < -_tol(smallest)
            signatures.append(None if bad else tuple(x[0, z] for x in _schur(h, abs(l-h))))
    limits = [None]*count
    gap, invalid, rounding = None, 0, set()
    width = max(1, _ELEMENTS//(nz+1))
    for k in range(nk):
        for e in range(0, ne, width):
            block = slice(e, min(ne, e+width))
            start = (k*ne+e)*(nz+1)
            l, h = _arcs(data, block, k, scale)
            d = abs(l-h)
            least = values[:, block, k, :].min(axis=2).T/scale
            bad = _invalid(l) | _invalid(h) | (least < -_tol(least))
            invalid += int(bad.sum())
            valid = ~bad
            gap = _gap_block(h, d, valid, grid, radius, gap, start, shape, gap_claim, rounding)
            params = _schur(h, d)
            for j, q in enumerate(rules.low_index):
                raw = values[:, block, k, j].T
                trace = np.add.accumulate(raw[:, :-1], axis=1)[:, -1]
                _require(np.isfinite(raw).all() and np.all(abs(trace-raw[:, -1])
                         <= _tol(np.maximum(abs(trace), abs(raw[:, -1])))), "cell limits pilot trace")
                if rules.low[j][0] == 0.:
                    _require(np.array_equal(raw, _centre(data, block, k, step)), "cell limits pilot centre")
                f = raw/scale
                cap, a, b = _cap(params, valid, f, 2*grid[q+1], 2*radius[q+1])
                claim = claims[j]
                if claim is not None:
                    i = _index(claim, *shape)-start
                    if 0 <= i < f.size:
                        _require(f.flat[i] == claim["value"] and a.flat[i] <= claim["cap"] <= b.flat[i],
                                 "cell limits cap or pilot value")
                    if signatures[j] is not None:
                        same = valid & (f == claim["value"])
                        for x, v in zip(params, signatures[j], strict=True):
                            same &= x == v
                        a = np.where(same, claim["cap"], a)
                        b = np.where(same, claim["cap"], b)
                previous = limits[j]
                i = _minimum(None if previous is None else previous["cap"], cap, a, b, start, claim,
                             shape, rounding, "cap")
                if i is not None:
                    limits[j] = dict(_location(start+i, nz, ne), cap=float(cap.flat[i]), value=float(f.flat[i]))
    if saved is not None:
        _require(saved["invalid"] == invalid, "cell limits invalid count")
        if any(_index(row, *shape) != _index(signed, *shape)
               for row, signed in zip(limits, claims, strict=True)):
            rounding.add("cap")
        if _index(gap, *shape) != _index(gap_claim, *shape) or gap["flag"] != gap_claim["flag"]:
            rounding.add("gap")
    return {"limits": limits, "gap": gap, "invalid": invalid}, sorted(rounding)


def cell_limits(t, low, high, moments, direct, values, rules, *, scale):
    """Пересчитать пределы весов low₀ и пропуск между узлами high₀.

    low, high — контурные M₀, остальные моменты в словаре moments.
    values[z,e,k,j] — невзвешенное ΔE(L+P)/(2π) на узле rules.low[j],
    последняя координата — след до деления на scale. При наличии нуля
    в low₀ обязательны прямые L,P в direct. Индексы результата с единицы,
    component=0 для следа. cap=1 означает отсутствие ограничения.
    Фазы заданы в долях шага, моменты по t=2φ. На каждом узле
    предел cap сравнивается с весом обеих мер. Тройки с недопустимой
    дугой или отрицательной пробой не участвуют в поиске экстремумов.
    При invalid>0 автоматический повторный выбор опоры исключён.
    """
    try:
        with np.errstate(over="raise", divide="raise", invalid="raise", under="ignore"):
            return _sweep(t, low, high, moments, direct, values, rules, scale, None)[0]
    except (KeyError, AttributeError, IndexError, TypeError, ArithmeticError, np.linalg.LinAlgError) as exc:
        raise ValueError(f"invalid modular cell limits {exc}") from exc


def verify_cell_limits(t, low, high, moments, direct, values, rules, summary, *, scale):
    """Сверить записанные limits, gap, invalid с двумя дугами и всем пилотом.

    При расхождении, допускаемом округлением восстановленных фаз, но
    меняющем выбор худшей тройки, verification=False. Достижимость
    всех моментов одновременно и полнота опоры здесь не доказываются.
    """
    try:
        _require(type(summary) is dict, "cell limits summary")
        with np.errstate(over="raise", divide="raise", invalid="raise", under="ignore"):
            result, rounding = _sweep(t, low, high, moments, direct, values, rules, scale, summary)
        return dict(result, verification=not rounding, rounding=rounding, coverage_verified=False)
    except (KeyError, AttributeError, IndexError, TypeError, ArithmeticError, np.linalg.LinAlgError) as exc:
        raise ValueError(f"invalid modular cell limits {exc}") from exc
