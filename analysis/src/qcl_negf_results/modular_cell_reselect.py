"""Независимая сверка одного изменения панелей по данным младшего пилота."""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from itertools import pairwise
import math
from typing import NamedTuple

from .equilibrium import _EPS, _require
from .equilibrium_bdd_checkpoint import identical
from .modular_cell_panels import (
    DEFAULT_CANDIDATE_LIMIT, _MIN_WIDTH, _positive_limit, _rank, _resolution, check_panel_measure,
    open_fejer, panel_layout, panel_rules, retained_count,
)

_IDS = ("panel", "index", "halves", "donor", "receiver")
_REPORT = {*_IDS, "action", "bounds", "orders", "count", "distinct", "changed", "coverage_verified"}
_ADDRESS = {"e", "k", "component"}
_GAP = _ADDRESS | {"flag", "left", "right", "phase", "lower"}
_POINT = {"phase", "spread", "score"}
_FULL = _POINT | {"e", "k", "kind"}
_INPUT = {"bounds", "orders", "distinct", "coverage_verified", "summary", "chosen",
          "omitted", "unresolved", "reason"}


def _real(*values):
    return all(type(x) is float and math.isfinite(x) for x in values)


def _address(rec):
    return all(type(rec[k]) is int and rec[k] > 0 for k in ("e", "k")) and (
        type(rec["component"]) is int and rec["component"] >= 0)


def _points(p, candidates, capacity):
    """На подготовке может быть известна только часть отметок из исходного журнала."""
    summary = p.get("summary")
    if "summary" in p:
        _require(type(summary) is dict, "modular reselect catalogue")
        top, chosen, n = summary["top"], p["chosen"], summary["retained"]
        _require(type(n) is int and 0 <= n <= capacity and type(top) is list and type(chosen) is list
                 and len(top) == min(8, n) and len(chosen) <= min(8, n), "modular reselect catalogue")
        retained_count(summary, capacity)
        if candidates is None:
            candidates = sorted(top+[c for c in chosen if c not in top], key=_rank)
        else:
            _require(len(candidates) == n, "modular reselect incomplete candidates")
    else:
        _require(candidates is not None, "modular reselect missing candidates")
        n = len(candidates)
    _require(type(candidates) is list and len(candidates) <= n <= capacity, "modular reselect retained")
    for c in candidates:
        _require(type(c) is dict and (c.keys() == _FULL or (summary is None and c.keys() == _POINT))
                 and _real(c["phase"], c["spread"], c["score"]) and -.5 <= c["phase"] <= .5
                 and 0. < c["spread"] <= .5 and c["score"] > 0., "modular reselect candidate")
        if "kind" in c:
            _require(c["kind"] in ("line", "split", "edge") and -.5 < c["phase"] < .5
                     and all(type(c[k]) is int and c[k] > 0 for k in ("e", "k")), "modular reselect location")
    if any("kind" in c for c in candidates):
        _require(all("kind" in c for c in candidates) and all(_rank(a) <= _rank(b) for a, b in pairwise(candidates)),
                 "modular reselect retained priority")
    if summary is not None:
        _require(identical(top, candidates[:8]), "modular reselect retained priority")
    return candidates, n


def _initial(p, candidates, level, capacity):
    _require(type(level) is int and 5 <= level <= 8 and type(p) is dict and p.keys() <= _INPUT,
             "modular reselect level or initial fields")
    points, n = _points(p, candidates, _positive_limit(capacity))
    bounds, orders, chosen, omitted = panel_layout(points, level)
    rule = panel_rules(p["bounds"], p["orders"], level)
    _require(identical(bounds, p["bounds"]) and identical(orders, p["orders"])
             and identical(rule.distinct, p["distinct"]) and p.get("coverage_verified", False) is False
             and all(x != 0. for x, _ in rule.shifted), "modular reselect initial geometry")
    missing = n-len(points)
    if "chosen" in p:
        _require(identical(p["chosen"], [points[i] for i in chosen]), "modular reselect chosen")
    if "omitted" in p:
        _require(type(p["omitted"]) is int and len(omitted) <= p["omitted"] <= len(omitted)+missing,
                 "modular reselect omitted")
    if "unresolved" in p:
        lo, hi = _resolution(points, rule, level, bounds)
        _require(type(p["unresolved"]) is int and lo <= p["unresolved"] <= hi+missing,
                 "modular reselect unresolved")
    if "reason" in p:
        reason = "planned" if n else "no_candidates"
        if p["unresolved"]:
            reason = "budget" if p["omitted"] else "resolution"
        _require(p["reason"] == reason, "modular reselect initial reason")
    return rule, points, missing


