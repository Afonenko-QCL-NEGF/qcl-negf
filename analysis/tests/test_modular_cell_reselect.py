"""Одна перестройка опоры, без повторного вызова функции Грина."""
from bisect import bisect_left
from copy import deepcopy
import json
import math

import numpy as np
import pytest

from qcl_negf_results.modular_cell_candidates import _modes
from qcl_negf_results.modular_cell_limits import cell_limits, verify_cell_limits
from qcl_negf_results.modular_cell_panels import panel_layout, panel_rules
from qcl_negf_results.modular_cell_reselect import verify_cell_reselect
from test_modular_cell_candidates import _case, _point, _record


def _setup(points, level=6, *, phase=None):
    b, o, _, _ = panel_layout(points, level)
    rules = panel_rules(b, o, level)
    p = dict(bounds=b, orders=o, distinct=rules.distinct)
    grid = [-.5, *(x for x, _ in rules.high), .5]
    target = 0. if phase is None else phase
    i = max(1, bisect_left(grid, target))
    gap = dict(e=1, k=1, component=1, left=grid[i-1], right=grid[i], phase=target,
               lower=0. if phase is None else .01, flag=phase is not None)
    caps = [dict(e=1, k=1, component=1, cap=1., value=0.) for _ in rules.low]
    return p, dict(invalid=0, gap=gap, limits=caps), rules


def _report(p, rules, action, level=6, *, donor=0, receiver=0, panel=0, index=0, halves=0):
    b, o = p["bounds"].copy(), p["orders"].copy()
    if action == "shrink":
        x = rules.low[index-1][0]
        r = (b[panel]-b[panel-1])/(2**(halves+1))
        b[panel-1:panel+1] = [x-r, x+r]
    if action == "redistribute":
        o[donor-1] -= 4
        o[receiver-1] += 4
    final = panel_rules(b, o, level)
    cost = sum(x != 0. for x, _ in rules.low)+final.distinct
    return dict(action=action, panel=panel, index=index, halves=halves, donor=donor, receiver=receiver,
                bounds=b, orders=o, count=cost, distinct=final.distinct,
                changed=action in ("shrink", "redistribute"), coverage_verified=False)


def _line(gamma, level):
    # Две одинаковые точные дуги для нормированной линии в t=2φ на [−1,1].
    mass = 2*math.atan(1./gamma)/math.pi
    second = 2*gamma/math.pi-gamma**2*mass
    points = []
    matrix = np.asarray([mass, 0., second]).reshape(3, 1, 1)
    _modes(points, 1, 1, matrix, 0., 1., set())
    points.sort(key=lambda c: (-c["score"], c["phase"], c["spread"]))
    p, _, rules = _setup(points, level)
    t = dict(axes=dict(nz=1, ne=1, nk=1, step=2*math.pi), model=dict(representation="bdd_coordinates"),
             projector_re=[1.], projector_im=[0.])
    arc = np.full((1, 1, 1, 1), mass, dtype=complex)
    moments = {name+"_m"+str(i+1): np.full_like(arc, v)
               for name in ("high", "low") for i, v in enumerate([0., second])}

    def density(x):
        return 2*gamma/math.pi/(4*x*x+gamma*gamma)

    direct = dict(L=np.full_like(arc, density(0.)), P=np.zeros_like(arc))
    values = np.asarray([density(x) for x, _ in rules.low])
    values = np.broadcast_to(values, (2, 1, 1, len(values)))
    args = (t, arc, arc, moments, direct, values, rules)
    result = cell_limits(*args, scale=1.)
    assert verify_cell_limits(*args, result, scale=1.)["verification"]
    return p, points, result, rules, density, mass


@pytest.mark.parametrize("level,gamma,action", [
    (5, .001, "blocked"), (6, .001, "shrink"), (7, .001, "kept"), (8, .001, "kept"),
    (5, 1., "kept"), (6, 1., "kept"), (7, 1., "kept"), (8, 1., "kept")])
def test_lorentzian_width_and_actual_budget(level, gamma, action):
    p, marks, limits, old, density, mass = _line(gamma, level)
    fields = dict(panel=5, index=12, halves=1) if action == "shrink" else {}
    saved = _report(p, old, action, level, **fields)
    final = panel_rules(saved["bounds"], saved["orders"], level)
    nodes, weights = map(list, zip(*final.high, strict=True))
    got = verify_cell_reselect(p, marks, limits, saved, level, nodes=nodes, weights=weights)
    assert got["verification"] and got["selection_verified"] and not got["coverage_verified"]
    assert got["unverified"] == [] and got["action"] == action
    assert got["counts"]["before"] == got["counts"]["after"] == old.max_real
    assert got["counts"]["charge"] == len(final.high) == len(old.high)
    assert got["counts"]["distinct"] == final.distinct
    assert not set(x for x, _ in final.shifted).intersection([0., *(x for x, _ in old.low)])
    assert json.loads(json.dumps(got, allow_nan=False)) == got
    if action == "shrink":
        assert (saved["count"], saved["distinct"]) == (141, 119)
        error = abs(math.fsum(w*density(x) for x, w in final.high)-mass)
        assert .017 < error < .018
    if level == 5 and gamma == .001:
        # Уменьшение ошибки одной линии не оправдывает отнятого разрешения у соседних.
        ix = next(i+1 for i, (x, _) in enumerate(old.low) if x == 0.)
        alternate = _report(p, old, "shrink", level, panel=3, index=ix, halves=4)
        with pytest.raises(ValueError, match="action"):
            verify_cell_reselect(p, marks, limits, alternate, level)


