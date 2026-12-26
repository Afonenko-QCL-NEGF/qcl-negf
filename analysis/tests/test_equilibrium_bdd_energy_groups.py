"""Контракт связности БДД на конечном окне и отрицательные проверки."""
from copy import deepcopy

import numpy as np
import pytest

from qcl_negf_results.equilibrium_bdd_causal import _energy_groups, _SEAL
from qcl_negf_results.equilibrium_bdd_energy_groups import check_vertices, verify_groups


def _passport():
    material = dict(high_frequency_relative_permittivity=10., static_relative_permittivity=12.)
    return dict(acoustic=dict(active=[1], shifts=1, emission=[.5, .2], absorption=[.5, .1]),
                donor_cells_cm2=[1.], resolved_physics=dict(physical=material))


def _case(s):
    a = dict(n=13, stride=s, shifts=[0, 4, 12], active=[True]*3,
             offsets=[4, 12] if not s else [4, 8, 12], period=4, labels=[1, 2, 3, 4], groups=4)
    op = dict(subdivisions=2)
    if s:
        op["drive_shift"] = s
    axes = dict(contour=dict(stride=2), la=dict(shifts=[0, 1]))
    return dict(schema="qcl-bdd-causal/v2", energy_groups=a, causal=op, passport=_passport(),
                rule=dict(length=13, pad=12), bdd_layout=dict(axes=axes))


@pytest.mark.parametrize("s", [0, 8, -8])
def test_causal_groups_and_legacy(s):
    t = _case(s)
    _energy_groups(t, plan=False)
    assert "energy_groups" in _SEAL
    with pytest.raises(ValueError, match="presence"):
        _energy_groups(t, plan=True)
    groups = t.pop("energy_groups")
    _energy_groups(t, plan=True)
    with pytest.raises(ValueError, match="presence"):
        _energy_groups(t, plan=False)
    t["schema"] = "qcl-bdd-causal/v1"
    _energy_groups(t, plan=False)
    with pytest.raises(ValueError, match="presence"):
        _energy_groups(dict(t, energy_groups=groups), plan=False)


@pytest.mark.parametrize("key, value", [("n", 12), ("stride", 8), ("labels", [1, 2, 3, 1]),
                                        ("shifts", [0, 2, 12]), ("offsets", [4, 12]),
                                        ("active", [1, True, True]), ("active", [True, False, True]),
                                        ("period", True), ("groups", 5), ("x", 1)])
def test_changed_graph(key, value):
    t = _case(-8)
    t["energy_groups"][key] = value
    with pytest.raises(ValueError, match="energy groups"):
        _energy_groups(t, plan=False)


def test_short_window_and_repeated_phonon_energy():
    # При НОД(3,4)=1 узел 3 изолирован. Непереносимые рёбра не замыкаются.
    g = dict(n=5, stride=-3, active=[True]*3, shifts=[0, 4, 4], offsets=[3, 4],
             period=3, labels=[1, 1, 2], groups=2)
    assert verify_groups(g, _passport(), 5, -3, g["shifts"]) == g
    values = np.array([1e-200])
    vertices = ([(0, 0., values), (4, .5, values), (0, 0., values), (4, .1, values)], (), ())
    check_vertices(g, vertices)
    for i in (0, 1, 3):
        broken = deepcopy(vertices)
        broken[0][i] = (*vertices[0][i][:2], np.zeros(1))
        with pytest.raises(ValueError, match="weighted vertices"):
            check_vertices(g, broken)
