"""Два выбора LA на переносе, фактической паре и средних по подъячеечной фазе."""
from copy import deepcopy
import json
import math
import shutil
import tomllib

import pytest

from qcl_negf_results.modular import _arrays
from qcl_negf_results.modular_kernels import read_kernels
from qcl_negf_results.modular_offgrid_replay import _actual, offgrid_replay
from qcl_negf_results.modular_scatter import scatter
from test_modular import _read, _toml
from test_modular_fill_start import _get
from test_modular_kernels import _raw
from test_modular_offgrid_subcells import _adaptive, _gap
from test_modular_phase_transfer import _write_files
from test_modular_resolved_la import _step
from test_modular_resolved_pairs import _case


def test_signed_paths_use_different_electronic_inputs():
    def row(x):
        return dict(la_power_W_cm2=x, la_pair_power_W_cm2=-2*x)

    report = dict(la_sampling={}, transfer_replay=row(11.), rebuilt_replay=row(17.),
                  retained_replay=row(5.), direct_replay=row(13.), held_replay=row(20.))
    _actual(report, row(9.))
    la = report["la_sampling"]
    expected = dict(exchange=6., sources=-4., sources_inherited=-6., exchange_actual=8.,
                    within=-4., within_inherited=15., exchange_integrated=-11.,
                    interaction=2., interaction_integrated=-19., path_error=0., path_error_integrated=0.)
    for name, value in expected.items():
        assert la[name+"_W_cm2"] == value
        assert la["pair_"+name+"_W_cm2"] == -2*value


def _joint(base, *, s=3, shift=1, model="M5", dense=False):
    """Файлы из проверки пар LA дополняются второй парой выходов.

    При dense центры получены обращением малой цепи, в роли средних
    используются другие синтетические матрицы. Здесь проверяется
    перенос этих данных между опорами, сами дуги проверяются отдельно.
    """
    _, root = _case(base, s=s, shift=shift, model=model, dense=dense)
    t = _read(root)
    old = read_kernels(root/"inherited", t, inherited=True)
    new = read_kernels(root, t)
    direct = {k: _get(root, t["mode_files"], k) for k in t["mode_files"]}
    retained = {k: _get(root/"offgrid"/"retained", t["offgrid_files"]["retained"], k) for k in direct}
    used = {k: x for k, x in direct.items() if k.startswith("used_")}
    _adaptive(t)
    record = dict(step=1, mode_files=_write_files(root/"cell"/"centres", direct),
                  metrics=t["metrics"], channels=t["channels"], window=t["window"])
    t["cell_files"] = [record]
    # Синтетический пример для одиночных частот ранее хранил в
    # power_error нуль. Журнал центра требует реального вычитания.
    retained_record = t["offgrid_controls"]["retained"]
    for entry in (record, retained_record):
        for row in entry["channels"].values():
            row["pairs"]["power_error"] = row["power"]-row["pairs"]["power"]
    powers = {k: v["power"] for k, v in record["channels"].items()}
    error = max(abs(v["pairs"]["power_error"]) for v in record["channels"].values())
    t["checks"][-1]["cell"] = dict(rows=[dict(phase=0., dyson=record["metrics"]["dyson"],
        profile=direct["profile"], current=direct["current"], powers=powers, pair_error=error,
        balance=dict(fresh=record["metrics"]["fresh"]))])
    inherited = dict(t)
    held = _step(inherited, used, old)
    result = _step(t, used, new)
    t["offgrid_files"]["held"] = _write_files(root/"offgrid"/"held", held)
    t["offgrid_controls"]["held"] = {k: inherited[k] for k in ("metrics", "channels", "window")}
    t["mode_files"] = _write_files(root, result)

    for name, left, right, x, y in (
            ("within", direct, result, record, t),
            ("within_inherited", retained, held, retained_record, inherited),
            ("exchange_integrated", held, result, inherited, t)):
        a, b = x["metrics"], y["metrics"]
        gap = _gap(t, left, right, b["fresh"]-a["fresh"])
        gap["number"] = b["I"]-a["I"]
        t["offgrid"][name] = gap
    # Число подцентров влияет на размер held, число шагов на него не влияет.
    plan, env = t["plan"], t["environment"]
    plan["joint_la"] = dict(version=1, extra_bytes=12*plan["matrix"]+2**20)
    added_cell = plan["cell"]["extra_bytes"]+3*(3*16384+3*(16384+768))
    plan["required_bytes"] += added_cell
    env["required_memory_bytes"] += added_cell+plan["joint_la"]["extra_bytes"]
    env["required_disk_bytes"] += 7*plan["matrix"]+320*s+96+65536+2**20
    env["available_disk_bytes"] = env["required_disk_bytes"]
    return root, tomllib.loads(_toml(t).decode())