def _gap_example():
    points = [dict(phase=x, spread=.001, score=1.) for x in (-.24, -.22)]
    p, limits, rule = _setup(points, phase=.1)
    result = _report(p, rule, "redistribute", donor=4, receiver=6)
    return p, points, limits, result


def test_geo_first_safe_donor_and_invalid_override():
    p, points, limits, result = _gap_example()
    assert p["orders"] == [3, 7, 7, 7, 7, 23, 3]
    assert result["orders"] == [3, 7, 7, 3, 7, 27, 3]
    report = verify_cell_reselect(p, points, limits, result, 6)
    assert report["verification"] and report["changed"]
    assert report["unverified"] == ["final_high_measure"]
    old = panel_rules(p["bounds"], p["orders"], 6)
    for donor in (2, 3, 5):
        wrong = _report(p, old, "redistribute", donor=donor, receiver=6)
        with pytest.raises(ValueError, match="action"):
            verify_cell_reselect(p, points, limits, wrong, 6)
    limits["invalid"] = 1
    with pytest.raises(ValueError, match="action"):
        verify_cell_reselect(p, points, limits, result, 6)
    invalid = _report(p, old, "invalid")
    assert verify_cell_reselect(p, points, limits, invalid, 6)["action"] == "invalid"


@pytest.mark.parametrize("phase", [None, .1])
def test_noncentral_overload_cannot_be_removed_or_replaced_by_a_gap(phase):
    points = [dict(phase=x, spread=.001, score=1.) for x in (-.24, -.22)]
    p, limits, old = _setup(points, phase=phase)
    limits["limits"][0].update(value=1., cap=.1*old.low[0][1])
    saved = _report(p, old, "blocked")
    assert verify_cell_reselect(p, points, limits, saved, 6)["verification"]
    wrong = _report(p, old, "redistribute", donor=4, receiver=6)
    with pytest.raises(ValueError, match="action"):
        verify_cell_reselect(p, points, limits, wrong, 6)


def _marks(xs):
    return [_point(2*x, 1./i, .001, e=i) for i, x in enumerate(xs, 1)]


@pytest.mark.parametrize("n,donor", [(3, 2), (4, 4), (6, 0)])
def test_omitted_marks_protect_real_gaps(n, donor):
    marks = _marks([-.24, -.22, -.1, -.37, -.23, -.16][:n])
    p, limits, old = _setup(marks, phase=.1)
    assert p["orders"] == [3, 7, 7, 7, 7, 7, 7, 7, 3]
    saved = (_report(p, old, "redistribute", donor=donor, receiver=8) if donor
             else _report(p, old, "blocked"))
    assert verify_cell_reselect(p, marks, limits, saved, 6)["verification"]
    for i in [2, 4]:
        if i != donor:
            wrong = _report(p, old, "redistribute", donor=i, receiver=8)
            with pytest.raises(ValueError, match="action"):
                verify_cell_reselect(p, marks, limits, wrong, 6)


def test_partial_preparation_enforces_geometry_but_not_unknown_priority():
    # Слабая девятая отметка меняет допустимого донора. В краткой записи
    # восемь лучших покрывают все выбранные панели, но теряют эту отметку.
    marks = _marks([-.24, -.22, -.1, -.24, -.22, -.1, -.24, -.22, -.37])
    _, limits, old = _setup(marks, phase=.1)
    data = _case(ne=9, nk=1, level=6)
    p = _record(data, marks)
    assert p["summary"]["retained"] == 9 and p["omitted"] == 1
    saved = _report(p, old, "redistribute", donor=4, receiver=8)
    assert verify_cell_reselect(p, marks, limits, saved, 6)["verification"]
    partial = verify_cell_reselect(p, None, limits, saved, 6)
    assert not partial["verification"] and not partial["selection_verified"]
    assert partial["candidates_checked"] == 8 and partial["retained"] == 9
    assert "retained_candidate_selection" in partial["unverified"]
    with pytest.raises(ValueError, match="incomplete candidates"):
        verify_cell_reselect(p, marks[:8], limits, saved, 6)
    wrong = _report(p, old, "redistribute", donor=2, receiver=8)
    assert not verify_cell_reselect(p, None, limits, wrong, 6)["verification"]
    with pytest.raises(ValueError, match="action"):
        verify_cell_reselect(p, marks, limits, wrong, 6)
    with pytest.raises(ValueError, match="price"):
        verify_cell_reselect(p, None, limits, dict(saved, count=saved["distinct"]), 6)
    with pytest.raises(ValueError, match="action"):
        verify_cell_reselect(p, None, limits, dict(saved, receiver=7), 6)
    with pytest.raises(ValueError, match="priority"):
        verify_cell_reselect(p, marks[::-1], limits, saved, 6)
    with pytest.raises(ValueError, match="chosen"):
        verify_cell_reselect(dict(p, chosen=p["chosen"][1:]), marks, limits, saved, 6)
    short = _record(data, marks[:8])
    assert verify_cell_reselect(short, None, limits, wrong, 6)["verification"]


