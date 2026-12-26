"""Контроль вычислений в узком резонансе на решаемых малых цепях."""
import numpy as np
import pytest

from qcl_negf_results import equilibrium_bdd_chain as chain
from qcl_negf_results import equilibrium_bdd_precision as precision


_WIDE = np.finfo(np.longdouble).eps < np.finfo(float).eps


@pytest.mark.skipif(np.finfo(np.longdouble).nmant < 58, reason="нет 58 бит мантиссы")
def test_weak_contact_preserves_extended_projection():
    z = np.clongdouble(1+.5j)
    delta = np.longdouble(2.)**-58
    a = np.array([[-z+delta, 1.]]*2).conj()
    rate = np.array([[[1., z], [z.conjugate(), 1.25]]]*2, dtype=complex)
    rate[1, 1, 1] -= np.finfo(float).eps
    expected = np.array([delta**2, delta**2-np.finfo(float).eps])
    np.testing.assert_array_equal(chain._contact_injection(a, rate), expected)


def _narrow(shift=0, *, occupation=.25):
    q = np.eye(2)
    h = np.array([[1000., -1000.], [-1000., 1000.]])
    energy = np.array([-.31, .100001, .47], complex)
    eye = np.eye(2, dtype=complex)[None]
    state = dict(r=.1*eye, n=(occupation*2.e-6)*eye, p=((1.-occupation)*2.e-6)*eye)
    out = {k: np.empty((len(energy), 2, 2), complex) for k in ("G", "L", "P")}
    chain._kinetics(energy, h, q, (0., 0., 0.), 0, shift, .3, state, state, out)
    # Диагонализация точна до вычисления двух скалярных знаменателей.
    dz = energy[1]-.1+1.e-6j
    expected = .5*(np.ones((2, 2))/dz+(h/1000.)/(dz-2000.))
    return out, expected


@pytest.mark.skipif(not _WIDE, reason="нет расширенной мантиссы")
def test_zero_recomputes_matrix_before_rounding():
    out, exact = _narrow()
    np.testing.assert_allclose(out["G"][1], exact, rtol=8.e-11)
    for k, scale in (("L", .5e-6), ("P", 1.5e-6)):
        np.testing.assert_allclose(out[k][1], scale*exact @ exact.conj().T, rtol=8.e-11)
        assert not out[k][[0, 2]].any()


@pytest.mark.skipif(not _WIDE, reason="нет расширенной мантиссы")
def test_refinement_preserves_independent_occupations_at_fixed_width():
    x, _ = _narrow(occupation=.25)
    y, _ = _narrow(occupation=.75)
    np.testing.assert_array_equal(x["G"], y["G"])
    np.testing.assert_allclose(x["L"], y["P"], rtol=2.e-14)
    np.testing.assert_allclose(x["P"], y["L"], rtol=2.e-14)
    assert np.linalg.norm(x["P"]-x["L"]) > 1.e4


def test_bad_preconditioner_rejected(monkeypatch):
    a = np.eye(2, dtype=np.clongdouble)
    monkeypatch.setattr(np.linalg, "inv", np.zeros_like)
    with pytest.raises(ValueError, match="BDD extended inverse"):
        precision._solve(a, None)


def test_selection_does_not_change_driven_equations(monkeypatch):
    def forbidden(*args):
        pytest.fail("the unshifted recurrence cannot be used in the field")
    monkeypatch.setattr(chain, "refine_unshifted", forbidden)
    _narrow(1)


def test_no_extended_mantissa_keeps_direct_path(monkeypatch):
    monkeypatch.setattr(precision, "_WIDE_EPS", np.finfo(float).eps)
    with pytest.warns(RuntimeWarning, match="keeping binary64"):
        out, _ = _narrow()
    direct, _ = _narrow(1)
    for k in out:
        np.testing.assert_array_equal(out[k], direct[k])


@pytest.mark.skipif(not _WIDE, reason="нет расширенной мантиссы")
def test_both_contacts_match_dense_chain_for_each_source():
    # Проверяем ориентацию инжекций комплексными внедиагональными элементами.
    h = np.array([[.9, -.071, 0.], [-.071, 1.2, -.082], [0., -.082, .93]])
    q = np.array([[.6, 0.], [.8, 0.], [0., 1.]])
    r = np.array([[.04, .023j], [-.023j, -.05]])
    n = np.array([[.12, .04j], [-.04j, .37]])
    p = np.array([[.8, .03-.012j], [.03+.012j, .35]])
    rates = [n, p, p/7, n*3]
    ends = -.16, .08, -.04
    g, feeds, err = precision._period(.99, h, q, r, rates, ends, 2, chain._contact_injection)
    assert err <= 64*precision._WIDE_EPS*len(h)
    a = .99*np.eye(3)-h-q @ (r-.5j*(n+p)) @ q.T
    full = np.kron(np.eye(5), a)
    for k in range(3, 15, 3):
        full[k-1, k] = full[k, k-1] = -ends[0]
    full[0, 0] -= ends[1]
    full[-1, -1] -= ends[2]
    rows = np.linalg.inv(full)[6:9]
    np.testing.assert_allclose(g, rows[:, 6:9], rtol=2.e-14)
    for rate, pair in zip(rates, feeds, strict=True):
        expected = rows @ np.kron(np.eye(5), q @ rate @ q.T) @ rows.conj().T
        injection = q @ rate @ q.T
        injection[[0, -1], [0, -1]] += pair
        np.testing.assert_allclose(g @ injection @ g.conj().T, expected, rtol=2.e-14)
