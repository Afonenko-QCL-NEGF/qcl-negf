"""Явный лимит каталога не меняет цены фаз и не доказывает полноту спектра."""
from copy import deepcopy
import math

import pytest

from qcl_negf_results.modular import verify_modular
from qcl_negf_results.modular_cell_candidates import verify_candidates
from qcl_negf_results.modular_cell_history import verify_cell_history
from qcl_negf_results.modular_cell_panels import _near_node, candidate_limit, candidate_plan, pilot_plan
from qcl_negf_results.modular_cell_refinement import pilot_history
from qcl_negf_results.modular_cell_reselect import verify_cell_reselect
from qcl_negf_results.modular_cells import centre_operator, verify_cell_plan
from qcl_negf_results.modular_offgrid import _resources
from test_modular import _cli, _publish, _read, _sha, _toml
from test_modular_cell_candidates import _atom, _case, _point, _record
from test_modular_cell_joint_la import _joint
from test_modular_cell_refinement import _case as _pilot
from test_modular_cell_reselect import _report, _setup
from test_modular_cell_support import _journal, _signed


_KEY = "cell_candidate_limit"
_PARTS = ("request", "operator", "iteration")


def _options(value):
    return {k: dict(quadrature="adaptive", cell_rule="resonance", cell_moments=True,
                    cell_candidate_limit=value) for k in _PARTS}


def test_effective_limit_and_accounted_storage():
    assert candidate_limit({}) == 4096
    old, memory = candidate_plan(7, 147, 2)
    assert old == 4096
    for limit in (6762, 8192, 2**63-1):
        assert candidate_limit(_options(limit)) == limit
        cap, larger = candidate_plan(7, 147, 2, cell_candidate_limit=limit)
        assert cap == 6762 and larger-memory == 2666*1024
        nodes, reserve = pilot_plan(7, 147, 2, 6, cap)
        assert nodes == 31 and reserve == 16*8*147*2*31+256*6762+2**21
        assert reserve-pilot_plan(7, 147, 2, 6, old)[1] == 2666*256
    assert candidate_plan(7, 147*3, 2, cell_candidate_limit=8192)[0] == 8192
    assert candidate_plan(7, 147, 2, cell_candidate_limit=1)[0] == 1
    with pytest.raises(ValueError, match="address space"):
        candidate_plan(7, 2**52, 1, cell_candidate_limit=2**63-1)
    # Оценка для большой сетки не требует хранения массива отметок.
    assert candidate_plan(11, 5379, 4, cell_candidate_limit=140000) == (140000, 144622592)
    assert pilot_plan(11, 5379, 4, 6, 140000) == (31, 166000384)


@pytest.mark.parametrize("value", [True, False, 0, -1, 1., 8192., "8192", 2**63, None])
def test_limit_is_an_explicit_positive_int(value):
    with pytest.raises(ValueError, match="candidate limit"):
        candidate_plan(2, 3, 4, cell_candidate_limit=value)
    with pytest.raises(ValueError, match="candidate limit"):
        candidate_limit(_options(value))


@pytest.mark.parametrize("section", _PARTS)
def test_all_three_signatures_bind_the_request(section):
    for key, value in ((_KEY, 4096), (_KEY, 8192.), ("quadrature", "centres"),
                       ("cell_rule", "fejer2"), ("cell_moments", 1)):
        t = _options(8192)
        t[section][key] = value
        with pytest.raises(ValueError, match="candidate limit"):
            candidate_limit(t)
    t = _options(4096)
    del t[section][_KEY]
    with pytest.raises(ValueError, match="markers"):
        candidate_limit(t)
    for field in ("candidate_capacity", "candidate_bytes"):
        t = _options(4096)
        t[section][field] = 4096
        with pytest.raises(ValueError, match="markers"):
            candidate_limit(t)
    for extra in ({_KEY: 4096}, dict(plan={_KEY: 4096}), dict(storage={_KEY: 4096}),
                  dict(plan=dict(cell={_KEY: 4096}))):
        with pytest.raises(ValueError, match="markers"):
            candidate_limit({**_options(4096), **extra})


