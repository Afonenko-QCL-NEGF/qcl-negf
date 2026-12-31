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
    usage = dict(phase=dict(charge=dict(stats, checked=1), operator_counts="unavailable", regularization_checks=0,
                            regularized_steps=0, spaced_steps=0, number_predictions=1, odds_steps=0, odds_corrections=0),
                 requested_steps=1, preparation_steps=1, free_steps=2, flux_steps=0, inherited=0, blend_steps=1,
                 history_depth=2, linear_steps=0, history_steps=1, multi_column_steps=0, combined_steps=0, joint_steps=0)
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


def _drift(start=.09375, mode="band", target=1.e-11):
    """H=(1,0)ᵀ, b=(1/8,0)ᵀ, d=1/2, дополнительный столбец Q=(1/4,0,0)ᵀ."""
    t = _sample()
    del t["number_metric"]
    method = "drift_krylov"
    t["request"]["phase_rule"]["charge_method"] = t["charge_method"] = method
    t["phase_budget"]["drift_plan"] = dict(max_columns=3, raw_calls=2, tangent_calls=10,
                                             tolerance=1.e-11, reserve=.05)
    c = t["preparation"][0]["charge"]
    for stats in (c, t["method_usage"]["phase"]["charge"]):
        stats.update(method=method, raw_calls=2, tangent_calls=6)
    for k in ("prediction", "prediction_error"):
        del c[k]
    del t["preparation"][0]["mixing"]["number_prediction"]
    t["method_usage"]["phase"]["number_predictions"] = 0
    norms = {k: c[k] for k in ("wn", "wp", "width", "rP", "dU")}
    limit = .09375
    center = start-.0625
    low, high = center-.5*limit, center+.5*limit
    res = 2.*abs(center-target)
    c.update(Q=0., D=target, residual=res)
    c["detail"] = dict(accepted=True, reason="accepted", raw_calls=2, tangent_calls=6,
        initial_Q=-.125, initial_D=start, initial_residual=limit, initial_norms=norms.copy(), gauge=0.,
        DIu=.5, DDu=0., alpha=.25, base=.01, fraction=1., free=.25*(.125+res),
        step_max_gamma=.001, step_max_U=.001, basis_rank=1, basis_R=[.25],
        basis_singular_values=[.25], basis_limit=2.**-26,
        columns=1, rank=1, beta=.125, hessenberg=[1., 0.], slack_column=[.25, 0., 0.],
        column_seconds=[.1, .2], drift_columns=[.5], smin=1., smax=1., rank_limit=2.**-26,
        singular_values=[1.], linear_minimum=0., minimum_D=center, drift_offset=start, drift_gain=.5,
        drift_lost=0., drift_floor=2.**-44, drift_radius=.5*limit, drift_low=low, drift_high=high,
        drift_slack_feasible=True, drift_slack_low=low-1.25e-12, drift_slack_high=high+1.25e-12,
        drift_mode=mode, drift_target=target, drift_residual=res,
        DI=.125, DD=target-start, predicted_Q=0., predicted_D=start+(target-start), predicted_residual=res,
        trial_Q=0., trial_D=target, trial_residual=res, trial_norms=norms.copy(), trial_frozen=res,
        branch_inverse=.5, vector_error=0., mask_input=0, mask_output=0, mask_changed=0)
    return t


@pytest.mark.parametrize("start, mode, target", [
    (.0625, "minimum", 0.), (.09375, "band", 1.e-11), (.15625, "reserve", .09375-.95*.046875)])
def test_drift_krylov_projection_and_repeat(start, mode, target):
    t = _drift(start, mode, target)
    _phase_card(t)
    _preparation(t)
    rows = [dict(number=1., phase_audit=dict(residual=t["preparation"][0]["charge"]["residual"])),
            dict(number=1.+target)]
    result = charge_report(t, rows)
    trial, = result["trials"]
    assert trial["drift_mode"] == mode and trial["error_Q"] == 0. and abs(trial["error_D"]) < 1.e-15
    tail = dict(charge_origin="drift_krylov", iteration=dict(prepare="none"))
    charge_parent(tail, t)
    with pytest.raises(ValueError, match="charge origin"):
        charge_parent(dict(tail, charge_origin="krylov"), t)
    t["phase_budget"]["drift_plan"]["max_columns"] += 1
    with pytest.raises(ValueError, match="drift Krylov plan"):
        charge_parent(tail, t)


