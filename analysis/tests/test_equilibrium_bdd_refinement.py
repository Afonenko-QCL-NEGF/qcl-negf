"""Проверка решений на уже прочитанных и связанных отчётах."""
from copy import deepcopy

import pytest
import test_equilibrium_bdd_layout as layout
from test_equilibrium_bdd_decision import _report
from test_equilibrium_bdd_sensitivity import _seal_test

from qcl_negf_results.equilibrium import _radial
from qcl_negf_results.equilibrium_bdd_decision import decide_field
from qcl_negf_results.equilibrium_bdd_layout import verify_layout
from qcl_negf_results.equilibrium_bdd_record import _hash
from qcl_negf_results.equilibrium_bdd_replay import _CURRENT
from qcl_negf_results.equilibrium_bdd_sensitivity import compare_verified_bdd

exported = layout.exported


def _reading(n, current, *, seam=0., tag="", source="core-a", upper=.6, checked=True, panels=None):
    name = str(n)+tag
    a = _report(name, card=str((n, upper, panels)))
    a.update(kind="matsubara", physical_validation="pending")
    f, r = a["continuation"], a["comparison_record"]
    r["identity"]["source"] = source
    r["cfg"].update(rings=n, kmax_nm_inv=upper)
    if panels:
        edges, orders = panels
        r["cfg"].update(gauss_edges=edges, gauss_orders=orders)
        r["axes"]["radial"] = "gauss_k_squared"
    k, w = _radial(r["cfg"])
    r["axes"].update(k=k.tolist(), wk=w.tolist())
    r["observation"]["current"] = dict(current=[current]*3, vertex=[current]*3)
    f.update(checkpoint=True, zero_replay=dict(agrees=True))
    f["replay"]["balance"]["seam_L1"] = seam
    f["replay"].update(checked_blocks=n*r["axes"]["rule"]["length"]-int(not checked),
                       errors=dict(charge=0., current_A_cm2=0., power_W_cm2=0.))
    r["reading_sha256"] = _hash(f)
    del r["record_sha256"]
    return dict(a, physical_decision=decide_field(f), comparison_record=_seal_test(r))


def _compare(*reports):
    return compare_verified_bdd(reports)["physical_decision"]


def test_threshold_change_has_its_own_scope():
    a, b = _reading(7, 100.), _reading(9, 149., seam=.051)
    d = _compare(a, b)
    assert d["verdict"] == "unknown" and "refinement_error_bounds" in d["missing"]
    s = d["refinement_consistency"]
    assert s["verdict"] == "rejected" and s["continuum_error_bounds"] is None
    p, = s["pairs"]
    assert p["thresholds"]["lost"] == ["seam_L1"]
    assert "vertex_spread" in p["thresholds"]["within_on_both"]
    assert p["distances"]["vertex_faces_A_cm2"]["min_max_error_to_common_value"] == pytest.approx(24.5-_CURRENT)
    # В пределах допуска чтения потеря статуса не подтверждена.
    s = _compare(a, _reading(9, 149., seam=.05+_CURRENT/2))["refinement_consistency"]
    assert s["verdict"] == "unknown"
    assert "seam_L1" in s["pairs"][0]["thresholds"]["unresolved"]


def test_small_currents_can_have_opposite_signs_without_a_physical_delta_limit():
    a, b = _reading(7, 1.e-5), _reading(9, -1.e-5)
    s = _compare(a, b)["refinement_consistency"]
    d = s["pairs"][0]["distances"]["vertex_left_A_cm2"]
    assert s["verdict"] == "unknown" and d["sign"] == "opposite" and d["observed"] < .05
    assert d["relative_to_weaker"][0] > 1
    assert d["weak_signal"] == "review_resolution"
    assert d["all_faces_signs"] == ["positive", "negative"]
    s = _compare(a, _reading(9, _CURRENT/2))["refinement_consistency"]
    d = s["pairs"][0]["distances"]["vertex_left_A_cm2"]
    assert d["relative_to_weaker"] is None and d["sign"] == "unresolved"


