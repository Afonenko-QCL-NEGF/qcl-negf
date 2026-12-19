"""Дроби на полной цепи, две компоненты, отказ при потере предпосылок."""
from fractions import Fraction as Q

import numpy as np
import pytest

from qcl_negf_results import equilibrium_fermi as f
from qcl_negf_results import equilibrium_inverse as iv
from qcl_negf_results import equilibrium_matsubara as m


def _case(periods):
    mu, omega = -.125, np.array([.125, 4.5, 20000.])
    diagonal, u, links = np.array([1., 1.5]), np.array([2.**-57, -.125]), np.array([-.375])
    q, ends = np.eye(2), (-.25, .125, -.25)
    sig = np.zeros((3, 2, 2, 2), complex)
    sig[:, 0, 0, 0] = -.125-.015625j
    sig[:, 1, 1, 1] = .25-.03125j
    h = np.diag(diagonal+u)+np.diag(links, 1)+np.diag(links, -1)
    full, _, isolated = m._central(mu+1j*omega, h, q, sig.sum(axis=-1).transpose(1, 2, 0),
                                   ends, periods, isolated=True)
    return mu, omega, diagonal, u, links, ends, periods, q, sig, full, isolated


def _fraction(case, j, cell):
    mu, omega, diagonal, u, links, ends, periods, _, sig, *_ = case
    n = 2*periods
    a = [Q(mu)-Q(diagonal[i%2])-Q(u[i%2])-Q(sum(sig[j, i%2, i%2]).real) for i in range(n)]
    b = [Q(omega[j])-Q(sum(sig[j, i%2, i%2]).imag) for i in range(n)]
    a[0] -= Q(ends[1])
    a[-1] -= Q(ends[2])
    index = 2*(periods//2)+cell
    for start, step in ((0, 1), (n-1, -1)):
        for i in range(start, index, step):
            hop = Q(ends[0] if min(i, i+step)%2 else links[0])
            den = a[i]**2+b[i]**2
            a[i+step] -= hop**2*a[i]/den
            b[i+step] += hop**2*b[i]/den
    den = a[index]**2+b[index]**2
    return a[index]/den, -b[index]/den


@pytest.mark.parametrize("periods", [1, 3, 7])
def test_fraction_all_periods(periods):
    case = _case(periods)
    w, diag = case[1], case[-2].diagonal(axis1=1, axis2=2)
    for probe in (diag, diag+(2.e-15+3.e-15j)/w[:, None]):
        bounds = iv.inverse_error(*case, observed=probe)
        assert np.max(bounds) < 1e-11
        for j in range(len(w)):
            for cell in range(2):
                exact = _fraction(case, j, cell)
                z = probe[j, cell]
                for part, got in enumerate([z.real, z.imag]):
                    error = Q(w[j])*abs(Q(got)-exact[part])
                    assert error <= Q(bounds[part, j, cell])
    bad = (*case[:-1], np.zeros_like(case[-1]))
    if periods > 1:
        assert np.max(iv.inverse_error(*bad)) > 1e-4


def test_inverse_guards():
    case = list(_case(3))
    case[7] = 2*case[7]
    assert iv.inverse_error(*case) is None
    case = _case(3)
    case[8][0, 0, 1, 0] = .125
    assert iv.inverse_error(*case) is None
    case = _case(3)
    case[8][0, 0, 0, 0] = 1j
    assert iv.inverse_error(*case) is None


def test_weighted_fermi_errors():
    axis, coeff = f._rule()
    w = np.array(list(map(float, axis)))
    y = (1/(1j*w-.5))[None, :, None]
    uniform = f.thermal_measure("standard", 1., w, y, [2.], moment_radius=2e-15)
    rad = np.full((2, *y.shape), 2e-15)
    sample = f.thermal_measure("standard", 1., w, y, [2.], moment_radius=rad)
    assert sample["bound_L1"] == uniform["bound_L1"]
    rad[0, 0, 3, 0] += 1e-10
    extra = f.thermal_measure("standard", 1., w, y, [2.], moment_radius=rad)
    assert extra["bound_L1"]-sample["bound_L1"] == pytest.approx(2e-10*abs(float(coeff[3])), abs=1e-23)
    assert extra["imag_error_L1"] == sample["imag_error_L1"]
    for bad in (rad[0], rad[:, :, :-1], -rad, rad*np.nan, rad.astype(complex)):
        with pytest.raises(ValueError, match="uncertainty"):
            f.thermal_measure("standard", 1., w, y, [2.], moment_radius=bad)


def test_false_tail_alarm():
    frequencies, _ = f._rule()
    omega = np.array(list(map(float, frequencies)))
    g = (1/(1j*omega))[:, None, None]
    obs = g[:, 0, :].copy()
    i = f._TAIL[-1]
    obs[i] -= 2.6e-15j/omega[i]
    old = f.thermal_measure("standard", 1., omega, obs[None], [1.], moment_radius=1e-15)
    assert old["status"] == "inconsistent" and old["tail_violations"] == 1
    radius = iv.inverse_error(0., omega, np.zeros(1), np.zeros(1), np.empty(0),
                              (0., 0., 0.), 1, np.eye(1), np.zeros((*g.shape, 1), complex),
                              g, g, observed=obs)
    assert radius[1, i, 0] > 2.4e-15
    q = f.thermal_measure("standard", 1., omega, obs[None], [1.], moment_radius=radius[:, None])
    assert q["status"] == "conditional" and q["tail_violations"] == 0
    assert q["number"] == .5 and q["bound_L1"] < 1e-12
