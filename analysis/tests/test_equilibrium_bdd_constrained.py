from copy import deepcopy

import numpy as np
import pytest

from qcl_negf_results.equilibrium_bdd_blocks import verify_transfer
from qcl_negf_results.equilibrium_bdd_causal import _drive
from qcl_negf_results.equilibrium_bdd_constrained import constraint_check, constraint_pair, constraint_trace
from qcl_negf_results.equilibrium_bdd_storage import _causal_storage


@pytest.mark.parametrize("sign", (-1, 1))
def test_constraint_record_and_measure(sign):
    p = dict(raw_n=.1, raw_p=.2, raw_width=.3, direct=1.+sign*.125, thermal=.5, vacancy=.25)
    key, response = ("vacancy", .25) if sign > 0 else ("thermal", .5)
    a = sign*.125/response
    c = dict(before=sign*.125, response=response, key=key, alpha=a, loss=.25, gain=.5, scale=2.,
             reference=8., gap=0., signed=0., rhs=.5, absolute=.6, max_trace=0., width_change=0.,
             input_n=.03, input_p=.06, raw_n=.1, raw_p=.2, raw_width=.3, positions=[p, p.copy()])
    c["lambda"] = 0.
    row = dict(j=1, phase=.25, tile=2, rn=0., rp=0., density=0., power=0., current=0., passed=True)
    op = dict(verify_transfer=True, mode="driven", drive_shift=sign*2, prepare_constrained=True,
              area_format="hermitian-v1", area_rule="midpoint", limiter="continuous", drive_boundary="shared_paired",
              voltage=sign*.25, subdivisions=1)
    t = dict(causal=op, metrics=dict(I=1., psd=0.), configuration=dict(rings=2), previous_sha256="x",
             transfer=dict(rows=[row, dict(row, j=2, phase=.75)], stride=2*sign, correction=True, passed=True,
                           constrained=c), rule=dict(length=3, pad=1, phase=.5, step=.125))
    nodes = [dict(phase=-.25, weight=.25), dict(phase=.25, weight=.75)]
    verify_transfer(t, nodes, plan=False)
    parent = dict(configuration=dict(field_stride=sign), bdd_layout=dict(axes=dict(contour=dict(stride=2))),
                  matsubara=dict(continuation=dict(shift=sign*2, voltage=sign*.25, rule=dict(length=3))))
    assert "prepare_constrained" in _drive(t, parent, nodes)
    obs = dict(p, prior=-2.*a, number=1., absolute=.6, input_n=.03, input_p=.06, width_change=0.,
               signed=0., rhs2=.25, reference=8., scale=2.)
    samples = [(.25, obs), (.75, obs)]
    assert constraint_check(c, samples, 1.)["alpha"] == a
    for k in ("input_n", "width_change", "signed", "rhs2", "prior", "reference", "scale", "thermal", "direct"):
        with pytest.raises(ValueError):
            constraint_check(c, [(.25, obs), (.75, dict(obs, **{k: .8}))], 1.)
    for k, v in (("loss", .1), ("gain", .6), ("alpha", 1.), ("scale", 0.), ("reference", np.nan),
                 ("lambda", 1.), ("key", "n"), ("positions", [p]), ("width_change", .01), ("response", 0.)):
        bad = deepcopy(t)
        bad["transfer"]["constrained"][k] = v
        with pytest.raises(ValueError):
            verify_transfer(bad, nodes, plan=False)
    for k, v in (("prepare_charge", True), ("prepare_kinetic", True), ("limiter", "dyadic"),
                 ("mode", "free"), ("prepare_constrained", 1), ("drive_boundary", "shared")):
        bad = dict(t, causal=dict(op, **{k: v}))
        with pytest.raises(ValueError):
            verify_transfer(bad, nodes, plan=False)
        with pytest.raises(ValueError):
            _drive(bad, parent, nodes)
    layout = dict(dimensions=dict(rank=7, cells=7, rings=4), working_nodes=776, pad=8)
    base = dict(passport=dict(acoustic=dict(shifts=4)), configuration=dict(bdd_periods=9, bdd_radial_order=2))
    control = dict(op, area_order=4, interpolation="hermite5", drive_shift=12*sign)
    prepared = _causal_storage(dict(base, causal=control), layout, 2, 2)
    del control["prepare_constrained"]
    direct = _causal_storage(dict(base, causal=control), layout, 2, 2)
    delta = prepared["thread_contacts"]-direct["thread_contacts"]
    assert prepared["memory"]-direct["memory"] == prepared["constrained_buffers"]+delta
    assert prepared["disk"]-direct["disk"] == prepared["constrained_log"] > 0


@pytest.mark.parametrize("key,alpha", (("vacancy", .25), ("thermal", -.3)))
def test_constraint_columns_and_full_trace(key, alpha):
    rule = dict(step=.1, first=-1, length=3, pad=1, phase=.25)
    mat = np.array([[1., .03j], [-.03j, 2.]])[:, :, None, None]*np.ones((3, 2))
    mat[:, :, 0, 0] *= 2.**-600
    raw = dict(n=.3*mat, p=.7*mat)
    f = 1./(1.+np.exp((np.arange(-1, 2)+.25)*.1/.05))
    column = raw["n"]*(1.-f)[:, None] if key == "vacancy" else raw["p"]*f[:, None]
    used = dict(n=raw["n"]-alpha*column, p=raw["p"]+alpha*column)
    cols = constraint_pair(rule, 0., .05, raw, used, dict(key=key, alpha=alpha))
    assert np.allclose(cols[key], column)
    wrong = deepcopy(used)
    wrong["p"][:, :, 0, 0] *= .99
    with pytest.raises(ValueError, match="tail"):
        constraint_pair(rule, 0., .05, raw, wrong, dict(key=key, alpha=alpha))
    with pytest.raises(ValueError):
        constraint_pair(dict(rule, first=0), 0., .05, raw, used, dict(key=key, alpha=alpha))
    rates = {k: v.transpose(3, 2, 0, 1) for k, v in used.items()}
    g = np.broadcast_to(np.eye(2), (2, 5, 2, 2))
    trace = constraint_trace(dict(spin=2, E0_eV=.1, L0_m=2.e-8), rule, [.3, .7], raw, used,
                             column, rates, dict(L=g, P=2.*g))
    assert trace["signed"] == 0. and trace["rhs2"] == 0.
    assert 0. < trace["scale"] < trace["reference"]
    assert trace["prior"] == pytest.approx(-alpha*trace["scale"], rel=1.e-13)
