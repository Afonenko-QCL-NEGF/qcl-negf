"""Различаем унаследованное окно, фактический ранг, группы LO и примеси."""
from copy import deepcopy

import pytest

from qcl_negf_results.modular_discretization import expected_discretization, verify_discretization
from qcl_negf_results.modular_models import request_model


def plan(name="M6IIPairs", representation=None):
    req = dict(model=name)
    if representation:
        req["representation"] = representation
    m = request_model(req)
    edges = [0., 4.4, 10.65, 11.74, 18.39, 20.67, 29.15, 30.06, 36.16]
    p = dict(device="dupont-v843", cells=[1, 2, 1, 1, 1, 2, 1, 2], required_faces_nm=edges,
             faces_nm=[0., 4.4, 7.525, 10.65, 11.74, 18.39, 20.67, 24.91, 29.15, 30.06, 33.11, 36.16],
             tolerance_nm=16*2.**-52*edges[-1],
             k_nm_inv=[.1, .2, .4, .5], radial_weights=[1, 8, 16, 11], radial_method="gauss_k_squared",
             acoustic=dict(order=16, nangle=16, cutoff_meV=19., vertex="cell"),
             lo_steps=64, energy_meV=list(range(200)), lo_longitudinal="continuum", roughness="exponential")
    t = dict(configuration=dict(modes=5, periods=5, rank=11, bdd_periods=9, rings=4, angles=64, kmax_nm_inv=.6),
             passport=p, request=req, model=m, operator=dict(quadrature="centres", periods=9, tails=0, phases=17),
             execution_route=dict(discretization_version=1),
             plan=dict(nz=11, nk=4, ne=200, modes=11 if representation else 0, periods=9))
    t["discretization"] = expected_discretization(t)
    return t


def test_applied_axes():
    t = plan()
    verify_discretization(t)
    d = t["discretization"]
    assert d["groups"] == dict(LO=[1, 1, 2, 2], acoustic=[1]*4, impurity=[1, 2, 3, 4])
    assert d["impurity"] == dict(rule="cell_pair", order=24)
    assert d["warnings"] == ["V843_BDD_11", "V843_K_4", "diagonal_source_covariance"]
    assert d["wannier_modes"] == 0 and d["states_per_period"] == 11 and d["bdd_periods"] == 9
    assert d["reference_window"] == dict(modes=5, periods=5, base_rank=11)
    assert d["layers"]["face_indices_zero_based"] == [0, 1, 3, 4, 5, 6, 8, 9, 11]
    assert d["layers"]["widths_nm"][6] == pytest.approx(.91, abs=1e-13)
    for change in (lambda x: x["discretization"].update(wannier_modes=5),
                   lambda x: x["discretization"]["groups"].update(LO=[1, 2, 2, 2]),
                   lambda x: x["discretization"]["impurity"].update(order=48),
                   lambda x: x["discretization"]["layers"]["widths_nm"].__setitem__(6, .9),
                   lambda x: x["passport"]["faces_nm"].__setitem__(8, 29.16),
                   lambda x: x["discretization"].update(warnings=[]),
                   lambda x: x["execution_route"].update(discretization_version=True),
                   lambda x: x["plan"].update(nk=16),
                   lambda x: x.pop("discretization")):
        bad = deepcopy(t)
        change(bad)
        with pytest.raises(ValueError, match="discretization"):
            verify_discretization(bad)
    w = plan("S3", "wannier_11")["discretization"]
    assert w["wannier_modes"] == 11 and w["bloch_phases"] == 17
    assert w["impurity"] == dict(rule="node", order=64)
