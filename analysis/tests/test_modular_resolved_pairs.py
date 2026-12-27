"""Две меры LA до группировки, обе разности на Y и на X."""
from copy import deepcopy
import json
import math

import numpy as np
import pytest

from qcl_negf_results.equilibrium import _E, _HBAR
from qcl_negf_results.modular import verify_modular
from qcl_negf_results.modular_history import solver_failures
from qcl_negf_results.modular_kernels import read_kernels
from qcl_negf_results.modular_la_support import _mask
from qcl_negf_results.modular_offgrid_replay import _differences
from test_modular import _publish, _read, _sha
from test_modular_fill_start import _get
from test_modular_kernels import _raw
from test_modular_offgrid import _direct_dispersion
from test_modular_phase_transfer import _template, _write_files
from test_modular_resolved_la import _signed, _step


def _support(t, name, array):
    p, ac = t["passport"], t["passport"]["acoustic"]
    spec = t["la_pairs"]
    step = ac["step"] if name == "original" else t["axes"]["step"]
    weights = [1/16, 6/16, 9/16]
    pairs = [dict(id=g, i=i, j=j, weight=w, min_energy=.1*spec["hv"]*(j-i))
             for g, ((i, j), w) in enumerate(zip(((1, 1), (1, 2), (2, 2)), weights, strict=True), 1)]
    assert p["L0_m"] == 1.e-9
    rows = []
    for m, shift in enumerate(spec[name+"_rings"]["shifts"]):
        upper = min(ac["cutoff"], (m+1)*step)
        empty = [j+1 for j in range(3) if not array[:, 0, m, j].any()]
        kin = [j for j in empty if pairs[j-1]["min_energy"] >= upper]
        val = sum((weights[j-1] for j in empty), 0.)
        rows.append(dict(native_shift=m, shift=shift, upper=upper, kinematic=kin,
                         other_zeros=[j for j in empty if j not in kin], opened_ids=empty, opened_count=len(empty),
                         opened_weight=val, kinematic_weight=sum((weights[j-1] for j in kin), 0.), zero_weight=val))
    spec[name+"_support"] = dict(pairs=pairs, rows=rows)


def _rings(root, t, s, new, velocity):
    p = t["passport"]
    p["resolved_physics"]["physical"]["sound_velocity"] = f"{velocity} m/s"
    hv = _HBAR*velocity/(_E*p["E0_eV"]*p["L0_m"])
    t["la_pairs"] = dict(hv=hv)
    fine = np.repeat(new["acoustic"].covariance, 3, axis=3)
    # Два радиуса 0 и 0.1, общие для обеих сеток.
    for j in range(s+1):
        up = min(p["acoustic"]["cutoff"], (j+1)*t["axes"]["step"])
        forbidden = [False, .1*hv >= up, .2*hv*math.sin(math.pi/(4*p["acoustic"]["nangle"])) >= up]
        fine[:, :, j, forbidden] = 0.
        fine[:, :, j] *= 16./sum(v for v, f in zip((1, 6, 9), forbidden, strict=True) if not f)
    original = np.zeros((3, 1, 2, 3))
    for m in range(2):
        for j in range(s+1):
            original[:, :, m] += fine[:, :, j]*max(0., 1-abs(m-j/s))
    for name, array, key in (("original", original, "inherited_kernels"), ("fine", fine, "kernel_witness")):
        field = name+"_rings"
        folder = root/"la_pairs"/field/"kernels"
        folder.mkdir(parents=True)
        record = deepcopy(t[key]["acoustic"])
        record.update(group=[1, 2], covariance=_raw(folder/"acoustic_covariance.bin", array))
        t["la_pairs"][field] = record
        _support(t, name, array)


