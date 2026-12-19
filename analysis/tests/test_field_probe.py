import json

import numpy as np
import pytest

from qcl_negf_results import field_probe
from qcl_negf_results.field_probe import probe_field_spectrum


def _field(*, stride=2, scale=1., gamma_meV=9., e0_eV=.2):
    # Scalar Dyson problem with a nonunit modal basis, unequal period
    # projections, one structural null direction and two different rings.
    unit = 1000*e0_eV
    grid = np.arange(-12, 13)*8.75+2.1875
    ne = len(grid)
    d = np.arange(ne)
    bases = scale*np.sqrt([.08, .66, .26])[:, None, None]*np.array([[1.], [0.]])
    S = scale**2*np.eye(1)
    h = S[..., None]*np.array([425., 4.9])/unit
    hartree = .2*S/unit
    widths = gamma_meV*(1+.015*d)/unit
    src = np.zeros((4, 2, ne, 2, 5))
    src[0, 0, :, :, 3] = .7*widths[:, None]
    src[0, 1, :, :, 0] = .3*widths[:, None]
    src[1, 0, :, :, 2] = .1*widths[:, None]
    # Build the nodal answer by direct differences of x log |x|, independently
    # of the projection, finite tail expansion, folding and complex continuation.
    def f(x):
        return x*np.log(np.maximum(1, abs(x)))

    sigma = 0.
    for offset, b in enumerate(bases[:, 0, 0], -1):
        x = d[:, None]-d+offset*stride
        pv = (f(x+1)+f(x-1)-2*f(x))/(2*np.pi)
        sigma += b**2*((pv-.5j*(x == 0))@widths)
    saved_r = 1/(grid[:, None]*S/unit-h[0, 0]-hartree-sigma[:, None])
    return dict(state_sha256="e"*64, energies_meV=grid, k_nm_inv=[0., .13], e0_eV=e0_eV,
                stride=stride, overlap=S, bases=bases, hamiltonian=h, hartree=hartree,
                applied=src, saved_r=saved_r[None, None, :, :], spectral_errors=[1., .07])


def test_hat_transform_matches_independent_quadrature_and_upper_boundary():
    z = np.array([-.8+.25j, 1+.5j, .7j, -3.49+.125j, 3.51+.25j, 1000+.25j])
    x, w = np.polynomial.legendre.leggauss(80)
    t = (x+1)/2.
    integral = sum((1/(z[:, None]-sign*t))@((1-t)*w/2) for sign in (-1, 1))/(2*np.pi)
    np.testing.assert_allclose(field_probe._hat(z), integral, atol=1e-15, rtol=2e-14)
    boundary = field_probe._hat(np.array([-1., -.25, 0., .25, 1.]))
    np.testing.assert_allclose(boundary.imag, [0., -.375, -.5, -.375, 0.])
    np.testing.assert_allclose(boundary.real[[0, 2, 4]], [-np.log(2)/np.pi, 0., np.log(2)/np.pi])
    with pytest.raises(ValueError):
        field_probe._hat(z.conj())


@pytest.mark.parametrize("stride", [-2, 0, 2])
def test_one_ring_replay_respects_units_shift_and_metric_support(stride):
    reports = [probe_field_spectrum(**_field(stride=stride, scale=s, e0_eV=u))
               for s, u in ((1., .2), (3.5, .08))]
    for r in reports:
        assert r["status"] == "within_probe_margin"
        assert r["coverage"] == "partial" and r["physical_validation"] == "pending"
        assert r["direct_control_required"] and not r["physical_totals_changed"]
        assert (r["ring"], r["cell"], r["center_meV"]) == (1, 12, 2.1875)
        assert (r["eligible_cells"], r["total_cells"]) == (30, 50)
        assert (r["metric_rank"], r["local_rank"], r["metric_nullity"]) == (1, 2, 1)
        assert r["metric_scope"] == "retained_support"
        assert r["anchor_relative"] < 1e-13 and r["normalized_complex_residual"] < 1e-13
        assert r["samples"] == 403 and r["gap"] < 1e-11
        change = r["unweighted_cell"]
        assert change["rule"] == "GL18p3" and change["gl_minus_node_mean_trace"] < -.02
        assert change["gl_minus_node_relative_to_metric"] == pytest.approx(-change["gl_minus_node_mean_trace"])
        json.dumps(r, allow_nan=False)
    assert reports[0]["curvature"] == pytest.approx(reports[1]["curvature"], rel=1e-13)


