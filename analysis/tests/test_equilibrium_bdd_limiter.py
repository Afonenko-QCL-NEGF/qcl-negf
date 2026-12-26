"""Спектральный контроль границы Безье, обе линии и тег при повторе."""
import numpy as np
import pytest

from qcl_negf_results import equilibrium_bdd_causal as causal
from qcl_negf_results.equilibrium_bdd_area import _derivatives, _kernel, _line, area_nodes
from qcl_negf_results.equilibrium_bdd_smooth import _continuous_factor, hermite_lines, smooth_line_errors


@pytest.mark.parametrize("side", [-1, 1])
def test_control_spectrum(side):
    w = np.array([[2., .2j], [-.2j, 1.]])
    d = side*3*w
    f = 0*w
    value = _continuous_factor(w, d, f, .25, 1.)
    # Слева расстояние короче, предел определяет только правый наклон вниз.
    expected = 1./1.2 if side == -1 else 1.
    assert value == pytest.approx((1-1.e-10)*expected, abs=1.e-14, rel=0.)
    assert _continuous_factor(0*w, d, f, 1., 1.) == 0.


def test_continuous_two_lines():
    a = np.ones((17, 1, 1), dtype=complex)
    phase = np.array([0.])
    y = .68
    before = hermite_lines(a, y)
    after = hermite_lines(a, y, "continuous")
    for x, z in zip(before, after, strict=True):
        np.testing.assert_array_equal(x, z)
    a[7:] = .02
    r, h, factors = hermite_lines(a, y, "continuous")
    old_r, old_h, old = hermite_lines(a, y)
    assert np.any(factors > old) and np.any(factors < 1)
    assert np.linalg.norm(old_r-r) > 1e-8 and np.linalg.norm(old_h-h) > 1e-8
    state = dict(n=.4*a, p=.6*a, r=r, h=h)
    errors, _ = smooth_line_errors(a, state, y, "continuous")
    assert max(errors.values()) < 1e-12
    with pytest.raises(ValueError, match="transform"):
        smooth_line_errors(a, state, y)
    terms, scales = _derivatives(a[:, None], phase, 5, "continuous")
    np.testing.assert_allclose(scales[:, 0], factors, atol=1e-13, rtol=0.)
    for height, ref in ((0., r), (y, h)):
        kern = _kernel(len(a), phase, phase, height)
        np.testing.assert_allclose(_line(terms, kern)[:, 0], ref, atol=1.e-13, rtol=0.)
    with pytest.raises(ValueError, match="limiter"):
        hermite_lines(a, y, "bad")
    with pytest.raises(ValueError, match="limiter"):
        _derivatives(a[:, None], phase, 7, "bad")


@pytest.mark.parametrize("schema", ["qcl-bdd-causal/v1", "qcl-bdd-causal/v2"])
def test_limiter_choice_restart(monkeypatch, schema):
    op = dict(mode="neutral", interpolation="hermite5")
    smooth = dict(op, limiter="continuous")
    assert not area_nodes(dict(causal=smooth))
    for other in (dict(op, limiter="dyadic"), dict(op, limiter=False),
                  dict(smooth, interpolation="linear")):
        with pytest.raises(ValueError, match="limiter"):
            area_nodes(dict(causal=other))
    monkeypatch.setattr(causal, "_header", lambda *args, **kw: None)
    for old, new in ((op, smooth), (smooth, op)):
        earlier = dict(schema=schema, causal=old, versions={}, rule={})
        selected = dict(earlier, causal=new, previous_sha256="digest")
        monkeypatch.setattr(causal, "_document", lambda *_: (earlier, "digest"))
        with pytest.raises(ValueError, match="changed limiter"):
            causal._previous("previous", selected, {}, "base")
        selected["schema"] = "qcl-bdd-causal/v2" if schema.endswith("v1") else "qcl-bdd-causal/v1"
        with pytest.raises(ValueError, match="changed schema"):
            causal._previous("previous", selected, {}, "base")