class _Grid(NamedTuple):
    nodes: tuple
    radii: tuple

    def near(self, x, r=0.):
        i = bisect_left(self.nodes, x)
        return [j for j in (i-1, i) if 0 <= j < len(self.nodes) and abs(x-self.nodes[j]) <= r+self.radii[j]]

    def gap(self, x):
        """Диапазон длины просвета. На узле берём больший из двух смежных."""
        i = bisect_left(self.nodes, x)

        def interval(j):
            a, da = (self.nodes[j-1], self.radii[j-1]) if j else (-.5, 0.)
            b, db = (self.nodes[j], self.radii[j]) if j < len(self.nodes) else (.5, 0.)
            return (b-a)-(da+db), (b-a)+(da+db)

        lo, hi = interval(i)
        for j in self.near(x):
            a, b = interval(j)
            c, d = interval(j+1)
            if self.radii[j] == 0.:
                return max(a, c), max(b, d)
            lo, hi = min(lo, a, c), max(hi, b, d)
        return lo, hi

    def widest(self):
        edges = [(-.5, 0.), *zip(self.nodes, self.radii, strict=True), (.5, 0.)]
        sizes = [(b-a-da-db, b-a+da+db) for (a, da), (b, db) in pairwise(edges)]
        return max(x[0] for x in sizes), max(x[1] for x in sizes)


def _grid(rule, bounds, *, shifted=False):
    """Как при чтении панелей. Центр Фейера вычислен по самим границам."""
    nodes, radii = [], []
    for x, _ in rule:
        i = bisect_right(bounds, x)
        a, b = bounds[i-1:i+1]
        radius = (16 if shifted else 8)*_EPS*(b-a)+2*math.ulp(x)
        radii.append(0. if not shifted and x in (0., (a+b)/2) else radius)
        nodes.append(x)
    return _Grid(tuple(nodes), tuple(radii))


def _signals(result, old, high, rounding):
    _require(type(result) is dict and result.keys() == {"limits", "gap", "invalid"}
             and type(result["invalid"]) is int and result["invalid"] >= 0
             and type(result["limits"]) is list and len(result["limits"]) == len(old.low),
             "modular reselect pilot")
    caps = []
    for row in result["limits"]:
        _require(type(row) is dict and row.keys() == _ADDRESS | {"cap", "value"} and _address(row)
                 and _real(row["cap"], row["value"]) and 0. <= row["cap"] <= 1.
                 and (result["invalid"] or row["cap"] == 1. or row["value"] > 0.),
                 "modular reselect limit")
        caps.append(row["cap"])
    gap = result["gap"]
    x, left, right = gap["phase"], gap["left"], gap["right"]
    _require(type(gap) is dict and gap.keys() == _GAP and _address(gap)
             and _real(x, left, right, gap["lower"]) and -.5 <= left <= x <= right <= .5 and left < right
             and ((gap["flag"] is True and gap["lower"] > 0. and left < x < right) or
                  (gap["flag"] is False and gap["lower"] == 0.)), "modular reselect gap")
    # Обе границы сообщил Solver. На точном узле нужен левый интервал,
    # в левой крайней точке допустима только первая открытая ячейка.
    grid = (-.5, *high.nodes, .5)
    eps = (0., *high.radii, 0.)
    i = bisect_left(high.nodes, x)
    _require(left < x or x == -.5, "modular reselect gap side")
    choices = [j for j in range(len(grid)-1) if abs(left-grid[j]) <= eps[j]
               and abs(right-grid[j+1]) <= eps[j+1]]
    _require(bool(choices), "modular reselect gap endpoints")
    if i not in choices or len(choices) > 1:
        rounding.add("gap_endpoints")
    return caps, gap


