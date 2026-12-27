"""Независимая проверка отрицательного аргумента прямым обращением."""
import numpy as np

from qcl_negf_results.equilibrium_contour import _regular


def test_regular_reflection():
    mu = .125
    omega = np.array([.2, .6, 1.])
    moment = np.array([.4, .37, .42])
    z = np.array([.19, .03+.07j, .22+.11j])
    h = np.array([[[.3, v], [v.conjugate(), -.15]] for v in (.08+.13j, .08)])
    iw = 1j*omega[:, None, None]
    plus = np.linalg.inv((mu+iw)*np.eye(2)-h[:, None, :, :])
    minus = np.linalg.inv((mu-iw)*np.eye(2)-h[:, None, :, :])
    expected = np.empty((2, len(z), 2, 2), complex)
    wrong = np.empty_like(expected)
    for j, x in enumerate(z):
        a = moment[:, None, None]/(2*(x-mu-iw))
        b = moment[:, None, None]/(2*(x-mu+iw))
        expected[:, j] = (a*plus+b*minus).sum(axis=1)
        wrong[:, j] = (a*plus+b*plus.conj()).sum(axis=1)
    actual = _regular(z, mu, omega, moment, plus)
    for k, reference in enumerate(expected):
        tol = 128*np.finfo(float).eps*max(1., np.abs(reference).max())
        np.testing.assert_allclose(actual[k], reference, rtol=0., atol=tol)
        error = np.abs(wrong[k]-reference).max()
        assert (error > 1e-3 if k == 0 else error <= tol)
    with np.testing.assert_raises(ValueError):
        _regular(z, mu, omega, moment, plus[:, :, :1, :])
