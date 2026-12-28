"""Изменения состояния до усреднения фаз."""
import numpy as np
import pytest

from qcl_negf_results.modular_phase_evolution import _change, _relative, phase_evolution


def test_phase_norm_does_not_cancel_opposite_changes():
    x = np.ones((1, 2, 2, 2))
    y = x+np.array([.25, -.25])
    ring, phase = np.array([3., 1.]), np.array([.5, .5])
    m = _relative(x, y, ring, phase)
    assert m["relative"] == pytest.approx(.25/np.sqrt(1+.25**2))
    assert m["worst"] == pytest.approx(.25) and m["phase"] == 2
    z = x.astype(complex)
    z[:, :, 1, 0] += 1j
    assert _relative(x, z, ring, phase)["relative"] == pytest.approx(1/3)
    with pytest.raises(ValueError):
        _relative(x, y, -ring, phase)


def test_changes_use_the_entire_fresh_pair():
    a = np.ones((1, 2, 1, 2))
    wk, weights = np.array([1.]), np.array([.5, .5])
    old = dict(L=a, P=a, sigma=2j*a, used_n=a, fresh_n=a*.75, used_p=a,
               fresh_p=a*1.25, used_U=np.array([.2]), fresh_U=np.array([.1]))
    new = dict(L=a, P=a, sigma=2j*a, used_n=a*.75, used_p=a*1.25, used_U=np.array([.1]))
    out = _change(old, new, wk, weights)
    assert out["lines"]["sigma"]["worst"] == 0.
    assert out["lines"]["n"]["worst"] == pytest.approx(.25)
    assert out["lines"]["p"]["relative"] == pytest.approx(.2)
    assert out["maximum"] == pytest.approx(.5)
    for k in ("used_n", "used_p", "used_U"):
        with pytest.raises(ValueError, match="discontinuous"):
            _change(old, dict(new, **{k: new[k]*.99}), wk, weights)
    with pytest.raises(ValueError, match="empty"):
        phase_evolution([])


def test_start_difference_separates_phase_cancellation_and_ring_cancellation():
    from qcl_negf_results.modular_phase_evolution import phase_start_difference

    x = np.ones((1, 2, 2, 2))
    j = np.zeros((2, 2, 2, 2))
    a = dict(L=x, P=x, used_n=x, used_p=x, fresh_n=x, fresh_p=x, sigma=-1j*x,
             face_current=j, used_U=np.zeros(1), fresh_U=np.zeros(1))
    axes = dict(nz=1, nk=2, ne=2, step=np.pi, spin=2, current_scale=3., target_dimless=2., wk=[1., 1.])
    w = [.5, .5]
    dl = x*np.array([.25, -.25])
    b = dict(a, L=x+dl, P=x-dl, used_n=x+dl, used_p=x-dl, face_current=j+2., fresh_U=np.ones(1))
    d = phase_start_difference(a, b, axes, w)
    assert d["lines"]["used_width"]["relative"] == d["number"] == d["profile_L1"] == 0.
    assert d["lines"]["P"]["worst"] == pytest.approx(.25)
    assert d["occupied_L1"] == .5 and d["phases"] == [.5, -.5]
    assert d["residual"]["n"]["difference"] == pytest.approx(.5)
    assert d["residual"]["U"]["difference"] == 1.
    assert d["faces"] == [24., 24.]
    c = dict(a, L=x+.25*np.array([[1.], [-1.]]))
    d = phase_start_difference(a, c, axes, w)
    assert d["number"] == 0. and d["profile_L1"] == .5
    with pytest.raises(ValueError):
        phase_start_difference(a, dict(c, fresh_p=x[0]), axes, w)
    with pytest.raises(ValueError):
        phase_start_difference(a, c, axes, [.5, .6])