def _limited(t, limit=1):
    t["request"], t["iteration"] = dict(t["operator"]), dict(t["operator"])
    for k in _PARTS:
        t[k][_KEY] = limit
    plan = t["plan"]["cell"]
    plan.update(candidate_capacity=limit, candidate_bytes=2**20+16*(64*4+512*2)+1024*limit)


def test_two_analytic_lines_one_retained():
    data = _case()
    t = data[0]
    _limited(t)
    _atom(data, .25, e=1)
    _atom(data, -.5, e=2)
    scale = math.sqrt(2.)
    best = _point(-.5, .5/scale, math.sqrt(256*math.ulp(1.)*scale), e=2)
    panels = _record(data, [best])
    panels["summary"].update(count=2, dropped=1, score_sum=(.5+.40625)/scale, status=8)
    result = verify_candidates(*data, panels, retained=[best])
    assert result["candidate_capacity"] == result[_KEY] == 1
    assert result["summary"]["retained"] == result["summary"]["dropped"] == 1
    assert result["summary"]["status"] == 8 and result["summary"]["top"][0]["e"] == 2
    assert "dropped" in result["limits"] and result["coverage_verified"] is False
    for points in ([], [best, best]):
        with pytest.raises(ValueError, match="retained count"):
            verify_candidates(*data, panels, retained=points)
    for field, value in (("status", 0), ("retained", True), ("count", 1), ("dropped", 0)):
        wrong = deepcopy(panels)
        wrong["summary"][field] = value
        with pytest.raises(ValueError):
            verify_candidates(*data, wrong)
    t["plan"]["cell"]["candidate_capacity"] = True
    with pytest.raises(ValueError, match="candidate plan"):
        verify_candidates(*data, panels)


def test_equal_scores_on_opposite_sides_of_the_cutoff():
    data = _case()
    _limited(data[0])
    _atom(data, -.5, e=1)
    _atom(data, .5, e=2)
    scale = math.sqrt(2.)
    score = .5/scale
    width = math.sqrt(256*math.ulp(1.)*scale)
    # При точном равенстве первой идёт отрицательная фаза. Округление
    # второго веса на 1 ulp допустимо только при наличии этой линии.
    for e in (1, 2, 3):
        chosen = _point(-.5 if e == 1 else .5, score if e == 1 else math.nextafter(score, 1.), width, e=e)
        p = _record(data, [chosen])
        p["summary"].update(count=2, dropped=1, status=8, score_sum=score+chosen["score"])
        if e == 3:
            with pytest.raises(ValueError, match="candidate top"):
                verify_candidates(*data, p, retained=[chosen])
            continue
        out = verify_candidates(*data, p, retained=[chosen])
        assert out["summary"]["top"][0]["e"] == 1
        if e == 1:
            assert not out["differences"]
        else:
            assert not out["verification"] and "retained_points" in out["differences"]


def test_equal_score_cannot_hide_a_duplicate_below_top_eight():
    data = _case(ne=10, nk=1, level=6)
    _limited(data[0], 9)
    scale = math.sqrt(2.)
    score = .40625/scale
    width = math.sqrt(256*math.ulp(1.)*scale)
    for e in range(1, 11):
        _atom(data, .25, e=e)
    records = [_point(.25, score, width, e=e) for e in range(1, 11)]
    p = _record(data, records[:9])
    p["summary"].update(count=10, status=8, dropped=1, score_sum=10*score)
    out = verify_candidates(*data, p, retained=records[:9])
    assert not out["differences"]
    # При пограничной ничьей другая энергия возможна, но та же линия
    # одной и той же ячейки не может попасть в список дважды.
    other = verify_candidates(*data, p, retained=records[:8]+records[9:])
    assert not other["verification"] and "retained_points" in other["differences"]
    with pytest.raises(ValueError, match="retained_points at e=8"):
        verify_candidates(*data, p, retained=records[:8]+records[7:8])


def test_rounding_interval_still_checks_all_neighbours():
    eps = math.ulp(1.)
    grid = tuple(.25+i*eps for i in (-8, -4, -1, 0, 3, 5, 6, 12))
    for x in (0., .25, .25-3*eps, .25+4*eps, .5):
        for ignored in ((), {grid[3]}, set(grid[2:]), set(grid)):
            expected = any(abs(x-v) <= 4*eps and v not in ignored for v in grid)
            assert _near_node(grid, x, ignored) == expected


