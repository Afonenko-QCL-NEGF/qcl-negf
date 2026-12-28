"""Независимые контроли (11), порядка E,фаза и ограничителя Γ."""
import json
import math
import tomllib

import numpy as np
import pytest
from test_modular import _sha, _toml
from test_modular_phase_drift import _stage, _unit

from qcl_negf_results.modular_phase_rank import _bernstein, _interior_stencil, _rows, phase_rank


def _saved(root, state=None, degree=7):
    _stage(root, [state or {}])
    summary = root/"summary.toml"
    t = tomllib.loads(summary.read_text())
    nodes = [-.25, .25]
    rule = t["operator"]["rule"]
    rule.update(nodes=nodes, weights=[.5, .5], bounds=[-.5, 0., .5],
                gamma_degree=degree, gamma_interpolation="positive_bernstein_v1")
    t["checks"][0]["rows"] = [dict(phase=x, weight=.5) for x in nodes]
    raw = _toml(t)
    summary.write_bytes(raw)
    return root, _sha(raw), 1


def _line(old, new=None, phases=2):
    old = np.asarray(old, dtype=float).reshape(1, -1, 1, phases)
    new = old if new is None else np.asarray(new, dtype=float).reshape(old.shape)
    return dict(used_n=old/4, used_p=old*.75, fresh_n=new/4, fresh_p=new*.75, sigma=-.5j*old)


def test_saved_sources_and_separate_phase_ranks(tmp_path):
    ref = _saved(tmp_path/"TC1", dict(L=[1., 2.], P=[1., 0.]))
    report = phase_rank(ref)
    json.dumps(report, allow_nan=False)
    assert report["full"]["rank"] == report["fixed_gamma"]["rank"] == 2
    assert not report["full"]["lost_rank"]
    assert report["full"]["condition"] == pytest.approx(math.sqrt(2))
    assert report["fixed_gamma"]["condition"] == pytest.approx(1.)
    np.testing.assert_allclose(report["full"]["singular_values"], np.sqrt(_unit()*np.array([2., 4.])))
    np.testing.assert_allclose(report["fixed_gamma"]["singular_values"], np.sqrt(2*_unit()))
    np.testing.assert_allclose(report["filling"]["singular_values"], np.sqrt(_unit()))
    b = report["bernstein"]
    # 3 z × 2 кольца, в каждой линии из 10 узлов 3 полных шаблона.
    assert (b["internal_segments"], b["edge_linear"], b["constant_half_steps"]) == (18, 36, 12)
    assert b["used"]["internal_linear"] == b["used"]["near_zero_coefficients"] == 0
    assert b["used"]["margin"] > 0
    assert b["first_switch"] is None
    assert b["tangent"]["unbounded"] and b["tangent"]["radius"] is None


def test_piecewise_constant_rule_has_no_limiter_and_still_checks_width(tmp_path):
    root = tmp_path/"H"
    _stage(root, [{}])
    ref = root, _sha((root/"summary.toml").read_bytes()), 1
    report = phase_rank(ref)
    assert report["fixed_gamma"]["rank"] == 2
    b = report["bernstein"]
    assert b["degree"] == b["internal_segments"] == b["edge_linear"] == 0
    assert b["tangent"]["unbounded"]
    bad = tmp_path/"bad"
    _stage(bad, [dict(sigma=-.75j)])
    with pytest.raises(ValueError, match="saved sigma"):
        phase_rank((bad, _sha((bad/"summary.toml").read_bytes()), 1))


def test_rank_loss_and_small_singular_value_are_distinct(tmp_path):
    d = phase_rank(_saved(tmp_path/"H", dict(L=[0., 1.], P=[0., 2.])))
    assert d["full"]["rank"] == d["full"]["nonzero_rank"] == 1
    assert d["fixed_gamma"]["lost_rank"] and d["fixed_gamma"]["condition"] is None
    e = phase_rank(_saved(tmp_path/"C", dict(L=[1.e-25, 1.], P=[0., 2.])))
    assert e["full"]["rank"] == 1 and e["full"]["nonzero_rank"] == 2
    json.dumps(e, allow_nan=False)


def test_zero_width_filling_coordinate_and_weighted_ring():
    v = _line([0., 1., 0., 1.])
    v.update(L=np.ones_like(v["used_n"]), P=np.zeros_like(v["used_n"]))
    r = _rows(v, dict(wk=[.75], step=np.pi, spin=2., target_dimless=3.))
    assert r["filling"]["rank"] == 1
    assert r["sign_radius"] is None
    np.testing.assert_allclose(r["fixed_gamma"]["singular_values"], [.5, .5])
    v["fresh_n"][0, 0, 0, 0] = .125
    r = _rows(v, dict(wk=[.75], step=np.pi, spin=2., target_dimless=3.))
    assert r["undefined_splits"] == 1
    assert r["sign_radius"] == 0.
    assert r["transfer_projection"] is None and r["width_projection"] is None


