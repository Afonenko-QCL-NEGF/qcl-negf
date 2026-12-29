"""Контроль происхождения и фактического применения коррекций в поле."""
from copy import deepcopy

import pytest

from qcl_negf_results.modular_phase_charge import charge_parent, charge_report, charge_usage
from qcl_negf_results.modular_phase_run import _phase_card, _preparation


def _sample():
    v = dict(nodes=[-.25, .25], weights=[.5, .5], gamma_degree=7, phase_la="aligned", transfer="resolved",
             real_history=True, grouped_free_la=False, flux_steps=0, regularize=False, reduce_la=False,
             charge_method="metric")
    req = dict(schema="qcl-modular-phase-input/v1", phase_rule=v, steps=1, shift=1, history=2,
               check_pairs=True, save_free=True, prepare="transfer")
    m = dict(before=1.125, I=1.125, after=1., wn=.1, wp=.1, width=.1, dU=.1, rP=.1)
    stats = dict(method="metric", attempts=1, applied=1, rejected=0, raw_calls=1, tangent_calls=0,
                 ready=False, exhausted=True, legacy_stop=False)
    c = dict(stats, attempted=True, accepted=True, reason="accepted", checked=True, wn=.01, wp=.01,
             width=.02, dU=.03, rP=.04, residual=.1, Q=-.125, D=.0625, prediction=.125, prediction_error=-.25)
    row = dict(step=1, mode="transfer", mu=0., metrics=m, mixing=dict(coeff=[1.], number_prediction=.125), charge=c)
    usage = dict(phase=dict(charge=dict(stats, checked=1), operator_counts="unavailable"), requested_steps=1,
                 preparation_steps=1, free_steps=2, flux_steps=0, inherited=0)
    return dict(shift=1, mu=0., request=req, iteration=dict(steps=1, blend=.5, prepare="transfer", check_pairs=True),
                operator=dict(rule={k: v[k] for k in ("nodes", "weights", "gamma_degree", "transfer")}),
                preparation=[row], phase_budget=dict(history=2), checks=[{}, {}], history_storage="real_diagonal",
                number_metric="before", charge_method="metric", method_usage=usage)


def test_actual_charge_and_drift_control_the_exit_and_repeat():
    t = _sample()
    _phase_card(t)
    _preparation(t)
    rows = [dict(number=.875, phase_audit=dict(residual=.1)), dict(number=.9375)]
    report = charge_report(t, rows)
    assert report["drift_verified"] and report["D"] == [.0625] and report["Q"] == [-.125, -.0625]
    assert report["direct_prediction_error"] == -.25 and report["exhausted"]
    assert not charge_report(t, rows[:1])["drift_verified"]
    with pytest.raises(ValueError, match="direct drift"):
        charge_report(t, [rows[0], dict(number=.875)])
    with pytest.raises(ValueError, match="direct charge"):
        charge_report(t, [dict(rows[0], number=1.), rows[1]])
    tail = dict(charge_origin="metric", iteration=dict(prepare="none"))
    charge_parent(tail, t)
    with pytest.raises(ValueError, match="charge origin"):
        charge_parent(dict(tail, charge_origin="filling"), t)
    with pytest.raises(ValueError, match="different phase charge method"):
        charge_parent(dict(t, charge_method="krylov"), t)
    for key, value in (("ready", True), ("exhausted", False), ("applied", 0), ("checked", False),
                       ("prediction", 0.), ("prediction_error", -.125), ("method", "constrained")):
        bad = deepcopy(t)
        bad["preparation"][0]["charge"][key] = value
        with pytest.raises(ValueError):
            _preparation(bad)
    t["request"]["phase_rule"]["charge_method"] = "anderson"
    with pytest.raises(ValueError, match="phase_rule"):
        _phase_card(t)


@pytest.mark.parametrize("method", ["filling", "krylov"])
def test_tangent_prediction_and_fallback(method):
    t = _sample()
    del t["number_metric"]
    t["charge_method"] = method
    c = t["preparation"][0]["charge"]
    usage = t["method_usage"]["phase"]["charge"]
    for stats in (c, usage):
        stats.update(method=method, raw_calls=2, tangent_calls=3)
    c.update(Q=0., D=.0625)
    d = c["detail"] = dict(accepted=True, reason="accepted", raw_calls=2, tangent_calls=3,
                           initial_Q=-.125, initial_D=.125, initial_residual=.2, DIu=.5, alpha=.25,
                           trial_Q=0., trial_D=.0625, trial_residual=.1, trial_frozen=.1,
                           gauge=0., branch_inverse=.5, base=.05, vector_error=0., DI=.125, DD=-.0625,
                           predicted_Q=0., predicted_D=.0625, predicted_residual=.1)
    if method == "krylov":
        d.update(rank=2, columns=2, fraction=.5, free=.1, smin=.1, smax=1.)
    charge_usage(t)
    for key, value in (("gauge", .1), ("DD", 0.), ("predicted_Q", .1), ("DIu", 0.), ("trial_residual", .3)):
        d0 = d[key]
        d[key] = value
        with pytest.raises(ValueError):
            charge_usage(t)
        d[key] = d0
    c.update(accepted=False, applied=0, rejected=1, reason="residual_growth")
    d.update(accepted=False, reason="residual_growth", trial_residual=.3)
    usage.update(applied=0, rejected=1)
    with pytest.raises(ValueError, match="fallback"):
        charge_usage(t)
    c.update(Q=-.125, D=.125, residual=.2)
    charge_usage(t)


def test_constrained_history_uses_raw_charges_and_reports_real_failure():
    t = _sample()
    del t["number_metric"]
    t["charge_method"] = method = "constrained"
    c = t["preparation"][0]["charge"]
    usage = t["method_usage"]["phase"]["charge"]
    for stats in (c, usage):
        stats.update(method=method, applied=0, rejected=1)
    c.update(accepted=False, reason="charge_rank")
    d = c["detail"] = dict(accepted=False, reason="charge_rank", raw_calls=0, tangent_calls=0,
                           rank=1, numbers=[.125], bracketed=False)
    charge_usage(t)
    d["numbers"] = [0.]
    with pytest.raises(ValueError, match="constrained charge history"):
        charge_usage(t)
