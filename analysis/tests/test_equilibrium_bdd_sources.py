from copy import deepcopy

import numpy as np
import pytest

from qcl_negf_results.equilibrium_bdd_sources import _trajectory, source_controls, source_input, source_potential
from qcl_negf_results.equilibrium_bdd_storage import _causal_storage


def _case():
    ctl = dict(mode="driven", verify_transfer=True, drive_boundary="shared_paired", drive_shift=2,
               area_order=4, interpolation="hermite5", limiter="continuous", area_format="hermitian-v1",
               area_rule="midpoint", prepare_constrained=True, source_steps=4, source_history=3, source_budget=5)
    cfg = dict(bdd_periods=9, bdd_radial_order=2, field_steps=1050, free_steps=8)
    return dict(causal=ctl, configuration=cfg, previous_sha256="a"*64, passport=dict(acoustic=dict(shifts=4)))


def test_source_plan():
    t = _case()
    assert source_controls(t, {}, plan=True) == {"source_steps", "source_budget", "source_history"}
    for key, value in (("prepare_constrained", False), ("mode", "free"), ("drive_boundary", "shared"),
                       ("source_steps", True), ("source_history", 1), ("source_budget", 1043),
                       ("source_budget", 3), ("source_steps", 2), ("source_history", -2)):
        with pytest.raises(ValueError):
            source_controls(dict(t, causal=dict(t["causal"], **{key: value})), {}, plan=True)
    with pytest.raises(ValueError):
        source_controls(dict(t, source_preparation={}), {}, plan=True)
    with pytest.raises(ValueError):
        source_controls(t, {}, plan=False)
    layout = dict(dimensions=dict(rank=7, cells=7, rings=4), working_nodes=776, pad=8)
    a = _causal_storage(t, layout, 2, 2)
    for key in ("source_steps", "source_history", "source_budget"):
        t["causal"].pop(key)
        if key != "source_budget":
            with pytest.raises(ValueError):
                source_controls(t, {}, plan=True)
    b = _causal_storage(t, layout, 2, 2)
    assert a["memory"]-b["memory"] == a["source_buffers"] > 20*a["source_input"]
    assert a["disk"]-b["disk"] == a["source_log"]+a["source_input"]
    assert a["source_input"] == 2*8*a["single_matrix"]


def _sample():
    t = _case()
    c = dict(before=0., alpha=0., signed=0., raw_n=0., raw_p=0., raw_width=0., input_n=0., input_p=0.)
    c["lambda"] = 0.
    metrics = dict(I=1., H=1.1, L1=.1, wn=.25, wp=.1, width=.1, psd=.2, rP=.1, dU=.125)
    balance = dict(spread=.5, field_plus_fresh=.125, field_plus_used=-.5)
    base = dict(**c, **metrics, **balance, current=[1., 1.5], count=0, change=0., rejected_score=0.,
                accepted=False, rejected="none", coefficients=[1.], score=.25)
    rows = [dict(base, j=j, trials=j, input=[.125*(j-1)], output=[.125*j]) for j in range(1, 5)]
    rows[0].update(score=1., wn=1.)
    rows[1].update(score=.5, wn=.5)
    rows[2].update(coefficients=[-.5, 1.5], accepted=True, input=[.5], output=[.625])
    rows[3].update(coefficients=[.2, .4, .4], trials=5, rejected="score", rejected_score=.3,
                   input=[.625], output=[.75])
    p = dict(initial_U=[0.], initial_mu=.1, log=rows, reason="steps")
    return dict(t, source_preparation=p, used_mu=.1, dimensions=dict(cells=1, rings=2), nodes=[{}, {}],
                rule=dict(length=3), transfer=dict(constrained=c), metrics=metrics,
                currents=dict(current=[1., 1.5], balance=balance))


@pytest.mark.parametrize("index,key,value", [
    (0, "j", True), (0, "input", [1.]), (0, "count", 1), (0, "raw_p", np.nan), (0, "current", [1., 2.]),
    (1, "input", [0.]), (1, "score", .51), (2, "accepted", False), (2, "coefficients", [1.5, 1.]),
    (2, "coefficients", [10., -9.]), (2, "count", 13), (2, "alpha", .8), (2, "dU", .25),
    (3, "trials", 4), (3, "rejected_score", .1), (3, "rejected", "none"), (3, "signed", 1.),
    (3, "H", 1.), (3, "field_plus_used", 0.), (3, "output", [0.]),
])
def test_history_rejects_changes(index, key, value):
    t = _sample()
    _trajectory(t, .5)
    t["source_preparation"]["log"][index][key] = value
    with pytest.raises(ValueError):
        _trajectory(t, .5)


def test_source_stop_and_input():
    t = _sample()
    t["causal"]["source_steps"] = 5
    with pytest.raises(ValueError, match="stop"):
        _trajectory(t, .5)
    p = t["source_preparation"]
    p["reason"] = "budget"
    _trajectory(t, .5)
    used = dict(U=np.array([.625]))
    source_potential(t, used, dict(U=[.75]))
    with pytest.raises(ValueError):
        source_potential(t, used, dict(U=[.5]))
    candidate = {k: np.ones((1, 1, 3, 2, 2), complex) for k in ("n", "p")}
    previous = dict(deepcopy(candidate), U=[0.], mu=.1)
    state = source_input(t, previous, used, candidate)
    assert state["mu"] == .1 and np.array_equal(state["U"], used["U"])
    p["log"] = p["log"][:1]
    source_input(t, previous, dict(U=[0.]), candidate)
    candidate["p"][0, 0, 2, 1, 1] = 2.
    with pytest.raises(ValueError, match="first pair"):
        source_input(t, previous, dict(U=[0.]), candidate)
