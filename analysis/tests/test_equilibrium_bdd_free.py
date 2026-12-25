"""Матрицы каждого свободного шага, непрерывность и повтор с другой нумерацией."""
from copy import deepcopy

import numpy as np
import pytest
import test_equilibrium_bdd_export as sample
from test_equilibrium_bdd_assess import _cli, _program
from test_equilibrium_bdd_batch import _write
from test_equilibrium_bdd_evidence import _analytic_tail, _free

from qcl_negf_results.equilibrium_bdd_free import _compare_files, _green, _index, _link, _pair_files, free_pair
from qcl_negf_results.equilibrium_bdd_measurement import _state
from qcl_negf_results.equilibrium_bdd_batch import review_bdd
from qcl_negf_results.equilibrium_bdd_decision import first_free_failure, free_metrics

exported = sample.exported


def _tiny_export(root, version):
    root.mkdir()
    folder = root.with_name(root.name+"_free")
    folder.mkdir()
    steps = [2, 3]
    history = [dict(step=i, mode="free") for i in steps]
    t = dict(input_sha256="a"*64, mode_endian="little", mode_files={},
             matsubara=dict(continuation=dict(history=history)))
    sink = dict(mode_files={})
    for key in "rnphU":
        def value(step):
            return np.array([float(step)]) if key == "U" else np.full((1, 1, 2, 1), step, complex)
        sample._save(root, t, "bdd_used_"+key, value(3))
        sample._save(root, t, "bdd_fresh_"+key, value(4))
        sample._save(folder, sink, "bdd_free_2_"+key, value(2))
        if version >= 2:
            sample._save(folder, sink, "bdd_free_2_fresh_"+key, value(3))
    if version >= 2:
        for step in steps:
            for key in "GYLP":
                prefix = "green_" if version == 3 else ""
                name = f"bdd_free_{step}_{prefix}{key}"
                if key == "P" and (folder/(name+".bin")).exists():
                    pytest.skip("legacy v2 needs a case-sensitive filesystem")
                sample._save(folder, sink, name, np.full((1, 1, 2, 1), 10+step, complex))
    raw = sample._toml(t)
    (root/"summary.toml").write_bytes(raw)
    index = dict(schema=f"qcl-bdd-free/v{version}", steps=steps, files=sink["mode_files"],
                 summary_sha256=sample._sha(raw), input_sha256=t["input_sha256"])
    data = sample._toml(index)
    (folder/"index.toml").write_bytes(data)
    chain = dict(schema=index["schema"], rows=[dict(step=i) for i in steps],
                 summary_sha256=index["summary_sha256"], index_sha256=sample._sha(data))
    return folder, t, index, chain


@pytest.mark.parametrize("version", [1, 2, 3])
def test_casefold_and_free_input(tmp_path, version):
    root = tmp_path/"primary"
    folder, t, index, chain = _tiny_export(root, version)
    names = set(index["files"])
    assert len(names) == (5 if version == 1 else 18)
    assert len({k.casefold() for k in names}) == len(names)-(version == 2)
    for step in index["steps"]:
        state = _state(root, t, chain["summary_sha256"], dict(state="free", step=step))
        assert all(np.all(state[k] == step) for k in "rnphU")
    if version >= 2:
        info, digest = _index(folder, t, chain["summary_sha256"], index["steps"])
        assert digest == chain["index_sha256"]
        _link(2, 3, t, info)
        for step, files in _pair_files(root, folder, chain):
            assert len(files) == 14 and files["P"][2] != files["used_p"][2]
            expected = {key: np.full((1, 2, 1, 1), 10+step, complex) for key in "GYLP"}
            assert all(e["error"] == 0. for e in _green(folder, info, step, expected).values())
        name = "bdd_free_2_green_P" if version == 3 else "bdd_free_2_P"
        path = folder/(name+".bin")
        # Утраченный P не заменять сохранившейся инжекцией p.
        path.write_bytes((folder/"bdd_free_2_p.bin").read_bytes())
        with pytest.raises(ValueError, match=name+" SHA-256"):
            _green(folder, info, 2, {k: np.full((1, 2, 1, 1), 12, complex) for k in "GYLP"})
        path.unlink()
        with pytest.raises(ValueError, match="missing "+name):
            _index(folder, t, chain["summary_sha256"], index["steps"])


@pytest.mark.parametrize("versions", [(2, 2), (2, 3), (3, 3)])
def test_equivalent_free_storage(tmp_path, versions):
    a, b = tmp_path/"primary", tmp_path/"replay"
    x, _, _, left = _tiny_export(a, versions[0])
    y, _, _, right = _tiny_export(b, versions[1])
    readings = [dict(role="original", free_chain=left), dict(role="restart", free_chain=right)]
    pair = free_pair(a, b, x, y, readings)
    assert pair["files_per_step"] == 14 and all(not row["different_bytes"] for row in pair["rows"])
    right["schema"] = "qcl-bdd-free/v2" if versions[1] == 3 else "qcl-bdd-free/v3"
    with pytest.raises(ValueError, match="changed index"):
        free_pair(a, b, x, y, readings)


