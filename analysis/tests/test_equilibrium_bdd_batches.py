"""Проверка резервов и подмен в отчёте повтора на двух потоках."""
import pytest

from qcl_negf_results import equilibrium_bdd_batches as batches


def test_replay_budget():
    plan = {"dimensions": {"rank": 7, "rings": 4}, "environment": {"julia_threads": 2},
            "bdd_layout": {"settings": {"working_nodes": {"applied": 776}}},
            "zero": {"stages": {"free": {"memory_bytes": 2982628160,
                                          "storage": {"single_matrix": 4867072, "kernels": 2013826320}}}}}
    axes = {"r": 7, "n": 1552, "nk": 4, "batch": 8, "block": 2, "workers": 2,
            "memory_bytes": 1322402416, "disk_bytes": 59453440}
    env = {"required_memory_bytes": axes["memory_bytes"], "required_disk_bytes": axes["disk_bytes"],
           "available_disk_bytes": axes["disk_bytes"], "additional_safe_bytes": axes["memory_bytes"],
           "julia_threads": 2}
    batches._resources(plan, axes, env)
    scratch = 40*7**2*1552*4*8
    disk = axes["disk_bytes"]+scratch
    expected = axes | {"disk_bytes": disk, "scratch_bytes": scratch}
    reserved = env | {"available_disk_bytes": disk, "required_disk_bytes": disk}
    batches._resources(plan, expected, reserved)
    with pytest.raises(ValueError):
        batches._resources(plan, expected | {"scratch_bytes": scratch-1}, reserved)
    with pytest.raises(ValueError):
        batches._resources(plan, expected, env)
    for key in ("r", "nk", "n", "memory_bytes", "disk_bytes", "batch", "workers", "block"):
        with pytest.raises(ValueError):
            batches._resources(plan, axes | {key: axes[key]+1}, env)
    for key, value in env.items():
        with pytest.raises(ValueError):
            batches._resources(plan, axes, env | {key: value-1})


def test_replay_generations(tmp_path, monkeypatch):
    (tmp_path/"free").mkdir()
    values = {f"x{i}": f"{i:064x}" for i in range(12)}
    plan = {"zero": {"stages": {"free": {}}}}
    index = {"summaries": {"fine": "a"*64, "free": "b"*64}}
    source = {"mode_files": {k: {"sha256": v} for k, v in values.items()}}
    monkeypatch.setattr(batches, "_document", lambda *_: (source, "b"*64))
    monkeypatch.setattr(batches, "_stage", lambda *_: None)
    row = {"seconds": 1.0, "sha256": values, "summary_sha256": "b"*64, "previous_sha256": "a"*64}
    batches._generation(tmp_path, "free", plan, index, row)
    for update in ({"sha256": values | {"x1": values["x2"]}}, {"seconds": float("nan")},
                   {"summary_sha256": "c"*64}, {"previous_sha256": "b"*64}):
        with pytest.raises(ValueError):
            batches._generation(tmp_path, "free", plan, index, row | update)