@pytest.mark.parametrize("free, compact", [(False, False), (False, True), (True, False)])
def test_summary_retains_the_dropped_gate(free, compact):
    op, row = _journal(free=free, compact=compact)
    op[_KEY] = 1
    info = row["cell"]
    info["panels"]["summary"].update(count=2, dropped=1, score_sum=.10, status=8)
    failures = info["history"][0]["failures"]
    failures.insert(0, "panel_resolution")
    assert verify_cell_history(op, row, free=free, compact=compact) == info.get("gates", [])
    with pytest.raises(ValueError, match="cardinality"):
        verify_cell_history(dict(op, cell_candidate_limit=2), row, free=free, compact=compact)
    failures.remove("panel_resolution")
    with pytest.raises(ValueError, match="level failures"):
        verify_cell_history(op, row, free=free, compact=compact)


def test_pilot_above_the_old_limit_with_identical_phase():
    # Много различных энергий, одна фаза. Число панелей и узлов не растёт.
    n = 4097
    marks = [_point(0., 1./e, .001, e=e) for e in range(1, n+1)]
    p, stats, rule = _setup(marks[:1])
    decision = _report(p, rule, "kept")
    p.update(chosen=marks[:1], summary=dict(top=marks[:8], count=n, retained=n, dropped=0, status=0))
    data = dict(level=6, panels=p, refinement=dict(stats, decision=decision))
    axes = dict(nz=2, ne=n, nk=1)
    assert pilot_history(data, axes, cell_candidate_limit=8192) == rule
    with pytest.raises(ValueError, match="catalogue"):
        pilot_history(data, axes)
    result = verify_cell_reselect(p, marks, stats, decision, 6, candidate_capacity=8192)
    assert result["candidates_checked"] == result["retained"] == n
    assert result["counts"]["before"] == result["counts"]["after"] == rule.max_real
    assert not result["coverage_verified"]
    with pytest.raises(ValueError, match="incomplete"):
        verify_cell_reselect(p, marks[:4096], stats, decision, 6, candidate_capacity=8192)


def _resize(t, value):
    for k in _PARTS:
        t[k][_KEY] = value
    p, env = t["plan"], t["environment"]
    cell = p["cell"]
    delta = min(value, 22*p["ne"])-cell["candidate_capacity"]
    cell["candidate_capacity"] += delta
    cell["candidate_bytes"] += 1024*delta
    memory = 1024*delta
    if "pilot_bytes" in cell:
        cell["pilot_bytes"] += 256*delta
        env["required_disk_bytes"] += 48*len(t["cell_files"])*delta
        memory += 256*delta
    cell["extra_bytes"] += memory
    p["required_bytes"] += memory
    env["required_memory_bytes"] += memory


def _resign(card, root, value):
    t = _read(root)
    _resize(t, value)
    card.write_bytes(_toml(t["request"]))
    t["input_sha256"] = _sha(card.read_bytes())
    _publish(root, t)
    return t


@pytest.mark.parametrize("s, model, limit", [(3, "M5", 220), (5, "M8", 8192), (3, "S1", 140), (5, "S3", 8192)])
def test_resolved_acoustic_uses_the_fine_axis_and_charges_each_copy(s, model, limit):
    t, _, _ = _joint(s=s, shift=1, model=model, method="refine")
    old = t["environment"].copy()
    _resize(t, limit)
    coarse = t["plan"]["offgrid"]
    assert coarse["ne"] == 5 and t["plan"]["ne"] == 5*s
    change = min(110*s, limit)-110*s
    assert t["environment"]["required_memory_bytes"] == old["required_memory_bytes"]+change*1280
    assert t["environment"]["required_disk_bytes"] == old["required_disk_bytes"]+change*48*2
    verify_cell_plan(t)
    _resources(t, coarse)
    bad = deepcopy(t)
    _resize(bad, 110)
    for name in _PARTS:
        bad[name][_KEY] = limit
    with pytest.raises(ValueError, match="pilot plan"):
        verify_cell_plan(bad)
    t["environment"]["required_disk_bytes"] -= 48*min(110*s, limit)
    with pytest.raises(ValueError, match="budget"):
        _resources(t, coarse)


