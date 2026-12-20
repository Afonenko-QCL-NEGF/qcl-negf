"""Дискретная приёмка БДД по результатам независимого пересчёта.

Классы с префиксом _ относятся только к памяти проверяющей программы.
Десериализации свидетельств из отчётов нет. Составить полное свидетельство
из прежнего вывода Runner нельзя. Проверка сеточной ошибки среднего тока
остаётся отдельной задачей.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction as Q
from functools import lru_cache

from .equilibrium import _require
from .equilibrium_bdd_history import AMPS, POWER
from .equilibrium_bdd_replay import _CURRENT, _MATRIX, _NUMBER, _POWER

REFINEMENTS = ("energy_step", "k", "kmax", "z", "angles", "q_z", "energy_window",
               "periods", "modes", "rank", "locality", "quadrature")
# Все форматы до first-map-v2 включительно не содержат полного набора
# матриц нуля и доказанных границ на дополнении к узлам.
UNAVAILABLE = ("zero_free_matrices", "zero_to_field_equations", "external_poles",
               "tail_mass_and_occupation", "independent_shifted_orders",
               "integral_error_bounds", "inter_node_channels", "refinement_error_bounds")

# Физические пределы и допуски повтора независимы. В частности, равенство
# _NUMBER и предела само по себе никогда не считается доказательством.
_CHARGE = ("number", "direct_number", "number_difference", "profile_L1")
_MATRIX_KEYS = ("r_sigma", "r_upper", "r_n", "r_p", "r_width", "r_excess",
                "r_K_n", "r_K_p", "r_identity", "r_green", "r_l", "r_u")
_CHANNELS = ("LO", "acoustic", "impurity", "IFR", "alloy")
_PROBES = ("r_Sn", "r_Sp", "r_Gamma")
_INTER_K = ("inter_K_n", "inter_K_p")
_LIMITS = {
    **dict.fromkeys(_CHARGE, (Q("1e-10"), _NUMBER)),
    "number_difference": (Q("1e-10"), 2*_NUMBER),
    **dict.fromkeys(_MATRIX_KEYS + _PROBES + _INTER_K + ("fA", "fbA"), (Q("1e-8"), _MATRIX)),
    **dict.fromkeys(("mean", "KMS", "psd", "voltage"), (Q("1e-10"), _MATRIX)),
    "poisson": (Q("1e-9"), _MATRIX), "delta_U": (Q("1e-7"), _MATRIX),
    "spectrum": (Q("1e-3"), _MATRIX),
    **dict.fromkeys(AMPS + ("vertex_spread", "maximum_current"), (Q(".05"), _CURRENT)),
    **dict.fromkeys(POWER + ("vertex_continuity",), (Q("5e-5"), _POWER)),
    **dict.fromkeys(("vertex_work_used", "vertex_work_fresh"), (Q("5e-5"), 2*_POWER)),
}


@dataclass(frozen=True, slots=True)
class _Bound:
    """Независимая центральная величина и неотрицательные абсолютные остатки."""
    centre: Q
    arithmetic: Q
    integration: Q
    remainder: Q

    def __post_init__(self):
        errors = self.arithmetic, self.integration, self.remainder
        _require(type(self.centre) is Q and all(type(x) is Q and x >= 0 for x in errors),
                 "BDD invalid enclosure")

    @property
    def error(self):
        return self.arithmetic + self.integration + self.remainder


@dataclass(frozen=True, slots=True)
class _Observation:
    # Независимый пересчёт с той же мерой. У векторных контролей компоненты
    # перечисляются по кольцам, каналам или граням. Для тока это сам профиль.
    name: str
    replay: tuple[Q, ...]
    components: tuple[_Bound, ...]


@dataclass(frozen=True, slots=True)
class _Outer:
    # Отдельные доказанные верхние границы по каждому кольцу и спину.
    # Единица массы относительная, занятость уже включает вес кольца / N₀.
    pole_mass: Q
    tail_mass: Q
    pole_occupation: Q
    tail_occupation: Q

    def __post_init__(self):
        _require(all(type(x) is Q and x >= 0 for x in
                     (self.pole_mass, self.tail_mass, self.pole_occupation, self.tail_occupation)),
                 "BDD invalid outside bound")


@dataclass(frozen=True, slots=True)
class _Grid:
    physics: bytes
    measure: bytes
    frame: bytes
    levels: tuple[int, ...]
    faces: int
    rings: int
    eta: Q = Q(0)


@dataclass(frozen=True, slots=True)
class _Site:
    grid: _Grid
    step: int
    voltage: Q
    mu: Q
    used: bytes
    fresh: bytes


@dataclass(frozen=True, slots=True)
class _Rule:
    # site обязан быть получен из фактически открытых исходных массивов.
    site: _Site
    order: tuple[int, int]
    edges: tuple[tuple[Q, ...], tuple[Q, ...]]
    signals: tuple[_Observation, ...]
    outer: tuple[_Outer, ...]
    fit_phases: tuple[Q, ...]
    held_out: tuple[Q, ...]


@dataclass(frozen=True, slots=True)
class _Step:
    site: _Site
    mixing: Q
    transfer: Q
    rules: tuple[_Rule, ...]


@dataclass(frozen=True, slots=True)
class _Start:
    # Результат проверки уравнений передачи и всей цепочки подготовки.
    # Первый шаг до подгонки и первая свободная подстановка имеют разные входы.
    input: bytes
    prepared: bytes
    first_free: bytes
    profile: tuple[_Bound, ...]
    filling: tuple[_Bound, ...]
    # Независимые ошибки воспроизведения U,r,n,p,h для проверяемых
    # нулевого выхода, первого входа до подгонки и результата карты.
    handoff: tuple[tuple[_Bound, ...], ...]


@dataclass(frozen=True, slots=True)
class _Run:
    summary: bytes
    parent: bytes | None
    zero: tuple[_Step, ...]
    start: _Start
    field: tuple[_Step, ...]


@dataclass(frozen=True, slots=True)
class _Repeat:
    # Сравнение по 14 блокам, пересчитанное из массивов для каждого шага.
    source: bytes
    trial: _Run
    differences: tuple[tuple[_Bound, ...], ...]


@dataclass(frozen=True, slots=True)
class _Refinement:
    source: bytes
    trial: _Run
    axis: str
    # Строгие дополнительные ошибки по каждому критерию, в тех же единицах.
    errors: tuple[tuple[str, Q], ...]


@dataclass(frozen=True, slots=True)
class _Proof:
    original: _Run
    restart: _Repeat
    second: _Repeat
    refinements: tuple[_Refinement, ...]


def _digest(x):
    return type(x) is bytes and len(x) == 32


def _sizes(grid, zero, held, anchor):
    n, k = grid.faces, grid.rings
    sizes = dict.fromkeys(_LIMITS, 1)
    sizes.update(spread=n, vertex_spread=n, spectrum=k, psd=k)
    # Отдельная проверка каждого из пяти каналов и их суммы на каждом сдвиге.
    sizes.update(dict.fromkeys(_PROBES, (len(_CHANNELS)+1)*k*held))
    sizes.update(dict.fromkeys(_INTER_K, k*held))
    if zero:
        sizes.update(KMS=len(_CHANNELS)*k, fA=k, fbA=k, maximum_current=n)
    else:
        for name in ("KMS", "fA", "fbA", "maximum_current"):
            sizes.pop(name)
    if anchor:
        for name in ("r_green", "r_l", "r_u"):
            sizes.pop(name)
    return sizes


def _partition(a, b, shifted):
    _require(all(len(p) >= 3 and all(type(x) is Q for x in p) and
                 all(x < y for x, y in zip(p, p[1:])) for p in (a, b, shifted)),
             "BDD quadrature partition")
    _require(a == b and a[0] == shifted[0] and a[-1] == shifted[-1]
             and set(b)-set(shifted) and set(shifted)-set(b), "BDD independent shifted partition")


def _layout(step, zero, anchor):
    a, b, c = step.rules
    _require(all(r.site == step.site for r in step.rules), "BDD different substitution")
    _require(all(len(r.order) == len(r.edges) == 2 and
                 all(type(i) is int and i > 0 for i in r.order) for r in step.rules)
             and all(i < j for i, j in zip(a.order, b.order, strict=True))
             and b.order == c.order, "BDD independent orders")
    for panels in zip(a.edges, b.edges, c.edges, strict=True):
        _partition(*panels)
    fit = set().union(*(r.fit_phases for r in step.rules))
    tests = a.held_out
    _require(all(r.fit_phases for r in step.rules) and len(tests) == len(set(tests)) >= 2
             and not fit.intersection(tests) and 0 not in tests
             and all(type(x) is Q and 0 <= x < 1 for x in (*fit, *tests))
             and all(r.held_out == tests for r in step.rules), "BDD holdout coverage")
    return _sizes(step.site.grid, zero, len(tests), anchor)


def _span(x):
    return max(x)-min(x)


def _norm(name, values):
    return _span(values) if name in ("spread", "vertex_spread") else max(map(abs, values))


@lru_cache(maxsize=256)
def _enclose(triple, tails):
    """Три оценки одного функционала, со знаками до модуля и суммы."""
    name = triple[0].name
    limit, guard = _LIMITS[name]
    values, errors = [], []
    for obs, outer in zip(triple, tails, strict=True):
        v = tuple(x.centre for x in obs.components)
        e = [x.error for x in obs.components]
        _require(all(type(a) is Q and abs(a-b) <= Q(guard)+err
                     for a, b, err in zip(obs.replay, v, e, strict=True)), "BDD independent replay disagreement")
        if name == "spectrum":
            e = [err+t.pole_mass+t.tail_mass for err, t in zip(e, outer, strict=True)]
        if name in _CHARGE:
            times = 2 if name in ("profile_L1", "number_difference") else 1
            e[0] += times*sum(t.pole_occupation+t.tail_occupation for t in outer)
        values.append(v)
        errors.append(max(e))
    # Размах зависит от двух сечений. Смена знака баланса не теряется.
    factor = 2 if name in ("spread", "vertex_spread") else 1
    movement = max(_span(x) for x in zip(*values, strict=True))
    budget = factor * (sum(errors) + movement)
    peaks = [_norm(name, v) for v in values]
    return max(peaks)+budget, min(peaks)-budget, limit


def _step(step, zero, anchor):
    sizes = _layout(step, zero, anchor)
    sets = []
    for rule in step.rules:
        signals = {x.name: x for x in rule.signals}
        _require(len(signals) == len(rule.signals) and signals.keys() == sizes.keys() and
                 all(len(signals[k].components) == n for k, n in sizes.items()),
                 "BDD full observable coverage")
        _require(len(rule.outer) == step.site.grid.rings and
                 all(type(o) is _Outer for o in rule.outer), "BDD missing exterior measure")
        sets.append(signals)
    tails = tuple(r.outer for r in step.rules)
    return {k: _enclose(tuple(a[k] for a in sets), tails) for k in sizes}


def _run(run):
    _require(_digest(run.summary) and len(run.zero) == 6 and len(run.field) >= 8,
             "BDD zero or field length")
    z, f = run.zero[0].site, run.field[0].site
    g, start = z.grid, run.start
    _require(all(_digest(x) for x in (g.physics, g.frame, g.measure, start.prepared))
             and len(g.levels) == len(REFINEMENTS) and all(type(i) is int and i > 0 for i in g.levels)
             and type(g.faces) is int and type(g.rings) is int and g.faces >= 2 and g.rings > 0
             and type(g.eta) is Q and g.eta == 0 and type(z.mu) is Q and type(f.voltage) is Q
             and f.voltage != 0 and f.step > 1, "BDD run identity")
    _require(len(start.profile) == g.faces-1 and start.filling and
             all(type(x) is _Bound for x in start.profile+start.filling)
             and start.first_free == f.used
             and start.input == (run.zero[-1].site.fresh if run.parent is None else start.prepared),
             "BDD first field substitution")
    _require(len(start.handoff) == 3 and all(len(row) == 5 for row in start.handoff)
             and all(type(x) is _Bound and abs(x.centre)+x.error <= Q("1e-10")
                     for row in start.handoff for x in row), "BDD transfer reconstruction")
    peaks, failed = {}, set()
    for zero, rows in ((True, run.zero), (False, run.field)):
        previous = None
        for i, row in enumerate(rows):
            site = row.site
            _require(site.grid == g and site.mu == z.mu and site.voltage == (0 if zero else f.voltage)
                     and type(site.step) is int and site.step == (i if zero else f.step+i)
                     and _digest(site.used) and _digest(site.fresh)
                     and (previous is None or previous == site.used)
                     and all(type(x) is Q for x in (site.voltage, site.mu, row.mixing, row.transfer))
                     and row.mixing == 1 and row.transfer == 0, "BDD discontinuous or fitted step")
            previous = site.fresh
            for key, (hi, lo, limit) in _step(row, zero, zero and i == 0).items():
                name = ("zero_" if zero else "") + key
                peaks[name] = max(peaks.get(name, 0), hi)
                if lo > limit:
                    failed.add(name)
    return peaks, failed


def _limit(key):
    return _LIMITS[key.removeprefix("zero_")][0]


def _repeat(base, repeat, restart):
    other = repeat.trial
    a, b = base.field[0].site, other.field[0].site
    _require(base.summary == repeat.source and a.grid == b.grid and a.voltage == b.voltage
             and len(base.field) == len(other.field), "BDD control mismatch")
    if abs(a.mu-b.mu) > Q(_MATRIX):
        return False
    x, y = base.start, other.start
    if restart:
        _require(other.parent == base.summary and x.prepared == y.prepared and a.mu == b.mu and b.step == 2,
                 "BDD restart origin")
    else:
        _require(other.parent is None and x.input != y.input, "BDD second primary")
        for u, v in ((x.profile, y.profile), (x.filling, y.filling)):
            _require(len(u) == len(v) and any(abs(i.centre-j.centre) > i.error+j.error
                                               for i, j in zip(u, v, strict=True)), "BDD distinct starts")
    _require(len(repeat.differences) == (len(base.field) if restart else 1)
             and all(len(row) == 14 for row in repeat.differences), "BDD incomplete repeat")
    return all(type(x) is _Bound and abs(x.centre)+x.error <= Q("1e-10")
               for row in repeat.differences for x in row)


def _signed_changes(reference, trial, *, repeat):
    """Величины до модуля и размаха. Для повторов сравниваются и токи на всех гранях."""
    pairs = zip(reference.field, trial.field, strict=True) if repeat else [
        (reference.field[-1], trial.field[-1])]
    for a, b in pairs:
        for x, y in zip(a.rules, b.rules, strict=True):
            _require((x.order, x.edges, x.held_out) == (y.order, y.edges, y.held_out),
                     "BDD repeat quadrature")
            other = {s.name: s.components for s in y.signals}
            for signal in x.signals:
                _, tol = _LIMITS[signal.name]
                if any(abs(u.centre-v.centre)+u.error+v.error > Q(tol)
                       for u, v in zip(signal.components, other[signal.name], strict=True)):
                    return False
    return True


def _scalar_motion(base, trial):
    """Нижняя оценка требуемой ошибки даже при совпадающих модулях остатков."""
    for prefix, ref, live in (("zero_", base.zero, trial.zero), ("", base.field, trial.field)):
        # Номер первого свободного шага может отличаться после подготовки.
        for a, b in zip(ref, live):
            left, right = a.rules[0], b.rules[0]
            other = {s.name: s.components for s in right.signals}
            for signal in left.signals:
                if len(signal.components) == len(other[signal.name]) == 1:
                    u, v = signal.components[0], other[signal.name][0]
                    yield prefix+signal.name, abs(u.centre-v.centre)-u.error-v.error


def _complete(proof):
    """Только для полностью пересчитанных свидетельств, без ввода из JSON."""
    _require(type(proof) is _Proof, "BDD independent evidence required")
    base = proof.original
    _require(base.parent is None, "BDD expected primary")
    grid = base.field[0].site.grid
    runs = (base, proof.restart.trial, proof.second.trial, *(r.trial for r in proof.refinements))
    _require(len(set(r.summary for r in runs)) == len(runs), "BDD reused control")
    peaks, failed = _run(base)
    if failed:
        return "rejected"
    if any(v > _limit(k) for k, v in peaks.items()):
        return "unknown"
    for repeat, restart in ((proof.restart, True), (proof.second, False)):
        if not _repeat(base, repeat, restart):
            return "unknown"
        other, bad = _run(repeat.trial)
        if (bad or any(v > _limit(k) for k, v in other.items())
                or not _signed_changes(base, repeat.trial, repeat=restart)):
            return "unknown"
    if len(proof.refinements) != len(REFINEMENTS):
        return "unknown"
    budget = dict.fromkeys(peaks, Q(0))
    seen, measures = set(), {grid.measure}
    for item in proof.refinements:
        run = item.trial
        s = run.field[0].site
        _require(item.axis in REFINEMENTS and item.axis not in seen and item.source == base.summary
                 and run.parent is None and s.grid.physics == grid.physics and s.grid.measure not in measures
                 and s.voltage == base.field[0].site.voltage and len(run.field) == len(base.field),
                 "BDD refinement source")
        seen.add(item.axis)
        measures.add(s.grid.measure)
        j = REFINEMENTS.index(item.axis)
        _require(all(y > x if i == j else y == x for i, (x, y) in
                     enumerate(zip(grid.levels, s.grid.levels, strict=True))), "BDD crossed axes")
        other, bad = _run(run)
        errors = dict(item.errors)
        _require(len(errors) == len(item.errors) and errors.keys() == peaks.keys() == other.keys()
                 and all(type(e) is Q and e >= 0 for e in errors.values()), "BDD refinement coverage")
        if bad or any(delta > errors[k] for k, delta in _scalar_motion(base, run)):
            return "unknown"
        for k, v in other.items():
            if v > _limit(k) or errors[k] < abs(v-peaks[k]):
                return "unknown"
            budget[k] += errors[k]
    # Для всей суммы абсолютных оценок нужен разрешённый отступ до порога.
    return "accepted" if all(peaks[k]+budget[k] < _limit(k) for k in peaks) else "unknown"


def discrete_verdict(confirmed, *, independent=None):
    """Обычные сводки и внешние JSON не передают объект independent."""
    if confirmed:
        return "rejected"
    return "unknown" if independent is None else _complete(independent)