@pytest.mark.parametrize("part", [
    "count", "distinct", "charge", "bounds", "orders", "halves", "index", "action", "coverage", "changed",
    "type", "extra", "level", "pilot_count", "invalid", "cap", "value", "location", "component",
    "gap_left", "gap_value", "gap_centre", "gap_type", "grid", "node", "weight", "hidden"])
def test_negative_signals_report_and_measure(part):
    p, points, limits, result = _gap_example()
    final = panel_rules(result["bounds"], result["orders"], 6)
    nodes, weights = map(list, zip(*final.high, strict=True))
    level = 6
    row, gap = limits["limits"][0], limits["gap"]
    if part in ("count", "distinct", "halves", "index"):
        result[part] += 1
    elif part == "charge":
        p0, _, rule = _setup([], level, phase=.1)
        result = _report(p0, rule, "kept")
    elif part == "bounds":
        result["bounds"][2] = math.nextafter(result["bounds"][2], 0.)
    elif part == "orders":
        result["orders"] = p["orders"]
    elif part == "action":
        result["action"] = "shrink"
    elif part == "coverage":
        result["coverage_verified"] = True
    elif part == "changed":
        result["changed"] = False
    elif part == "type":
        result["panel"] = False
    elif part == "extra":
        result["status"] = "ok"
    elif part == "level":
        level = 7
    elif part == "pilot_count":
        limits["limits"].pop()
    elif part == "invalid":
        limits["invalid"] = True
    elif part == "cap":
        row["cap"] = 1.01
    elif part == "value":
        row["cap"] = .9
    elif part == "location":
        row["k"] = 0
    elif part == "component":
        row["component"] = True
    elif part == "gap_left":
        gap["left"] = -.5
    elif part == "gap_value":
        gap["lower"] = 0.
    elif part == "gap_centre":
        gap["phase"] = gap["right"]
    elif part == "gap_type":
        gap["flag"] = 1
    elif part == "grid":
        p["bounds"][2] += 1.e-5
    elif part == "node":
        nodes[2] += 1.e-8
    elif part == "weight":
        weights[2] += 1.e-8
        weights[3] -= 1.e-8
    else:
        nodes = None
    with pytest.raises(ValueError):
        verify_cell_reselect(p, points, limits, result, level, nodes=nodes, weights=weights)


def test_two_excesses_and_stale_half_step():
    p, marks, limits, old, _, _ = _line(.001, 6)
    state = deepcopy((p, marks, limits))
    saved = _report(p, old, "shrink", panel=5, index=12, halves=1)
    assert old.high[old.low_index[11]][1] < limits["limits"][11]["cap"] < old.low[11][1]
    verify_cell_reselect(p, marks, limits, saved, 6)
    assert (p, marks, limits) == state
    for changes in (dict(halves=2), dict(panel=3), dict(index=11)):
        with pytest.raises(ValueError, match="action"):
            verify_cell_reselect(p, marks, limits, dict(saved, **changes), 6)
    blocked = _report(p, old, "blocked")
    limits["limits"][0].update(value=.1, cap=old.low[0][1]*(1.-1.e-6))
    with pytest.raises(ValueError, match="action"):
        verify_cell_reselect(p, marks, limits, saved, 6)
    assert verify_cell_reselect(p, marks, limits, blocked, 6)["verification"]
    original = state[-1]
    original["limits"][11]["cap"] = 0.
    assert verify_cell_reselect(p, marks, original, blocked, 6)["verification"]


def test_unresolved_weight_rounding_is_not_a_positive_decision():
    p, marks, limits, old, _, _ = _line(.001, 6)
    limits["limits"][11]["cap"] = old.low[11][1]*(1.-128*math.ulp(1.))
    for report in (_report(p, old, "kept"), _report(p, old, "shrink", panel=5, index=12, halves=1)):
        checked = verify_cell_reselect(p, marks, limits, report, 6)
        assert not checked["selection_verified"] and "pilot_limit" in checked["rounding"]
    with pytest.raises(ValueError, match="action"):
        verify_cell_reselect(p, marks, limits, _report(p, old, "invalid"), 6)
