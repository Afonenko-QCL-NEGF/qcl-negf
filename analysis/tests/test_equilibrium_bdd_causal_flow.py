"""Действительная ось нулевого шага и раздельное сложение фаз."""
from copy import deepcopy

import numpy as np
import pytest

from qcl_negf_results.equilibrium import _E, _HBAR
from qcl_negf_results.equilibrium_bdd_causal_flow import add_ring, finish_flow, fold_flow, verify_flow, zero_flow
from qcl_negf_results.equilibrium_bdd_storage import _causal_storage


def test_seam_sources_and_power():
    # Один уровень, два внутренних узла. Справа выход и слева вход
    # определяются контактами. Положительная мощность означает приток.
    rule = dict(length=2, first=-1, pad=1, phase=.5, step=.2, y=.1, tau=1., cut=0.)
    passport = dict(E0_eV=.2, spin=2, L0_m=1.e-8)
    links = np.array([-.7])
    row = zero_flow(rule, .1, .2, passport, links)
    row["moments"].fill(0.)
    g = {key: np.zeros((4, 1, 1)) for key in ("L", "P")}
    g["P"][1:, 0, 0] = 1.
    zero, inj = np.zeros((2, 1, 1)), np.array([.5, .25])[:, None, None]
    used = dict(n=inj, p=zero)
    fresh = dict(n=2*inj, p=zero)
    seam = np.array([[0., 0.], [1., 1.5], [2., 2.25], [0., 0.]])
    anti, flow = np.zeros((4, 1)), np.zeros((2, 4, 1))
    add_ring(row, .125, anti, flow, seam, g, used, fresh)
    part = finish_flow(row)
    scale = 2*.125*.2/(2*np.pi)*_E**2*.2/(_HBAR*1.e-16*1.e4)
    assert np.allclose(part["direct"], [3*scale, 0., 3.75*scale], rtol=1e-14)
    b = part["balance"]
    assert b["collision_used"] == pytest.approx(.75*scale, rel=1e-14)
    assert b["collision_fresh"] == pytest.approx(1.5*scale, rel=1e-14)
    assert b["used"] == pytest.approx(-.25*.1*.2*scale, rel=1e-14)
    assert b["fresh"] == pytest.approx(2*b["used"])
    assert b["continuity_L1"] <= 1e-12*scale
    other = deepcopy(part)
    for k in ("current", "direct", "flux", "source"):
        other[k] = -np.asarray(part[k])
    for k in b:
        if k not in ("seam_L1", "continuity_L1", "spread"):
            other["balance"][k] = -b[k]
    total = fold_flow(fold_flow(None, part, .5), other, .5)
    reported = dict(total, equation=np.zeros(2), maximum_current=0.,
                    balance=dict(total["balance"], spread=0.))
    check = verify_flow(reported, total)
    assert check["balance"]["seam_L1"] == pytest.approx(.75*scale)
    assert check["balance"]["spread"] == 0.
    for key in ("seam_L1", "fresh"):
        corrupted = deepcopy(reported)
        corrupted["balance"][key] += 1.
        with pytest.raises(ValueError, match=key):
            verify_flow(corrupted, total)


def test_flow_storage():
    x = dict(passport=dict(acoustic=dict(shifts=4)))
    layout = dict(dimensions=dict(rank=23, cells=72, rings=11), working_nodes=960, pad=64)
    old = _causal_storage(x, layout, 2, 8)
    new = _causal_storage(dict(x, environment=dict(field_storage=dict(flow_buffers=0))), layout, 2, 8)
    assert new["disk"] == old["disk"]
    assert new["memory"]-old["memory"] == new["flow_buffers"] == 8*(72*11*8+12*1920+64*72+128)