def _cost(old, new):
    # Повторный узел между low₀ и high₁ вычисляется заново, за исключением
    # центра. Отдельных вызовов для вложенного low₁ нет.
    pilot = sum(x != 0. for x, _ in old.low)
    main = sum(x != 0. for x, _ in new.high)
    check = sum(x != 0. for x, _ in new.shifted)
    return dict(pilot=pilot, high=main, shifted=check, before=old.max_real, after=1+pilot+main+check,
                distinct=new.distinct, charge=len(new.high))


def _limit(w, cap, order, centre):
    """−1 при допустимом весе, +1 при избытке, 0 при спорном округлении."""
    # В центре sinpi(j/2) при нечётном j равен ±1. В сумме n/2 слагаемых
    # с абсолютной суммой меньше 4 и результатом больше 2/3. Здесь нет
    # неопределённости тригонометрии, но сохраняем запас на сложения.
    tol = (4 if centre else 64)*_EPS*(order+1)*w

    def over(value):
        return value-cap > 128*_EPS*max(value, cap)

    return (1 if over(w-tol) else -1 if not over(w+tol) else 0), tol


def _pilots(rule, orders):
    cursor = 0
    for j, order in enumerate(orders):
        width = (order-1)//2
        for offset in range(width):
            i = cursor+offset
            w = max(rule.low[i][1], rule.high[rule.low_index[i]][1])
            yield i, w, j, offset == width//2
        cursor += width


def _targets(rule, orders, caps, rounding):
    """Сохранить возможную развилку при ничьей или весе на границе cap."""
    possible, lower = [], 0.
    for i, w, j, centre in _pilots(rule, orders):
        state, tol = _limit(w, caps[i], orders[j], centre)
        if state >= 0:
            possible.append((i, j, centre, w-caps[i]+tol))
        if state > 0:
            lower = max(lower, w-caps[i]-tol)
    targets = [(i, j, centre) for i, j, centre, upper in possible if upper >= lower]
    if len(targets) > 1:
        rounding.add("pilot_priority")
    if targets and not lower:
        rounding.add("pilot_limit")
    return targets, lower == 0.


def _weights(old, original, new, bounds, orders, caps, rounding):
    """Каждый сохранившийся узел проверяется по обоим окончательным весам."""
    weights = dict(new.high)
    for x, w in new.low:
        weights[x] = max(w, weights[x])
    for i, w, j, centre in _pilots(old, original):
        x = old.low[i][0]
        if x not in weights:
            # При удалении узла он не должен быть перегружен в пилоте.
            state, _ = _limit(w, caps[i], original[j], centre)
        else:
            panel = bisect_right(bounds, x)-1
            middle = x == (bounds[panel]+bounds[panel+1])/2
            state, _ = _limit(weights[x], caps[i], orders[panel], middle)
        if state > 0:
            return False
        if not state:
            rounding.add("retained_limit")
    return True


def _safe_width(new, old, rounding):
    if new[0] > old[1]+32*_EPS:
        return False
    if new[1] > old[0]+32*_EPS:
        rounding.add("panel_width")
    return True


def _protect(points, high, shifted, trial, check, ref, rounding):
    """Зазоры у всех оставленных отметок, включая пропущенные при разбиении."""
    if not _safe_width(trial.widest(), high.widest(), rounding):
        return False
    for c in points:
        x, spread = c["phase"], c["spread"]
        h, s = high.gap(x), shifted.gap(x)
        n, t = trial.gap(x), check.gap(x)
        if h == n and s == t:
            continue
        a, b = max(h[0], s[0]), max(h[1], s[1])
        u, v = max(n[0], t[0]), max(n[1], t[1])
        if not _safe_width((u, v), (a, b), rounding):
            return False
        left, right = ref.gap(x)
        if b <= spread and 2*h[1] <= left and (u > spread or 2*n[0] > right):
            return False
        if a <= spread and 2*h[0] <= right and (v > spread or 2*n[1] > left):
            rounding.add("panel_resolution")
    return True


