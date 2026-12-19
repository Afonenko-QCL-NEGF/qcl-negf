"""Повреждение свободного участка с пересчитанными SHA и проверка сохранённой пары."""
from copy import deepcopy
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import tomllib

import numpy as np
import pytest
import test_equilibrium_bdd_export as sample
from test_equilibrium_bdd_assess import _program
from test_equilibrium_bdd_batch import _write
from test_equilibrium_bdd_evidence import _analytic_tail
from test_equilibrium_bdd_free import _v2

from qcl_negf_results.equilibrium_bdd_assess import assess_bdd
from qcl_negf_results.equilibrium_bdd_batch import review_bdd
from qcl_negf_results.equilibrium_bdd_free import verify_free_pair
from qcl_negf_results.equilibrium_bdd_record import _hash
from qcl_negf_results.equilibrium_bdd_sensitivity import compare_verified_bdd

exported = sample.exported


@pytest.fixture(scope="module")
def trajectory(exported, tmp_path_factory):
    root = tmp_path_factory.mktemp("free_trajectory")
    source = _program(exported, root/"primary", "1.13.4")
    replay = root/"replay"
    tail = _analytic_tail(source)
    sample._resume(source, replay)
    for path in (source, replay):
        _v2(path, root/(path.name+"_free"), tail)
    return root