def _case(tmp_path, template=None, *, s=3, shift=1, dense=False, model="M5", parent=None, label="resolved",
          velocity=250000., nangle=32):
    if template is None:
        template = _template(tmp_path)
    if nangle != 32:
        material = tmp_path/"base/equilibrium.toml"
        material.write_bytes(material.read_bytes()+f"la_nangle={nangle}\n".encode())
        template["configuration"]["la_nangle"] = nangle
        template["passport"]["acoustic"]["nangle"] = nangle
        template["base_sha256"] = _sha(material.read_bytes())
    card, root = _signed(tmp_path, template, label, s=s, shift=shift, model=model, dense=dense, parent=parent)
    t = _read(root)
    old = read_kernels(root/"inherited", t, inherited=True)
    new = read_kernels(root, t)
    final = {k: _get(root, t["mode_files"], k) for k in t["mode_files"]}
    y = {k: _get(root/"offgrid"/"transfer", t["offgrid_files"]["transfer"], k) for k in final}
    if dense:
        # Изменяем заполнение двух боковых фаз при неизменной Γ. Тогда
        # прямое обращение на пяти ячейках с логарифмическим интегралом
        # дисперсии остаётся точным, а L,P и мощность уже различают X,Y.
        original = {k: v.copy() for k, v in final.items() if k.startswith("used_")}
        for j, d in ((0, .01), (2, -.02)):
            original["used_n"][0, 0, j::s, :] += d
            original["used_p"][0, 0, j::s, :] -= d
        final = _step(t, original, new, dense=True)
        t["mode_files"] = _write_files(root, final)
        t["checks"][-1].update(metrics=t["metrics"], current=final["current"], profile=final["profile"],
                               failures=solver_failures(t["metrics"], t["shift"]))
        t["offgrid"]["dispersion"] = _direct_dispersion(t, final, y)
    point = dict(t)
    held = _step(point, {k: v for k, v in final.items() if k.startswith("used_")}, old, dense=dense)
    t["offgrid_files"]["retained"] = _write_files(root/"offgrid"/"retained", held)
    t["offgrid_controls"]["retained"] = {k: point[k] for k in ("metrics", "channels", "window")}
    # Обе разности считаем в одном порядке осей, как после записи в Julia.
    rebuilt = {k: _get(root/"offgrid"/"rebuilt", t["offgrid_files"]["rebuilt"], k) for k in final}
    held = {k: _get(root/"offgrid"/"retained", t["offgrid_files"]["retained"], k) for k in final}
    final = {k: _get(root, t["mode_files"], k) for k in final}
    changed = t["metrics"]["fresh"]-t["offgrid_controls"]["rebuilt"]["metrics"]["fresh"]
    t["offgrid"]["sources"] = _differences(t["axes"], rebuilt, final, 1, changed)
    watts = point["metrics"]["fresh"]
    t["offgrid"].update(exchange_actual=_differences(t["axes"], held, final, 1, t["metrics"]["fresh"]-watts),
                        sources_inherited=_differences(t["axes"], y, held, 1,
                                                       watts-t["offgrid_controls"]["transfer"]["metrics"]["fresh"]))
    _rings(root, t, s, new, velocity)
    plan, env = t["plan"]["la_sampling"], t["environment"]
    added = (72+4096+1536)*(s+3)+2**20
    record = 7*1440*s+320*s+96+65536
    memory = 12*1440*s+2*added
    plan.update(pair_version=1, disk_bytes=plan["disk_bytes"]+added, extra_bytes=plan["extra_bytes"]+memory)
    env["required_memory_bytes"] += memory
    env["required_disk_bytes"] += added+record
    _publish(root, t)
    return card, root


@pytest.mark.parametrize("s,shift,model,dense", [(3, 1, "M5", True), (3, -1, "M8", False), (5, 0, "M8", False)])
def test_resolved_pairs_from_signed_files(tmp_path, s, shift, model, dense):
    card, root = _case(tmp_path, s=s, shift=shift, model=model, dense=dense)
    result = verify_modular(card, root, green=dense)
    replay = result["offgrid_replay"]
    la, pairs = replay["la_sampling"], replay["la_sampling"]["pairs"]
    assert pairs["count"] == 3 and pairs["projection_verified"] and pairs["support_verified"]
    assert pairs["fine"]["kinematic"] == s//2 and pairs["original"]["kinematic"] == 0
    assert not pairs["material_rebuilt"] and not pairs["diagnostic_failures"]
    assert replay["checked_arrays"] == 48 and not replay["coverage_verified"]
    assert max(replay["retained_replay"]["fresh_relative"].values()) < 1.e-12
    assert replay["exchange_actual"]["power"] > 0.
    assert abs(la["exchange_actual_W_cm2"]) == pytest.approx(replay["exchange_actual"]["power"], abs=1.e-9)
    assert la["pair_exchange_actual_W_cm2"] == pytest.approx(la["exchange_actual_W_cm2"], abs=1.e-9)
    assert abs(la["path_error_W_cm2"]) < 1.e-9 and abs(la["pair_path_error_W_cm2"]) < 1.e-9
    if dense:
        assert replay["retained_replay"]["samples"]
        assert replay["sources_inherited"]["L"] > 0. and replay["sources_inherited"]["P"] > 0.
        assert la["exchange_actual_W_cm2"] != pytest.approx(la["exchange_W_cm2"])
        assert la["interaction_W_cm2"] == pytest.approx(la["sources_W_cm2"]-la["sources_inherited_W_cm2"])
    else:
        assert replay["sources_inherited"]["used_n"] == replay["sources"]["used_n"] > 0.
    json.dumps(result, allow_nan=False)