class _Choice(NamedTuple):
    action: str
    panel: int = 0
    index: int = 0
    halves: int = 0
    donor: int = 0
    receiver: int = 0


class _Replay:
    """Различать невозможное решение и несколько вариантов на границе округления."""

    def __init__(self, p, candidates, limits, level, capacity):
        self.old, self.points, self.missing = _initial(p, candidates, level, capacity)
        self.bounds, self.orders, self.level = p["bounds"], p["orders"], level
        self.high = _grid(self.old.high, self.bounds)
        self.shifted = _grid(self.old.shifted, self.bounds, shifted=True)
        self.pilot = _grid(self.old.low, self.bounds)
        self.ref = _grid(open_fejer(1 << level), [-.5, .5])
        self.rounding = set()
        self.caps, self.gap = _signals(limits, self.old, self.high, self.rounding)
        self.options = {}
        if limits["invalid"]:
            self._keep("invalid")
        else:
            targets, no_excess = _targets(self.old, self.orders, self.caps, self.rounding)
            for i, j, centre in targets:
                if centre and j in range(2, len(self.orders)-2, 2):
                    self._shrink(i, j)
                else:
                    self._keep("blocked")
            if no_excess:
                if self.gap["flag"]:
                    self._move()
                else:
                    self._keep("kept")

    def _keep(self, action):
        self.options[_Choice(action)] = (self.bounds, self.orders)

    def _trial(self, bounds, orders):
        try:
            return panel_rules(bounds, orders, self.level)
        except ValueError:
            # На малой панели фазы могут слиться из-за округления.
            return None

    def _guard(self, new, bounds, orders, phase=None):
        """None означает отказ, пустое множество — устойчивое решение."""
        costs = _cost(self.old, new)
        if costs["before"] != costs["after"] or costs["charge"] > len(self.old.high):
            return None
        high = _grid(new.high, bounds)
        shifted = _grid(new.shifted, bounds, shifted=True)
        if 0. in shifted.nodes or not set(self.pilot.nodes).isdisjoint(shifted.nodes):
            return None
        flags = set()
        if phase is not None:
            a, b = self.high.gap(phase)
            u, v = high.gap(phase)
            if b-u <= 128*_EPS:
                return None
            if a-v <= 128*_EPS:
                flags.add("gap_reduction")
        if not _weights(self.old, self.orders, new, bounds, orders, self.caps, flags):
            return None
        if not _protect(self.points, self.high, self.shifted, high, shifted, self.ref, flags):
            return None
        for x, r in zip(*shifted, strict=True):
            if abs(x) <= r or self.pilot.near(x, r) or high.near(x, r):
                flags.add("shifted_separation")
        return flags

    def _shrink(self, i, j):
        x, cap = self.old.low[i][0], self.caps[i]
        radius = (self.bounds[j+1]-self.bounds[j])/2
        for halves in range(1, 41):
            radius *= .5
            if radius < _MIN_WIDTH:
                break
            bounds = self.bounds.copy()
            bounds[j:j+2] = [x-radius, x+radius]
            if (bounds[j]+bounds[j+1])/2 != x:
                continue
            new = self._trial(bounds, self.orders)
            if new is None or new.low[i][0] != x:
                continue
            w = max(new.low[i][1], new.high[new.low_index[i]][1])
            state, _ = _limit(w, cap, self.orders[j], True)
            if state > 0:
                continue
            if not state:
                self.rounding.add("shrink_limit")
            flags = self._guard(new, bounds, self.orders)
            if flags is not None:
                self.rounding.update(flags)
                self.options[_Choice("shrink", j+1, i+1, halves)] = (bounds, self.orders)
                if not flags and not self.missing and state < 0:
                    return
            # После первого допустимого веса отказ защиты окончательный.
            if state < 0:
                break
        self._keep("blocked")

    def _move(self):
        x = self.gap["phase"]
        receiver = bisect_right(self.bounds, x)-1
        for donor in range(1, len(self.orders)-1):
            if donor == receiver or self.orders[donor] < 7:
                continue
            orders = self.orders.copy()
            orders[donor] -= 4
            orders[receiver] += 4
            new = self._trial(self.bounds, orders)
            if new is None:
                continue
            flags = self._guard(new, self.bounds, orders, x)
            if flags is None:
                continue
            self.rounding.update(flags)
            choice = _Choice("redistribute", donor=donor+1, receiver=receiver+1)
            self.options[choice] = (self.bounds, orders)
            if not flags and not self.missing:
                return
        self._keep("blocked")


