"""Контроль измерения площади по полной цепи и аналитическому пику."""
import math

import numpy as np
import pytest

from qcl_negf_results.equilibrium_bdd_annular import _integral, _lower, _upper, _validate_report
from qcl_negf_results.equilibrium_bdd_chain import _kinetics, _project


def test_isolated_peak_between_nodes():
    c, gamma = .431, 1.e-4
    a = np.eye(3, dtype=complex)*(c+1j*gamma)
    rates = np.ones((4, 3, 1, 1))*gamma
    rates[2] *= 2
    rates[3] *= .5
    q = np.ones((1, 1))
    result, err = _integral(a, np.ones(3), rates, q, 0., 1.)
    expected = math.atan((1-c)/gamma)+math.atan(c/gamma)
    assert err <= 1e-14
    np.testing.assert_allclose(result[1], np.eye(3)*expected, rtol=2e-12)
    np.testing.assert_allclose(result[1]+result[2], 1j*(result[0]-result[0].conj().T), atol=1e-11)
    np.testing.assert_allclose(result[3], 2*result[1])
    np.testing.assert_allclose(result[4], .5*result[2])
    assert abs(gamma*result[0, 1, 1]) < 1.e-3
    with pytest.raises(ValueError, match="real pole"):
        _integral(a.real.astype(complex), np.ones(3), rates, q, 0., 1.)


@pytest.mark.parametrize("shift", [-1, 0, 1])
def test_bonds_and_injections(shift):
    q = np.array([[.8, .6], [.6, -.8]])
    h = np.array([[.06, -.021], [-.021, .04]])
    ends = -.014, .012, -.008
    slope = np.array([.032, .044])
    z = (.1*np.arange(-2, 3)+.057).astype(complex)
    y = z+.035j
    template = np.repeat(np.eye(2)[None], 3, axis=0).astype(complex)
    n = .031*template
    n[:, 0, 1] = .008j
    n[:, 1, 0] = -.008j
    p = .048*template
    r = .02*template
    used = dict(r=r, n=n, p=p, h=r-.5j*(n+p))
    fresh = dict(n=1.5*n, p=.25*p)
    out = {k: np.empty((len(z), 2, 2), complex) for k in "GLPY"}
    source = np.empty((3, 3, 2), complex)
    args = q, ends, 1, shift, .1
    limits = .01, .13
    hi = _upper(y, h, slope, *args, used, out, *limits, source)
    lo = _lower(z, h, slope, *args, used, fresh, out, *limits, source, None)
    reference = {key: np.zeros_like(v) for key, v in out.items()}
    profiles = [np.zeros_like(v) for v in (*hi[:2], *lo[:3], source)]
    x, w = np.polynomial.legendre.leggauss(36)
    for t, weight in zip(.07+.06*x, w/2, strict=True):
        trial = {k: np.empty_like(v) for k, v in out.items()}
        b = np.empty_like(source)
        a = h+np.diag(slope*t)
        uy = _project(y, a, *args[:1], used["h"], *args[1:], trial["Y"], upper=True, source=b)
        ky = _kinetics(z, a, *args, used, fresh, trial, moments=b)
        for value, actual in zip(profiles, (*uy[:2], *ky[:3], b), strict=True):
            value += weight*actual
        for key in out:
            reference[key] += weight*trial[key]
    for key in out:
        np.testing.assert_allclose(out[key], reference[key], atol=2.e-12, rtol=1.e-11)
    for value, actual in zip(profiles, (*hi[:2], *lo[:3], source), strict=True):
        np.testing.assert_allclose(actual, value, atol=2.e-12, rtol=1.e-11)
    np.testing.assert_allclose(np.sqrt(lo[3][:, 0]/lo[3][:, 1]), [.5, .75], atol=1.e-11)


def test_annular_output_guard():
    plan = dict(method="annular", source="constant_in_ring", reference="nodes",
                max_dimension=256, full=True, workers=1, lines_bytes=1, work_bytes=2, required_bytes=3)
    a = dict(methods=["contacts", "positive", "full"],
             reasons=["none", "small", "order", "breakdown", "dimension", "decomposition", "kinetic_skew"],
             upper=[dict(previous=32, order=64, green=.4, profile=0., current=0., power=0., passed=True)])
    t = dict(annular=a, replay=dict(annular_plan=plan, required_memory_bytes=4))
    shape = (5, 2)
    data = {"annular_"+k: np.full(shape, v) for k, v in
            dict(method=1, order=12, fallback=1, closure=1.e-13).items()}
    _validate_report(t, data.copy(), shape, 21)
    for key, value in (("order", 8), ("fallback", 3), ("method", 0), ("closure", 2.e-8)):
        with pytest.raises(ValueError, match="lower checks"):
            _validate_report(t, {**data, "annular_"+key: np.full(shape, value)}, shape, 21)
    a["upper"][0]["green"] = 2.
    with pytest.raises(ValueError, match="upper checks"):
        _validate_report(t, data.copy(), shape, 21)
