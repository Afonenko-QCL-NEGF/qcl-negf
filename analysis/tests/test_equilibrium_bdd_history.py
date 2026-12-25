"""Порядок и условия переходов к двум свободным участкам полевой ветви."""
import copy

import pytest

from qcl_negf_results.equilibrium_bdd_history import check_bridge, field_history, lower_history


def _row(i):
    change = float(i == 1)
    return dict(step=i, mode="prepare", free_count=0, r_green=change, r_l=change, r_u=change,
                r_sigma=.01, r_n=0., r_p=0., r_width=0., r_excess=0., r_upper=0.,
                r_P=0., mean=0., delta_U=0., linear=0., neutrality=0., jump_error=0.,
                number=1., direct_number=.99, direct_difference=.01, before=0., amount=0.,
                current=10., spread=.02, seam_L1=.01, continuity_L1=0., collision_fresh=0.,
                collision_used=.01, field=.02, energy_continuity=0., seam_power=0.,
                used=-.02, fresh=-.02, field_plus_used=0., field_plus_fresh=0.,
                boundary=dict(n=0., p=0., dispersion=0., removed_current=0.))


def _field(rows, **updates):
    f = dict(resume=False, status="budget", free_count=0, history=rows, checkpoint=False,
             voltage=.01, rule=dict(length=636))
    f.update(updates)
    return f, dict(rings=2, field_steps=len(rows), free_steps=8), .2


def _predict(step, depth, refresh, joint):
    row = _row(step)
    p = row["prediction"] = dict(peak=1., coeff=[0.]*(depth-1)+[1.], clipped=0, amount=0.,
                                  joint=joint, refresh=refresh, spectral=0.)
    if step > 10:
        p["quality"] = dict(peak=.3, step=1. if joint else .5, scale=-1., error=1e-10, mass=1e-13)
        if joint:
            p["blocks"] = dict(count=32, accepted=31, steps=67, inner=500, worst=1e-13)
        else:
            p["spectral"] = .01
    return row


def _flat():
    rows = []
    depth = 0
    # Две одинаковые полные истории после включения производной.
    for step in range(1, 50):
        refresh = step in (11, 31, 47)
        depth = 1 if refresh else min(depth+1, 10)
        rows.append(_predict(step, depth, refresh, step >= 31))
    return _field(rows+[_row(50)])


def test_predictor_reset_and_stall():
    args = _flat()
    rows = args[0]["history"]
    rows[2]["prediction"]["peak"] = 51.  # переход к последнему вектору
    rows[4]["prediction"].update(clipped=1, amount=1e-11)
    rows[6].update(before=.02, amount=-.03)
    assert field_history(*args)["steps"] == 50


def test_occupied_transfer_and_shorter_trial():
    rows = [_predict(1, 1, False, False), _predict(2, 1, False, False),
            _predict(3, 2, False, False), _row(4)]
    rows[0].update(occupied_transfer=dict(response=2., thermal_response=.4), before=1.,
                   amount=-.5, direct_number=1.)
    bad = dict(before=1.5, thermal_response=.75, occupied=1.)
    rows[1].update(halving=dict(fraction=.25, rejected=[bad, dict(bad, before=-1.)]))
    args = _field(rows)
    assert field_history(*args)["steps"] == 4
    for i, key, value in ((0, "halving", rows[1]["halving"]), (0, "amount", -.4),
                          (0, "direct_number", .997), (0, "occupied_transfer", dict(response=2., thermal_response=1.)),
                          (1, "halving", dict(fraction=.5, rejected=[])),
                          (1, "halving", dict(fraction=.25, rejected=[bad])),
                          (1, "halving", dict(fraction=.5, rejected=[dict(bad, occupied=2.)])),
                          (1, "halving", dict(fraction=2.**-9, rejected=[bad]*9)),
                          (2, "prediction", _predict(3, 3, False, False)["prediction"])):
        broken = copy.deepcopy(args)
        broken[0]["history"][i][key] = value
        with pytest.raises(ValueError):
            field_history(*broken)


def test_shorter_trial_does_not_postpone_refresh():
    args = _flat()
    rows = args[0]["history"]
    rows[29]["halving"] = dict(fraction=.5, rejected=[dict(before=-1., thermal_response=.2, occupied=2.)])
    rows[29]["prediction"]["coeff"] = [1.]
    assert field_history(*args)["steps"] == 50
    rows[30]["prediction"]["refresh"] = False
    with pytest.raises(ValueError):
        field_history(*args)


@pytest.mark.parametrize(("i", "bad"), [
    (1, dict(coeff=[.5])), (2, dict(joint=True)), (3, dict(clipped=0, amount=1e-5)),
    (8, dict(spectral=.01)), (11, dict(refresh=False)), (12, dict(coeff=[1.])),
    (13, dict(quality=dict(skipped="singular"))), (14, dict(peak=1.5)),
    (31, dict(joint=False)), (32, dict(refresh=True)), (33, dict(spectral=.01)),
    (35, dict(quality=dict(skipped="failed"))), (47, dict(refresh=False)),
])
def test_bad_prediction(i, bad):
    args = _flat()
    args[0]["history"][i-1]["prediction"].update(bad)
    with pytest.raises(ValueError):
        field_history(*args)


