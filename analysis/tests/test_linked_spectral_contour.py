import numpy as np

from qcl_negf_results.linked_spectral_contour import integrate_windows


def test_contour_includes_narrow_pole_outside_archived_window():
    etas = np.array([1e-4, 2.5e-5])
    windows = [-128.0, -2.0, 3.0, 128.0]
    centers = np.array([0.71875, 4.1])
    actual = integrate_windows(
        windows, 0.25, 32, np.array([-2.0, 0.1, 3.0]), np.array([0]), 0.0,
        [np.eye(2)], np.diag(centers), np.zeros((1, 2, 2)), etas,
        {"contour_step_scaled": 1.0, "batch_size": 16},
    )
    phases = np.arctan((np.array(windows)[:, None, None] - centers[:, None]) / etas)
    expected = np.diff(phases, axis=0).sum(axis=1) / np.pi
    np.testing.assert_allclose(actual, expected, rtol=0, atol=5e-12)