def _change(root, t, name, edit):
    field = name+"_rings"
    folder = root/"la_pairs"/field/"kernels"
    record = t["la_pairs"][field]["covariance"]
    values = _get(folder, {"acoustic_covariance": record}, "acoustic_covariance")
    edit(values)
    t["la_pairs"][field]["covariance"] = _raw(folder/"acoustic_covariance.bin", values)
    _support(t, name, values)
    _publish(root, t)


def _compensate(x, m):
    # Две противоположные подмены сохраняют взвешенную сумму.
    before = x[0, 0, m] @ np.array([1., 6., 9.])
    d = x[0, 0, m, 0]/24.
    x[0, 0, m, 0] -= 6*d
    x[0, 0, m, 1] += d
    assert x[0, 0, m] @ np.array([1., 6., 9.]) == pytest.approx(before, rel=1.e-15)


def test_opening_forbidden_pair_even_with_same_average_and_new_mask(tmp_path):
    card, root = _case(tmp_path)
    t = _read(root)
    _change(root, t, "fine", lambda x: _compensate(x, 0))
    assert t["la_pairs"]["fine_support"]["rows"][0]["kinematic"] == []
    with pytest.raises(ValueError, match="LA pair support"):
        verify_modular(card, root)


def test_uncompensated_pair_is_rejected_after_resigning(tmp_path):
    card, root = _case(tmp_path)
    t = _read(root)
    _change(root, t, "original", lambda x: x.__setitem__((0, 0, -1, 0), .02))
    with pytest.raises(ValueError, match="LA ring average"):
        verify_modular(card, root)


@pytest.mark.parametrize("name", ["fine", "original"])
def test_compensated_pair_in_last_shell_keeps_grouped_and_breaks_projection(tmp_path, name):
    card, root = _case(tmp_path, s=5)
    t = _read(root)
    _change(root, t, name, lambda x: _compensate(x, -1))
    result = verify_modular(card, root)
    la = result["offgrid_replay"]["la_sampling"]
    pairs = la["pairs"]
    assert la["hat_projection"]["verified"] and not pairs["projection_verified"]
    assert pairs["worst_pair"] in (1, 2) and pairs["max_pair_relative"] > 1.e-5
    assert "la_pair_hat_projection" in result["diagnostic_failures"]


def test_angular_miss_and_resolved_kinematic_zero(tmp_path):
    card, root = _case(tmp_path, nangle=2)
    result = verify_modular(card, root)
    fine = result["offgrid_replay"]["la_sampling"]["pairs"]["fine"]
    assert fine["angular_only"] == fine["kinematic"] == 1
    assert fine["min_angles_for_support"] == 3 and fine["opened_count"] == 2
    assert "la_angular_support" in result["diagnostic_failures"]
    t = _read(root)
    row = t["la_pairs"]["fine_support"]["rows"][0]
    row["kinematic"], row["other_zeros"] = row["other_zeros"], row["kinematic"]
    row["kinematic_weight"] = 9/16
    _publish(root, t)
    with pytest.raises(ValueError, match="forbidden pairs"):
        verify_modular(card, root)


def test_threshold_does_not_certify_an_ambiguous_block(tmp_path):
    # Межкольцевая передача ровно на верхней границе первой оболочки.
    velocity = (.0367/3)*_E/(_HBAR*1.e8)
    card, root = _case(tmp_path, velocity=velocity)
    result = verify_modular(card, root)
    pairs = result["offgrid_replay"]["la_sampling"]["pairs"]
    assert not pairs["support_verified"] and pairs["fine"]["unresolved"] == 1
    assert "la_pair_threshold" in result["diagnostic_failures"]
    t = _read(root)
    t["la_pairs"]["fine_support"]["rows"][0]["opened_count"] += 1
    _publish(root, t)
    with pytest.raises(ValueError, match="forbidden pairs"):
        verify_modular(card, root)


def test_contact_at_one_threshold_does_not_override_other_prohibition():
    # При точном совпадении b=u0 первый угловой узел надёжно за границей.
    # Нельзя получить положительный блок даже с учётом округления u0.
    pair = dict(id=1, i=1, j=2, weight=1., min_energy=1.)
    row = dict(native_shift=0, shift=0, upper=1., kinematic=[], other_zeros=[],
               opened_ids=[], opened_count=0, zero_weight=0., kinematic_weight=0., opened_weight=0.)
    with pytest.raises(ValueError, match="LA pair support"):
        _mask(dict(pairs=[pair], rows=[row]), [dict(pair, sampled=1.2)], [0], 1., 1., observed_zeros=[[]])