def test_fresh_projection_distinguishes_transfer_and_width(tmp_path):
    a = phase_rank(_saved(tmp_path/"T", dict(L=1., P=3., fresh_n=.375, fresh_p=.125)))
    assert a["sign_radius"] == pytest.approx(2.)
    np.testing.assert_allclose(a["transfer_projection"], [.5*_unit()]*2)
    np.testing.assert_allclose(a["residual_projection"], a["transfer_projection"])
    assert a["width_projection"] == [0., 0.]
    b = phase_rank(_saved(tmp_path/"W", dict(L=1., P=3., fresh_n=.375, fresh_p=.375)))
    np.testing.assert_allclose(b["width_projection"], [.25*_unit()]*2)
    np.testing.assert_allclose(b["residual_projection"], b["width_projection"])
    assert b["transfer_projection"] == [0., 0.]


@pytest.mark.parametrize("degree", [1, 3, 7, 11])
def test_stencil_reproduces_bernstein_boundaries_and_polynomials(degree):
    nodes = np.arange(degree+1, dtype=float)-degree//2
    stencil = _interior_stencil(degree)
    # Проверка воспроизведения константы и x без исходных коэффициентов Julia.
    np.testing.assert_allclose(stencil@np.ones_like(nodes), 1., atol=3.e-15)
    np.testing.assert_allclose(stencil@nodes, np.arange(1, degree)/degree, atol=3.e-15)
    if degree > 1:
        b = np.arange(1, degree)
        np.testing.assert_allclose(stencil@(nodes**2), b*(b-1)/(degree*(degree-1)), atol=3.e-15)


def test_internal_linear_trigger_phase_order_and_margin():
    # Первый шаблон (12,1,1,1) даёт в кубическом базисе (-2/9,7/18).
    v = _line([12., 1., 1., 1., 1., 1.], [1.]*6)
    b = _bernstein(v, 3)
    assert b["internal_segments"] == 3 and b["edge_linear"] == 2
    assert b["used"]["internal_linear"] == b["used"]["negative_coefficients"] == 1
    assert b["fresh"]["internal_linear"] == 0 and b["changed_branches"] == 1
    assert b["first_switch"] == dict(z=1, ring=1, left_energy=1, left_phase=2,
                                     from_linear=True, t=pytest.approx(2/11))
    assert b["used"]["margin"] == pytest.approx(1/6)
    assert b["fresh"]["margin"] == pytest.approx(.75)
    assert b["tangent"]["radius"] == pytest.approx(2/11)
    assert not b["tangent"]["stable_to_fresh"]
    reverse = _bernstein(_line([1.]*6, [12., 1., 1., 1., 1., 1.]), 3)
    assert reverse["first_switch"]["t"] == pytest.approx(9/11)
    assert not reverse["first_switch"]["from_linear"]


def test_two_sided_margin_can_limit_a_backward_step_only():
    v = _line([12., 1., 1., 1.], [23., 1., 1., 1.])
    b = _bernstein(v, 3)
    assert b["first_switch"] is None and b["changed_branches"] == 0
    assert b["tangent"]["radius"] == pytest.approx(2/11)


def test_negative_to_negative_can_pass_through_unlimited_branch():
    b = _bernstein(_line([12., 1., 1., 1.], [1., 1., 1., 12.]), 3)
    assert b["changed_branches"] == 0 and b["intermediate_only"] == 1
    assert b["first_switch"]["t"] == pytest.approx(4/11)


def test_another_negative_coefficient_can_pin_the_branch():
    b = _bernstein(_line([10., 1., 1., 1.]), 3)
    touch = b["used"]
    assert touch["near_zero_coefficients"] == touch["uncertain_intervals"] == 1
    assert touch["margin"] == 0.
    assert b["tangent"]["radius"] == 0.
    pinned = _bernstein(_line([19., 1., 1., 1.]), 3)["used"]
    assert pinned["near_zero_coefficients"] == pinned["internal_linear"] == 1
    assert pinned["uncertain_intervals"] == 0 and pinned["margin"] > 0


def test_refuse_detached_summary_wrong_sigma_and_changed_bytes(tmp_path):
    ref = _saved(tmp_path/"T")
    with pytest.raises(ValueError, match="signature"):
        phase_rank((ref[0], "0"*64, 1))
    with pytest.raises(ValueError, match="saved sigma"):
        phase_rank(_saved(tmp_path/"X", dict(sigma=-.75j)))
    path = ref[0]/"step_1"/"fresh_p.bin"
    raw = path.read_bytes()
    path.write_bytes(bytes([raw[0] ^ 1])+raw[1:])
    with pytest.raises(ValueError, match="SHA-256"):
        phase_rank(ref)