@pytest.mark.parametrize("sign", (-1, 1))
def test_field_flow_and_contacts(sign):
    rule = dict(length=4, first=-1, pad=1, phase=.5, step=.125, y=.1, tau=1., cut=0.)
    passport = dict(E0_eV=.2, spin=2, L0_m=1.e-8, acoustic=dict(shifts=4))
    links = np.array([-.7])
    row = zero_flow(rule, .1, .2, passport, links, shift=2*sign)
    left = 2 if sign > 0 else 0
    right = left-2*sign
    row["current"][left, 0] = 3.
    row["current"][right, -1] = 3.
    row["collision"][:, 0] = row["current"][:, -1]-row["current"][:, 0]
    part = finish_flow(row)
    b = part["balance"]
    assert b["field"] == pytest.approx(.15*sign)
    assert b["seam_L1"] == b["continuity_L1"] == 0.
    assert abs(b["seam_power"]) < 1e-14 and abs(b["field_plus_used"]) < 1e-14
    assert row["energy"][0] == pytest.approx((-.5-sign)*.125*.2)
    layout = dict(dimensions=dict(rank=23, cells=72, rings=11), working_nodes=960, pad=64)
    t = dict(passport=passport, configuration=dict(bdd_periods=21))
    a = _causal_storage(t, layout, 2, 8)
    d = _causal_storage(dict(t, causal=dict(mode="driven", drive_shift=54*sign)), layout, 2, 8)
    assert d["disk"] == a["disk"]
    field = dict(mode="driven", drive_shift=54*sign, area_order=4, interpolation="hermite5",
                 area_format="hermitian-v1", verify_transfer=True)
    base = dict(t, configuration=dict(t["configuration"], bdd_radial_order=2))
    raw = _causal_storage(dict(base, causal=field), layout, 2, 8)
    prep = _causal_storage(dict(base, causal=dict(field, prepare_charge=True)), layout, 2, 8)
    assert prep["memory"]-raw["memory"] == prep["charge"] > 0 and prep["disk"] == raw["disk"]
    assert d["memory"]-a["memory"] == d["thread_contacts"]-a["thread_contacts"] == 64*540*25*11


def test_field_shift_controls_and_restart():
    from qcl_negf_results.equilibrium_bdd_causal import _drive, _drive_previous

    seed = dict(shift=-6, voltage=-.75, rule=dict(length=64))
    src = dict(configuration=dict(field_stride=-3), bdd_layout=dict(axes=dict(contour=dict(stride=2))),
               matsubara=dict(continuation=seed))
    op = dict(mode="driven", subdivisions=2, drive_shift=-12, voltage=-.75,
              area_format="hermitian-v1", area_rule="midpoint", limiter="continuous", verify_transfer=True)
    t = dict(causal=op, rule=dict(step=.0625))
    assert _drive(t, src, (1,)) == {"drive_shift", "voltage"}
    control = dict(op, prepare_charge=True)
    assert _drive(dict(t, causal=control), src, (1,)) == {"drive_shift", "voltage", "prepare_charge"}
    _drive_previous(control, op)
    _drive_previous(op, control)
    for bad in (False, 1, None):
        with pytest.raises(ValueError):
            _drive(dict(t, causal=dict(op, prepare_charge=bad)), src, (1,))
    for key, value in (("drive_shift", 12), ("drive_shift", -6), ("voltage", .75), ("mode", "free"),
                       ("subdivisions", 4), ("area_refine", True), ("verify_transfer", False),
                       ("thermal_scattering", "real"), ("area_rule", "gauss"), ("width_mix", .5)):
        with pytest.raises(ValueError):
            _drive(dict(t, causal=dict(op, **{key: value})), src, (1,))
    for mode in ("neutral", "free", "driven"):
        _drive_previous(dict(op, mode=mode, prepare_metric="root"), op)
    for earlier, later in ((op, dict(mode="neutral")), (op, dict(mode="free")),
                           (op, dict(op, drive_shift=12)), (dict(op, mode="neutral"), op)):
        with pytest.raises(ValueError):
            _drive_previous(earlier, later)
