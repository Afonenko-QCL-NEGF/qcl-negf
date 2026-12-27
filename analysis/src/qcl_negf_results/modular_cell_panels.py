"""Одна положительная фазовая мера на заданных панелях для всех E и k."""
from bisect import bisect_left
from collections import defaultdict
from functools import lru_cache
import math
from typing import NamedTuple

import numpy as np

from .equilibrium import _EPS, _require

_MIN_WIDTH = 2.**-38
DEFAULT_CANDIDATE_LIMIT = 4096


class PanelRules(NamedTuple):
    low: tuple
    high: tuple
    shifted: tuple
    low_index: tuple
    distinct: int
    max_real: int


def _budget(level):
    _require(type(level) is int and 5 <= level <= 8, "modular cell panel level")
    return 1 << level


def panel_gap(nodes, phase):
    """На узле берём больший из двух смежных промежутков."""
    j = bisect_left(nodes, phase)
    left = nodes[j-1] if j else -.5
    if j == len(nodes):
        return .5-left
    if nodes[j] != phase:
        return nodes[j]-left
    right = nodes[j+1] if j+1 < len(nodes) else .5
    return max(phase-left, right-phase)


def panel_layout(points, level):
    """Выделить границы и внутренние линии. Индексы массива points начинаются с нуля."""
    budget = _budget(level)
    edge = 4*max(1, budget//64)
    focus = 4*min(6, max(2, budget//32))
    background = 4 if budget == 32 else 8
    capacity = (budget-2*edge-background)//(focus+background)

    def radius(i):
        x = points[i]["phase"]
        return min(min(4., focus/4)*points[i]["spread"], .25*(focus/budget)*math.sqrt((.5-x)*(.5+x)))

    chosen, omitted = [], []
    gaps = [.25*(edge/budget)**2]*2
    edges = [None, None]
    priority = sorted(range(len(points)), key=lambda i: (-points[i]["score"], points[i]["phase"], points[i]["spread"]))
    for i in priority:
        x = points[i]["phase"]
        d = .5-abs(x)
        if d <= max(6*_MIN_WIDTH, radius(i)):
            side = int(x >= 0.)
            width = max(_MIN_WIDTH, d+4*points[i]["spread"])
            if edges[side] is None or width < gaps[side]:
                edges[side] = i
                gaps[side] = min(gaps[side], width)
        elif not any(abs(points[j]["phase"]-x) <= 6*_MIN_WIDTH for j in chosen):
            (chosen if len(chosen) < capacity else omitted).append(i)
    chosen.sort(key=lambda i: points[i]["phase"])
    centres = [-.5]+[points[i]["phase"] for i in chosen]+[.5]
    bounds, orders = [-.5], [edge-1]
    for j, i in enumerate(chosen, 1):
        x = centres[j]
        r = max(_MIN_WIDTH, min(radius(i), min(x-centres[j-1], centres[j+1]-x)/3))
        bounds.extend((x-r, x+r))
        orders.extend((background-1, focus-1))
    bounds.append(.5)
    bounds.insert(1, -.5+min(gaps[0], (bounds[1]+.5)/2))
    bounds.insert(-1, .5-min(gaps[1], (.5-bounds[-2])/2))
    orders.extend((background-1, edge-1))
    # Оставшиеся четвёрки отдаем наибольшему шагу на фоне.
    for _ in range((budget-sum(orders)-len(orders))//4):
        index = max(range(1, len(orders)-1, 2), key=lambda i: (bounds[i+1]-bounds[i])/(orders[i]+1))
        orders[index] += 4
    chosen.extend(i for i in edges if i is not None)
    chosen.sort(key=lambda i: points[i]["phase"])
    return bounds, orders, chosen, omitted


@lru_cache(maxsize=128)
def open_fejer(n):
    """Углы приводятся к первому квадранту. n не обязан быть степенью двух."""
    def sine(j):
        r = j % n
        return (-1 if (j//n) % 2 else 1)*math.sin(math.pi*min(r, n-r)/n)

    return tuple((.5*sine(j-n//2), (2./n)*sine(j)*math.fsum(sine(j*k)/k for k in range(1, n, 2)))
                 for j in range(1, n))


@lru_cache(maxsize=64)
def _split_gauss(n):
    """Два независимых правила Лежандра на отрезках длины 7/16 и 9/16."""
    x, w = np.polynomial.legendre.leggauss(n//2)
    return tuple((float(centre+scale*v), float(scale*y)) for scale, centre in ((7/32, -9/32), (9/32, 7/32))
                 for v, y in zip(x, w, strict=True))


def _map(rule, a, b):
    width = b-a
    for x, w in rule:
        if x < 0:
            node = math.fma(width, .5+x, a)
        elif x > 0:
            node = math.fma(-width, .5-x, b)
        else:
            node = (a+b)/2
        _require(a < node < b, "modular cell panel open support")
        yield (node, width*w)


def panel_rules(bounds, orders, level):
    """Восстановить обе вложенные меры и отдельный контроль со стыком на 7/16."""
    budget = _budget(level)
    _require(type(bounds) is list and type(orders) is list and 1 <= len(orders) <= budget//4
             and len(bounds) == len(orders)+1 and all(type(o) is int and o >= 3 and o % 4 == 3 for o in orders)
             and sum(orders)+len(orders) <= budget and all(type(x) is float and math.isfinite(x) for x in bounds)
             and bounds[0] == -.5 and bounds[-1] == .5 and all(x < y for x, y in zip(bounds[:-1], bounds[1:], strict=True)),
             "modular cell panel bounds or orders")
    return _rules(tuple(bounds), tuple(orders))


@lru_cache(maxsize=64)
def _rules(bounds, orders):
    low, high, shifted, indices = [], [], [], []
    for a, b, order in zip(bounds[:-1], bounds[1:], orders, strict=True):
        n = order+1
        indices.extend(range(len(high)+1, len(high)+order, 2))
        low.extend(_map(open_fejer(n//2), a, b))
        high.extend(_map(open_fejer(n), a, b))
        shifted.extend(_map(_split_gauss(n), a, b))
    for rule in (low, high, shifted):
        _require(all(x[0] < y[0] for x, y in zip(rule[:-1], rule[1:], strict=True)) and all(w > 0. for _, w in rule)
                 and abs(math.fsum(w for _, w in rule)-1.) < 2.e-13, "modular cell panel positive measure")
    _require(all(low[j][0] == high[i][0] for j, i in enumerate(indices))
             and {x for x, _ in high}.isdisjoint(x for x, _ in shifted), "modular cell panel nesting")
    distinct = 1+sum(x != 0. for x, _ in high)+sum(x != 0. for x, _ in shifted)
    return PanelRules(tuple(low), tuple(high), tuple(shifted), tuple(indices),
                      distinct, distinct+sum(x != 0. for x, _ in low))


_COUNTS = {"status", "count", "retained", "dropped", "edge", "invalid", "ambiguous", "cells"}
_VALUES = {"excluded_mass", "arc_difference", "score_sum", "score_max"}


def _positive_limit(value):
    _require(type(value) is int and 0 < value < 2**63, "modular cell candidate limit")
    return value


def candidate_option(record):
    """Запрошенный предел до ограничения числом возможных отметок на сетке."""
    if "cell_candidate_limit" not in record:
        return DEFAULT_CANDIDATE_LIMIT
    _require(record.get("quadrature") == "adaptive" and record.get("cell_rule") == "resonance"
             and record.get("cell_moments") is True, "modular cell candidate limit options")
    return _positive_limit(record["cell_candidate_limit"])


def candidate_limit(t):
    """Даже явные 4096 надо отличать от отсутствия ключа при рестарте."""
    req, op, it, plan, storage = (t.get(k, {}) for k in ("request", "operator", "iteration", "plan", "storage"))
    key = "cell_candidate_limit"
    enabled = key in req
    _require(all(key not in obj for obj in (t, plan, plan.get("cell", {}), storage))
             and not any({"candidate_capacity", "candidate_bytes"}.intersection(obj)
                         for obj in (t, plan, storage, req, op, it))
             and (key in op) == (key in it) == enabled, "modular cell candidate limit markers")
    limit = candidate_option(req)
    if enabled:
        _require(candidate_option(op) == candidate_option(it) == limit,
                 "modular cell candidate limit mismatch")
    return limit


def candidate_plan(z, e, k, *, cell_candidate_limit=DEFAULT_CANDIDATE_LIMIT):
    _require(all(type(x) is int and x > 0 for x in (z, e, k)), "modular cell candidate axes")
    count = (3*z+2)*e*k
    capacity = min(_positive_limit(cell_candidate_limit), count)
    extra = 2**20+16*(64*z*z+512*z)+1024*capacity
    _require(max(count, extra, 16*z*z*e*k) < 2**63, "modular cell panel address space")
    return capacity, extra


def pilot_plan(z, e, k, level, capacity):
    """Резерв пилота на все допустимые отметки до получения фактических моментов."""
    nodes = _budget(level)//2-1
    extra = 16*(z+1)*e*k*nodes+256*capacity+2**21
    _require(extra < 2**63, "modular cell pilot address space")
    return nodes, extra


def retained_count(summary, capacity):
    """Длина действительного списка и бит отсечения в краткой записи или у пилота."""
    n, kept, dropped, status = (summary[k] for k in ("count", "retained", "dropped", "status"))
    _require(all(type(x) is int and x >= 0 for x in (n, kept, dropped, status))
             and kept == min(n, capacity) and dropped == n-kept and status < 32
             and bool(status & 8) == bool(dropped), "modular cell panel status or cardinality")
    return kept


def _rank(c):
    return (-c["score"], c["phase"], c["spread"], c["e"], c["k"], c["kind"])


def _candidate(c, axes, edge):
    _require(type(c) is dict and c.keys() == {"phase", "spread", "score", "e", "k", "kind"}
             and all(type(c[k]) is float for k in ("phase", "spread", "score"))
             and -.5 < c["phase"] < .5 and 0. < c["spread"] <= .5 and 0. < c["score"] < math.inf
             and (c["phase"] != 0. or math.copysign(1., c["phase"]) > 0.)
             and c["kind"] in ("line", "split", "edge")
             and all(type(c[k]) is int and 1 <= c[k] <= axes["n"+k] for k in ("e", "k")),
             "modular cell panel candidate")
    if c["kind"] == "edge":
        _require(abs(c["phase"]) == .5-c["spread"] and c["spread"] >= math.ulp(.5)
                 and 2*c["score"] > 1.e-3/axes["ne"],
                 "modular cell panel candidate edge")
        if edge is not None:
            height = min(.5, max(math.ulp(.5), edge["high_height"]/axes["step"]))
            _require(height == c["spread"] and 2*c["score"] <= edge["peak"]["value"],
                     "modular cell panel edge height or score")
    else:
        _require(c["spread"] >= .5*math.sqrt(128*_EPS), "modular cell panel candidate uncertainty")


def _origins(known, summary, nz, moments):
    """Одно направление даёт линию и до двух спутников, краевой риск даёт пару."""
    lines, splits, edges = defaultdict(int), defaultdict(int), defaultdict(list)
    for c in known:
        i = c["e"], c["k"]
        if c["kind"] == "edge":
            edges[i].append(c)
        elif c["kind"] == "line":
            lines[i] += 1
        else:
            splits[i] += 1
    complete = summary["count"] == len(known)
    _require(len(lines.keys() | splits.keys()) <= summary["cells"]-summary["invalid"]
             and len(splits) <= summary["ambiguous"]
             and all(v <= nz for v in lines.values())
             and all(v <= 2*(lines.get(i, 0) if complete else nz) for i, v in splits.items()),
             "modular cell panel direction counts")
    _require(len(edges) <= summary["edge"] and len({c["spread"] for pair in edges.values() for c in pair}) <= 1
             and all(len(pair) == 1 or (len(pair) == 2 and pair[0]["phase"] == -pair[1]["phase"]
                     and pair[0]["score"] == pair[1]["score"]) for pair in edges.values()),
             "modular cell panel mirrored edges")
    if moments is not None and summary["edge"]:
        peak = moments["edge"]["peak"]
        pair = edges.get((peak["e"], peak["k"]), ())
        visible = sum(map(len, edges.values())) == 2*summary["edge"] or peak["value"]/2 > summary["top"][-1]["score"]
        _require((not visible or len(pair) == 2) and all(2*c["score"] == peak["value"] for c in pair),
                 "modular cell panel edge maximum")


def _catalog(p, axes, moments, guard, cell_candidate_limit):
    s = p["summary"]
    _require(type(s) is dict and s.keys() == _COUNTS | _VALUES | {"top"}
             and all(type(s[k]) is int and s[k] >= 0 for k in _COUNTS)
             and all(type(s[k]) is float and 0. <= s[k] < math.inf for k in _VALUES),
             "modular cell panel summary")
    z, ne, nk = axes["nz"], axes["ne"], axes["nk"]
    cells = ne*nk
    capacity, _ = candidate_plan(z, ne, nk, cell_candidate_limit=cell_candidate_limit)
    n, kept, edge = s["count"], retained_count(s, capacity), s["edge"]
    top, chosen = s["top"], p["chosen"]
    status = ((s["invalid"] > 0) + 2*(s["ambiguous"] > 0) + 4*(edge > 0)
              + 8*(s["dropped"] > 0) + 16*(s["arc_difference"] > 1.e-5))
    _require(s["cells"] == cells and edge <= cells and s["invalid"]+s["ambiguous"] <= cells
             and 2*edge <= n <= 2*edge+z*(cells-s["invalid"]+2*s["ambiguous"])
             and (s["invalid"] < cells or s["excluded_mass"] == 0.)
             and s["status"] == status
             and type(top) is list and len(top) == min(8, kept)
             and type(chosen) is list and len(chosen) <= min(8, kept)
             and bool(chosen) == bool(n), "modular cell panel status or cardinality")
    if moments is not None:
        worst = max(guard["guard_error"], moments["m1"]["contour"], moments["m2"]["contour"])
        _require(s["arc_difference"] <= worst*(1+4*_EPS)
                 and worst <= ne*s["arc_difference"]*(1+4*ne*_EPS)
                 and (edge > 0) == (moments["edge"]["peak"]["value"] > 1.e-3/ne),
                 "modular cell panel moment evidence")
    for c in top+chosen:
        _candidate(c, axes, moments["edge"] if moments is not None else None)
    known = top+[c for c in chosen if c not in top]
    known.sort(key=_rank)
    _require(len(known) <= kept and known[:len(top)] == top
             and sum(c["kind"] == "edge" for c in known) <= 2*edge
             <= sum(c["kind"] == "edge" for c in known)+n-len(known)
             and s["score_max"] == (top[0]["score"] if n else 0.), "modular cell panel priority")
    score = math.fsum(c["score"] for c in known)
    upper = score+(n-len(known))*(top[-1]["score"] if n else 0.)
    _require(score <= (1+4*n*_EPS)*s["score_sum"] and s["score_sum"] <= upper*(1+4*n*_EPS),
             "modular cell panel total score")
    _origins(known, s, z, moments)
    return known


def _near_node(grid, x, ignored):
    """В отсортированной сетке только соседи x могут попасть в интервал округления."""
    i = bisect_left(grid, x)
    for indices in (range(i-1, -1, -1), range(i, len(grid))):
        for j in indices:
            if abs(x-grid[j]) > 4*_EPS:
                break
            if grid[j] not in ignored:
                return True
    return False


def _resolution(known, rules, level, bounds):
    # При совпадении с узлом последняя цифра может изменить выбор
    # промежутка. Пропуски, неоднозначные по округлению, не утверждаем.
    grids = [tuple(x for x, _ in rule) for rule in (rules.high, rules.shifted, open_fejer(1 << level))]
    midpoints = {(a+b)/2 for a, b in zip(bounds[:-1], bounds[1:], strict=True)}
    definite = possible = 0
    for c in known:
        x = c["phase"]
        high, shifted, ref = (panel_gap(v, x) for v in grids)
        error = max(max(high, shifted)-c["spread"], 2*high-ref)
        close = x != 0. and any(_near_node(grid, x, midpoints if j == 0 else ())
                                for j, grid in enumerate(grids))
        definite += int(not close and error > 16*_EPS)
        possible += int(close or error >= -16*_EPS)
    return definite, possible


def verify_panels(panels, axes, level, *, moments=None, guard=None, cell_candidate_limit=DEFAULT_CANDIDATE_LIMIT):
    """Проверить журнал и восстановить три правила. Геометрия неизвестных отметок остаётся непроверенной."""
    p = panels
    keys = {"summary", "bounds", "orders", "chosen", "omitted", "unresolved", "reason", "distinct"}
    _require(type(p) is dict and p.keys() == keys
             and all(type(p[k]) is int and p[k] >= 0 for k in ("omitted", "unresolved", "distinct")),
             "modular cell panel fields")
    known = _catalog(p, axes, moments, guard, cell_candidate_limit)
    rules = panel_rules(p["bounds"], p["orders"], level)
    b, o, chosen, omitted = panel_layout(known, level)
    _require(o == p["orders"] and b == p["bounds"] and rules.distinct == p["distinct"]
             and [known[j] for j in chosen] == p["chosen"], "modular cell panel layout")
    missing = p["summary"]["retained"]-len(known)
    lower, upper = _resolution(known, rules, level, b)
    _require(len(omitted) <= p["omitted"] <= len(omitted)+missing
             and lower <= p["unresolved"] <= upper+missing, "modular cell panel unresolved or omitted")
    reason = "no_candidates" if not known else "planned"
    if p["unresolved"]:
        reason = "budget" if p["omitted"] else "resolution"
    _require(p["reason"] == reason, "modular cell panel reason")
    return rules


def check_panel_measure(panels, rule, nodes, weights):
    """Малая абсолютная погрешность не оправдывает исчезновение узкой панели."""
    bounds = panels["bounds"]
    start = 0
    for a, b, order in zip(bounds[:-1], bounds[1:], panels["orders"], strict=True):
        width = b-a
        end = start+order
        _require(abs(math.fsum(weights[start:end])-width) <= 64*_EPS*order*width,
                 "modular cell panel weights")
        for i in range(start, end):
            x, w = rule[i]
            _require(a < nodes[i] < b and (i == 0 or nodes[i-1] < nodes[i]) and (x == 0.) == (nodes[i] == 0.)
                     and abs(x-nodes[i]) <= 8*_EPS*width+2*math.ulp(x)
                     and abs(w-weights[i]) <= 64*_EPS*(order+1)*w, "modular cell panel measure")
        start = end