def _measured(nodes, weights, report, final, replay):
    _require(type(nodes) is list and type(weights) is list and len(nodes) == len(weights) == len(final.high)
             and _real(*nodes, *weights) and all(w > 0. for w in weights)
             and abs(math.fsum(weights)-1.) < 2.e-13, "modular reselect final measure")
    check_panel_measure(report, final.high, nodes, weights)
    bounds = report["bounds"]
    start = 0
    for i, order in enumerate(report["orders"]):
        _require(nodes[start+order//2] == (bounds[i]+bounds[i+1])/2,
                 "modular reselect panel centre")
        start += order
    if report["changed"] or report["action"] == "kept":
        # У совпадающих центров Фейера фаза задана точно границами
        # панели. Здесь доступен сам записанный вес без допуска на sinpi.
        observed = dict(zip(nodes, weights, strict=True))
        for i, x in enumerate(replay.pilot.nodes):
            if not replay.pilot.radii[i] and x in observed:
                w, c = observed[x], replay.caps[i]
                _require(w-c <= 128*_EPS*max(w, c), "modular reselect measured centre weight")
    trials = {x for x, _ in final.shifted}
    _require(trials.isdisjoint([0., *replay.pilot.nodes, *nodes]), "modular reselect shifted overlap")


def verify_cell_reselect(panels, candidates, limits_result, report, level, *, nodes=None, weights=None,
                         candidate_capacity=DEFAULT_CANDIDATE_LIMIT):
    """Сверить выбор, неизменную цену и геометрию по исходным данным Solver.

    На свободном шаге candidates содержит все retained в порядке приоритета.
    При candidates=None доступен только исходный журнал top и chosen.
    candidate_capacity уже ограничена числом направлений на фактической сетке.
    Пара nodes, weights при наличии относится к окончательному high.
    Сверка limits_result с дугами и значениями пилота выполняется отдельно.
    """
    try:
        _require(type(report) is dict and report.keys() == _REPORT and type(report["action"]) is str
                 and report["coverage_verified"] is False
                 and all(type(report[k]) is int and report[k] >= 0 for k in _IDS)
                 and (nodes is None) == (weights is None), "modular reselect report")
        action = report["action"]
        change = action in ("shrink", "redistribute")
        _require(report["changed"] is change, "modular reselect changed")
        final = panel_rules(report["bounds"], report["orders"], level)
        replay = _Replay(panels, candidates, limits_result, level, candidate_capacity)
        cost = _cost(replay.old, final)
        _require(identical(report["count"], cost["after"]) and identical(report["distinct"], cost["distinct"])
                 and cost["before"] == cost["after"] <= 1+5*(1 << (level-1))
                 and cost["charge"] <= len(replay.old.high) and len(report["orders"]) == len(replay.orders),
                 "modular reselect price")
        choice = _Choice(action, *(report[k] for k in _IDS))
        _require(choice in replay.options, "modular reselect action or address")
        b, o = replay.options[choice]
        _require(identical(report["bounds"], b) and identical(report["orders"], o),
                 "modular reselect selected geometry")
        if nodes is not None:
            _measured(nodes, weights, report, final, replay)
        unverified = []
        if nodes is None:
            unverified.append("final_high_measure")
        if replay.missing:
            unverified.append("retained_candidate_selection")
        verified = not replay.missing and not replay.rounding
        return dict(verification=verified, selection_verified=verified, coverage_verified=False, action=action,
                    changed=change, counts=cost, candidates_checked=len(replay.points),
                    retained=len(replay.points)+replay.missing, rounding=sorted(replay.rounding),
                    unverified=unverified)
    except (AttributeError, ArithmeticError, IndexError, KeyError, TypeError) as exc:
        raise ValueError(f"invalid modular reselect {exc}") from exc
