"""Синтетические проверки геометрии и регистрации осей без внешних матриц."""
from copy import deepcopy

import numpy as np
import pytest
from qcl_negf_results.equilibrium_bdd_sensitivity import (
    _changes,
    _common_faces,
    _different,
    _faces,
    _profile,
    _projection,
)


def _sample():
    return dict(
        voltage_mV=15.4828125,
        cfg=dict(field_stride=27, lo_steps=64, cells=[1, 1], rings=3, kmax_nm_inv=.6,
                 qz_nodes=401, qmax_nm_inv=10., lo_longitudinal="axis", modes=5, rank=23,
                 periods=7, bdd_periods=21, angles=64, la_nangle=32, la_order=16,
                 energy_lo_min=-8, energy_lo_max=20, matsubara_grid="standard"),
        axes=dict(radial="annular", k=[0., .3, .6], wk=[.01, .08, .07],
                  rule=dict(first=-448, length=960, pad=64, phase=.5, step=.005734375,
                            cut=-1.74325, tau=.0229375, y=5.75),
                  closure="paired_cauchy", impurity="node", aperture="axis", qz="axis1",
                  matsubara="standard", faces_nm=[0., 1., 3.], tolerance_nm=1e-14,
                  dose=[1., 0.]),
    )


def _classify(a, b):
    return _changes(a, b, _different(a["cfg"], b["cfg"]))


@pytest.mark.parametrize(("key", "value", "effective", "expected"), [
    ("angles", 128, {}, "angles"),
    ("la_nangle", 64, {}, "la_angles"),
    ("la_order", 32, {}, "la_quadrature"),
    ("rank", 26, {}, "rank"),
    ("modes", 8, {}, "modes"),
    ("periods", 9, {}, "basis_periods"),
    ("bdd_periods", 31, {}, "periods"),
    ("qz_nodes", 801, {"qz": "axis2"}, "q_z"),
    ("lo_longitudinal", "continuum", {"qz": "continuum", "aperture": "continuum"}, "q_z_rule"),
    ("impurity_radial", "cell_pair", {"impurity": "cell_pair"}, "impurity_quadrature"),
    ("matsubara_grid", "refined", {"matsubara": "refined"}, "matsubara_quadrature"),
    ("cells", [2, 1], {"faces_nm": [0., .5, 1., 3.], "dose": [.5, .5, 0.]}, "z"),
])
def test_one_parameter(key, value, effective, expected):
    a = _sample()
    b = deepcopy(a)
    b["cfg"][key] = value
    b["axes"].update(effective)
    assert _classify(a, b) == ([expected], [])


def test_same_signed_voltage_and_actual_energy_window():
    a, b = _sample(), _sample()
    b["cfg"].update(field_stride=54, lo_steps=128)
    r = b["axes"]["rule"]
    r.update(first=-896, length=1920, pad=128, step=r["step"]/2, tau=r["tau"]/2)
    r["cut"] = (r["first"] + 144)*r["step"]
    assert _classify(a, b) == (["energy_step"], [])
    r["length"] += 128
    assert _classify(a, b) == (["energy_step", "energy_window"], [])
    b["cfg"]["field_stride"] *= -1
    assert "voltage" in _classify(a, b)[1]
    b["cfg"]["field_stride"] *= -1
    b["voltage_mV"] *= -1
    assert "voltage" in _classify(a, b)[1]


def _extension():
    a, b = _sample(), _sample()
    b["cfg"].update(rings=4, kmax_nm_inv=.9)
    b["axes"].update(k=[0., .3, .6, .9], wk=[.01, .08, .07, .20])
    return a, b


def test_extension_preserves_the_common_measure_up_to_roundoff():
    a, b = _extension()
    b["axes"]["k"][2] = np.nextafter(.6, 1.)
    b["axes"]["wk"][1] = np.nextafter(.08, 0.)
    assert _classify(a, b) == (["kmax"], [])
    assert _classify(b, a) == (["kmax"], [])
    b["axes"]["k"][2] = .55
    assert _classify(a, b) == (["k", "kmax"], [])


def test_common_nodes_with_changed_weights_are_a_second_control():
    a, b = _extension()
    b["axes"]["wk"] = [.01, .08, .16, .11]
    assert _classify(a, b) == (["k_quadrature", "kmax"], [])
    # Даже при совпадении массы внутренней области нужно сравнивать каждый вес.
    b["axes"]["wk"] = [.02, .07, .07, .20]
    assert _classify(a, b) == (["k_quadrature", "kmax"], [])
    a["axes"]["wk"] = [1e-18, .09, .07]
    b["axes"]["wk"] = [2e-18, .09, .07, .20]
    assert _classify(a, b) == (["k_quadrature", "kmax"], [])


