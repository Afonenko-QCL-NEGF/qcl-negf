import numpy as np
import pytest

from qcl_negf_results.equilibrium_bdd_causal_mass import _ring


def test_window_is_not_extended_mass():
    eye = np.eye(2)
    a = dict(node=.6*eye, inner=.6*eye, left=.15*eye, right=.25*eye)
    a.update({"coarse_"+k: a[k] for k in ("inner", "left", "right")})
    row = dict(window=.4, spectral=0., closure=0., quadrature=0., uncertainty=0., minimum_psd=.15, mismatch=0.)
    assert _ring(a, row, 2) == "ok"
    assert _ring(a, dict(row, mismatch=2.e-10), 2) == "operator"
    assert _ring(dict(a, node=.59*eye), dict(row, window=.41, spectral=.01), 2) == "spectral"
    with pytest.raises(ValueError, match="mass"):
        _ring(dict(a, right=.24*eye), row, 2)
    with pytest.raises(ValueError, match="Hermitian"):
        _ring(dict(a, node=a["node"]*(1+1j)), row, 2)
