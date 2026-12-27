"""Прямое перечисление направленных событий при трёх и пяти подузлах."""
from dataclasses import replace
import json
import math

import numpy as np
import pytest

from qcl_negf_results import modular_phase_power as power
from qcl_negf_results.modular_kernels import Kernel, _groups, _thermal
from test_modular_kernels import _explicit
from test_modular_offgrid import _point


def _average(x, s):
    return np.stack([sum(x[:, :, i:i+s, :].transpose(2, 0, 1, 3))/s for i in range(0, x.shape[2], s)], axis=2)


def _products(t, pair, l, p):
    a = t["axes"]
    gain = np.zeros((a["ne"], a["nk"]))
    loss = np.zeros_like(gain)
    for i, k in np.ndindex(gain.shape):
        w = a["wk"][k]*a["spin"]*a["current_scale"]*a["step"]/(2*math.pi)
        gain[i, k] = w*np.trace(pair[0][:, :, i, k] @ p[:, :, i, k]).real
        loss[i, k] = w*np.trace(pair[1][:, :, i, k] @ l[:, :, i, k]).real
    en = (np.array(a["en"])-.5*t["voltage"])*a["energy_scale_eV"]
    return gain.sum(1), loss.sum(1), en


def _channel(t, kernel, l, p):
    n, b = np.zeros_like(l), np.zeros_like(p)
    rates = dict.fromkeys(("elastic", "absorption", "emission", "absorption_power", "emission_power"), 0.)
    for j, m in enumerate(kernel.shifts):
        row = dict(group=kernel.group, shifts=[m], emission=[kernel.emission[j]], absorption=[kernel.absorption[j]])
        x, y, direct = _explicit(t, l, p, row, kernel.covariance[:, :, j:j+1, :], kernel.probes)
        n += x
        b += y
        for key in rates:
            # В _explicit энергетическая единица равна одному шагу.
            rates[key] += float(direct["pairs"][key])*(m if key.endswith("_power") else 1)
    g, v, en = _products(t, (n, b), l, p)
    value = dict(gain=float(g.sum()), loss=float(v.sum()), collision=float((g-v).sum()), power=float(en @ (g-v)),
                 pair_power=rates["absorption_power"]-rates["emission_power"], **rates)
    return (n, b), value, (g, v, en)


def _contrast(fine, average, s):
    # Эталон ковариаций по разности произведений на общей средней
    # энергии. В независимом чтении перемножаются отклонения.
    g, v, en = fine
    gm, vm, mid = average
    delta = float(en @ (g-v)-mid @ (gm-vm))
    coordinate = float((en-mid.repeat(s)) @ (g-v))
    n = float(mid @ (g.reshape(-1, s).sum(1)-gm))
    p = float(mid @ (vm-v.reshape(-1, s).sum(1)))
    return dict(delta=delta, coordinate=coordinate, covariance_n=n, covariance_p=p, remainder=delta-coordinate-n-p)


