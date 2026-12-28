"""Контурный поиск пропущенного веса и контроль ориентации дуги."""
import numpy as np
import pytest

from qcl_negf_results.modular_phase_contour import _path, _difference, _integrate
from qcl_negf_results.modular_phase_continuous import Cauchy


def test_narrow_line_between_real_nodes():
    def integral(order):
        x, w = _path(order)
        return -np.imag(w@(1/(x-.07+1.e-7j)))/np.pi

    exact = (np.arctan(.43/1.e-7)+np.arctan(.57/1.e-7))/np.pi
    assert integral(-4) < 1.e-4
    assert integral(20) == pytest.approx(exact, abs=1.e-13)


def test_displaced_triangular_chain_contour():
    sigma = Cauchy(np.full((24, 2), 1.4), 3)
    geom = (np.zeros((2, 1)), np.array([-.31]), (-.27, .02, -.04))
    grid = (np.arange(24)-11.5)*.05
    arc, a = _integrate(sigma, grid, .05, 0, 0, 1, geom, 20, (.04, .35))
    real, b = _integrate(sigma, grid, .05, 0, 0, 1, geom, -12, (.04, .35))
    # Крайние полуинтервалы имеют логарифмическую особенность на краю обрезания.
    np.testing.assert_allclose(arc[1:-1], real[1:-1], atol=2.e-14)
    np.testing.assert_allclose(a[1:-1], b[1:-1], atol=2.e-14)
    assert (arc > a).all() and (a > 0).all()


def test_panel_norm_precedes_signed_sum():
    x = np.array([[.25, .75], [.75, .25]])
    delta = _difference(x, 1-x, 2.)
    assert delta["net_L1"] == 0. and delta["local_L1"] == 2.
    assert delta["sheet_positive"] == 2.
