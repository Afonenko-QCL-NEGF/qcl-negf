"""Длительная проверка свободного участка через команду Runner и чтение Analysis."""
import os
import subprocess
import tomllib
from pathlib import Path

import pytest
from qcl_negf_results.equilibrium_bdd_assess import assess_bdd
from qcl_negf_results.equilibrium_bdd_layout import verify_bdd_plan
from qcl_negf_results.equilibrium_bdd_measurement import verify_measurement


@pytest.mark.parametrize("rule", ["fixed", "adaptive"])
def test_real_bdd_restart(tmp_path, rule):
    script = Path(__file__).with_name("bdd_pair.jl")
    project = os.environ.get("QCL_NEGF_SOLVER_PROJECT", script.parents[2] / "runner")
    subprocess.run(
        ["julia", "--startup-file=no", "--check-bounds=yes", "--threads=2", "-O1",
         f"--project={project}", script, tmp_path, rule],
        env=dict(os.environ, OPENBLAS_NUM_THREADS="1"), check=True,
    )
    card, root = tmp_path / "field.toml", tmp_path / "result"
    plan = verify_bdd_plan(card, root / "check.toml")
    pair = tomllib.loads((root / "pair.toml").read_text())
    assert pair["versions"]["tree_verified"]
    assert pair["comparison"]["verdict"] == "matched"
    assert pair["comparison"]["free_steps_compared"] == 8
    report = assess_bdd(card, root / "primary", restart=root / "replay",
                        free=root / "primary_free", restart_free=root / "replay_free")
    free = report["free_pair"]
    assert free["status"] == "compared" and len(free["rows"]) == 8
    assert free["files_per_step"] == 14 and free["matrix_limit"] == 1e-10
    assert all(max(row["different_bytes"].values(), default=0.) <= free["matrix_limit"]
               for row in free["rows"])
    assert report["comparison"]["comparable"]
    if "start_work" in plan["storage"]["field_storage"]:
        first, replay = (r["field_input"] for r in report["readings"])
        assert first["source"] in ("anchor", "fresh")
        assert replay["source"] == "prepared"
        assert first["index_sha256"] == first["origin_sha256"] == replay["origin_sha256"]
        assert first["index_sha256"] != replay["index_sha256"]
        assert "second_start" in report["physical_decision"]["missing"]
    assert report["physical_validation"] == "pending"
    assert report["physical_decision"]["verdict"] == "rejected"
    assert "direct_number" in report["physical_decision"]["confirmed"]
    check = verify_measurement(card, root / "primary", tmp_path / "measurement")
    assert check["physical_validation"] == "pending"
    if rule == "fixed":
        assert check["result"]["k_prime_grid"]["inner_nodes"] == 7
        assert check["result"]["status"] == "conditional"
    else:
        comparison = check["result"]["resonances"]["comparison"]
        assert comparison["injections"]["cells"] == 10
        assert len(comparison["changes"]) == 2
        for change in comparison["changes"]:
            assert change["source_error"] <= 1e-10
            assert "measurement_change" in change and "solution_change" in change