def test_trend_needs_three_independent_common_annular_grids():
    a, b, c = _reading(7, 1.), _reading(9, 3.), _reading(11, 2.)
    s = _compare(a, c, b, b)["refinement_consistency"]
    t, = s["annular_k_trends"]
    assert t["rings"] == [7, 9, 11] and len(s["pairs"]) == 2
    assert t["distances"]["vertex_faces_A_cm2"]["change"] == "decreasing"
    for old in (_reading(7, 1., tag="return"), _reading(11, 2., source="other"),
                _reading(11, 2., checked=False), _reading(11, 2., upper=.75)):
        assert _compare(a, b, old)["refinement_consistency"]["annular_k_trends"] == []
    forged = deepcopy(b)
    forged["continuation"]["replay"]["errors"]["current_A_cm2"] = .01
    with pytest.raises(ValueError, match="changed reading"):
        _compare(a, forged)


@pytest.mark.parametrize(("n", "m", "upper"), [(7, 8, .7), (17, 25, .9)])
def test_reweighted_annular_endpoint_does_not_close_the_cutoff(n, m, upper):
    a, b = _reading(n, 1.), _reading(m, 2., upper=upper)
    pair = compare_verified_bdd([a, b])
    assert pair["kind"] == "mixed" and pair["axes"] == ["k_quadrature", "kmax"]
    assert not pair["comparable"] and pair["differences"] is None
    d = pair["physical_decision"]
    assert not d["controls"][0]["measured"] and "kmax" in d["missing_refinements"]
    assert not d["observed_refinements"] and not d["refinement_consistency"]["pairs"]


def test_outer_gauss_panel_preserves_inner_nodes_and_weights():
    a = _reading(3, 1., panels=([0., 1.], [3]))
    # В x=(k/kmax)² прежняя граница 0,60 нм⁻¹ переходит в 4/9.
    b = _reading(5, 2., upper=.9, panels=([0., 4/9, 1.], [3, 2]))
    d = _compare(a, b)
    assert d["observed_refinements"] == ["kmax"] and d["controls"][0]["measured"]
    assert d["refinement_consistency"]["pairs"][0]["category"] == "domain"
    assert d["verdict"] == "unknown" and "refinement_error_bounds" in d["missing"]
    assert "kmax" in _compare(b, a)["missing_refinements"]
    shifted = _reading(5, 2., upper=.9, panels=([0., .5, 1.], [3, 2]))
    pair = compare_verified_bdd([a, shifted])
    assert pair["kind"] == "mixed" and pair["axes"] == ["k", "kmax"]
    assert "kmax" in pair["physical_decision"]["missing_refinements"]


def test_common_measure_requires_checked_source_nodes_and_weights(exported, tmp_path):
    # В bdd-comparison/v1 отдельной оси k′ нет. Обе сверяются до сравнения.
    _, t, given, measure, files = layout._case(exported, tmp_path)
    verify_layout(t, given, measure, files)
    axes = t["bdd_layout"]["axes"]
    assert axes["k_prime"] == axes["k"]
    for key in ("nodes", "weights"):
        bad = deepcopy(t)
        bad["bdd_layout"]["axes"]["k_prime"][key][-1] += 1e-8
        with pytest.raises(ValueError, match=r"axes\.k_prime\."+key):
            verify_layout(bad, given, measure, files)


def test_observed_increment_can_exceed_margin_without_crossing_the_limit():
    a, b = _reading(7, 1., seam=.04), _reading(9, 1., seam=.01)
    s = _compare(a, b)["refinement_consistency"]
    t = s["pairs"][0]["thresholds"]
    assert s["verdict"] == "unknown" and "seam_L1" in t["within_on_both"]
    assert s["observed_change_budget"]["verdict"] == "rejected"
    assert "seam_L1" in t["exceeds_reference_margin"] and "seam_L1" not in t["exceeds_trial_margin"]
    r = t["resolution"]["seam_L1"]
    assert r["reference"]["observed_change"] == "exceeds" and r["trial"]["observed_change"] == "fits"
    assert r["change"] == pytest.approx([.03-2*_CURRENT, .03+2*_CURRENT])
