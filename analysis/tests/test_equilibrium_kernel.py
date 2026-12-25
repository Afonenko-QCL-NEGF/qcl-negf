import numpy as np
import pytest

from qcl_negf_results.equilibrium import _bdd_basis_options
from qcl_negf_results.equilibrium_matsubara_sources import _grouped_kernel


def test_ordered_radial_average():
    w = np.array([1., 2., 4., 5., 8.])
    x = np.arange(25.).reshape(5, 5)
    x = x + x.T
    p = dict(bdd_kernel_groups=2, radial_weights=w)
    y = _grouped_kernel(p, x.copy())
    proj = np.array([[1/3, 2/3, 0, 0, 0]]*2 + [[0, 0, 4/17, 5/17, 8/17]]*3)
    np.testing.assert_allclose(y, proj @ x @ proj.T)
    z = _grouped_kernel(dict(p, bdd_kernel_groups=1), x[:, :, None, None].copy())
    np.testing.assert_allclose(z, w @ x @ w / w.sum()**2)
    assert np.array_equal(x, _grouped_kernel(dict(p, bdd_kernel_groups=5), x.copy()))


def test_radial_kernel_passport():
    cfg = dict(matsubara_grid="standard", rings=5, bdd_kernel_groups=1, bdd_kernel_reduced=True)
    _bdd_basis_options(cfg, cfg)
    for bad in [dict(bdd_kernel_groups=k) for k in (0, True, 2, 6)] + [
            dict(bdd_kernel_reduced=1), dict(bdd_quadrature={}), dict(matsubara_compress=True)]:
        with pytest.raises(ValueError):
            _bdd_basis_options(cfg | bad, cfg | bad)
    with pytest.raises(ValueError):
        _bdd_basis_options(cfg, dict(cfg, bdd_kernel_reduced=False))
