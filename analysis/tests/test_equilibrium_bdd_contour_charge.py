"""Ориентация контура, обе вертикали и независимый контроль потенциала."""
import numpy as np
import pytest

from qcl_negf_results.equilibrium_bdd_area import _basis
from qcl_negf_results.equilibrium_bdd_causal_direct import _root_search
from qcl_negf_results.equilibrium_bdd_contour_charge import _side_kernel
from qcl_negf_results.equilibrium_bdd_storage import _causal_storage


def test_vertical_hermite_integrals():
    height = np.array([.3, .7, 1.8, 24.])
    n = 7
    actual = _side_kernel(n, height)
    z = np.r_[1j*height, n+1j*height]
    c, w = np.polynomial.legendre.leggauss(56)
    x = .5*(c+1)
    values = _basis(x)*(w[:, None]/(4*np.pi))
    for j in range(n):
        y = z[:, None]-(j+.5)
        expected = 1/(y-x) @ values + (1/(y+x) @ values)*[1., -1., 1.]
        np.testing.assert_allclose(actual[:, j], expected, atol=1e-14, rtol=1e-13)
    # У кромки при η→0 мнимая часть преобразования равна −Γ/2.
    edge = _side_kernel(n, np.array([1e-12]))
    np.testing.assert_allclose(edge[0, 0].imag, -.5*_basis(np.array(.5))*[1., -1., 1.], atol=1e-11)
    np.testing.assert_allclose(edge[1, -1].imag, -.5*_basis(np.array(.5)), atol=1e-11)


def test_contour_root_is_not_repeated():
    t = dict(causal=dict(mode="neutral", prepare_metric="contour", contour_charge=True),
             metrics=dict(roots=0), used_mu=1., fresh_mu=1., preparation=dict(log=[dict(mu=1.)]))
    assert _root_search(t, dict(mu=0.)) == dict(status="fixed_after_preparation", iterations=0)
    for bad in (dict(used_mu=0.), dict(fresh_mu=0.), dict(metrics=dict(roots=1)),
                dict(preparation=dict(log=[dict(mu=2.)]))):
        with pytest.raises(ValueError):
            _root_search(dict(t, **bad), dict(mu=0.))


def test_contour_budget_has_two_columns():
    layout = dict(dimensions=dict(rank=7, cells=9, rings=4), working_nodes=776, pad=8)
    src = dict(passport=dict(acoustic=dict(shifts=5)), causal=dict(area_order=2, interpolation="hermite5"))
    direct = _causal_storage(src, layout, 2, 6)
    src["causal"]["contour_charge"] = True
    closed = _causal_storage(src, layout, 2, 6)
    n = 1552
    extra = 8*n*4*(160+8*4)+16*4*(n+32)*(2*49+6*9+8)+4096*(49+9)*4
    assert closed["contour_buffers"] == extra == closed["memory"]-direct["memory"]
    assert closed["disk"] == direct["disk"]
