"""Read the large, dual-component linked result emitted by Runner's JSON writer."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

import numpy as np

from qcl_negf_results.current import linked_current_profile


def test_linked_result_exceeding_old_budget_preserves_packing_and_current(tmp_path):
    julia = os.environ.get("JULIA") or shutil.which("julia")
    assert julia, "Julia is required for the linked current integration"
    project = os.environ.get("QCL_NEGF_SOLVER_PROJECT", str(Path(__file__).resolve().parents[2] / "runner"))
    path = tmp_path / "large-current.json"
    fixture = Path(__file__).with_name("linked_large_current_state.jl")
    process = subprocess.run(
        [julia, "--startup-file=no", "--threads=2", "--check-bounds=yes",
         f"--project={project}", str(fixture), str(path)],
        capture_output=True, text=True, timeout=240,
    )
    assert process.returncode == 0, process.stdout + process.stderr
    assert path.stat().st_size > 32 * 1024**2

    profile = linked_current_profile(path)
    assert profile["input_id"] == "synthetic-rank-100"
    with path.open("rb") as stream:
        assert profile["result_sha256"] == hashlib.file_digest(stream, "sha256").hexdigest()
    np.testing.assert_array_equal(profile["z_nm"], np.arange(101))

    def moments(component, packed_indices):
        ring = np.arange(1, 101)[:, None]
        return np.ldexp(997 * packed_indices + 1723 * ring + 7411 * component + 2192.75, -32)

    # The imaginary part of each neighboring upper-triangle entry contributes
    # to the matching interior cut when the frame is the identity.
    interior_indices = 100 + np.arange(1, 100) * np.arange(2, 101)
    interior = 0.5 * moments(1, interior_indices).sum(axis=0)
    seam = 0.5 * sum(range(1, 101))
    np.testing.assert_allclose(profile["current_density"], np.r_[seam, interior, -seam],
                               rtol=4e-15, atol=1e-15)
    with path.open("rb") as stream:
        state = json.load(stream)["state"]
    np.testing.assert_array_equal(state["packed_lesser_energy_moment_by_ring"],
                                  moments(1, np.arange(1, 10001)))
    np.testing.assert_array_equal(state["packed_greater_energy_moment_by_ring"],
                                  moments(2, np.arange(1, 10001)))
