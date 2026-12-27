"""Вход, память и дополнительная опора контроля инерции."""
from copy import deepcopy

import numpy as np
import pytest

from qcl_negf_results.modular_radial import _rules
from qcl_negf_results.modular_radial_history import radial_controls, radial_history
from test_modular_radial import _case
from test_modular_radial_history import _point, _row


def _inspected():
    t = _point(save=True)
    p = t["plan"]
    for row in (t["request"], t["operator"], t["iteration"], p["radial"]):
        row["radial_inertia"] = True
    # 2 класса длины 2 и 3 плюс 4 внешних периода. 2 кольца.
    inertia = 64*2*3+16*(3*81*7+8*9*7+32*81+256*9)
    extra = inertia+14*(12960+800)+65536
    budget = p["radial"]
    budget.update(classes=2, inertia_bytes=inertia, max_real=305, subdivided_order=32)
    budget["extra_bytes"] += extra
    logs = 3*2*(32*1024+256*2)
    p["required_bytes"] += extra+3*logs
    t["environment"]["required_memory_bytes"] += extra+3*logs
    t["environment"]["required_disk_bytes"] += 3*(7*12960+800+288+65536)+2*logs
    return t


@pytest.mark.parametrize("section,key", [
    ("operator", "radial_inertia"), ("iteration", "radial_inertia"), ("request", "radial_inertia"),
    ("plan", "required_bytes"), ("environment", "required_memory_bytes"), ("environment", "required_disk_bytes"),
    ("radial", "inertia_bytes"), ("radial", "subdivided_order"), ("radial", "classes"), ("radial", "max_real"),
])
def test_inspection_requires_budget_and_link(section, key):
    t = _inspected()
    assert radial_controls(t)["radial_inertia"] is True
    row = t["plan"]["radial"] if section == "radial" else t[section]
    row[key] -= 1
    with pytest.raises(ValueError):
        radial_controls(t)


@pytest.mark.parametrize("free", [True, False])
def test_rejection_does_not_depend_on_sampled_peak(free):
    t, row = _inspected(), _row(free)
    r = row["radial"]
    r["evaluations"] += 32
    s = r["inertia"] = dict(classes=4, ambiguous=1, finite_width=3, hits=1, poles=2, zero_hits=0,
                            change=deepcopy(r["change"]))
    r["gates"] = ["radial_inertia"]
    assert radial_history(t, row, free=free) == r["gates"]
    s.update(ambiguous=0, zero_hits=1)
    assert radial_history(t, row, free=free) == r["gates"]
    s["change"]["P"] *= 1.01
    with pytest.raises(ValueError):
        radial_history(t, row, free=free)
    r["gates"].append("radial_subdivided")
    assert radial_history(t, row, free=free) == r["gates"]
    s["hits"] = 0
    with pytest.raises(ValueError):
        radial_history(t, row, free=free)


@pytest.mark.parametrize("key", ["nodes", "weights"])
def test_split_ring_uses_two_distinct_gauss_halves(key):
    t, info, rings = _case()
    t["plan"]["radial"].update(subdivided_order=32, radial_inertia=True)
    info["evaluations"] += 32
    x, w = np.polynomial.legendre.leggauss(16)
    for ring, a, b in zip(rings, (0., 1.), (1., 3.), strict=True):
        nodes = a+(b-a)*np.concatenate((1+x, 3+x))/4
        ring.update(inertia=[], subdivided=dict(nodes=nodes.tolist(), weights=(np.tile(w, 2)/4).tolist()))
    assert all(r["subdivided"]["nodes"] == 32 for r in _rules(t, info, rings))
    pair = rings[1]["subdivided"][key]
    pair[0] += 1.e-6
    pair[1] -= 1.e-6
    with pytest.raises(ValueError):
        _rules(t, info, rings)
