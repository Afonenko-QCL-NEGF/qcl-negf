"""Проверки на положительной мере с известным точным интегралом."""
import math

import numpy as np
import pytest

from qcl_negf_results.equilibrium_bdd_thermal import _bounds, thermal_window


@pytest.mark.parametrize("height,phase", [(.75, .5), (2., .1), (5.75, .5)])
def test_atom_at_either_edge_or_inside(height, phase):
    s = dict(first=-448, length=960, step=1., y=height, phase=phase, tau=4., cut=-304.)
    theta, mu = 7.5, 34.
    b = _bounds(s, mu, theta)
    remainder = sum(b[k] for k in ("upper_truncation", "strip_lower", "strip_upper"))

    def weight(x):
        return 1/(1+np.exp((x-mu)/theta))/(1+np.exp((s["cut"]-x)/s["tau"]))

    z = np.arange(-448, 512)+phase+1j*height
    poles = np.array([-601., -448.5+phase, -304.4, -93., .5, 34., 35.1, 511.5+phase, 800.])
    # G(z) = 1/(z−ω). Интеграл на полной прямой равен значению окна на атоме.
    measured = -np.imag(weight(z)[:, None]/(z[:, None]-poles)).sum(0)/np.pi
    np.testing.assert_allclose(measured, weight(poles), rtol=0, atol=remainder+4e-15)
    assert max(weight(poles[[0, 1, -2, -1]])) <= b["real_exterior"]*(1+1e-14)
    if height == 5.75:
        assert 1.8e-15 < sum(b.values()) < 2.1e-15
    else:
        assert np.max(abs(measured-weight(poles))) > 1e-7


def test_weights_applied_once_and_units_cancel():
    rule = dict(first=-100, length=190, step=1., y=5., phase=.5, tau=4., cut=-80.)
    cfg = dict(cells=[1, 1], rings=2)
    p = dict(spin=2, sheet_cm2=1e10, L0_m=1e-8, radial_weights=[.03, .05])
    q = dict(T=[.2, .2, .3, .3], FA=[.1, .2, .3, .4])
    f = dict(rule=rule, mu=1., bridge=dict(free_zero=dict(initial=dict(integrals=q))))
    b = dict(continuation=f, kT=7.)
    t = dict(passport=p, matsubara=b)
    report = thermal_window(t, cfg)
    assert report["scale"] == pytest.approx(32.)
    assert report["signed_by_ring"] == pytest.approx([.1, -.1])
    assert report["signed"] == pytest.approx(0., abs=1e-15)
    assert report["L1"] == pytest.approx(.2)
    assert report["conditional_bound"] == pytest.approx(32*sum(_bounds(rule, 1., 7.).values()))
    for k in ("step", "cut", "tau"):
        rule[k] *= .125
    f["mu"] *= .125
    b["kT"] *= .125
    assert thermal_window(t, cfg) == report
    p["radial_weights"][0] = -.03
    with pytest.raises(ValueError, match="thermal measure"):
        thermal_window(t, cfg)


@pytest.mark.parametrize("height", [0., math.pi*4, math.pi*4+.01])
def test_no_strip_across_pole(height):
    s = dict(first=-40, length=64, step=1., y=height, phase=.5, tau=4., cut=-20.)
    with pytest.raises(ValueError, match="thermal strip"):
        _bounds(s, 1., 5.)
