"""Проверка общей истории. Численный контроль отдельного шага остаётся обязательным."""
from copy import deepcopy
from dataclasses import replace
import hashlib
import math
import shutil
import tomllib

import pytest

from qcl_negf_results import equilibrium_bdd_series as series


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path, data):
    path.write_text(data)
    return sha(path)


@pytest.fixture
def chain(tmp_path, monkeypatch):
    card, study, author = (tmp_path / name for name in ("in.toml", "point.yaml", "device.yaml"))
    source = tmp_path / "source"
    source.mkdir()
    digest = write(source / "summary.toml", f"""
input_sha256 = "{write(card, 'input')}"
configuration.study = "point.yaml"
passport.study_sha256 = "{write(study, 'point')}"
passport.author_inputs = [{{ name="device.yaml", sha256="{write(author, 'device')}" }}]
matsubara.continuation.diagnostic_sha256 = "{write(source / 'bdd_diagnostic.toml', 'seed')}"
mode_files.diag.sha256 = "{write(source / 'diag.bin', 'source')}"
""")
    stages = []
    for name in ("base", "free", "repeat"):
        folder = tmp_path / name
        folder.mkdir()
        primary = not stages
        parent = "" if primary else f'previous_sha256 = "{stages[0].summary_sha256}"'
        signature = write(folder / "summary.toml", f"""
{parent}
restart_sha256 = "{digest}"
causal_sha256 = "{write(folder / 'causal.toml', 'start' if primary else 'final')}"
elapsed_seconds = {len(stages)}.0
maxrss_bytes = {len(stages)}
used_mu = 0.125
transfer.correction = false
transfer.passed = true
causal.mode = "{'neutral' if primary else 'free'}"
versions.core_revision = "A"
mode_files.data.sha256 = "{write(folder / 'data.bin', 'array')}"
environment.resident_bytes = {len(stages)}
environment.memory_limit = 10
""")
        stages.append(series.CausalStage(name, folder, signature, None if primary else "base"))
    log = []
    old = {"summary_sha256": digest}

    def start(*args):
        assert args == (card, source)
        log.append("source")
        return old

    def direct(c, seed, folder, previous, *, verified_source):
        assert (c, seed) == (card, source)
        assert verified_source is old
        log.append(folder.name)
        return dict(summary_sha256=sha(folder / "summary.toml"), source_sha256=digest,
                    storage={"bytes": 24}, result={"vector": [1., 2.]})

    def header(row, src, h, *, plan):
        assert not plan and h == digest and src["input_sha256"] == sha(card)
        log.append("header")
        return {"bytes": 24}

    def prior(folder, row, src, h):
        assert sha(folder / "summary.toml") == row["previous_sha256"]
        log.append("previous")

    monkeypatch.setattr(series, "verify_equilibrium", start)
    monkeypatch.setattr(series, "_verify", direct)
    monkeypatch.setattr(series, "_header", header)
    monkeypatch.setattr(series, "_previous", prior)
    monkeypatch.setattr(series, "_arrays", lambda folder, row: log.append("arrays"))

    def run(**kwargs):
        return series.verify_causal_series(card, source, stages, source_sha256=digest,
                                           author_inputs=[author], **kwargs)

    return stages, run, log


def test_reproduction_and_direct_path(chain):
    stages, run, log = chain
    result = run()
    assert log == ["source", "base", "free", "header", "previous", "arrays"]
    assert result["repeated_from"] == {"repeat": "free"}
    assert result["diagnostic_only"] and result["physical_validation"] == "pending"
    log.clear()
    check = run(reuse_repeats=False)
    assert log == ["source", "base", "free", "repeat"]
    assert not check["repeated_from"]
    assert result["stages"] == check["stages"]
    assert result["stages"]["repeat"]["summary_sha256"] == stages[-1].summary_sha256
    result["stages"]["repeat"]["result"]["vector"].pop()
    assert result["stages"]["free"]["result"]["vector"] == [1., 2.]


@pytest.mark.parametrize("target", [
    "in.toml", "point.yaml", "device.yaml", "source/summary.toml", "source/bdd_diagnostic.toml",
    "source/diag.bin", "base/causal.toml", "base/data.bin", "base/summary.toml",
    "repeat/data.bin", "repeat/causal.toml", "repeat/summary.toml", "repeat/extra.bin",
])
def test_bad_files(chain, tmp_path, target):
    _, run, _ = chain
    path = tmp_path / target
    path.write_bytes(b"changed")
    with pytest.raises(ValueError):
        run()


