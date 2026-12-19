"""Малые проверки независимых свидетельств и пропущенных измерений."""
from copy import deepcopy

import numpy as np
import pytest
import test_equilibrium_bdd_export as sample
from test_equilibrium_bdd_assess import _cli, _program
from test_equilibrium_bdd_batch import _write
from qcl_negf_results.equilibrium_bdd_batch import review_bdd
from qcl_negf_results.equilibrium_bdd_evidence import _refinements
from qcl_negf_results.equilibrium_bdd_history import POWER
from qcl_negf_results.equilibrium_bdd_record import _hash
from qcl_negf_results.equilibrium_bdd_refinement import _resolution

exported = sample.exported


def _analytic_tail(source):
    """В малой модели есть округлённые до нуля хвосты. Сохраняем их прямые подстановки."""
    t = sample._read(source)
    cfg = t["configuration"]
    measure = sample.eq._measure(cfg, t["passport"])
    files = {k: sample.eq._read_modes(source, t, k, v["shape"], real=v["element"] == "Float64")
             for k, v in t["mode_files"].items()}
    used = {k: files["bdd_prepared_"+k] for k in "rnphU"}
    tail = []
    for i in range(9):
        green, _ = sample.field_chain(t, cfg, measure, files, lower=files["bdd_lower"], used=used, fresh=used)
        actual = sample.field_fresh(t, cfg, measure, files, **green)
        used = {key: np.asfortranarray(actual[key].transpose(2, 3, 1, 0)) for key in "rnph"} | {"U": used["U"]}
        tail.append(used)
    for name, state in zip(("used", "fresh"), tail[-2:], strict=True):
        for key in "rnph":
            sample._save(source, t, f"bdd_{name}_{key}", state[key])
    (source/"summary.toml").write_bytes(sample._toml(t))
    return tail[:-2]


def _free(source, folder, tail):
    folder.mkdir()
    t = sample._read(source)
    steps = [r["step"] for r in t["matsubara"]["continuation"]["history"] if r["mode"] == "free"]
    files = {}
    for step, used in zip(steps[:-1], tail, strict=True):
        for key in "rnphU":
            name, original = f"bdd_free_{step}_{key}", "bdd_used_"+key
            raw = used[key].tobytes(order="F")
            files[name] = dict(t["mode_files"][original], sha256=sample._sha(raw))
            (folder/(name+".bin")).write_bytes(raw)
    index = dict(schema="qcl-bdd-free/v1", summary_sha256=sample._sha((source/"summary.toml").read_bytes()),
                 input_sha256=t["input_sha256"], steps=steps, files=files)
    (folder/"index.toml").write_bytes(sample._toml(index))
    return index


def test_free_chain(exported, tmp_path, monkeypatch, capsys):
    source = _program(exported, tmp_path/"source", "1.13.4")
    tail = _analytic_tail(source)
    sample._resume(source, tmp_path/"replay")
    primary = _free(source, tmp_path/"primary_free", tail)
    _free(tmp_path/"replay", tmp_path/"replay_free", tail)
    result = _cli(monkeypatch, capsys, "assess-bdd", source/"input.toml", source,
                  "--free", tmp_path/"primary_free", "--restart", tmp_path/"replay",
                  "--restart-free", tmp_path/"replay_free")
    assert [r["step"] for r in result["readings"][0]["free_chain"]["rows"]] == primary["steps"]
    assert "field_intermediate_matrices" not in result["physical_decision"]["missing"]
    assert "restart" not in result["physical_decision"]["missing"]
    assert "r_l" in result["physical_decision"]["metrics"]
    assert "psd" not in result["physical_decision"]["confirmed"]
    assert result["physical_decision"]["verdict"] == "rejected"
    report = review_bdd([_write(tmp_path/"report", result)])
    assert report["accepted"] == 0
    evidence = report["attempts"][0]["evidence"]
    assert evidence["checks"]["field_intermediate_matrices"]["status"] == "replayed"
    assert evidence["checks"]["spectral_matrix_per_ring"]["status"] == "node_only"
    assert len(evidence["matrix_replay"]["restart"]["spectral"]["minimum_psd"]) == 8
    # Подмена недиагональной компоненты даже с новым хешем не пройдёт.
    row = result["readings"][0]
    matrix = row["free_chain"]["rows"][2]["spectral_rings"][1]["real"]
    matrix[0][1] = matrix[1][0] = 1.
    row["free_chain_sha256"] = _hash(row["free_chain"])
    with pytest.raises(ValueError, match="spectral sum"):
        review_bdd([_write(tmp_path/"report", result)])

    folder = tmp_path/"primary_free"
    case = dict(card="source/input.toml", original="source", free="primary_free")
    batch = _write(tmp_path/"batch", dict(schema="qcl-bdd-batch/v1", cases=[case]))
    with pytest.raises(ValueError, match="read-matrices"):
        review_bdd([batch], allow_matrices=False)
    for mutation, message in ((dict(steps=primary["steps"][1:]), "free steps"),
                              (dict(input_sha256="b"*64), "free source"),
                              (dict(summary_sha256="a"*64), "free source")):
        (folder/"index.toml").write_bytes(sample._toml(primary | mutation))
        with pytest.raises(ValueError, match=message):
            review_bdd([batch])
    name = "bdd_free_3_n"
    path = folder/(name+".bin")
    raw = bytes(path.stat().st_size)
    path.write_bytes(raw)
    (folder/"index.toml").write_bytes(sample._toml(primary))
    with pytest.raises(ValueError, match="SHA-256"):
        review_bdd([batch])
    # Переписанный индекс без контрольной подстановки не должен дать положительный ответ.
    primary["files"][name]["sha256"] = sample._sha(raw)
    (folder/"index.toml").write_bytes(sample._toml(primary))
    with pytest.raises(ValueError, match="BDD replay"):
        review_bdd([batch])