@pytest.mark.parametrize("role,names,reason", [
    ("primary", ["bdd_free_3_n"], "free step 2: .*fresh matrices n ring=0"),
    ("primary", ["bdd_free_4_r"], "link 3 -> 4 r"),
    ("primary", ["bdd_free_3_fresh_p", "bdd_free_4_p"], "free step 3: .*fresh matrices p ring=0"),
    ("primary", ["bdd_free_3_fresh_n", "bdd_free_4_n"], "kinetic tails n ring=0 energy=0 error=1"),
    ("primary", ["bdd_free_3_fresh_U", "bdd_free_4_U"], "free step 3: .*fresh U"),
    ("primary", ["bdd_free_9_fresh_r", "bdd_used_r"], "free step 9: .*fresh matrices r ring=0"),
    ("primary", ["bdd_fresh_h"], "free step 10: .*fresh matrices h ring=0"),
    ("replay", ["bdd_free_2_p"], "free step 1: .*fresh matrices p ring=0"),
    ("replay", ["bdd_free_2_fresh_r", "bdd_free_3_r"], "free step 2: .*fresh matrices r ring=0"),
    ("replay", ["bdd_prepared_h"], "restart checkpoint"),
    ("replay", ["bdd_used_p"], "link 8 -> 9 p"),
    ("replay", ["bdd_fresh_U"], "free step 9: .*fresh U"),
    ("replay", ["shift"], "BDD contour reference"),
    ("replay", ["gap"], "BDD free steps"),
])
def test_rehashed_state(trajectory, tmp_path, role, names, reason):
    # Берём отдельную копию только изменяемой стороны. Восстановление
    # проверяется относительно нетронутой исходной контрольной точки.
    with TemporaryDirectory(dir=tmp_path) as path:
        root = shutil.copytree(trajectory/role, Path(path)/role)
        folder = shutil.copytree(trajectory/(role+"_free"), Path(path)/"free")
        t = sample._read(root)
        index = tomllib.loads((folder/"index.toml").read_text())
        f = t["matsubara"]["continuation"]
        for name in names:
            if name == "shift":
                f["shift"] *= -1
                continue
            if name == "gap":
                del index["steps"][3]
                continue
            directory, files = ((folder, index["files"]) if name.startswith("bdd_free_")
                                else (root, t["mode_files"]))
            data = directory/(name+".bin")
            entry = files[name]
            dtype = float if name.endswith("_U") else complex
            x = np.fromfile(data, dtype=dtype).reshape(entry["shape"], order="F")
            if x.ndim == 1:
                x[0] += .01
            elif names[0] == "bdd_free_3_fresh_n":
                assert not x[:, :, 0, 0].any()
                x[0, 0, 0, 0] = 1e-180
            elif names[0] == "bdd_free_2_fresh_r":
                x = np.roll(x, 1, axis=2)
            else:
                x[0, 0, x.shape[2]//2, 0] += .01
            raw = x.tobytes(order="F")
            data.write_bytes(raw)
            entry["sha256"] = sample._sha(raw)
            if name.startswith("bdd_prepared_"):
                f["checkpoint_sha256"] = sample._seal(root, t)
        summary = sample._toml(t)
        (root/"summary.toml").write_bytes(summary)
        index["summary_sha256"] = sample._sha(summary)
        (folder/"index.toml").write_bytes(sample._toml(index))
        origin = trajectory/"primary" if role == "replay" else None
        with pytest.raises(ValueError, match=reason):
            sample._verify(root, free=folder, restart=origin)


@pytest.fixture(scope="module")
def report(trajectory):
    source = trajectory/"primary"
    return assess_bdd(source/"input.toml", source, restart=trajectory/"replay",
                      free=trajectory/"primary_free", restart_free=trajectory/"replay_free")


@pytest.mark.parametrize("mutation,reason", [
    ("no_pair", "pair coverage"), ("gap", "pair coverage"), ("extra", "pair coverage"),
    ("number", "pair primary"), ("delta", "pair primary"), ("name", "pair primary"),
    ("missing", "step counts"), ("offset", "restart offset"), ("schema", "missing schema"),
    ("voltage", "axes step"), ("axes", "axes step"), ("fresh_error", "fresh_error step"),
    ("rate_error", "rate_error step"), ("green", "Green error"), ("all_voltages", "summary axes"),
])
def test_review_checks_pair_and_every_step(report, trajectory, tmp_path, mutation, reason):
    bad = deepcopy(report)
    pair = bad["free_pair"]
    reading = bad["readings"][1]
    chain = reading["free_chain"]
    row = chain["rows"][2]
    if mutation == "no_pair":
        del bad["free_pair"]
    elif mutation == "gap":
        pair["rows"].pop(2)
    elif mutation == "extra":
        pair["extra_restart_steps"] = 1
    elif mutation == "number":
        pair["rows"][3]["restart"] += 1
    elif mutation == "delta":
        pair["rows"][3]["different_bytes"]["used_r"] = 1.
    elif mutation == "name":
        pair["rows"][3]["different_bytes"]["used_G"] = 0.
    elif mutation == "missing":
        chain["rows"].pop()
        chain["checked_links"] -= 1
    elif mutation == "offset":
        for step in chain["rows"]:
            step["step"] += 1
        chain["first_failure"]["step"] += 1
    elif mutation == "schema":
        del chain["schema"]
    elif mutation == "voltage":
        row["voltage_mV"] *= -1
    elif mutation == "axes":
        row["checked_blocks"] *= 2
    elif mutation in ("fresh_error", "rate_error"):
        row[mutation]["n"] = 1.
    elif mutation == "green":
        row["green_errors"]["P"]["error"] = True
    else:
        for record in bad["readings"]:
            for step in record["free_chain"]["rows"]:
                step["voltage_mV"] *= -1
            record["free_chain_sha256"] = _hash(record["free_chain"])
    reading["free_chain_sha256"] = _hash(chain)
    paths = [_write(tmp_path/"report", bad)]
    if mutation == "all_voltages":
        paths.append(trajectory/"primary"/"summary.toml")
    with pytest.raises(ValueError, match=reason):
        review_bdd(paths)


def test_free_pair_limits(report, trajectory, tmp_path):
    sources = [trajectory/role/"summary.toml" for role in ("primary", "replay")]
    result = review_bdd([_write(tmp_path/"report", report), *sources])
    assert result["accepted"] == 0 and result["counts"]["numerical_pairs"] == 1
    # Если исходный ход упёрся в бюджет, после загрузки допустим
    # дополнительный шаг. Нумерацию сверяют только на общем участке.
    partial = deepcopy(report)
    a = partial["readings"][0]
    a.update(status="budget", free_count=7, numerical_free_count=7)
    a["free_chain"]["rows"].pop()
    a["free_chain"]["checked_links"] -= 1
    a["free_chain_sha256"] = _hash(a["free_chain"])
    partial["free_pair"]["rows"].pop()
    partial["free_pair"]["extra_restart_steps"] = 1
    verify_free_pair(partial, {})
    # Отсутствие повторной выгрузки нужно обозначить явно.
    del partial["readings"][1]
    partial["free_pair"] = dict(status="incomplete", missing=["restart"])
    verify_free_pair(partial, {})
    partial["free_pair"]["missing"] = ["original"]
    with pytest.raises(ValueError, match="missing role"):
        verify_free_pair(partial, {})


def test_missing_both_trajectories(report, tmp_path):
    bad = deepcopy(report)
    del bad["free_pair"]
    for row in bad["readings"]:
        del row["free_chain"], row["free_chain_sha256"]
    with pytest.raises(ValueError, match="free missing primary sequence"):
        review_bdd([_write(tmp_path/"report", bad)])


def test_rehashed_comparison(trajectory):
    source = trajectory/"primary"
    original = sample._verify(source, free=trajectory/"primary_free")
    replay = sample._verify(trajectory/"replay", restart=source, free=trajectory/"replay_free")
    assert compare_verified_bdd([original, replay])["kind"] == "restart"
    for name in ("checkpoint", "origin", "shift", "voltage", "file", "blocks", "missing", "final"):
        changed = deepcopy(replay)
        field, record = changed["continuation"], changed["comparison_record"]
        chain = field["free_chain"]
        if name == "checkpoint":
            field["checkpoint_sha256"] = "8"*64
        elif name == "origin":
            field["restart_sha256"] = "8"*64
        elif name == "shift":
            field["shift"] *= -1
        elif name == "voltage":
            for row in chain["rows"]:
                row["voltage_mV"] *= -1
        elif name == "file":
            chain["summary_sha256"] = "9"*64
        elif name == "blocks":
            for row in chain["rows"]:
                row["checked_blocks"] *= 2
        elif name == "missing":
            chain["rows"].pop(0)
            chain["checked_links"] -= 1
            chain["first_failure"]["step"] += 1
        else:
            chain["rows"][-1]["current_A_cm2"] += 1.
        record["reading_sha256"] = _hash(field)
        del record["record_sha256"]
        record["record_sha256"] = _hash(record)
        with pytest.raises(ValueError, match="BDD free"):
            compare_verified_bdd([original, changed])
