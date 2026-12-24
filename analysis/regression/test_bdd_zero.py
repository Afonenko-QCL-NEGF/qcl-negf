"""Полная диагностическая мера на малой задаче, отдельно от полевой пары."""
import json
import os
import subprocess
from pathlib import Path

import pytest

from qcl_negf_results.equilibrium_bdd_causal import verify_causal_step
from qcl_negf_results.equilibrium_bdd_causal_zero import verify_causal_zero


@pytest.mark.parametrize("interface,depth,radial", [
    ("local_product", 0, None), ("local_product", 3, None), ("amplitude", 0, None),
    pytest.param("local_product", 3, 2, id="gl2"),
])
def test_causal_zero(tmp_path, interface, depth, radial):
    script = Path(__file__).with_name("bdd_zero.jl")
    project = os.environ.get("QCL_NEGF_SOLVER_PROJECT", script.parents[2] / "runner")
    subprocess.run(["julia", "--startup-file=no", "--check-bounds=yes", "--threads=2", "-O1",
                    f"--project={project}", script, tmp_path, interface, str(depth),
                    *([] if radial is None else [str(radial)])],
                   env=dict(os.environ, OPENBLAS_NUM_THREADS="1"), check=True)
    root = tmp_path / "zero"
    card, seed = tmp_path / "field.toml", root / "seed"
    report = verify_causal_zero(card, root)
    assert report["replayed"] and report["free_steps"] == 1 and report["failure_agrees"]
    assert report["seed_status"] == "causal_seed"
    assert report["diagnostic_only"] and report["mass"]["matrices_per_run"] == 7
    prepared = report["stages"]["prepared"]
    if radial is not None:
        assert "radial" not in report["stages"]["centre"]
        rule = prepared["radial"]
        assert rule["order"] == radial
        assert rule == report["stages"]["free"]["radial"] == report["stages"]["replay"]["radial"]
    assert prepared["controls"]["prepare_history"] == depth
    assert len(prepared["preparation"]["log"]) == 6
    direct = report["stages"]["free"]["result"]
    (tmp_path / "verified.json").write_text(json.dumps(report, allow_nan=False))
    full = verify_causal_step(card, seed, tmp_path / "dense", restart=root / "fine")
    assert full["result"] == direct
    check_blocks = depth == 0 or radial is not None
    if interface == "local_product" and check_blocks:
        from qcl_negf_results.equilibrium_bdd_batches import verify_causal_batches

        batches = verify_causal_batches(root, tmp_path / "batches")
        assert batches["index_sha256"] == report["summary_sha256"] and batches["free_steps_added"] == 0
        assert batches["axes"]["batch"] == 10 and len(batches["gamma24"]) == 4
    if check_blocks:
        from qcl_negf_results.equilibrium_bdd_batches import verify_causal_batches

        with pytest.raises((OSError, ValueError)):
            verify_causal_batches(root, tmp_path / "partial")
        checked = verify_causal_batches(root, tmp_path / "strips")
        assert checked["index_sha256"] == report["summary_sha256"] and checked["free_steps_added"] == 0
        assert checked["strips"]["tile"] == 127
        if interface == "local_product":
            assert checked["axes"]["position_bytes"] == 16*7**2*1552*4
            assert checked["axes"]["scratch_bytes"] == 40*7**2*1552*4*10
            for stage in ("fine", "free"):
                assert checked["stages"][stage]["sha256"] == batches["stages"][stage]["sha256"]