@pytest.mark.parametrize("bad", [
    dict(k=[0., .3, .6, .6]), dict(k=[0., .3, .6, 1.]),
    dict(wk=[.01, .08, .07]), dict(wk=[.01, .08, .07, 0.]),
    dict(wk=[.01, .08, .07, -.2]), dict(wk=[.01, .08, .07, .19]),
])
def test_invalid_tail_is_not_a_cutoff_control(bad):
    a, b = _extension()
    b["axes"].update(bad)
    assert "radial_axis_mismatch" in _classify(a, b)[1]


def test_added_nodes_must_lie_outside_the_old_domain():
    a, b = _extension()
    a["axes"]["k"][-1] = b["axes"]["k"][2] = .55
    b["axes"]["k"][3] = .59
    assert _classify(a, b) == (["k", "kmax"], [])
    # Дополнительный узел оказался у меньшей из двух отсечек.
    a["cfg"]["kmax_nm_inv"], b["cfg"]["kmax_nm_inv"] = .9, .6
    assert _classify(a, b) == (["k", "kmax"], [])


def test_changed_radial_method_is_a_quadrature_control():
    a, b = _sample(), _sample()
    b["cfg"].update(gauss_edges=[0., 1.], gauss_orders=[3])
    b["axes"].update(radial="gauss_k_squared", k=[.14, .3, .58], wk=[.04, .08, .04])
    assert _classify(a, b) == (["k_quadrature"], [])


@pytest.mark.parametrize(("changes", "reason"), [
    ({"rings": 9}, "radial_axis_mismatch"),
    ({"lo_steps": 128, "field_stride": 54}, "energy_step_mismatch"),
    ({"energy_lo_min": -10}, "inactive_energy_window"),
    ({"impurity_radial": "node"}, "impurity_rule_mismatch"),
    ({"qz_nodes": 801}, "q_z_axis_mismatch"),
    ({"cells": [3, 3]}, "spatial_axis_mismatch"),
    ({"mix": .25}, "uncontrolled:mix"),
])
def test_inactive_or_other_parameter_is_not_a_control(changes, reason):
    a, b = _sample(), _sample()
    b["cfg"].update(changes)
    assert reason in _classify(a, b)[1]


def test_mass_and_face_geometry_preserve_edges_and_subcell_redistribution():
    a, b = _sample(), _sample()
    b["axes"]["faces_nm"] = [0., .5, 1.+1e-15, 2., 3.]
    x, y, p, q = _common_faces(a, b)
    assert (p.tolist(), q.tolist()) == ([0, 1, 2], [0, 2, 4])
    left = dict(profile=[.4, .6], potential_meV=[1., 3.])
    right = dict(profile=[.3, .1, .3, .3], potential_meV=[1., 1., 3., 5.])
    d = _profile(x, y, p, q, left, right)
    assert d["sheet_N0"] == pytest.approx(0.)
    assert d["common_cells_L1_N0"] == pytest.approx(0.)
    assert d["piecewise_L1_N0"] == pytest.approx(.2)
    assert d["mean_abs_U_meV"] == pytest.approx(2./3)
    current = _faces(x, y, p, q, [1., 2., 3.], [1., 100., 2., 0., 4.])
    assert current["common_delta"] == [0., 0., 1.]
    assert current["peak_common_nm"] == 3.
    assert current["base_mean"] == pytest.approx((1.5+5)/3.)
    assert current["variant_mean"] == pytest.approx((.25*101+.25*102+1+2)/3.)
    assert current["variant_spread"] == 100
    assert current["max_abs_common"] == 1


@pytest.mark.parametrize("edges", [[0., 1., 4.], [0., 1e-16, 1., 3.]])
def test_period_ends_and_ambiguity(edges):
    a, b = _sample(), _sample()
    b["axes"]["faces_nm"] = edges
    with pytest.raises(ValueError):
        _common_faces(a, b)


def test_projection_rotation_subdivision_and_nonmatching_support():
    x = np.array([0., 1., 3.])
    y = np.array([0., .2, 1., 2., 3.])
    a = np.eye(2)
    b = np.array([[.2**.5, 0.], [.8**.5, 0.], [0., .5**.5], [0., .5**.5]])
    q = np.array([[0., -1.], [1., 0.]])
    assert not _projection(x, y, a, b@q)["changed"]
    # Смена знака в одной ячейке меняет носитель подпространства.
    b[2] *= -1
    d = _projection(x, y, a, b)
    assert d["changed"] and d["frobenius"] == pytest.approx(2.**.5)
    assert d["base_outside"] == pytest.approx(1.)
    assert d["variant_outside"] == pytest.approx(1.)
    smaller = _projection(x, x, a[:, :1], a)
    assert smaller["changed"] and smaller["frobenius"] == pytest.approx(1.)
    assert smaller["base_outside"] == pytest.approx(0.)