def test_joint_after_full_transfer():
    rows = [_predict(i, i, False, False) for i in range(1, 11)]
    row = _predict(11, 1, True, True)
    row["prediction"]["entry_peak"] = 1.01
    args = _field(rows+[row, _predict(12, 2, False, True), _row(13)])
    assert field_history(*args)["steps"] == 13
    for i, value in ((10, 1.), (10, .1), (10, float("inf")), (10, float("nan")),
                     (0, 5.), (11, 1.01)):
        broken = copy.deepcopy(args)
        broken[0]["history"][i]["prediction"]["entry_peak"] = value
        with pytest.raises(ValueError):
            field_history(*broken)
    row["r_sigma"] = .15
    with pytest.raises(ValueError, match="kinetic transfer"):
        field_history(*args)


@pytest.mark.parametrize("reason", ["singular", "unresolved"])
def test_joint_after_kinetic_failure(reason):
    rows = [_predict(i, i, False, False) for i in range(1, 11)]
    row = _predict(11, 1, True, True)
    row["prediction"]["quality"] = dict(skipped=reason)
    args = _field(rows+[row, _row(12)])
    field_history(*args)
    for k, bad in (("count", 33), ("accepted", 35), ("steps", -1), ("inner", 100000), ("worst", .01)):
        broken = copy.deepcopy(args)
        broken[0]["history"][10]["prediction"]["blocks"][k] = bad
        with pytest.raises(ValueError):
            field_history(*broken)


def _tail():
    check = dict(r_K_n=1e-8, r_K_p=0., r_identity=0., minimum_psd=[-1e-10]*7,
                 spectral_error_by_ring=[.015, .001])
    start = _row(1) | dict(mode="replay")
    free = [_row(i+1) | dict(mode="free", r_sigma=1e-8, free_count=i, check=copy.deepcopy(check))
            for i in range(1, 9)]
    return _field([start]+free, status="stationary", free_count=8, resume=True, checkpoint=True)


@pytest.mark.parametrize("name", ["spread", "seam_L1", "continuity_L1", "collision_used",
                                  "collision_fresh", "energy_continuity", "field_plus_used",
                                  "field_plus_fresh"])
def test_whole_tail_balance_required(name):
    args = _tail()
    f = args[0]
    assert field_history(*args)["numerical_tail_passed"]
    row = f["history"][-1]
    if name.startswith("field_plus_"):
        target = name.removeprefix("field_plus_")
        row[target] += 6e-5
        row[name] += 6e-5
    else:
        row[name] = 6e-5 if name == "energy_continuity" else .050001
    row["seam_power"] = row["field_plus_used"]+row["energy_continuity"]
    with pytest.raises(ValueError):
        field_history(*args)
    row["free_count"] = 0
    f.update(status="unbalanced", free_count=0)
    assert field_history(*args)["numerical_free_count"] == 8


@pytest.mark.parametrize("bad", [
    {"free_count": True}, {"amount": 1e-12}, {"number": .99}, {"r_l": 1.1e-8}, {"r_green": -1e-13},
    {"r_P": 2e-9}, {"jump_error": 1.001e-10}, {"mode": "replay"}, {"before": float("nan")},
    {"field": 1.}, {"direct_difference": .001}, {"prediction": {}}, {"step": 3},
])
def test_bad_free_step(bad):
    args = _tail()
    args[0]["history"][-1].update(bad)
    with pytest.raises(ValueError):
        field_history(*args)


def test_drift_stops_immediately():
    args = _tail()
    f = args[0]
    f["history"][1]["check"]["minimum_psd"][-1] = -1.001e-10
    f["history"][1]["free_count"] = 0
    f.update(status="drift", free_count=0)
    with pytest.raises(ValueError):
        field_history(*args)
    f["history"] = f["history"][:2]
    assert not field_history(*args)["numerical_tail_passed"]


def test_lower_and_bridge_require_distinct_checks():
    rows = [dict(step=i, mode="prepare" if i <= 2 else "free", free_count=max(0, i-2),
                 r_sigma=1e-12, r_green=float(i == 1), minimum_S=0., minimum_G=0., fraction=1.)
            for i in range(1, 11)]
    lower = dict(history=rows, free_count=8, passed=True)
    lower_history(lower, 100)
    for i, bad in [(0, dict(fraction=.1)), (1, dict(r_sigma=4e-11)), (3, dict(minimum_S=-2e-10)),
                   (4, dict(mode="prepare")), (5, dict(fraction=.5)), (9, dict(free_count=7))]:
        changed = copy.deepcopy(lower)
        changed["history"][i].update(bad)
        with pytest.raises(ValueError):
            lower_history(changed, 100)
    bridge = dict(stage="bridge", kms=0., residual=1e-8, number=1., profile_L1=1e-10,
                  minimum_psd=-1e-10, maximum_current=.05, r_P=1e-9, mean=0., delta_U=1e-7, passed=True)
    check_bridge(bridge)
    for key, value in (("residual", 2e-8), ("profile_L1", 2e-10), ("maximum_current", .051),
                       ("r_P", 1.1e-9), ("mean", 2e-10), ("minimum_psd", -2e-10), ("number", 1.01)):
        changed = bridge | {key: value}
        with pytest.raises(ValueError):
            check_bridge(changed)
        check_bridge(changed | dict(passed=False))