def test_plain_resonance_has_no_pilot_cost(tmp_path):
    _, root = _signed(tmp_path, free=1)
    t = _read(root)
    _resize(t, 3)
    for k in _PARTS:
        del t[k]["cell_support"]
    cell, env = t["plan"]["cell"], t["environment"]
    del cell["cell_support"]
    extra = cell.pop("support_bytes")
    cell["extra_bytes"] -= extra
    t["plan"]["required_bytes"] -= extra+3*2**14
    env["required_memory_bytes"] -= extra+3*2**14
    env["required_disk_bytes"] -= 32*4*5*2+3*2**14
    verify_cell_plan(t)
    env["required_disk_bytes"] += 48*3
    with pytest.raises(ValueError, match="memory or disk"):
        verify_cell_plan(t)


@pytest.mark.parametrize("make, value", [(_signed, 3), (_pilot, 1), (_pilot, 8192)])
def test_cli_checks_every_saved_catalogue(tmp_path, monkeypatch, capsys, make, value):
    card, root = make(tmp_path)
    t = _resign(card, root, value)
    assert _KEY not in centre_operator(t)
    report = _cli(monkeypatch, capsys, "verify-modular", card, root)
    for item in (report["cell_replay"], report["history"]["earlier_free"][0]["cell_replay"]):
        candidates = item["candidates"]
        assert candidates[_KEY] == value and candidates["candidate_capacity"] == min(value, 110)
        assert candidates["summary"]["retained"] == 1 and not candidates["coverage_verified"]
        if make is _pilot:
            assert item["refinement"]["selection"]["candidates_checked"] == 1
    for key in ("candidate_bytes", "candidate_capacity", "extra_bytes", "pilot_bytes", "max_real", "max_nodes"):
        if key in t["plan"]["cell"]:
            bad = deepcopy(t)
            bad["plan"]["cell"][key] += 1
            with pytest.raises(ValueError):
                verify_cell_plan(bad)
    for key in ("required_memory_bytes", "required_disk_bytes"):
        bad = deepcopy(t)
        bad["environment"][key] -= 1
        with pytest.raises(ValueError, match="memory or disk"):
            verify_cell_plan(bad)


def test_changed_card_and_resigned_wrong_pilot_count(tmp_path):
    card, root = _pilot(tmp_path)
    t = _resign(card, root, 8192)
    original = card.read_bytes()
    card.write_bytes(_toml(dict(t["request"], cell_candidate_limit=4096)))
    with pytest.raises(ValueError, match="input or SHA"):
        verify_modular(card, root)
    _publish(root, dict(t, input_sha256=_sha(card.read_bytes())))
    with pytest.raises(ValueError, match="modular request"):
        verify_modular(card, root)
    card.write_bytes(original)
    path = root/"free_1/cell/pilot_candidates.bin"
    path.write_bytes(path.read_bytes()*2)
    spec = t["cell_files"][0]["pilot"]["candidates"]
    spec["sha256"] = _sha(path.read_bytes())
    for shape in ([6, 1], [6, 2], [6, True], [6, 1.]):
        spec["shape"] = shape
        _publish(root, t)
        with pytest.raises(ValueError, match="pilot_candidates"):
            verify_modular(card, root)


@pytest.mark.parametrize("old, new", [(None, 4096), (4096, None), (4096, 8192), (8192, 8192)])
def test_restart_even_when_effective_capacity_is_identical(tmp_path, old, new):
    card, prior = _pilot(tmp_path, shift=0)
    if old is not None:
        _resign(card, prior, old)
    else:
        assert _KEY not in verify_modular(card, prior)["cell_replay"]["candidates"]
    card, root = _pilot(tmp_path, parent=prior)
    if new is not None:
        _resign(card, root, new)
    if old == new:
        report = verify_modular(card, root, restart=prior)
        assert report["restart"]["input_verified"]
        assert all(item["pilot_verified"] for item in report["restart"]["parent_support"])
    else:
        with pytest.raises(ValueError, match="restart operator"):
            verify_modular(card, root, restart=prior)
