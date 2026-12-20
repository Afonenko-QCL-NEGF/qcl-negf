"""Полная модельная регрессия арифметики допуска. Не пример принятого расчёта QCL."""
from dataclasses import replace
from fractions import Fraction as Q
from functools import lru_cache
import hashlib

import pytest

from qcl_negf_results import equilibrium_bdd_acceptance as gate
from qcl_negf_results.equilibrium_bdd_bounds import replay_interval
from qcl_negf_results.equilibrium_bdd_decision import classify_metrics
from qcl_negf_results.equilibrium_bdd_faces import face_metrics
from qcl_negf_results.equilibrium_bdd_history import AMPS, POWER


def sha(*parts):
    return hashlib.sha256(repr(parts).encode()).digest()


def exact(x):
    return gate._Bound(Q(x), Q(0), Q(0), Q(0))


def signal(name, *values):
    return gate._Observation(name, tuple(map(Q, values)), tuple(map(exact, values)))


def panels(edges, order):
    """Два точных порядка для линейной функции, включая смещённое разбиение."""
    for a, b in zip(edges, edges[1:]):
        if order == 2:
            yield (a+b)/2, b-a
        else:
            assert order == 4
            yield a, (b-a)/6
            yield (a+b)/2, 4*(b-a)/6
            yield b, (b-a)/6


def spectral(e, u):
    # Две ортогональные координаты с одинаковой полной мерой.
    # Плотность точно нулевая вне прямоугольника. Внешних атомов нет.
    if abs(e) > 1 or not 0 <= u <= 1:
        return Q(0)
    return (1+e/4)*(1+(u-Q(1, 2))/4)/2


@lru_cache(maxsize=32)
def finite(f, voltage, order, edges, anchor, tests):
    """Конечная задача с двумя ячейками, двумя кольцами и пятью каналами.

    Полная матрица спектра пропорциональна I. Суммы с точными весами
    совпадают с интегралом линейной по каждой координате плотности.
    Оба заполнения вычисляются раздельно, с суммой, равной единице.
    """
    s = sum(spectral(e, u)*w*v for e, w in panels(edges[0], order[0])
            for u, v in panels(edges[1], order[1]))
    a = (f, 1-f)
    lo = tuple(s*x for x in a)
    hi = tuple(s*(1-x) for x in a)
    closure = max(abs(x+y-s) for x, y in zip(lo, hi, strict=True))
    direct, contour = sum(lo), sum(s*x for x in a)
    # Поток поля не ограничен по модулю. Работа компенсируется на обоих входах.
    j = Q(20) if voltage else Q(0)
    flux = -voltage*j
    fresh = sum(flux/5 for _ in range(5))
    p = voltage*j
    power = (flux-fresh, p+flux, p+flux, p+fresh)
    rows = [signal("number", contour-1), signal("direct_number", direct-1),
            signal("number_difference", contour-direct), signal("profile_L1", sum(
                abs(s*x-y) for x, y in zip(a, lo, strict=True))),
            signal("spectrum", abs(s-1), abs(s-1)), signal("psd", max(0, -min(*lo, *hi)), 0),
            signal("spread", j, j, j), signal("vertex_spread", j, j, j),
            signal("vertex_continuity", flux-fresh), signal("vertex_work_used", p+flux),
            signal("vertex_work_fresh", p+fresh)]
    rows += [signal(name, closure) for name in gate._MATRIX_KEYS
             if not (anchor and name in ("r_green", "r_l", "r_u"))]
    rows += [signal(name, 0) for name in ("poisson", "mean", "delta_U", "voltage")]
    rows += [signal(name, j-j) for name in AMPS[1:]]
    rows += [signal(name, v) for name, v in zip(POWER, power, strict=True)]
    rates, kin = [[], [], []], [[], []]
    for phase in tests:
        for ring in range(2):
            gamma = spectral(phase, Q(ring, 2)+phase/2)
            n, h = gamma*a[ring], gamma*(1-a[ring])
            kin[0].append(n-gamma*a[ring])
            kin[1].append(h-gamma*(1-a[ring]))
            for rate, parts in zip((n, h, gamma), rates, strict=True):
                channels = [rate/5]*5
                parts.extend([rate/5-x for x in channels]+[rate-sum(channels)])
    rows += [signal(name, *array) for name, array in zip(gate._PROBES, rates, strict=True)]
    rows += [signal(name, *array) for name, array in zip(gate._INTER_K, kin, strict=True)]
    if not voltage:
        kms = [(1-x)*l/5-x*h/5 for l, h, x in zip(lo, hi, a, strict=True) for _ in range(5)]
        rows += [signal("KMS", *kms), signal("fA", *(l-x*s for l, x in zip(lo, a, strict=True))),
                 signal("fbA", *(h-(1-x)*s for h, x in zip(hi, a, strict=True))),
                 signal("maximum_current", j, j, j)]
    return tuple(rows)