def _check(root, t, **kwargs):
    return offgrid_replay(root, t, _arrays(root, t), _arrays, kernels=read_kernels(root, t), **kwargs)


@pytest.fixture(scope="module")
def original(tmp_path_factory):
    return _joint(tmp_path_factory.mktemp("joint"), dense=True)


def test_direct_exchange_and_integrated_exchange_differ(original):
    root, t = original
    report = _check(root, t, parent=True)
    la = report["la_sampling"]
    assert report["checked_arrays"] == 72 and not report["coverage_verified"]
    assert report["within_reference"] == "cell/centres"
    assert la["exchange_integrated_W_cm2"] != pytest.approx(la["exchange_actual_W_cm2"])
    assert la["exchange_actual_W_cm2"] != pytest.approx(la["exchange_W_cm2"])
    assert set(report["power_of_means_change_W_cm2"]) == t["offgrid"].keys()-{"dispersion"}
    for kind in ("exchange", "exchange_actual", "exchange_integrated"):
        assert report[kind]["used_n"] == report[kind]["used_p"] == report[kind]["G"] == 0.
        assert report[kind]["fresh_n"] > 0. and report[kind]["fresh_p"] > 0.
        signed = la[kind+"_W_cm2"]
        assert signed == pytest.approx(la["pair_"+kind+"_W_cm2"], abs=1.e-9)
        assert abs(signed) == pytest.approx(report[kind]["power"], abs=1.e-9)
    for k in ("centres", "transfer", "rebuilt", "direct", "held", "retained", "result"):
        assert max(report[k+"_replay"]["fresh_relative"].values()) < 1.e-10
    for k in ("G", "L", "P", "profile", "current", "potential", "number"):
        assert report["within"][k] == report["within_inherited"][k]
    assert report["within"]["L"] > 0.
    for role in ("within", "within_inherited"):
        for key in ("fresh_n", "fresh_p"):
            assert report[role][key] == pytest.approx(t["offgrid"][role][key], abs=1.e-10)
    assert abs(la["path_error_integrated_W_cm2"]) < 1.e-9
    json.dumps(report, allow_nan=False)


@pytest.mark.parametrize("s,shift,model", [(3, 0, "M5"), (5, -1, "M6"), (3, 1, "M7"), (5, 0, "M8")])
def test_both_acoustic_kernels_on_every_signed_anchor(tmp_path, s, shift, model):
    root, t = _joint(tmp_path, s=s, shift=shift, model=model)
    report = _check(root, t)
    la = report["la_sampling"]
    assert la["pairs"]["support_verified"] and la["pairs"]["projection_verified"]
    assert report["transfer"] == ("copy" if shift else "thermal")
    assert report["partners"]["acoustic"] == list(range(s+1))
    assert report["partners"]["LO"] == [s]
    assert report["exchange_integrated"]["power"] > 0.
    assert report["within"]["L"] == 0.


def test_offgrid_last_of_eight_charges_only_one_held_record(original):
    root, template = original
    t = deepcopy(template)
    # Предыдущие записи обрабатывает отдельный путь _saved_free.
    # Здесь достаточно индексов, чтобы выявить выбор неверной опоры.
    t["request"].update(free=8, save_free=True)
    t["iteration"]["free"] = 8
    t["free_files"] = [{} for _ in range(7)]
    t["cell_files"] = [dict(step=i) for i in range(1, 8)]+[dict(t["cell_files"][0], step=8)]
    t["checks"] = [{} for _ in range(7)]+t["checks"]
    plan, env = t["plan"], t["environment"]
    record = 7*plan["matrix"]+64*plan["ne"]+96+65536
    logs = 7*(3*16384+3*(16384+768))
    plan["required_bytes"] += 3*logs
    env["required_memory_bytes"] += 3*logs
    env["required_disk_bytes"] += 7*(2*record+2*plan["matrix"]+32768+384)+2*logs
    env["available_disk_bytes"] = env["required_disk_bytes"]
    assert _check(root, t, parent=True)["checked_arrays"] == 72
    env["required_disk_bytes"] += 7*record
    env["available_disk_bytes"] = env["required_disk_bytes"]
    with pytest.raises(ValueError, match="budget"):
        _check(root, t, parent=True)


