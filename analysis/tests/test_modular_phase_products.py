"""Две меры мощности и контроль непрерывности на коротких линиях."""
import numpy as np
import pytest

from qcl_negf_results.modular_phase_products import continuity, ring_rates, split_power


def test_signed_split_nonuniform_measure():
    w, wk = np.array([.25, .75]), np.array([2., 3.])
    n = np.array([[[[1., 3.], [2., 2.]]]])
    right = np.array([[[[4., 8.], [1., 3.]]]])
    zero = np.zeros_like(n)
    rates = ring_rates(n, zero, zero, right, wk, w)
    (centre, phase), pieces = split_power(*rates, np.array([2.]), np.array([-.3, .1]), w, 1.)
    assert pieces["covariance"] == pytest.approx([-6., 0.])
    assert pieces["moment"] == pytest.approx([-3., -.9])
    assert sum(pieces["difference"]) == pytest.approx(centre-phase)
    assert centre-phase == pytest.approx(-9.9)


@pytest.mark.parametrize("shift", [-1, 0, 1])
def test_absolute_defect_after_ring_sum_before_phase_average(shift):
    t = dict(shift=shift, voltage=float(shift), axes=dict(
        spin=2., step=1., current_scale=np.pi, wk=[1., 2.], en=[1., 2.], energy_scale_eV=1.))
    raw = np.zeros((2, 2, 2, 2))
    raw[0, 0, 0] = [1., -1.]
    raw[1, 1, 0] = [1., -1.]
    raw[:, 1, 1] = -raw[:, 1, 0]/2
    rates = [(np.zeros((2, 2)), np.zeros((2, 2, 2)))]*2
    a, b = continuity(t, raw, rates, np.array([-.25, .25]), np.array([.5, .5]))
    assert a["seam_L1"] == a["continuity_L1"] == 0.
    assert b["seam_L1"] == b["continuity_L1"] == 1.


def test_shifted_reference_uses_actual_transfer():
    from unittest.mock import patch
    from qcl_negf_results import modular_phase_response as r
    from qcl_negf_results import modular_phase_refinement as m
    from qcl_negf_results.modular_kernels import Kernel
    from qcl_negf_results.modular_phase_run import _scatter
    geometry=(np.tile(np.arange(4)*.03, (2,1)),np.array([-.31]),(-.27,.02,-.04))
    axes=dict(step=.1,en=np.arange(12)*.1-.55,ne=12,nz=2,nk=4,kT=.12,
              wk=[1.,8.,16.,11.],spin=2.,target_dimless=1.,current_scale=1.,
              energy_scale_eV=1.,faces_nm=[0.,1.,2.])
    op=dict(dispersion='causal',tails=0,backend='band',periods=3,
            rule=dict(gamma_degree=7,gamma_interpolation='positive_bernstein_v1',transfer="resolved"))
    t=dict(axes=axes,operator=op,model=dict(covariance="D"),shift=1,
           configuration=dict(eta_meV=0.),mu=-.023,voltage=.1,passport={})
    rule=np.array([-.25,.25]),np.array([.5,.5]),None
    n=np.full((2,12,4,2),.001,order="F")
    n[:,4:6]=.15
    v=dict(used_n=n,used_p=.2-n,used_U=np.zeros(2))
    kernel=Kernel([1]*4,[0],[.5],[.5],np.ones((2,1,1,1)),None)
    # Сравнение проходит до Пуассона. Внешнее решение U в тесте не участвует.
    with patch.object(r,"_geometry",return_value=geometry), patch.object(m,"_poisson",return_value=(np.zeros(2),dict(r_P=0.))):
        v.update(r.phase_response(t,v,rule,0.,mass=True))
        v["fresh_n"],v["fresh_p"]=_scatter(kernel,v["L"],v["P"],np.asarray(axes["wk"]))
        def inspect():
            return m._quadrature(t,v,rule,dict(impurity=kernel),*m._panels(1))
        assert inspect()["identities"]["fresh_n"]["relative"] < 1e-12
        op["rule"]["transfer"]="mean"
        for field in ("fresh_n","fresh_p"):
            a=v[field]
            b=np.broadcast_to(np.einsum("zeka,a->zek",a,rule[1])[...,None],a.shape)
            assert not np.allclose(a,b)
            v[field]=b
        assert inspect()["identities"]["fresh_n"]["relative"] < 1e-12
        v["fresh_p"] = v["fresh_p"] + .01
        with pytest.raises(ValueError, match="fresh_p"):
            inspect()