def _v2(source, folder, tail):
    index = _free(source, folder, tail)
    index.update(schema="qcl-bdd-free/v2")
    t = sample._read(source)
    cfg = t["configuration"]
    measure = sample.eq._measure(cfg, t["passport"])
    files = {k: sample.eq._read_modes(source, t, k, v["shape"], real=v["element"] == "Float64")
             for k, v in t["mode_files"].items()}
    pad = t["matsubara"]["continuation"]["rule"]["pad"]
    states = tail+[{k: files["bdd_used_"+k] for k in "rnphU"}]
    for i, step in enumerate(index["steps"]):
        fresh = states[i+1] if i+1 < len(states) else {k: files["bdd_fresh_"+k] for k in "rnphU"}
        green, _ = sample.field_chain(t, cfg, measure, files, lower=files["bdd_lower"], used=states[i], fresh=fresh)
        sink = dict(mode_files=index["files"])
        if step != index["steps"][-1]:
            for key, v in fresh.items():
                sample._save(folder, sink, f"bdd_free_{step}_fresh_{key}", v)
        for key in "GYLP":
            sample._save(folder, sink, f"bdd_free_{step}_{key}", green[key][:, pad:-pad].transpose(2, 3, 1, 0))
    (folder/"index.toml").write_bytes(sample._toml(index))
    return index


def test_free_v2(exported, tmp_path, monkeypatch, capsys):
    source = _program(exported, tmp_path/"source", "1.13.4")
    replay = tmp_path/"replay"
    tail = _analytic_tail(source)
    sample._resume(source, replay)
    folder, other = tmp_path/"primary_free", tmp_path/"replay_free"
    index, restart = _v2(source, folder, tail), _v2(replay, other, tail)
    args = ("assess-bdd", source/"input.toml", source, "--free", folder)
    result = _cli(monkeypatch, capsys, *args, "--restart", replay, "--restart-free", other)
    pair = result["free_pair"]
    assert pair["status"] == "compared" and pair["files_per_step"] == 14
    assert len(pair["rows"]) == 8 and pair["extra_restart_steps"] == 0
    assert pair["rows"][0] == dict(original=3, restart=2, different_bytes={})
    assert result["physical_decision"]["verdict"] == "rejected"
    audited = review_bdd([_write(tmp_path/"report", result)])
    assert audited["attempts"][0]["evidence"]["matrix_replay"]["primary"]["checked_links"] == 7
    for reading in result["readings"]:
        chain = reading["free_chain"]
        assert chain["schema"] == "qcl-bdd-free/v2" and chain["checked_links"] == 7
        for row in chain["rows"]:
            assert set(row["green_errors"]) == set("GYLP")
            assert max(v["error"] for v in row["green_errors"].values()) == 0.
    changed = deepcopy(result["readings"][0]["free_chain"])
    changed["rows"][0]["r_green"] = .1
    changed["rows"][-1]["r_green"] = .2
    changed["first_failure"] = first_free_failure(changed)
    assert changed["first_failure"]["step"] == 3
    assert free_metrics(changed)["r_green"]["step"] == 10
    changed["first_failure"]["step"] = 10
    with pytest.raises(ValueError, match="free replay evidence"):
        free_metrics(changed)
    assert _cli(monkeypatch, capsys, *args)["free_pair"] == dict(status="incomplete", missing=["restart"])

    t = sample._read(source)
    for patch, message in ((dict(schema="qcl-bdd-free/v4"), "free schema"),
                           (dict(schema="qcl-bdd-free/v1"), "unexpected"),
                           (dict(steps=index["steps"][1:]), "free steps")):
        (folder/"index.toml").write_bytes(sample._toml(index | patch))
        with pytest.raises(ValueError, match=message):
            _index(folder, t, index["summary_sha256"], index["steps"])
    wrong = deepcopy(index)
    wrong["files"]["bdd_free_4_P"]["shape"][2] += 1
    (folder/"index.toml").write_bytes(sample._toml(wrong))
    with pytest.raises(ValueError, match="metadata bdd_free_4_P"):
        _index(folder, t, index["summary_sha256"], index["steps"])
    (folder/"index.toml").write_bytes(sample._toml(index))
    path = folder/"bdd_free_3_L.bin"
    raw = path.read_bytes()
    path.unlink()
    with pytest.raises(ValueError, match="missing bdd_free_3_L"):
        _index(folder, t, index["summary_sha256"], index["steps"])
    path.write_bytes(raw)

    for name, message in (("bdd_free_3_fresh_p", "link 3 -> 4 p"), ("bdd_free_9_fresh_U", "link 9 -> 10 U"),
                          ("bdd_free_3_G", "bdd_free_3_G ring=0 energy=1"),
                          ("bdd_free_10_Y", "bdd_free_10_Y ring=0 energy=1")):
        path = folder/(name+".bin")
        raw = path.read_bytes()
        data = np.frombuffer(raw, dtype=float if name.endswith("_U") else complex).copy()
        data[0 if name.endswith("_U") else 9] += .5
        edited = deepcopy(index)
        edited["files"][name]["sha256"] = sample._sha(data.tobytes())
        path.write_bytes(data.tobytes())
        (folder/"index.toml").write_bytes(sample._toml(edited))
        with pytest.raises(ValueError, match=message):
            sample._verify(source, free=folder)
        if name == "bdd_free_3_G":
            def entry(root, item, i):
                return root, dict(mode_endian=t["mode_endian"], mode_files=item["files"]), f"bdd_free_{i}_G"
            with pytest.raises(ValueError, match="pair G ring=0 energy=1"):
                _compare_files(entry(folder, edited, 3), entry(other, restart, 2), "pair G")
        path.write_bytes(raw)