def _controls(summary, card):
    edges = summary["window_E0"]
    lo, hi = edges
    values = dict(profile_N0=[[.5, 0., 0.]]*2, direct_profile_N0=[[.5, 0., 0.]]*2,
                  spectral_defect=[0., 0.], current_A_cm2=[12.]*4, **{k+"_W_cm2": 1.e-6 for k in POWER})
    errors = {k: np.zeros_like(v).tolist() for k, v in values.items()}
    rows = [dict(order=order, edges_E0=[lo, lo+fraction*(hi-lo), hi],
                 values=deepcopy(values), absolute_errors=deepcopy(errors))
            for order, fraction in ((2, .5), (4, .5), (4, .75))]
    bounds = dict(mass_relative=[1.e-5]*2, occupation_N0=[1.e-12]*2)
    return dict(schema="qcl-bdd-evidence/v1", summary_sha256=summary["summary_sha256"],
                state_sha256=summary["state_sha256"], measure=summary["measure"], input_sha256=card,
                quadratures=rows, external_poles=bounds, tail_mass_and_occupation=deepcopy(bounds))


def test_summary_and_error_evidence(exported, tmp_path, monkeypatch, capsys):
    source = _program(exported, tmp_path/"source", "1.13.4")
    result = _cli(monkeypatch, capsys, "assess-bdd", source/"input.toml", source)
    paths = [_write(tmp_path/"report", result), source/"summary.toml"]
    attempt, = review_bdd(paths, allow_matrices=False)["attempts"]
    summary = attempt["evidence"]["summaries"]["primary"]
    assert summary["scope"] == "solver_history" and len(summary["steps"]) == 8
    data = _controls(summary, attempt["input_sha256"])

    def extra(d):
        return review_bdd([_write(tmp_path/"extra", d), *paths], allow_matrices=False)["attempts"][0]

    tested = extra(data)
    checks = tested["evidence"]["checks"]
    assert checks["integral_error_bounds"]["status"] == "conditional"
    assert checks["tail_mass_and_occupation"]["including_poles_N0"] == 4.e-12
    assert checks["spectral_matrix_per_ring"]["status"] == "summary_only"
    assert "field_intermediate_matrices" in tested["uncertainty"]["missing"]
    assert tested["physical"] == attempt["physical"]
    changed = deepcopy(data)
    changed["quadratures"][-1]["values"]["current_A_cm2"] = [20.]*4
    assert extra(changed)["evidence"]["checks"]["integral_error_bounds"]["status"] == "unresolved"
    changed = deepcopy(data)
    changed["quadratures"][0].pop("absolute_errors")
    assert extra(changed)["evidence"]["checks"]["integral_error_bounds"]["status"] == "incomplete"

    for update in (dict(state_sha256="c"*64), dict(summary_sha256="0"*64),
                   dict(measure="different"), dict(accepted=True),
                   dict(external_poles={"mass_relative": [0., 0.], "occupation_N0": [-1., 0.]})):
        with pytest.raises(ValueError):
            extra(data | update)
    for mutate in (lambda d: d["quadratures"][0].update(order=4),
                   lambda d: d["quadratures"][1]["values"].update(current_A_cm2=[12.]*3),
                   lambda d: d["quadratures"][2]["absolute_errors"].update(spectral_defect=[1.]),
                   lambda d: d["quadratures"][2]["values"].update(current_A_m2=[12.]*4)):
        changed = deepcopy(data)
        mutate(changed)
        with pytest.raises(ValueError):
            extra(changed)
    for damage in (dict(unit="A/m2"), dict(limit=5.), dict(replay_guard=-1.)):
        changed = deepcopy(result)
        changed["physical_decision"]["metrics"]["seam_L1"].update(damage)
        with pytest.raises(ValueError):
            review_bdd([_write(tmp_path/"corrupt", changed)])
    with (source/"summary.toml").open("a") as stream:
        stream.write("\n")
    with pytest.raises(ValueError, match="unlinked"):
        review_bdd(paths)


def test_refinement_needs_single_bound_trial_and_enough_margin():
    digest = "f"*64
    metric = dict(value=.02, unit="A/cm2", limit=.05, replay_guard=1e-6)
    metrics = dict(vertex_spread=metric)
    resolution = dict(vertex_spread=_resolution(metric, dict(metric, value=.03)))
    pair = dict(summaries=["a"*64, digest], axis="angles", thresholds=dict(resolution=resolution))
    item = dict(primary_sha256="a"*64, uncertainty=dict(refinement_consistency=dict(pairs=[pair])),
                controls=[dict(kind="single", axes=["angles"], measured=True, summary_sha256=digest)])
    bound = dict(summary_sha256=digest, axis="angles", bounds=dict(vertex_spread=dict(unit="A/cm2", absolute=.02)))
    result = _refinements([bound], item, metrics)
    assert not result["unresolved"] and "k" in result["missing_axes"] and result["status"] == "unresolved"
    for value in (0., .03):
        bound["bounds"]["vertex_spread"]["absolute"] = value
        assert _refinements([bound], item, metrics)["unresolved"]
    for change in (dict(axis="k"), dict(summary_sha256="1"*64), dict(bounds={})):
        with pytest.raises(ValueError):
            _refinements([bound | change], item, metrics)
