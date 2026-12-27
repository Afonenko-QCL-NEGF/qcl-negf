"""Входы двух прямых контролей и связь со списком полюсов."""
from copy import deepcopy

import pytest

from qcl_negf_results.modular_radial import _rules, verify_radial
from test_modular_radial_rule import _rule


def _case():
    plan = dict(control_order=16, radial_order=8, radial_rule="rational", radial_nodes=32,
                use_poles=True, rank=30, candidates=90)
    t = dict(plan=dict(radial=plan), radial_faces=[0., 1., 3.])
    rings = []
    for i, (a, b) in enumerate(((0., 1.), (1., 3.))):
        s = dict(maximum_rank=30, complete=not i, reason="unresolved" if i else "ok",
                 measured=True, residual=2.e-15, count=0 if i else 90)
        control = _rule([(a, b, [])], 16, "gauss", "requested")
        selected = _rule([(a, b, [])], 8, "direct", "incomplete_poles") if i else _rule([(a, b, [.6+.1j])], 8)
        rings.append(dict(search=s, rule=selected, control=control))
    return t, dict(evaluations=25, fallback=1), rings


def test_separate_proofs_for_neighbouring_rings():
    t, info, rings = _case()
    a, b = _rules(t, info, rings)
    assert a["rule"]["mode"] == "rational" and b["rule"]["direct_required"]
    assert a["control"]["mode"] == b["control"]["mode"] == "gauss"


@pytest.mark.parametrize("kind", ["coverage", "rejection", "rank", "count", "residual", "control",
                                  "area", "nodes", "fallback", "origin", "fewer"])
def test_swapped_or_incomplete_witness(kind):
    t, info, rings = _case()
    a, b = rings
    if kind == "coverage":
        b["search"] = deepcopy(a["search"])
    elif kind == "rejection":
        a["search"] = deepcopy(b["search"])
    elif kind == "rank":
        a["search"]["maximum_rank"] += 1
    elif kind == "count":
        a["search"]["count"] -= 1
    elif kind == "residual":
        a["search"]["residual"] = 1.e-7
    elif kind == "control":
        b["control"] = deepcopy(a["control"])
    elif kind == "area":
        t["radial_faces"][1] += .1
    elif kind == "nodes":
        info["evaluations"] += 1
    elif kind == "fallback":
        info["fallback"] = 0
    elif kind == "origin":
        a["search"]["reason"] = "rank"
    else:
        rings.pop()
    with pytest.raises(ValueError):
        _rules(t, info, rings)


def test_radial_directory_and_request_are_bound(tmp_path):
    assert verify_radial(tmp_path, {}, {}, 1, None) is None
    with pytest.raises(ValueError):
        verify_radial(tmp_path, dict(radial_files=[]), {}, 1, None)
    (tmp_path/"radial").mkdir()
    with pytest.raises(ValueError):
        verify_radial(tmp_path, {}, {}, 1, None)
