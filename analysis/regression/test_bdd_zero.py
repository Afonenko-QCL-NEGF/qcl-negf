"""Полная диагностическая мера на малой задаче, отдельно от полевой пары."""
import json
import os
import subprocess
from pathlib import Path

import pytest
from qcl_negf_results.equilibrium_bdd_causal import verify_causal_step
from qcl_negf_results.equilibrium_bdd_causal_zero import verify_causal_zero


@pytest.mark.parametrize("interface,depth", [("local_product", 0), ("local_product", 3), ("amplitude", 0)])
def test_causal_zero(tmp_path, interface, depth):
    script = Path(__file__).with_name("bdd_zero.jl")
    project = os.environ.get("QCL_NEGF_SOLVER_PROJECT", script.parents[2] / "runner")
    subprocess.run(["julia", "--startup-file=no", "--check-bounds=yes", "--threads=2", "-O1",
                    f"--project={project}", script, tmp_path, interface, str(depth)],
                   env=dict(os.environ, OPENBLAS_NUM_THREADS="1"), check=True)
    root = tmp_path / "zero"
    card, seed = tmp_path / "field.toml", root / "seed"
    report = verify_causal_zero(card, root)
    assert report["replayed"] and report["free_steps"] == 1 and report["failure_agrees"]
    assert report["seed_status"] == "causal_seed"
    assert report["diagnostic_only"] and report["mass"]["matrices_per_run"] == 7
    prepared = report["stages"]["prepared"]
    assert prepared["controls"]["prepare_history"] == depth
    assert len(prepared["preparation"]["log"]) == 6
    direct = report["stages"]["free"]["result"]
    (tmp_path / "verified.json").write_text(json.dumps(report, allow_nan=False))
    full = verify_causal_step(card, seed, tmp_path / "dense", restart=root / "fine")
    assert full["result"] == direct
    if interface == "local_product" and depth == 0:
        _check_batches(root, tmp_path / "batches")


def _check_batches(root, directory):
    import hashlib
    import tomllib

    from qcl_negf_results.equilibrium_bdd_width_ring import verify_width_ring

    def read(path):
        return tomllib.loads(path.read_text())

    summary = read(directory / "summary.toml")
    index = read(root / "summary.toml")
    assert summary["index_sha256"] == hashlib.sha256((root / "summary.toml").read_bytes()).hexdigest()
    assert summary["process"] == "completed" and summary["physical_validation"] == "pending"
    assert summary["axes"]["batch"] == 10 and len(summary["gamma24"]) == 4
    for ring, digest in enumerate(summary["gamma24"], 1):
        info = verify_width_ring(root, directory / f"gamma-24-{ring}.bin", stage="prepared", ring=ring,
                                 sha256=digest, source_sha256=index["summaries"]["prepared"])
        assert info["exact"] and info["signed_zeros"] and info["plan_sha256"] == summary["plan_sha256"]
    for stage in ("fine", "free"):
        direct = read(root / stage / "summary.toml")
        row = summary["stages"][stage]
        assert summary["versions"] == direct["versions"]
        assert row["summary_sha256"] == index["summaries"][stage]
        assert row["previous_sha256"] == direct["previous_sha256"]
        assert row["sha256"] == {key: data["sha256"] for key, data in direct["mode_files"].items()}