def test_refinement_stays_local_and_preserves_input():
    field = _field(gamma_meV=1.)
    saved = field["saved_r"].copy()
    report = probe_field_spectrum(**field)
    assert report["status"] == "refined" and report["gap"] > 1e-5
    assert report["refined_gap"] + report["estimated_error"] < report["tolerance"]
    assert report["samples"] <= report["sample_limit"] == 768
    assert report["direct_control_required"] and not report["physical_totals_changed"]
    assert report["unweighted_cell"]["rule"] == "refined"
    assert report["unweighted_cell"]["gl_minus_node_mean_trace"] > .6
    np.testing.assert_array_equal(field["saved_r"], saved)


def test_nonorthogonal_complex_modes_recover_the_original_ring_norm():
    modes = np.array([[1., .2j], [.1-.1j, .7]])
    center = np.array([[.4, .2j], [.1j, .08], [.1, -.12]])@modes
    overlap = modes.conj().T@modes
    T, _, s = field_probe._projection(overlap, center, {})
    metric = center@np.linalg.solve(overlap, center.conj().T)
    np.testing.assert_allclose(T@np.linalg.solve(overlap, T.conj().T), np.eye(2), atol=1e-14)
    change = np.array([[.5, 1j], [-1j, -.3]])
    direct = center@change@center.conj().T
    scaled = s[:, None]*(T@change@T.conj().T)*s
    assert np.linalg.norm(scaled)/np.linalg.norm(s*s) == pytest.approx(
        np.linalg.norm(direct)/np.linalg.norm(metric), rel=1e-14)


@pytest.mark.parametrize(("gamma", "reason"), [(0., "window_unresolved"), (.02, "depth_exhausted")])
def test_hidden_line_is_flagged_even_with_no_imaginary_signal(gamma, reason):
    field = _field(gamma_meV=gamma)
    if not gamma:
        assert not field["saved_r"].imag.any()
    report = probe_field_spectrum(**field)
    assert (report["ring"], report["cell"]) == (1, 12)
    assert report["status"] == "inconclusive" and report["reason"] == reason
    assert report["gap"] > .15 and report["moment_gap"] > .05
    assert "unweighted_cell" not in report
    assert report["samples"] <= report["sample_limit"] and not report["physical_totals_changed"]


def test_singular_projection_beyond_the_structural_nullity_is_unusable():
    field = _field()
    field.update(overlap=np.eye(2), hartree=np.zeros((2, 2)), hamiltonian=np.zeros((2, 2, 2)),
                 saved_r=np.zeros((2, 2, 25, 2)), bases=np.repeat(field["bases"], 2, axis=2))
    report = probe_field_spectrum(**field)
    assert report["status"] == "inconclusive" and report["reason"] == "ill_conditioned_metric"
    assert report["metric_rank"] == 1 and report["samples"] == 0


@pytest.mark.parametrize(("key", "factor", "reason"), [
    ("saved_r", 1.01, "saved_retarded_mismatch"),
    ("applied", -1, "nonpassive_width"),
    ("hamiltonian", 1j, "nonhermitian_hamiltonian"),
    ("stride", 13, "incompatible_field_axes"),
    ("e0_eV", -1, "incompatible_field_axes"),
])
def test_bad_replay_stays_inconclusive(key, factor, reason):
    field = _field()
    field[key] = field[key]*factor
    report = probe_field_spectrum(**field)
    assert report["status"] == "inconclusive" and report["reason"] == reason
    assert report["samples"] <= 1 and not report["physical_totals_changed"]


def test_energy_axis_and_work_limits(monkeypatch):
    field = _field()
    field["energies_meV"][5] += .1
    assert probe_field_spectrum(**field)["reason"] == "nonuniform_energy"
    field = _field()
    field["stride"] = 20
    field["bases"] = np.broadcast_to(field["bases"][1], (501, 2, 1))
    assert probe_field_spectrum(**field)["reason"] == "matrix_budget"
    monkeypatch.setattr(field_probe, "_MAX_SAMPLES", 12)
    report = probe_field_spectrum(**_field())
    assert report["reason"] == "sample_budget" and report["samples"] == 7
    assert report["status"] == "inconclusive" and report["coverage"] == "partial"