def test_shared_green_checked_only_on_correct_measure(original, monkeypatch):
    root, t = original
    parent = _check(root, t, parent=True)
    centre = parent["direct_replay"]
    # Здесь имитируем уже выполненную сверку обеих мер verify_cells.
    cells = dict(step=1, status="checked", centre_I=centre["I"], centre_power_W_cm2=centre["power"],
                 centre_la_power_W_cm2=centre["la_power_W_cm2"],
                 centre_la_pair_power_W_cm2=centre["la_pair_power_W_cm2"],
                 centre_fresh_relative=centre["fresh_relative"], centre_samples=dict(status="checked"),
                 samples=dict(status="checked", quadrature="adaptive"))
    calls = []

    def probe(point, data):
        assert point["operator"]["quadrature"] == "centres"
        calls.append(point["mode_files"]["G"]["sha256"])
        return dict(status="checked")

    monkeypatch.setattr("qcl_negf_results.modular_green.verify_green", probe)
    final = scatter(t, _arrays(root, t), read_kernels(root, t))
    replay = _check(root, t, green=True, cells=cells, final_scatter=final,
                    measured_power=parent["result_replay"]["power"])
    assert sorted(calls) == sorted(t["offgrid_files"][k]["G"]["sha256"] for k in ("centres", "transfer"))
    assert replay["held_replay"]["green_reference"] == "cell_replay.samples"
    assert replay["retained_replay"]["green_reference"] == "cell_replay.centre_samples"
    assert replay["la_sampling"] == parent["la_sampling"]
    cells["samples"]["quadrature"] = "centres"
    with pytest.raises(ValueError, match="requires cell Green"):
        _check(root, t, green=True, cells=cells, final_scatter=final, measured_power=parent["result_replay"]["power"])


@pytest.mark.parametrize("part", [
    "held", "within_inherited", "exchange_integrated", "exchange_actual", "sources", "within",
    "version", "memory", "disk", "current", "current_down", "sign", "old_pair", "held_G", "held_n", "held_p", "held_power"])
def test_joint_anchor_substitution_is_rejected(original, tmp_path, part):
    root, old = original
    t = deepcopy(old)
    info = t["offgrid"]
    if part == "held":
        t["offgrid_controls"].pop("held")
    elif part in ("within_inherited", "exchange_integrated"):
        info.pop(part)
    elif part == "exchange_actual":
        info[part] = deepcopy(info["exchange_integrated"])
    elif part in ("sources", "within"):
        info[part] = deepcopy(info[part+"_inherited"])
    elif part == "version":
        t["plan"]["joint_la"]["version"] = True
    elif part in ("disk", "memory"):
        t["environment"]["required_"+part+"_bytes"] -= 1
    elif part in ("current", "current_down"):
        # При токе порядка 1400 прибавление 1e-13 округляется к исходному значению.
        x = info["within_inherited"]["current"]
        y = math.nextafter(x, math.inf if part == "current" else -math.inf)
        assert x == info["within"]["current"] and y != x and y > 0.
        info["within_inherited"]["current"] = y
        with pytest.raises(ValueError, match="within common observables"):
            _check(root, t, parent=True)
        return
    elif part == "sign":
        info["within_inherited"]["number"] *= -1.
        info["within"]["number"] *= -1.
    elif part == "old_pair":
        t["inherited_kernels"]["acoustic"] = t["kernel_witness"]["acoustic"]
    elif part == "held_power":
        t["offgrid_controls"]["held"]["metrics"]["fresh"] += .001
    else:
        root = shutil.copytree(root, tmp_path/"copy")
        key = {"held_G": "G", "held_n": "fresh_n", "held_p": "fresh_p"}[part]
        if key == "G":
            x = _get(root/"cell"/"centres", t["cell_files"][-1]["mode_files"], key)
        else:
            x = _get(root, t["mode_files"], key)
        t["offgrid_files"]["held"][key] = _raw(root/"offgrid"/"held"/(key+".bin"), x)
    with pytest.raises(ValueError):
        _check(root, t, parent=True)