@pytest.mark.parametrize("key, value", [
    ("drift_low", -.2), ("drift_slack_low", -.015625), ("drift_slack_feasible", False),
    ("hessenberg", [1., -.01]), ("beta", .5), ("basis_rank", 0), ("basis_R", [0.]),
    ("rank", 0), ("singular_values", [.5]), ("minimum_D", 0.), ("column_seconds", [-.01, .1]),
    ("drift_gain", .25), ("drift_mode", "reserve"), ("drift_target", 0.), ("drift_residual", .5),
    ("mask_input", 1), ("mask_changed", 1), ("drift_columns", [-.5]), ("trial_Q", .5)])
def test_drift_krylov_detects_damaged_projection_and_response(key, value):
    t = _drift()
    t["preparation"][0]["charge"]["detail"][key] = value
    with pytest.raises(ValueError):
        charge_usage(t)


def _refusal(t, reason):
    c = t["preparation"][0]["charge"]
    d = c["detail"]
    for stats in (c, t["method_usage"]["phase"]["charge"]):
        stats.update(applied=0, rejected=1)
    c.update(accepted=False, reason=reason, Q=d["initial_Q"], D=d["initial_D"], residual=d["initial_residual"])
    d.update(accepted=False, reason=reason)
    return d


@pytest.mark.parametrize("reason", ["mask_change", "prediction_mismatch", "lost_tolerance"])
def test_drift_krylov_nonlinear_refusals_restore_initial_candidate(reason):
    t = _drift()
    d = _refusal(t, reason)
    if reason == "mask_change":
        d.update(mask_output=1, mask_changed=1)
    elif reason == "prediction_mismatch":
        d.update(trial_D=.1)
    else:
        d["initial_norms"]["wn"] = t["preparation"][0]["charge"]["wn"] = 0.
        d["trial_norms"]["wn"] = .01
    charge_usage(t)
    t["preparation"][0]["charge"]["Q"] = d["trial_Q"]
    with pytest.raises(ValueError, match="fallback"):
        charge_usage(t)


@pytest.mark.parametrize("reason", ["residual_infeasible", "basis_rank", "rank_deficient", "drift_rank"])
def test_drift_krylov_rejects_bad_rank_or_empty_reachable_interval(reason):
    t = _drift()
    c = t["preparation"][0]["charge"]
    d = _refusal(t, reason)
    for stats in (d, c, t["method_usage"]["phase"]["charge"]):
        stats.update(raw_calls=1, tangent_calls=4)
    for key in ("free", "fraction", "trial_Q", "trial_D", "trial_residual",
                "trial_frozen", "vector_error", "predicted_D", "predicted_Q", "predicted_residual", "DI", "DD",
                "mask_input", "mask_output", "mask_changed", "initial_norms", "trial_norms", "branch_inverse",
                "step_max_gamma", "step_max_U"):
        del d[key]
    if reason != "basis_rank":
        for key in ("drift_mode", "drift_target", "drift_residual"):
            del d[key]
    if reason in ("residual_infeasible", "rank_deficient"):
        for key in ("drift_low", "drift_high", "drift_radius", "drift_slack_low", "drift_slack_high"):
            del d[key]
    if reason == "residual_infeasible":
        d.update(hessenberg=[0., 1.], minimum_D=d["initial_D"], linear_minimum=.125, drift_slack_feasible=False)
    elif reason == "basis_rank":
        d.update(basis_R=[0.], basis_singular_values=[0.], basis_rank=0)
    elif reason == "rank_deficient":
        d.update(hessenberg=[0., 0.], rank=0, smin=0., smax=0., singular_values=[0.], drift_lost=.5)
        for key in ("minimum_D", "linear_minimum", "drift_slack_feasible", "drift_gain", "drift_floor"):
            del d[key]
    else:
        d.update(drift_columns=[0.], drift_gain=0., drift_radius=0., minimum_D=.09375,
                 drift_low=.09375, drift_high=.09375, drift_slack_low=.09375, drift_slack_high=.09375)
    charge_usage(t)
    d["reason"] = c["reason"] = "step_limit"
    with pytest.raises(ValueError, match="phase drift"):
        charge_usage(t)
