"""Полная диагностическая мера на малой задаче, отдельно от полевой пары."""
import os
import subprocess
from pathlib import Path

import pytest

from qcl_negf_results.equilibrium_bdd_causal import verify_causal_step


@pytest.mark.parametrize("interface,depth", [("local_product", 0), ("local_product", 3), ("amplitude", 0)])
def test_causal_zero(tmp_path, interface, depth):
    script = Path(__file__).with_name("bdd_zero.jl")
    project = os.environ.get("QCL_NEGF_SOLVER_PROJECT", script.parents[2] / "runner")
    subprocess.run(["julia", "--startup-file=no", "--check-bounds=yes", "--threads=2", "-O1",
                    f"--project={project}", script, tmp_path, interface, str(depth)],
                   env=dict(os.environ, OPENBLAS_NUM_THREADS="1"), check=True)
    root = tmp_path / "zero"
    card, seed = tmp_path / "field.toml", root / "seed"
    for name, old in (("centre", None), ("base", "centre"), ("prepared", "base"),
                      ("fine", "prepared"), ("free", "fine"), ("replay", "fine")):
        report = verify_causal_step(card, seed, root / name, restart=root / old if old else None)
        assert report["source_status"] == "causal_seed" and report["diagnostic_only"]
        if name == "prepared":
            assert report["controls"]["prepare_history"] == depth
            assert len(report["preparation"]["log"]) == 6
        if name == "free":
            direct = report["result"]
        if name == "replay":
            assert direct == report["result"]
    full = verify_causal_step(card, seed, tmp_path / "dense", restart=root / "fine")
    assert full["result"] == direct
