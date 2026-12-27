"""Раздельные моменты L и P и предварительный допуск всех порций."""
import json

import numpy as np
import pytest
from qcl_negf_results import modular_cell_green as green
from qcl_negf_results.modular_cell_contour import verify_cell_contour
from test_modular_cell_contour import _blank_moments, _masses
from test_modular_cell_green import _NODES, _WEIGHTS, _adaptive
from test_modular_green import _dense

POINTS = [(4, 1), (3, 0), (2, 0), (0, 1), (4, 0), (2, 1), (0, 0), (1, 0)]
REAL = ("real_L1", "real_L2", "real_P1", "real_P2")


def _case(tmp_path, shift=2, model="M5", points=POINTS):
    t, files = _adaptive(tmp_path, shift, model)
    t["operator"]["guard_order"] = 4
    m = _blank_moments(files)
    del m["real_m1"], m["real_m2"]
    m.update({key: np.zeros_like(files["L"]) for key in REAL})
    low, high = _masses(t, files, points, moments=m)
    # Обращение всей цепи с прямыми логарифмами. Суммируем на узлах
    # независимо от поверхностного исключения и блоков фаз читателя.
    state = {key: value.copy() for key, value in files.items()}
    for x, w in zip(_NODES, _WEIGHTS, strict=True):
        for e, k in points:
            _dense(t, state, e, k, phase=x)
            for name in ("G", "L", "P", "face_current"):
                files[name][..., e, k] += w*state[name][..., e, k]
            for name in ("L", "P"):
                for degree in (1, 2):
                    weight = w*(2*x)**degree*t["axes"]["step"]/(2*np.pi)
                    m[f"real_{name}{degree}"][:, :, e, k] += weight*state[name][:, :, e, k]
    return t, files, low, high, m


@pytest.mark.parametrize("shift,model", [(2, "M5"), (-2, "M8"), (0, "M10")])
def test_each_kinetic_and_both_arcs_match_full_inverse(tmp_path, shift, model):
    t, files, low, high, m = _case(tmp_path, shift, model)
    for arr in (*files.values(), *m.values(), low, high):
        arr.flags.writeable = False
    args = t, files, _NODES, _WEIGHTS, POINTS
    full = green.verify_cell_green(*args, moments=m)
    split = green.verify_cell_green_groups(*args, moments=m)
    contour = verify_cell_contour(t, files, low, high, POINTS, moments=m)
    assert len(split["batches"]) == 1 and split["samples"] == full["samples"]
    assert split["estimated_work"] == full["estimated_work"] == split["unsplit_estimated_work"]
    assert max(full["max_error"], contour["max_error"]) < 2e-12
    assert all(set(REAL) <= r["errors"].keys() for r in full["samples"])
    assert all({"low_m1", "high_m2", "low_edge", "high_edge"} <= r["errors"].keys()
               for r in contour["samples"])
    common = {key: value for key, value in m.items() if key not in REAL}
    for j in (1, 2):
        common[f"real_m{j}"] = m[f"real_L{j}"] + m[f"real_P{j}"]
    old = green.verify_cell_green(*args, moments=common)
    assert old["estimated_work"] < full["estimated_work"]
    assert old["estimated_bytes"] < full["estimated_bytes"]
    assert old["max_error"] < 2e-12
    json.dumps(split, allow_nan=False)


def test_unchanged_sum_does_not_hide_opposite_errors(tmp_path):
    points = [(2, 1)]
    t, files, _, _, m = _case(tmp_path, points=points)
    args = t, files, _NODES, _WEIGHTS, points
    for key in REAL:
        changed = dict(m)
        changed[key] = m[key].copy()
        changed[key][0, 1, 2, 1] += 3.e-9j
        report = green.verify_cell_green_groups(*args, moments=changed)
        assert 1.e-10 < report["max_error"] == report["samples"][0]["errors"][key]
        changed[key][0, 1, 2, 1] += .005j
        with pytest.raises(ValueError, match=key):
            green.verify_cell_green_groups(*args, moments=changed)
    for j in (1, 2):
        changed = dict(m)
        changed[f"real_L{j}"] = m[f"real_L{j}"]+.01
        changed[f"real_P{j}"] = m[f"real_P{j}"]-.01
        with pytest.raises(ValueError, match=f"real_L{j}"):
            green.verify_cell_green(*args, moments=changed)


def test_incomplete_or_mixed_sets_and_bad_types_are_rejected(tmp_path):
    points = [(1, 0)]
    t, files, low, high, m = _case(tmp_path, points=points)
    partial = dict(m)
    del partial["real_P1"]
    for data in (partial, dict(m, real_m1=m["real_L1"]),
                 dict(m, real_L2=m["real_L2"].real), dict(m, high_edge=m["high_edge"].T)):
        with pytest.raises(ValueError, match="moment"):
            green.verify_cell_green_groups(t, files, _NODES, _WEIGHTS, points, moments=data)
        with pytest.raises(ValueError, match="moment"):
            verify_cell_contour(t, files, low, high, points, moments=data)


def test_budget_partition_keeps_every_position_and_phase(tmp_path):
    t, files, _, _, m = _case(tmp_path)
    args = t, files, _NODES, _WEIGHTS, POINTS
    one = green.verify_cell_green(*args, moments=m)
    limit = max(green._plan(t, files, [p], len(_NODES), 128*2**20, 2**32, m)[-1]["estimated_work"]
                for p in POINTS)
    with pytest.raises(ValueError, match="work budget"):
        green.verify_cell_green(*args, moments=m, max_work=limit)
    many = green.verify_cell_green_groups(*args, moments=m, max_work=limit)
    batches = many["batches"]
    assert 1 < len(batches) <= len(POINTS) and many["sample_coverage_verified"]
    assert not many["coverage_verified"] and many["node_count"] == len(_NODES)
    assert sorted(i for part in batches for i in part["positions"]) == list(range(len(POINTS)))
    assert many["unsplit_estimated_work"] == one["estimated_work"] > limit
    assert all(part["estimated_work"] <= limit for part in batches)
    assert many["estimated_work"] == sum(part["estimated_work"] for part in batches)
    assert many["estimated_bytes"] == max(part["estimated_bytes"] for part in batches)
    assert many["max_error"] == max(part["max_error"] for part in batches)
    assert many["samples"] == one["samples"]


def test_no_retry_of_other_failures_or_partial_solution(tmp_path, monkeypatch):
    t, files, _, _, m = _case(tmp_path)
    args = t, files, _NODES, _WEIGHTS
    calls = []

    def fail(*args):
        calls.append(True)
        raise ValueError("unexpected solve")

    monkeypatch.setattr(green, "_geometry", fail)
    with pytest.raises(ValueError, match="indices"):
        green.verify_cell_green_groups(*args, [POINTS[0]]*2, moments=m)
    with pytest.raises(ValueError, match="work budget"):
        green.verify_cell_green_groups(*args, POINTS, moments=m, max_work=1)
    assert calls == []
    with pytest.raises(ValueError, match="unexpected solve"):
        green.verify_cell_green_groups(*args, POINTS, moments=m)
    assert calls == [True]