def test_rescaling_all_nodes_changes_resolution_and_cutoff():
    a, b = _sample(), _sample()
    b["cfg"]["kmax_nm_inv"] = 1.2
    b["axes"].update(k=[0., .6, 1.2], wk=[.04, .32, .28])
    assert _classify(a, b) == (["k", "kmax"], [])


@pytest.mark.parametrize(("qmax", "nodes", "axes"), [
    (12., 481, ["q_z_cutoff"]),
    (12., 401, ["q_z", "q_z_cutoff"]),
    (12.025, 482, ["q_z", "q_z_cutoff"]),
])
def test_symmetric_qz_extension_keeps_step_and_node_parity(qmax, nodes, axes):
    a, b = _sample(), _sample()
    b["cfg"].update(qmax_nm_inv=qmax, qz_nodes=nodes)
    b["axes"]["qz"] = "axis2"
    assert _classify(a, b) == (axes, [])


def _record(name, *, origin=None, settings="a", state=None):
    """Только попарная логика, без имитации чтения больших матриц."""
    from qcl_negf_results.equilibrium_bdd_record import _hash

    a = _sample()
    a["axes"]["frame"] = [[1.], [0.]]
    a.update(schema="bdd-comparison/v1", physical_validation="pending", status="unbalanced",
             identity={"source": "core-a", "software": "runtime-a", "physics": "device-a"},
             summary_sha256=_hash(name), input_sha256=_hash(settings),
             state_sha256=_hash(state or name), checkpoint_sha256=_hash("ck-"+settings),
             restart_sha256=_hash(origin) if origin else None)
    a["observation"] = {
        "mu_meV": 1., "current": {"current": [2., 2., 2.]}, "profile": [.5, .5],
        "potential_meV": [0., 0.], "charge": {"direct_number": 1.},
        "channels": {}, "boundary": {"removed_current": 0.},
        "power": dict.fromkeys(("field", "used", "fresh", "field_plus_used", "field_plus_fresh",
                                 "energy_continuity", "seam_power", "seam_L1"), 0.),
    }
    return a


def _seal_test(record):
    from qcl_negf_results.equilibrium_bdd_record import _hash

    return {**record, "record_sha256": _hash(record)}


def test_diagnostic_pair_cannot_grant_acceptance():
    from qcl_negf_results.equilibrium_bdd_sensitivity import analyze_bdd_pair

    a = _seal_test(_record("primary"))
    for other, kind in [
        (_record("primary"), "duplicate"),
        (_record("copy", state="primary"), "duplicate"),
        (_record("fresh"), "same_input"),
        (_record("replay", origin="primary"), "restart"),
        (_record("replay", origin="someone-else"), "incomparable"),
    ]:
        out = analyze_bdd_pair(a, _seal_test(other))
        assert out["kind"] == kind
        assert out["physical_validation"] == "pending" and out["diagnostic_only"]
        assert out["comparable"] is (kind in ("same_input", "restart"))


def test_false_agreement_and_changed_program_are_not_single_controls():
    from qcl_negf_results.equilibrium_bdd_sensitivity import analyze_bdd_pair

    a = _seal_test(_record("primary"))
    b = _record("other", settings="b")
    b["cfg"]["angles"] *= 2
    b["observation"]["current"]["current"][1] = 4.
    out = analyze_bdd_pair(a, _seal_test(b))
    assert out["kind"] == "single" and out["axes"] == ["angles"]
    assert out["differences"]["current_A_cm2"]["current"]["max_abs_common"] == 2.
    for key in ("state_sha256", "input_sha256", "checkpoint_sha256"):
        altered = {**b, key: a[key]}
        assert analyze_bdd_pair(a, _seal_test(altered))["kind"] == "incomparable"
    for key in ("source", "software", "physics"):
        altered = {**b, "identity": {**b["identity"], key: "changed"}}
        assert analyze_bdd_pair(a, _seal_test(altered))["kind"] == "incomparable"
    altered = _seal_test(b)
    altered["observation"]["current"]["current"][1] = 2.
    with pytest.raises(ValueError):
        analyze_bdd_pair(a, altered)