def test_pair_markers_budget_weights_and_shifts(tmp_path):
    card, root = _case(tmp_path)
    original = _read(root)
    changes = [
        (("plan", "la_sampling", "pair_version"), True),
        (("plan", "la_sampling", "pair_version"), None),
        (("la_pairs",), None), (("offgrid_files", "retained"), None),
        (("offgrid_controls", "retained"), None), (("offgrid", "exchange_actual"), None),
        (("offgrid", "sources_inherited"), None),
        (("environment", "required_memory_bytes"), original["environment"]["required_memory_bytes"]-1),
        (("environment", "required_disk_bytes"), original["environment"]["required_disk_bytes"]-1),
        (("plan", "la_sampling", "disk_bytes"), original["plan"]["la_sampling"]["disk_bytes"]-1),
        (("la_pairs", "original_support", "pairs", 0, "weight"), .5),
        (("la_pairs", "fine_support", "rows", 0, "zero_weight"), 0.),
        (("la_pairs", "fine_support", "pairs", 1, "min_energy"), .1),
        (("la_pairs", "fine_support", "pairs", 0, "id"), True),
        (("la_pairs", "fine_support", "rows", -1, "upper"), .5),
        (("la_pairs", "original_rings", "shifts"), [0, 1]),
        (("la_pairs", "fine_rings", "group"), [2, 1]),
        (("la_pairs", "fine_rings", "emission", 0), .5000000000000001),
        (("la_pairs", "fine_rings", "covariance", "shape"), [3, 1, 3, 4]),
        (("la_pairs", "original_rings", "covariance", "sha256"), "3"*64),
        (("la_pairs", "hv"), .25),
        (("passport", "resolved_physics", "physical", "sound_velocity"), "200000 m/s"),
    ]
    for path, replacement in changes:
        t = deepcopy(original)
        part = t
        for key in path[:-1]:
            part = part[key]
        if replacement is None:
            del part[path[-1]]
        else:
            part[path[-1]] = replacement
        _publish(root, t)
        with pytest.raises(ValueError):
            verify_modular(card, root)


def test_retained_cannot_use_transfer_or_rebuilt_data(tmp_path):
    card, root = _case(tmp_path, dense=True)
    saved = _read(root)
    area = root/"offgrid"/"retained"
    for key in ("used_n", "used_p", "G", "L", "P", "current", "face_current", "profile", "fresh_U",
                "fresh_n", "fresh_p"):
        t = deepcopy(saved)
        path = area/(key+".bin")
        data = path.read_bytes()
        src = root if key in ("fresh_n", "fresh_p") else root/"offgrid"/"transfer"
        x = _get(src, t["mode_files"], key)
        if x.tobytes(order="F") == data:
            x.flat[0] += .005
        t["offgrid_files"]["retained"][key] = _raw(path, x)
        _publish(root, t)
        with pytest.raises(ValueError):
            verify_modular(card, root)
        path.write_bytes(data)
    for name in ("exchange_actual", "sources_inherited"):
        for key in ("power", "fresh_n", "fresh_p", "profile"):
            t = deepcopy(saved)
            t["offgrid"][name][key] += .05
            _publish(root, t)
            with pytest.raises(ValueError):
                verify_modular(card, root)


def test_parent_pairs_and_retained_control_replayed(tmp_path):
    template = _template(tmp_path)
    _, parent = _case(tmp_path, template, label="parent")
    card, root = _case(tmp_path, template, parent=parent, label="child")
    result = verify_modular(card, root, restart=parent)
    assert result["restart"]["input_verified"]
    assert result["restart"]["parent_offgrid_replay"]["checked_arrays"] == 48
    t, source = _read(root), _read(parent)
    old = deepcopy(source)
    old["offgrid_controls"]["retained"]["channels"]["acoustic"]["pairs"]["elastic"] += 1.
    _publish(parent, old)
    t["previous_sha256"] = _sha((parent/"summary.toml").read_bytes())
    _publish(root, t)
    with pytest.raises(ValueError, match="acoustic pairs"):
        verify_modular(card, root, restart=parent)
    _change(parent, source, "original", lambda x: _compensate(x, -1))
    t["previous_sha256"] = _sha((parent/"summary.toml").read_bytes())
    _publish(root, t)
    with pytest.raises(ValueError, match="restart LA pair"):
        verify_modular(card, root, restart=parent)
