"""Ориентация обмена энергией и работа при неодинаковых расстояниях."""
import pytest
from test_equilibrium_bdd_vertex import _report

from qcl_negf_results.equilibrium_bdd_vertex_power import verify_power


def _case():
    field = _report()
    p = dict(faces_nm=[0., 1., 3., 6.], E0_eV=.2)
    u = [.2, .3, -.4]
    field.update(flux_rule="complex-energy-v1", voltage=-.1, shift=-1)
    field["currents"]["balance"]["fresh"] = -.06
    flux = field["currents"]["flux"] = [1., 1.04, .92, .94]
    # Центры на 1/12, 1/3 и 3/4 периода. На обоих швах U = −0,1.
    field["vertex_power"] = dict(
        first_end=[.04, -.12, .02], second_end=[-.02, .08, 0.],
        cells=[.01, -.02, .01], bath=[.03, -.10, .01], correction=[0., -.01, .01, 0.],
        bdd=flux.copy(), flux=[1., 1.03, .93, .94], continuity_L1=0., projection_error=2e-14,
        work_bdd=-.04-1/2400, work_correction=1/2400, work_total=-.04,
        hartree_bdd=-.045, hartree_correction=.045, hartree_total=0.)
    return field, p, u


def test_applied_and_hartree_work_use_charge_current_at_every_face():
    values = verify_power(*_case())
    assert values["trace_error_W_cm2"] < 1e-15
    assert values["work_total"] == -.04 and values["hartree_total"] == 0.
    assert not values["independent_replay"]


@pytest.mark.parametrize("kind", [
    "vertex", "shift", "flux_rule", "trace", "projection", "work_bdd", "work_total",
    "work_correction", "hartree_bdd", "hartree_total", "hartree_correction", "continuity_L1",
    "bdd", "first_end", "second_end", "cells", "bath", "correction", "flux", "unexpected",
])
def test_bad_energy_component(kind):
    f, p, u = _case()
    v = f["vertex_power"]
    if kind in ("vertex", "flux_rule"):
        del f[kind]
    elif kind == "trace":
        f["currents"]["balance"]["fresh"] *= -1
    elif kind == "shift":
        f["shift"] = 0
    elif kind == "projection":
        v["projection_error"] = 1.1e-8
    elif kind == "unexpected":
        v["accepted"] = True
    elif isinstance(v[kind], list):
        v[kind][1] += .005
    else:
        v[kind] += .005
    with pytest.raises(ValueError, match="power"):
        verify_power(f, p, u)
