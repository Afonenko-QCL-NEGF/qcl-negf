"""Контроль относительной ошибки малых матриц до суммирования по энергии."""
import numpy as np
import pytest

from qcl_negf_results.modular_scatter import _matrix_error


@pytest.mark.parametrize("scale", [1e-200, 1e-280, 1e-308])
def test_fresh_tail_detects_reversed_sign_even_next_to_large_signal(scale):
    a = np.zeros((2, 2, 2), complex)
    a[0, 0, 0] = 1.
    a[0, 1, 1], a[1, 0, 1] = scale*1j, -scale*1j
    b = a.copy()
    b[:, :, 1] *= -1
    with pytest.raises(ValueError, match="modular kernel fresh_p"):
        _matrix_error(a, b, "p")


@pytest.mark.parametrize("scale", [1., 1e-200, np.finfo(float).tiny, 1e200])
def test_fresh_threshold_is_unchanged_under_rescaling(scale):
    a = np.array([[[complex(scale, -scale)]]])
    with np.errstate(over="raise", divide="raise", invalid="raise"):
        error = _matrix_error(a, a*(1-9e-11), "n")
        assert error == pytest.approx(9e-11, abs=2e-16)
        with pytest.raises(ValueError, match="modular kernel fresh_n"):
            _matrix_error(a, a*(1-1.1e-10), "n")


def test_fresh_zero_and_subnormal_roundoff_keep_floatmin_denominator():
    a = np.zeros((1, 1, 2), complex)
    b = a.copy()
    b[0, 0, 1] = np.finfo(float).smallest_subnormal
    assert _matrix_error(a, a, "p") == 0.
    assert _matrix_error(a, b, "p") == np.finfo(float).eps