@pytest.mark.parametrize("mode", ["loss", "replace", "link"])
def test_disappearing_ancestor(chain, tmp_path, mode, monkeypatch):
    _, run, _ = chain
    target = tmp_path / "base" / "data.bin"
    backup = tmp_path / "backup"
    backup.write_bytes(target.read_bytes())

    def change(*args):
        target.unlink()
        if mode == "replace":
            backup.replace(target)
        if mode == "link":
            target.symlink_to(backup)

    monkeypatch.setattr(series, "_arrays", change)
    with pytest.raises(ValueError):
        run()


def change_header(stage, key, value):
    path = stage.directory / "summary.toml"
    content = path.read_text()
    assert content.count(key) == 1
    return replace(stage, summary_sha256=write(path, content.replace(key, value)))


@pytest.mark.parametrize("case", ["missing", "unknown", "omitted", "late", "version", "seed",
                                  "signature", "file", "name", "empty", "wrong"])
def test_no_false_history(chain, case):
    stages, run, _ = chain
    base, free, repeat = stages
    if case == "missing":
        stages.pop(0)
    if case == "unknown":
        stages[-1] = replace(repeat, restart="missing")
    if case == "omitted":
        stages[-1] = replace(repeat, restart=None)
    if case == "late":
        stages.reverse()
    if case == "version":
        stages[-1] = change_header(repeat, 'revision = "A"', 'revision = "B"')
    if case == "seed":
        stages[-1] = change_header(repeat, "restart_sha256", "no_restart")
    if case == "signature":
        stages[-1] = replace(repeat, summary_sha256="0" * 64)
    if case == "file":
        stages[-1] = replace(free, name=repeat.name)
    if case == "name":
        stages[-1] = replace(repeat, name=free.name)
    if case == "empty":
        stages.clear()
    if case == "wrong":
        stages[-1] = replace(repeat, restart=free.name)
    with pytest.raises(ValueError):
        run()


def test_distinct_ancestors_and_same_signature(chain, tmp_path):
    stages, run, log = chain
    twin = tmp_path / "twin"
    shutil.copytree(stages[0].directory, twin)
    stages.insert(1, replace(stages[0], directory=twin, name="twin"))
    stages[-1] = replace(stages[-1], restart="twin")
    assert not run()["repeated_from"]
    assert log == ["source", "base", "twin", "free", "repeat"]


@pytest.mark.parametrize("key,value", [
    ("used_mu", math.nextafter(0.125, 1.)), ("used_mu", -0.0), ("elapsed_seconds", -1.0),
    ("elapsed_seconds", True), ("maxrss_bytes", 1.), ("unknown", 1), ("environment.memory_limit", 11),
    ("environment.resident_bytes", True), ("transfer.correction", 0), ("transfer.passed", 1),
    ("mode_files.data.sha256", "a" * 64),
])
def test_exact_match(chain, key, value):
    stages, _, _ = chain
    original = tomllib.loads((stages[1].directory / "summary.toml").read_text())
    if key == "used_mu" and value == 0:
        original[key] = 0.
    candidate = deepcopy(original)
    target = candidate
    *keys, field = key.split(".")
    for item in keys:
        target = target[item]
    target[field] = value
    assert not series._same_run(original, candidate)


def test_one_ulp_requires_full_check(chain):
    stages, run, log = chain
    stages[-1] = change_header(stages[-1], "0.125", str(math.nextafter(.125, 1.)))
    assert not run()["repeated_from"]
    assert log == ["source", "base", "free", "repeat"]


@pytest.mark.parametrize("old,new", [
    ("correction = false", "correction = true"), ("passed = true", "passed = false"),
    ('mode = "free"', 'mode = "neutral"'), ('mode = "free"', 'mode = "driven"'),
    ('mode = "free"', 'mode = "free"\ncausal.prepare_charge = true'),
])
def test_no_reuse_of_unchecked_or_modified_transfers(chain, old, new):
    stages, run, log = chain
    for k in (1, 2):
        stages[k] = change_header(stages[k], old, new)
    assert not run()["repeated_from"]
    assert log == ["source", "base", "free", "repeat"]
