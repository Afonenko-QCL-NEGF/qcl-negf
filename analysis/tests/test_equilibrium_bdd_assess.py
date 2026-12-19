"""Вход Analysis по каталогам. Трёхуровневая проверяемая модель из публичного экспорта."""
import json
import shutil
import sys
import tomllib

import pytest
import test_equilibrium_bdd_export as sample

from qcl_negf_results import cli, equilibrium, equilibrium_bdd_field

exported = sample.exported


def _cli(monkeypatch, capsys, *args):
    monkeypatch.setattr(sys, "argv", ["qcl-negf-results", *map(str, args)])
    cli.main()
    return json.loads(capsys.readouterr().out)


def _error(monkeypatch, capsys, *args):
    with pytest.raises(SystemExit) as exc:
        _cli(monkeypatch, capsys, "assess-bdd", *args)
    out = capsys.readouterr()
    assert exc.value.code == 2 and not out.out
    return out.err


def _program(source, root, version):
    shutil.copytree(source, root)
    t = sample._read(root)
    t["toolchain"] = dict(julia_version=version, julia_threads=1)
    (root/"summary.toml").write_bytes(sample._toml(t))
    return root


def test_assess_matches_manual_path_and_reads_each_distinct_result_once(exported, tmp_path, monkeypatch, capsys):
    a = _program(exported, tmp_path/"original", "1.13.4")
    b = tmp_path/"restart"
    sample._resume(a, b)
    c = _program(exported, tmp_path/"different", "1.13.5")
    card = a/"input.toml"
    observed, replayed = [], []
    verify, replay = equilibrium.verify_equilibrium, equilibrium_bdd_field.field_replay

    def trace_verify(path, root, *, restart=None):
        value = verify(path, root, restart=restart)
        observed.append((root, restart, value))
        return value

    def trace_replay(*args):
        replayed.append(args[0]["input_sha256"])
        return replay(*args)

    monkeypatch.setattr(equilibrium, "verify_equilibrium", trace_verify)
    monkeypatch.setattr(equilibrium_bdd_field, "field_replay", trace_replay)
    before = set(tmp_path.rglob("*"))
    answer = _cli(monkeypatch, capsys, "assess-bdd", card, a, "--restart", b,
                  "--control", c/"input.toml", c, "--control", card, a)
    assert before == set(tmp_path.rglob("*"))
    assert [(root, origin) for root, origin, _ in observed] == [(a, None), (b, a), (c, None)]
    assert len(replayed) == 3
    assert answer["readings"][-1]["reused_from"] == 0
    assert answer["physical_decision"]["verdict"] == "rejected"
    assert "restart" not in answer["physical_decision"]["missing"]
    # Прежний сериализованный путь на тех же независимых чтениях.
    paths = []
    for i, (_, _, reading) in enumerate(observed):
        path = tmp_path/f"verify-{i}.json"
        path.write_text(json.dumps(reading, allow_nan=False))
        paths.append(path)
    manual = _cli(monkeypatch, capsys, "compare-bdd", *paths, paths[0])
    assert answer["comparison"] == manual
    assert answer["physical_decision"] == manual["physical_decision"]
    assert [v["kind"] for v in manual["pairs"]] == ["restart", "incomparable", "duplicate"]
    assert "identity:software" in manual["pairs"][1]["reasons"]
    assert len(replayed) == 3


def test_assess_unavailable_control_does_not_override_primary(exported, tmp_path, monkeypatch, capsys):
    a = _program(exported, tmp_path/"original", "1.13.4")
    # Старый корректный отчёт без toolchain не доказывает тождество среды.
    value = _cli(monkeypatch, capsys, "assess-bdd", a/"input.toml", a,
                 "--control", exported/"input.toml", exported)
    assert value["comparison"] is None
    assert value["readings"][1]["unavailable"] == "comparison_record"
    assert value["physical_decision"]["verdict"] == "rejected"
    assert "restart" in value["physical_decision"]["missing"]


def test_assess_budget_is_unknown_and_same_as_single_reading(exported, tmp_path, monkeypatch, capsys):
    # Модель останавливается после четырёх свободных шагов, без требуемых восьми.
    root = _program(exported, tmp_path/"short", "1.13.4")
    t, card = sample._read(root), root/"input.toml"
    t["discrete_stationary"] = False
    f = t["matsubara"]["continuation"]
    data = sample._toml(tomllib.loads(card.read_text()) | {"field_steps": 6})
    card.write_bytes(data)
    t["configuration"]["field_steps"] = 6
    t["input_sha256"] = sample._sha(data)
    f.update(status="budget", history=f["history"][:6], free_count=4)
    for key in ("memory", "disk"):
        t["environment"]["field_storage"][key] -= 2*8192*4
    f["checkpoint_sha256"] = sample._seal(root, t)
    (root/"summary.toml").write_bytes(sample._toml(t))
    value = _cli(monkeypatch, capsys, "assess-bdd", card, root)
    assert value["physical_decision"]["verdict"] == "unknown"
    assert value["comparison"] is None
    manual = _cli(monkeypatch, capsys, "verify-equilibrium", card, root)
    assert value["physical_decision"] == manual["physical_decision"]


def test_missing_or_conflicting_input_stops_before_replay(exported, tmp_path, monkeypatch, capsys):
    def unexpected(*args, **kwargs):
        pytest.fail("unexpected matrix replay")

    monkeypatch.setattr(equilibrium, "verify_equilibrium", unexpected)
    card = exported/"input.toml"
    missing = tmp_path/"absent"
    for extra in (("--restart", missing), ("--control", card, missing), ("--control", missing, tmp_path)):
        assert "missing file" in _error(monkeypatch, capsys, card, exported, *extra)
    assert "conflicting" in _error(monkeypatch, capsys, card, exported, "--restart", exported)
    assert not missing.exists()


def test_refuse_wrong_origin_and_damaged_binary(exported, tmp_path, monkeypatch, capsys):
    source = _program(exported, tmp_path/"source", "1.13.4")
    other = _program(exported, tmp_path/"other", "1.13.5")
    replay = tmp_path/"restart"
    sample._resume(other, replay)
    card = source/"input.toml"
    assert "SHA-256" in _error(monkeypatch, capsys, card, source, "--restart", replay)
    (source/"bdd_used_U.bin").write_bytes(b"broken")
    assert "bdd_used_U" in _error(monkeypatch, capsys, card, source)


def test_opposite_field_cannot_count_as_refinement(exported, tmp_path, monkeypatch, capsys):
    a = _program(exported, tmp_path/"positive", "1.13.4")
    b = tmp_path/"negative"
    b.mkdir()
    args = sample._model_bdd(b)
    t, cfg, _, files, *_ = args
    card = b/"input.toml"
    data = sample._toml(tomllib.loads(card.read_text()) | {"field_stride": -1})
    card.write_bytes(data)
    cfg["field_stride"] = -1
    t.update(input_sha256=sample._sha(data), toolchain=sample._read(a)["toolchain"])
    f = t["matsubara"]["continuation"]
    for key in ("shift", "stride", "voltage", "voltage_mV"):
        f[key] *= -1
    sample._state(*args)
    sample._publish(b, t, files)
    out = _cli(monkeypatch, capsys, "assess-bdd", a/"input.toml", a, "--control", card, b)
    assert out["comparison"]["kind"] == "incomparable"
    assert "voltage" in out["comparison"]["reasons"]
    assert out["physical_decision"]["observed_refinements"] == []