def test_fixed_width_conserves_each_cell_and_each_width():
    from qcl_negf_results.modular_phase_products import transferred_pair

    weights = np.array([.25, .75])
    n = np.array([0., 0., 1., 6., 1e-22, 0.]).reshape((1, 3, 1, 2))
    p = np.array([0., 0., 2., 1., 3., 1.]).reshape(n.shape)
    left, right = transferred_pair(n, p, weights, "fixed_width")
    assert not np.array_equal(n, left)
    np.testing.assert_allclose(left+right, n+p, atol=0., rtol=1e-15)
    for a, b in ((left, n), (right, p)):
        np.testing.assert_allclose(a@weights, b@weights, atol=0., rtol=1e-15)
    assert np.all(left[:, -1] > 0)


@pytest.mark.parametrize("overlap,expected", [(True, 1), (False, 3)])
def test_method_usage_distinguishes_requested_and_applied_la(overlap, expected):
    from qcl_negf_results.modular_phase_run import _phase_usage
    counts = dict(common_la_calls=expected, blocked_la_calls=0, reused_pairs=0)
    phase = dict(operator_counts="recorded", **counts, regularization_checks=0, regularized_steps=0,
                 spaced_steps=0, number_predictions=0, odds_steps=0, odds_corrections=0)
    rule = dict(nodes=[-1/3, 0., 1/3])
    if overlap:
        rule["phase_la"] = "overlap_v1"
    t = dict(preparation=[dict(usage=counts, metrics={}, mixing=dict(coeff=[1.]))], operator=dict(rule=rule), axes=dict(nk=2),
             request=dict(steps=1), preparation_scatter="sum_common_la", checks=[{}],
             kernel_witness=dict(acoustic=dict(group=[1, 1])),
             method_usage=dict(phase=phase, requested_steps=1, preparation_steps=1,
                               free_steps=1, flux_steps=0, inherited=0, blend_steps=1, history_depth=0,
                               linear_steps=1, history_steps=0, multi_column_steps=0, combined_steps=0, joint_steps=0))
    _phase_usage(t)
    phase["common_la_calls"] = 0
    with pytest.raises(ValueError, match="totals"):
        _phase_usage(t)
    counts["common_la_calls"] = 0
    with pytest.raises(ValueError, match="operator counts"):
        _phase_usage(t)
    del t["method_usage"]
    with pytest.raises(ValueError, match="missing"):
        _phase_usage(t)
    del t["preparation"][0]["usage"]
    _phase_usage(t)


def test_phase_usage_reconstructs_mixing_without_operator_measurements():
    from qcl_negf_results.modular_phase_run import _phase_usage

    phase = dict(operator_counts="unavailable", regularization_checks=0, regularized_steps=0,
                 spaced_steps=0, number_predictions=0, odds_steps=0, odds_corrections=0)
    usage = dict(phase=phase, requested_steps=1, inherited=0, preparation_steps=1, free_steps=1,
                 flux_steps=0, blend_steps=1, history_depth=0, linear_steps=1, history_steps=0,
                 multi_column_steps=0, combined_steps=0, joint_steps=0)
    t = dict(preparation=[dict(metrics={}, mixing=dict(coeff=[1.]))], request=dict(steps=1, history=0),
             checks=[{}], method_usage=usage)
    _phase_usage(t)
    for k in usage.keys()-{"phase"}:
        with pytest.raises(ValueError):
            _phase_usage(dict(t, method_usage=dict(usage, **{k: 77})))
    for k in phase.keys()-{"operator_counts"}:
        with pytest.raises(ValueError):
            _phase_usage(dict(t, method_usage=dict(usage, phase=dict(phase, **{k: 99}))))