def run(tag, grid, *, f=Q(1, 4), restart=None):
    levels = grid.levels
    potential = Q(1, 100)
    z = sha("zero", f, grid)
    r = sha("field", potential, grid)
    outer = (gate._Outer(Q(0), Q(0), Q(0), Q(0)),)*2

    def step(v, i):
        state = r if v else z
        site = gate._Site(grid, i, v, Q(0), state, state)
        rules = []
        for order, part in ((2, Q(1, 2)), (4, Q(1, 2)), (4, Q(1, 3))):
            edges = ((Q(-1), 2*part-1, Q(1)), (Q(0), part, Q(1)))
            spec = (order, order)
            hold = (Q(1, 7), Q(4, 7))
            data = finite(Q(1, 2) if v else f, v, spec, edges, i == 0, hold)
            rules.append(gate._Rule(site, spec, edges, data, outer, (Q(1, 2),), hold))
        return gate._Step(site, Q(1), Q(0), tuple(rules))

    origin = 2 if restart else 13
    entry = tuple(map(exact, (f, 1-f)))
    start = gate._Start(r if restart else z, r, r, entry, entry, ((exact(0),)*5,)*3)
    return gate._Run(sha(tag, levels), restart, tuple(step(Q(0), i) for i in range(6)), start,
                     tuple(step(potential, i) for i in range(origin, origin+8)))


@pytest.fixture(scope="module")
def proof():
    grid = gate._Grid(sha("physics"), sha("measure"), sha("frame"), (1,)*len(gate.REFINEMENTS), 3, 2)
    a = run("main", grid)
    restart = gate._Repeat(a.summary, run("restart", grid, restart=a.summary), ((exact(0),)*14,)*8)
    second = gate._Repeat(a.summary, run("second", grid, f=Q(3, 4)), ((exact(0),)*14,))
    refinements = []
    errors = tuple((k, Q(0)) for k in gate._run(a)[0])
    for i, key in enumerate(gate.REFINEMENTS):
        other = replace(grid, measure=sha(key), levels=tuple(1+int(i == j) for j in range(len(grid.levels))))
        refinements.append(gate._Refinement(a.summary, run(key, other), key, errors))
    return gate._Proof(a, restart, second, tuple(refinements))


def decide(proof):
    return gate.discrete_verdict([], independent=proof)


def change(proof, fn, *, zero=False, step=3):
    key = "zero" if zero else "field"
    series = list(getattr(proof.original, key))
    series[step] = fn(series[step])
    return replace(proof, original=replace(proof.original, **{key: tuple(series)}))


def change_signals(proof, name, fn, **kw):
    def edit(row):
        return replace(row, rules=tuple(replace(r, signals=tuple(
            fn(s) if s.name == name else s for s in r.signals)) for r in row.rules))
    return change(proof, edit, **kw)


def test_complete_model(proof):
    assert decide(proof) == "accepted"
    assert gate.discrete_verdict(["zero_direct_number"], independent=proof) == "rejected"
    assert gate.discrete_verdict([]) == "unknown"
    assert decide(replace(proof, refinements=proof.refinements[:-1])) == "unknown"


@pytest.mark.parametrize("name,zero", [("r_Sn", True), ("r_Sp", False), ("r_Gamma", False),
    ("inter_K_n", False), ("inter_K_p", True), ("spread", False), ("vertex_spread", False),
    ("vertex_work_fresh", False),
    ("field_plus_used", False), ("seam_power", False), ("maximum_current", True),
    ("direct_number", True), ("psd", True), ("KMS", True), ("spectrum", True),
    ("poisson", False), ("r_l", True), ("r_u", False), ("vertex_continuity", False)])
def test_one_failed_step(proof, name, zero):
    def bad(s):
        return signal(s.name, *(s.replay[:-1]+(s.replay[-1]+1,)))
    assert decide(change_signals(proof, name, bad, zero=zero)) == "rejected"


@pytest.mark.parametrize("key", ["pole_mass", "tail_mass", "pole_occupation", "tail_occupation"])
def test_outer_measure_and_uncertain_integral(proof, key):
    def edit(row):
        return replace(row, rules=tuple(replace(r, outer=(r.outer[0],
            replace(r.outer[1], **{key: Q(1, 10)}))) for r in row.rules))
    assert decide(change(proof, edit)) == "unknown"


@pytest.mark.parametrize("damage", ["state", "fit", "holdout", "channel", "phase", "site", "outside",
                                    "origin", "profile", "filling", "grid", "steps", "mixing", "field"])