def _reference(t, files, kernels):
    s, a = t["request"]["offgrid"], t["axes"]
    l, p = files["L"], files["P"]
    lm, pm = _average(l, s), _average(p, s)
    coarse = dict(t, axes=dict(a, en=a["en"][s//2::s], ne=a["ne"]//s, step=a["step"]*s))
    left = float(np.sum(files["face_current"][0]*a["wk"])*a["spin"]*a["current_scale"]*a["step"]/(2*math.pi))
    field = left*t["voltage"]*a["energy_scale_eV"]
    commute = dict(n=0., p=0., width=0.)
    out = dict(factor=s, ne=a["ne"], shift=t["shift"], left_current=left, field=field,
               resolved={}, mean={}, commute=commute.copy(), channels={})
    files["fresh_n"], files["fresh_p"] = np.zeros_like(l), np.zeros_like(l)
    for name, kernel in kernels.items():
        parent = replace(kernel, shifts=[m//s for m in kernel.shifts])
        (n, b), fine, x = _channel(t, kernel, l, p)
        (nm, bm), avg, y = _channel(coarse, parent, lm, pm)
        np.testing.assert_allclose(_average(n, s), nm, rtol=2.e-14)
        np.testing.assert_allclose(_average(b, s), bm, rtol=2.e-14)
        files["fresh_n"] += n
        files["fresh_p"] += b
        out["channels"][name] = dict(resolved=fine, mean=avg, commute=commute.copy(), **_contrast(x, y, s))
        direct = {key: fine[key] for key in ("gain", "loss", "collision", "power")}
        pairs = {key: value for key, value in fine.items() if key not in direct and key != "pair_power"}
        t["channels"][name] = dict(direct, pairs=dict(pairs, power=fine["pair_power"]))
    for key in ("used", "fresh"):
        pair = files[key+"_n"], files[key+"_p"]
        x = _products(t, pair, l, p)
        y = _products(coarse, tuple(_average(m, s) for m in pair), lm, pm)
        out[key] = _contrast(x, y, s)
        for mode, (g, v, energy) in (("resolved", x), ("mean", y)):
            report = out[mode]
            report[key] = float((g-v) @ energy)
            report["collision_"+key] = float((g-v).sum())
            report["field_plus_"+key] = field+report[key]
    t["metrics"] = dict(out["resolved"], field=field)
    t["phase_power"] = out


def fixture(s=3, shift=1, *, flat=False, model="M8"):
    t, _, _, _ = _point(s=s, shift=shift, model=model)
    a = t["axes"]
    a.update(current_scale=2.e4, energy_scale_eV=.2, spin=2.)
    t["operator"].update(backend="band", tails=0)
    t["request"].update(phase_power=True, check_pairs=True)
    z, e, k = np.indices((3, a["ne"], 2))
    phase = np.zeros_like(e) if flat else (e % s-s//2)/s
    files = {}
    for i, key in enumerate(("L", "P", "used_n", "used_p")):
        v = (1.+.17*z+.03*(e//s)+.12*k)*(1.+(.5, -.35, .2, .9)[i]*phase)
        files[key] = np.eye(3, dtype=complex)[:, :, None, None]*v[:, None, :, :]
    files["face_current"] = np.full((4, a["ne"], 2), .21)
    files["face_current"][0] += .5+phase[0]
    kernels = {}
    for i, name in enumerate(t["channels"]):
        group, pairs = _groups(t["model"], name, 2)
        shifts, emission, absorption = _thermal(t, name)
        c = .01*(1.+i+np.arange(3*len(shifts)*pairs)).reshape(3, 1, len(shifts), pairs)
        if name == "LO" and pairs > 1:
            c[:, :, :, 0] = 0.
        if name == "alloy":
            c.fill(0.)
        kernels[name] = Kernel(group, shifts, list(emission), list(absorption), c, None)
    _reference(t, files, kernels)
    return t, files, kernels


@pytest.mark.parametrize("s,shift", [(3, 1), (3, -2), (5, 1), (5, -1)])
def test_same_phase_at_both_ends_of_each_transition(s, shift):
    t, files, kernels = fixture(s, shift)
    for x in files.values():
        x.flags.writeable = False
    assert power.verify_phase_power_schema(t) is None
    result = power.verify_phase_power(t, files, kernels)
    assert json.loads(json.dumps(result, allow_nan=False)) == result
    assert result["status"] == "checked" and not result["coverage_verified"]
    assert max(result["fresh_relative"].values()) < 2.e-14
    assert max(result["fresh_weighted"].values()) < 2.e-14
    assert max(result["commute"].values()) < 2.e-14
    assert abs(result["fresh"]["coordinate"]) < 1.e-12
    assert abs(result["fresh"]["delta"]) > 1.e-6
    assert abs(result["used"]["coordinate"]) > 1.e-6
    for name, row in result["channels"].items():
        assert abs(row["remainder"]) < 1.e-12
        for mode in ("resolved", "mean"):
            assert row[mode]["power"] == pytest.approx(row[mode]["pair_power"], abs=1.e-12)
            if name in ("IFR", "impurity", "alloy"):
                assert row[mode]["pair_power"] == 0.
    assert not any(result["channels"]["alloy"]["commute"].values())


def test_constant_subcentres_have_no_contrast():
    t, files, kernels = fixture(flat=True)
    report = power.verify_phase_power(t, files, kernels)
    assert abs(report["resolved"]["fresh"]) > 1.e-6
    for row in (report["used"], report["fresh"], *report["channels"].values()):
        for key in ("delta", "coordinate", "covariance_n", "covariance_p", "remainder"):
            assert abs(row[key]) < 1.e-12


def test_swap_one_partner_hides_in_mean_but_changes_emission():
    t, files, kernels = fixture()
    before = power.verify_phase_power(t, files, kernels)["channels"]["LO"]
    # Только P нижней ячейки одного кольца. Средние каждой матрицы
    # и обеих кинетик сохраняются, но пары подузлов уже другие.
    block = files["P"][:, :, :3, 1]
    block[:] = block[:, :, ::-1].copy()
    with pytest.raises(ValueError, match="fresh_p"):
        power.verify_phase_power(t, files, kernels)
    _reference(t, files, kernels)
    after = power.verify_phase_power(t, files, kernels)["channels"]["LO"]
    assert before["mean"] == pytest.approx(after["mean"], abs=1.e-12)
    assert abs(after["resolved"]["emission_power"]-before["resolved"]["emission_power"]) > 1.e-6
    assert abs(after["covariance_p"]-before["covariance_p"]) > 1.e-6


def test_permuting_both_ends_preserves_pair_rates():
    t, files, kernels = fixture()
    before = power.verify_phase_power(t, files, kernels)
    for key in ("L", "P", "used_n", "used_p"):
        x = files[key]
        files[key] = x.reshape(3, 3, 5, 3, 2)[:, :, :, ::-1].reshape(x.shape)
    _reference(t, files, kernels)
    after = power.verify_phase_power(t, files, kernels)
    assert before["used"]["coordinate"] == pytest.approx(-after["used"]["coordinate"], abs=1.e-12)
    for name in kernels:
        for mode in ("mean", "resolved"):
            assert before["channels"][name][mode] == pytest.approx(after["channels"][name][mode], abs=1.e-12)


@pytest.mark.parametrize("key", ["fresh_n", "fresh_p", "used_n", "used_p", "face_current"])
def test_corrupt_physical_files(key):
    t, files, kernels = fixture()
    if key == "face_current":
        files[key][0, 0, 1] += .2
    else:
        files[key][0, 0, 0, 1] += .1
    with pytest.raises(ValueError, match="phase power|kernel fresh"):
        power.verify_phase_power(t, files, kernels)


@pytest.mark.parametrize("path", [
    "factor", "ne", "shift", "left_current", "field", "resolved.field_plus_used",
    "mean.collision_fresh", "channels.LO.mean.emission_power", "channels.acoustic.resolved.pair_power",
    "commute.p", "channels.IFR.commute.width", "fresh.remainder", "used.coordinate",
])
def test_bad_header_or_accounting(path):
    t, _, _ = fixture()
    table = t["phase_power"]
    *keys, key = path.split(".")
    for name in keys:
        table = table[name]
    table[key] += 1
    with pytest.raises(ValueError, match="phase power"):
        power.verify_phase_power_schema(t)


@pytest.mark.parametrize("side", ["fresh", "used", "LO", "acoustic"])
def test_cancelled_forgery_requires_full_replay(side):
    t, files, kernels = fixture()
    q = t["phase_power"]
    row = q[side] if side in q else q["channels"][side]
    row["covariance_n"] += .001
    row["covariance_p"] -= .001
    power.verify_phase_power_schema(t)
    with pytest.raises(ValueError, match="covariance"):
        power.verify_phase_power(t, files, kernels)


def test_short_blocks_and_fortran_order(monkeypatch):
    t, files, kernels = fixture(s=5, shift=-1)
    monkeypatch.setattr(power, "_ELEMENTS", 1)
    replay = power.verify_phase_power(t, {k: np.asfortranarray(v) for k, v in files.items()}, kernels)
    assert max(replay["max_error"].values()) < 1.e-11


@pytest.mark.parametrize("model", ["M3", "M4", "M5", "M6", "M7"])
def test_elastic_and_inelastic_acoustic_models(model):
    t, files, kernels = fixture(model=model)
    channels = power.verify_phase_power(t, files, kernels)["channels"]
    assert channels["LO"]["resolved"]["emission_power"] > 0.
    for mode in ("mean", "resolved"):
        row = channels["acoustic"][mode]
        assert row["elastic"] > 0.
        if model in ("M3", "M4"):
            assert row["emission"] == row["absorption"] == row["pair_power"] == 0.
        else:
            assert row["emission_power"] > 0. and row["absorption_power"] > 0.


@pytest.mark.parametrize("damage", ["shift", "thermal", "negative", "probe", "shape", "group"])
def test_invalid_kernel_even_at_zero_strength(damage):
    t, files, kernels = fixture()
    k = kernels["alloy"]
    if damage == "shift":
        # Подменяем также паспорт сохранённого ядра. Сдвиг нарушает фазу.
        k.shifts[0] = 1
        t["kernel_witness"]["alloy"]["shifts"] = [1]
    elif damage == "thermal":
        k.absorption[0] *= .99
    elif damage == "negative":
        k.covariance[0, 0, 0, 0] = -1.e-25
    elif damage == "probe":
        kernels["alloy"] = replace(k, probes=np.ones((1, 3)))
    elif damage == "shape":
        kernels["alloy"] = replace(k, covariance=np.zeros((3, 3, 1, 1)))
    else:
        k.group[0] = 0
    with pytest.raises(ValueError, match="partners|thermal"):
        power.verify_phase_power(t, files, kernels)


@pytest.mark.parametrize("damage", ["negative", "imag", "offdiagonal"])
def test_invalid_source_before_diagonal_projection(damage):
    t, files, kernels = fixture()
    x = files["used_n"]
    if damage == "negative":
        x[0, 0, 0, 0] = -.01
    elif damage == "imag":
        x[0, 0, 0, 0] += 1.e-24j
    else:
        x[0, 1, 0, 0] = 1.e-24
    with pytest.raises(ValueError, match="diagonal used_n"):
        power.verify_phase_power(t, files, kernels)


def test_no_source_and_no_response():
    t, files, kernels = fixture()
    for x in files.values():
        x.fill(0.)
    _reference(t, files, kernels)
    replay = power.verify_phase_power(t, files, kernels)
    assert not any(replay["commute"].values())
    assert not any(replay["fresh_relative"].values())
    assert replay["resolved"] == replay["mean"] == dict.fromkeys(replay["mean"], 0.)


@pytest.mark.parametrize("key", ["fresh_n", "fresh_p"])
def test_weak_injection_preserving_cell_mean(key):
    t, files, kernels = fixture()
    files["L" if key.endswith("n") else "P"] *= 1.e-70
    _reference(t, files, kernels)
    power.verify_phase_power(t, files, kernels)
    x = files[key][0, 0, :3, 0]
    h = 1.e-6*x[0]
    assert h.real > 0.
    x[0] += h
    x[2] -= h
    with pytest.raises(ValueError, match="kernel "+key):
        power.verify_phase_power(t, files, kernels)


def test_physical_left_seam_in_both_budgets():
    t, files, kernels = fixture(s=15, shift=-1)
    left = t["phase_power"]["left_current"]
    files["current"] = np.array([left, 0., 0., 0.])
    report = power.verify_phase_power(t, files, kernels)
    assert report["field"] == pytest.approx(left*t["voltage"]*t["axes"]["energy_scale_eV"])
    assert report["field"] < 0.
    files["current"][0] += 1.e-3
    with pytest.raises(ValueError, match="left_current"):
        power.verify_phase_power(t, files, kernels)


@pytest.mark.parametrize("channel", ["LO", "IFR"])
def test_equal_false_directional_powers_hide_in_net_exchange(channel):
    t, _, _ = fixture()
    row = t["phase_power"]["channels"][channel]["mean"]
    row["emission_power"] += .001
    row["absorption_power"] += .001
    with pytest.raises(ValueError, match="absorption_power"):
        power.verify_phase_power_schema(t)
