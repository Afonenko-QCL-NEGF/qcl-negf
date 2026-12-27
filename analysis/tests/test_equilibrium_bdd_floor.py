"""Ограничение трёх малых блоков совместной истории на мерах I и T."""
from copy import deepcopy
from math import sqrt

import numpy as np
import pytest
from qcl_negf_results.equilibrium_bdd_causal import _METRICS, _SEAL, _arrays
from qcl_negf_results.equilibrium_bdd_causal_direct import _root_search
from qcl_negf_results.equilibrium_bdd_floor import FloorAudit
from qcl_negf_results.equilibrium_bdd_storage import _causal_storage
from qcl_negf_results.equilibrium_bdd_width import width_controls
from qcl_negf_results.equilibrium_matsubara import _poisson
from test_equilibrium_bdd_field_probe import _array, _write
from test_equilibrium_bdd_width import _joint_preparation, _plan


@pytest.mark.parametrize("base", ["joint", "contour"])
def test_floor_plan(base):
    t = _plan()
    layout = {"dimensions": {"rank": 7, "cells": 7, "rings": 4}, "working_nodes": 776, "pad": 8}
    op = t["causal"]
    op.update(prepare_metric=base)
    if base == "contour":
        op.update(contour_charge=True)
    assert width_controls(t, plan=True)
    old = _causal_storage(t, layout, 2, 2)
    op.update(prepare_metric=base+"_floor")
    assert width_controls(t, plan=True)
    new = _causal_storage(t, layout, 2, 2)
    for key in old:
        extra = 2048*op["prepare_steps"] if key in ("prepare_buffers", "prepare_log", "disk", "memory") else 0
        assert new[key] == old[key]+extra
    for change in ({"prepare_metric": "guarded_floor"}, {"prepare_history": 0}, {"mode": "free"},
                   {"contour_charge": base != "contour"}):
        with pytest.raises(ValueError, match="preparation"):
            width_controls(dict(t, causal=dict(op, **change)), plan=True)
    if base == "contour":
        with pytest.raises(ValueError, match="floor measure"):
            width_controls(dict(t, causal=dict(op, thermal_scattering="real")), plan=True)
        del op["contour_charge"]
        with pytest.raises(ValueError, match="floor measure"):
            width_controls(t, plan=True)


def _prepared(metric="joint_floor"):
    t = _joint_preparation()
    t["passport"]["lattice_K"] = 140.
    t["causal"].update(prepare_metric=metric, prepare_history=2)
    contour = metric == "contour_floor"
    if contour:
        t["causal"].update(contour_charge=True)
    rows = t["preparation"]["log"]
    u = np.zeros(2)
    history = []
    for row, gamma, number in zip(rows, (4., 1., 2.), (1., .8, 1.), strict=True):
        # На двух равных ячейках дефекты противоположны по знаку.
        du = row["raw_U"]-u
        history.append([gamma, gamma/4, gamma/4, float(du@du), row["profile_L1"]**2/2, (number-1)**2])
        values = list(map(max, zip(*history[-2:], strict=True)))
        first = row["j"] == 1
        if first:
            values[-1] = 1e-22
        row.update(Iold=number, floor={"denominators": values, "limited": [False, False, first]})
        if contour:
            row.update(contour={"T": .8, "B": .2, "left": .1, "right": -.1, "side_order": 8, "side_bound": 0.,
                                "direct_I": 1., "direct_L1": .01})
        if row["j"] == 3:
            row.update(U=(u+.5*du).tolist(), c=[0., 1.], backtracks=0, extra=False, accepted=False)
        u = np.asarray(row["U"])
    t.update(metrics={"roots": 0 if contour else 2}, used_mu=rows[-1]["mu"], fresh_mu=rows[-1]["mu"])
    return t


@pytest.mark.parametrize("metric", ["joint_floor", "contour_floor"])
def test_floor_history_and_charge(metric):
    t = _prepared(metric)
    assert width_controls(t, plan=False)
    contour = metric == "contour_floor"
    status = "fixed_after_preparation" if contour else "reported"
    assert _root_search(t, {"mu": 0.}) == {"status": status, "iterations": 0 if contour else 2}
    with pytest.raises(ValueError, match="root count"):
        _root_search(dict(t, metrics={"roots": 1 if contour else 0}), {"mu": 0.})
    if contour:
        with pytest.raises(ValueError, match="contour mu"):
            _root_search(dict(t, used_mu=.5, fresh_mu=.5), {"mu": 0.})
        bad = deepcopy(t)
        bad["preparation"]["log"][1]["contour"]["right"] = 0.
        with pytest.raises(ValueError, match="contour preparation"):
            width_controls(bad, plan=False)
    old = deepcopy(t)
    old["causal"]["prepare_metric"] = metric.removesuffix("_floor")
    with pytest.raises(ValueError, match="preparation step"):
        width_controls(old, plan=False)
    for row in old["preparation"]["log"]:
        del row["floor"]
    assert width_controls(old, plan=False)
    del t["preparation"]["log"][0]["floor"]
    with pytest.raises(ValueError, match="preparation step"):
        width_controls(t, plan=False)