def test_invalid_or_unrelated(proof, damage):
    def rows(row):
        a, b, c = row.rules
        if damage == "fit":
            return replace(row, transfer=Q(1, 10**16))
        if damage == "mixing":
            return replace(row, mixing=Q(9, 10))
        if damage == "site":
            return replace(row, site=replace(row.site, mu=Q(1, 1000)))
        if damage == "state":
            c = replace(c, site=replace(c.site, used=sha("foreign")))
        if damage == "holdout":
            c = replace(c, fit_phases=c.held_out)
        if damage == "phase":
            c = replace(c, edges=b.edges)
        if damage == "outside":
            c = replace(c, outer=())
        if damage == "channel":
            c = replace(c, signals=tuple(x for x in c.signals if x.name != "r_Sn"))
        return replace(row, rules=(a, b, c))

    p, s = proof.original, proof.second
    if damage == "origin":
        bad = replace(proof, restart=replace(proof.restart, source=sha("wrong")))
    elif damage in ("profile", "filling"):
        start = replace(s.trial.start, **{damage: getattr(p.start, damage)})
        bad = replace(proof, second=replace(s, trial=replace(s.trial, start=start)))
    elif damage == "grid":
        bad = replace(proof, refinements=(replace(proof.refinements[0], axis="k"), *proof.refinements[1:]))
    elif damage in ("steps", "field"):
        short = replace(p, zero=p.zero[:-1]) if damage == "steps" else replace(p, field=p.field[:-1])
        bad = replace(proof, original=short)
    else:
        bad = change(proof, rows)
    with pytest.raises(ValueError):
        decide(bad)


def test_equal_guard_is_not_a_proof_and_input_is_not_a_report(proof):
    m = dict(value=4e-15, limit=1e-10, replay_guard=1e-10)
    assert classify_metrics({"number": m}) == ([], ["number"])
    assert replay_interval(m)[1] > m["limit"]
    with pytest.raises(ValueError):
        decide({"passed": True, "value": 0.})
    def loose(s):
        return replace(s, components=(replace(s.components[0], integration=Q("5e-11")),))
    assert decide(change_signals(proof, "number", loose)) == "unknown"


def test_current_and_correction_are_separate():
    row = dict(voltage_mV=0., current_A_cm2=25., balance=dict(collision_fresh=0., spread=1., fresh=0., used=0.),
               face_trace=dict(faces_nm=[0., 1., 2.], bdd=[25., 26., 25.], first=[1., -1.], second=[1., -1.],
                               flux=[0.]*3, power_first=[0.]*2, power_second=[0.]*2,
                               work_bdd=0., work_correction=0.))
    m = face_metrics(row)
    assert m["spread"] == m["correction_peak"] == 1 and m["vertex_spread"] == 0
    assert m["vertex_continuity"] == 0
    row["face_trace"]["first"][0] = 0.
    with pytest.raises(ValueError, match="traces"):
        face_metrics(row)


@pytest.mark.parametrize("measured", ["0.001670678", "0.004069446"])
def test_held_out_140K_counterexample_with_exact_charge(proof, measured):
    # Проверяем порог по известным отказам, физическую задачу не повторяем.
    def replace_one_channel(s):
        return signal(s.name, Q(measured), *s.replay[1:])
    assert decide(change_signals(proof, "r_Sn", replace_one_channel)) == "rejected"


def test_reproduction_and_distinct_grids(proof):
    bad = replace(proof.restart, differences=((exact(Q("1.1e-10")),)*14,)*8)
    assert decide(replace(proof, restart=bad)) == "unknown"
    # Сдвиг всех токов сохраняет размах, но не даёт воспроизведения.
    other = replace(proof, original=proof.restart.trial)
    other = change_signals(other, "spread", lambda s: signal(s.name, 50, 50, 50))
    assert decide(replace(proof, restart=replace(proof.restart, trial=other.original))) == "unknown"
    # Один и тот же вариант сетки не должен закрыть два направления.
    with pytest.raises(ValueError):
        decide(replace(proof, refinements=proof.refinements[:-1]+(proof.refinements[0],)))


def test_refinement_errors_accumulate(proof):
    def edit(item):
        errors = tuple((k, Q("9e-12") if k=="number" else e) for k, e in item.errors)
        return replace(item, errors=errors)
    assert decide(replace(proof, refinements=tuple(map(edit, proof.refinements)))) == "unknown"


def test_full_spectrum_uses_offdiagonal_elements_and_outward_rounding():
    from qcl_negf_results.equilibrium_bdd_bounds import _sampled

    matrix = dict(real=[[1., .003], [.003, 1.]], imag=[[0., .004], [-.004, 0.]])
    r = _sampled(matrix, 2)
    lo, hi = r["relative_frobenius"]
    assert .001 < lo <= hi
    assert Q(lo)**2 <= Q(.003)**2+Q(.004)**2 <= Q(hi)**2
    assert Q(r["hermitian_eigenvalue_lower"]) <= 1-Q(.003)-Q(.004)


def test_wrong_grid_and_sources_do_not_pass(proof):
    first = proof.original
    broken = replace(first.start, handoff=((exact(1),)*5,)*3)
    with pytest.raises(ValueError, match="transfer"):
        decide(replace(proof, original=replace(first, start=broken)))
    with pytest.raises(ValueError):
        decide(change(proof, lambda row: replace(row, site=replace(row.site,
            grid=replace(row.site.grid, eta=Q(1, 100000))))))


def test_equal_guard_is_preserved_in_archived_decisions():
    from qcl_negf_results.equilibrium_bdd_evidence import validate_metrics

    metric = dict(value=1.e-16, replay_guard=1.e-10, unit="N0", step=1, limit=1.e-10)
    validate_metrics(dict(number=metric))
    with pytest.raises(ValueError, match="guard"):
        validate_metrics(dict(number=dict(metric, replay_guard=1.e-15)))
