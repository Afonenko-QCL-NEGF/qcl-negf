from copy import deepcopy

import numpy as np
import pytest

from qcl_negf_results.equilibrium_bdd_blocks import verify_transfer
from qcl_negf_results.equilibrium_bdd_causal import _drive
from qcl_negf_results.equilibrium_bdd_causal_flow import zero_flow
from qcl_negf_results.equilibrium_bdd_kinetic import kinetic_pair, kinetic_trace
from qcl_negf_results.equilibrium_bdd_storage import _causal_storage


@pytest.mark.parametrize("sign", (-1, 1))
def test_kinetic_report(sign):
    p = dict(j=1, band=2, groups=2, bytes=8*(13*6-6), x=[-.1]*6, active=0, frozen=0, distance=0.,
             before=1.25, direct=-.25, raw_n=.3, raw_p=.6, raw_width=.9, delta_n=.1, delta_p=.2,
             delta_width=0., **{"lambda": 0.}, lambda_x=0., lambda_z=0., original=1.e-13,
             defect=1.e-12, raw_x=1.e-14, raw_z=1.e-13)
    kin = dict(positions=[p, dict(p, j=2)], before=.25, target=-.25, direct=-.25, H=1.25, rP=.1,
               rhs=.04, signed=0., max_trace=0., wn=.3, wp=.6, width=.9, free=1., alpha=0., distance=0.)
    row = dict(j=1, phase=.25, tile=2, rn=0., rp=0., density=0., power=0., current=0., passed=True)
    op = dict(verify_transfer=True, mode="driven", drive_shift=sign*2, prepare_kinetic=True,
              area_format="hermitian-v1", area_rule="midpoint", limiter="continuous", drive_boundary="shared_paired",
              voltage=sign*.25, subdivisions=1)
    t = dict(causal=op, metrics=dict(I=1.), configuration=dict(rings=2), previous_sha256="x",
             transfer=dict(rows=[row, dict(row, j=2, phase=.75)], stride=2*sign, correction=True, passed=True, kinetic=kin),
             rule=dict(length=3, pad=1, phase=.5, step=.125))
    nodes = [dict(phase=-.25, weight=.25), dict(phase=.25, weight=.75)]
    verify_transfer(t, nodes, plan=False)
    for key, value in (("x", [0.]*5), ("x", [np.nan]*6), ("band", 1), ("groups", 3), ("active", True),
                       ("j", 2), ("raw_p", .7), ("lambda", .01), ("original", 1.e-4), ("delta_width", 1.e-7)):
        bad = deepcopy(t)
        bad["transfer"]["kinetic"]["positions"][0][key] = value
        with pytest.raises(ValueError):
            verify_transfer(bad, nodes, plan=False)
    src = dict(configuration=dict(field_stride=sign), bdd_layout=dict(axes=dict(contour=dict(stride=2))),
               matsubara=dict(continuation=dict(shift=sign*2, voltage=sign*.25, rule=dict(length=3))))
    assert "prepare_kinetic" in _drive(t, src, nodes)
    for key, value in (("drive_boundary", "shared"), ("mode", "free"), ("prepare_charge", True),
                       ("prepare_kinetic", 1), ("verify_transfer", False)):
        bad = dict(t, causal=dict(op, **{key: value}))
        with pytest.raises(ValueError):
            verify_transfer(bad, nodes, plan=False)
        with pytest.raises(ValueError):
            _drive(bad, src, nodes)
    layout = dict(dimensions=dict(rank=7, cells=7, rings=4), working_nodes=776, pad=8)
    base = dict(passport=dict(acoustic=dict(shifts=4)), configuration=dict(bdd_periods=9))
    control = dict(op, area_order=4, interpolation="hermite5", drive_shift=12*sign)
    prepared = _causal_storage(dict(base, causal=control), layout, 2, 2)
    del control["prepare_kinetic"]
    direct = _causal_storage(dict(base, causal=control), layout, 2, 2)
    n = 2*776*4
    assert prepared["kinetic_band"] == 8*n*(4*n-1)
    assert prepared["memory"]-direct["memory"] == prepared["kinetic_buffers"] > prepared["kinetic_band"]
    assert prepared["disk"]-direct["disk"] == prepared["kinetic_log"] > 32*n*8


def test_kinetic_pair_order_and_weak_tail():
    v = np.array([[1., .4j], [-.4j, 2.]])[:, :, None, None]*np.ones((3, 2))
    v[:, :, 0, 0] *= 2.**-600
    raw = dict(n=.3*v, p=.7*v)
    f = np.array([-.05, .02, .03, -.09, .12, .07])
    used = dict(n=raw["n"]+f.reshape(3, 2)*v, p=raw["p"]-f.reshape(3, 2)*v)
    kinetic_pair(dict(x=f), raw, used)
    for bad in (f.reshape(3, 2).T.ravel(), -f, np.r_[0., f[1:]]):
        with pytest.raises(ValueError):
            kinetic_pair(dict(x=bad), raw, used)
    with pytest.raises(ValueError):
        kinetic_pair(dict(x=f), raw, dict(used, p=raw["p"]))


def test_trace_units_and_orientation():
    p = dict(E0_eV=.2, spin=2, L0_m=1.e-8)
    rule = dict(length=3, first=0, pad=1, step=.125, y=.1, tau=1., cut=0., phase=.5)
    scale = zero_flow(rule, .1, .2, p, np.array([-.7]))["scale"]
    g = np.array([[1., .2j], [-.2j, .7]])*np.ones((2, 5, 1, 1))
    raw = dict(n=np.zeros((2, 2, 3, 2)), p=np.zeros((2, 2, 3, 2)))
    rates = dict(n=2*g[:, 1:4], p=g[:, 1:4])
    g[:, (0, 4)] = 100.
    result = kinetic_trace(p, rule, [.25, .75], raw, rates, dict(P=g, L=3*g))
    a = scale*(1.+.7**2+2*.2**2)
    assert result["rhs"] == pytest.approx(np.sqrt(3*(.25**2+.75**2))*a)
    assert result["signed"] == pytest.approx(-3*a)