def test_floor_damaged_log():
    t = _prepared()
    for change in ({"other": []}, {"limited": [False, False, 1]}, {"limited": [False]*2},
                   {"limited": [False]*3}, {"denominators": [1.]*5}):
        bad = deepcopy(t)
        bad["preparation"]["log"][0]["floor"].update(change)
        with pytest.raises(ValueError, match="floor"):
            width_controls(bad, plan=False)
    for j, k, v in ((0, 0, float("nan")), (0, 0, -1.), (0, 0, 4), (0, 0, 5.), (0, 1, 5.), (0, 1, 3.5),
                    (1, 0, 3.), (0, 3, 0.), (0, 4, 1e-22), (0, 5, 1e-11), (2, 5, 1e-22)):
        bad = deepcopy(t)
        bad["preparation"]["log"][j]["floor"]["denominators"][k] = v
        with pytest.raises(ValueError, match="floor"):
            width_controls(bad, plan=False)
    for k in (3, 4):
        bad = deepcopy(t)
        a, _, b = bad["preparation"]["log"]
        b["floor"]["denominators"][k] = a["floor"]["denominators"][k]
        with pytest.raises(ValueError, match="floor"):
            width_controls(bad, plan=False)


def test_floor_sealed_contour_input(tmp_path):
    t = _prepared("contour_floor")
    t["dimensions"]["rank"] = 1
    t["causal"]["area_format"] = "hermitian-v1"
    t["metrics"] = dict.fromkeys(_METRICS, 0.)
    t["metrics"]["roots"] = 0
    t.update(mode_files={}, mode_endian="little")
    files = t["mode_files"]
    last = t["preparation"]["log"][-1]
    for label, fields in (("used", "rnph"), ("fresh", "np")):
        for field in fields:
            name = f"bdd_{label}_{field}"
            files[name] = _array(tmp_path, name, np.zeros((1, 1, 6, 1, 4)))
        name = f"bdd_{label}_U"
        files[name] = _array(tmp_path, name, last["U"])
    for name in ("bdd_I", "bdd_FA", "bdd_T", "bdd_D"):
        files[name] = _array(tmp_path, name, np.zeros((2, 1)))
    files["bdd_width"] = _array(tmp_path, "bdd_width", np.zeros((24, 1, 1)))

    def seal():
        t["causal_sha256"] = _write(tmp_path, {k: t[k] for k in _SEAL if k in t}, "causal.toml")

    seal()
    _arrays(tmp_path, t)
    last["floor"]["limited"][0] = True
    with pytest.raises(ValueError, match="causal seal"):
        _arrays(tmp_path, t)
    last["floor"]["limited"][0] = False
    files["bdd_used_U"] = _array(tmp_path, "bdd_used_U", [0., 0.])
    seal()
    with pytest.raises(ValueError, match="contour prepared input"):
        _arrays(tmp_path, t)


def test_floor_zero_blocks_and_boundary():
    t = _prepared()
    t["causal"].update(prepare_steps=1, prepare_history=1)
    row = t["preparation"]["log"][0]
    t["preparation"]["log"] = [row]
    u, profile = np.zeros(2), [2/3, 1/3]
    raw, gauss = _poisson(t["passport"], u, profile)
    upper = 1.380649e-23/1.602176634e-19*140/.2*1e-10
    row.update(profile=profile, profile_L1=0., raw_U=raw.tolist(), dU=float(max(abs(raw))),
               U=(.5*raw).tolist(), rP=gauss["r_P"], residual=0., wn_thermal=0., wp_thermal=0.,
               floor={"denominators": [0., 0., 0., upper**2, (1e-10/sqrt(2))**2, 1e-22], "limited": [True]*3})
    assert width_controls(t, plan=False)
    for i in range(3):
        bad = deepcopy(t)
        bad["preparation"]["log"][0]["floor"]["limited"][i] = False
        with pytest.raises(ValueError, match="floor"):
            width_controls(bad, plan=False)
    # При точном равенстве квадратов ограничение не срабатывает.
    row["raw_U"] = [upper, 0.]
    with pytest.raises(ValueError, match="floor dU"):
        FloorAudit(t["passport"], 2, 1).check(row, u, gauss)
    row["floor"]["limited"][0] = False
    FloorAudit(t["passport"], 2, 1).check(row, u, gauss)


def test_floor_small_profile_on_uneven_grid():
    # При таком дефекте только из L¹ невозможно установить срабатывание порога.
    # Явно строим профиль по четырём проводимостям с периодическим замыканием.
    p = _prepared()["passport"]
    p.update(cells=[1, 2, 1], donor_cells_cm2=[.75e10]*4)
    p["resolved_physics"]["physical"]["layers"] = [
        {"thickness": h, "relative_permittivity": eps}
        for h, eps in (("0.7e-9 m", 11.), ("2.4e-9 m", 12.), ("1.5e-9 m", 13.))]
    w, eps = np.array([.7, 1.2, 1.2, 1.5]), np.array([11., 12., 12., 13.])
    u = np.array([7e-6, -3e-6, -2e-6, 0.])
    u -= (u@w)/sum(w)
    x = w/eps
    charge = (2*8.8541878128e-12*.2/(1e-9*1.602176634e-19*3e14))*(u-np.roll(u, -1))/(x+np.roll(x, -1))
    expected = .25+charge-np.roll(charge, 1)
    profile = expected+[4e-11, -4e-11, 0., 0.]
    delta, gauss = _poisson(p, u, profile)
    v = profile-expected
    values = [2., .5, .5, (1.380649e-23/1.602176634e-19*140/.2*1e-10)**2, float(v@v), 1e-22]
    row = {"j": 1, "Iold": 1., "profile": profile.tolist(), "profile_L1": float(sum(abs(v))),
           "raw_U": (u+delta).tolist(), "floor": {"denominators": values, "limited": [True, False, True]}}
    FloorAudit(p, 4, 1).check(row, u, gauss)
    for limit, scale in ((True, 5e-11), (False, 6.1e-11)):
        row["floor"]["limited"][1] = limit
        values[4] = scale**2
        with pytest.raises(ValueError, match="floor profile"):
            FloorAudit(p, 4, 1).check(row, u, gauss)
