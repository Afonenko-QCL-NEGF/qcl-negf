"""Exercise radial and spatial mesh changes and independently read checkpoints."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

import h5py
import numpy as np
import pytest

from qcl_negf_results.current import linked_current_profile
from qcl_negf_results.linked_restart import read_linked_restart

RUNNER = Path(__file__).resolve().parents[2] / "runner"


def test_linked_mesh_transition(tmp_path):
    julia = os.environ.get("JULIA") or shutil.which("julia")
    assert julia, "Julia is required for the linked mesh integration"
    project = os.environ.get("QCL_NEGF_SOLVER_PROJECT", str(RUNNER))
    fixture = Path(__file__).with_name("linked_mesh_transition.jl")
    process = subprocess.run(
        [julia, "-O0", "--startup-file=no", "--threads=2", "--check-bounds=yes",
         f"--project={project}", str(fixture), str(tmp_path)],
        env={**os.environ, "OPENBLAS_NUM_THREADS": "1"},
        capture_output=True, text=True, timeout=600,
    )
    assert process.returncode == 0, process.stdout + process.stderr

    first = read_linked_restart(tmp_path / "coarse-1.h5", block_bytes=128)
    np.testing.assert_array_equal(first["radial_nodes_per_nm"], [0., 1.])
    np.testing.assert_array_equal(first["current_cuts_nm"], [0., 1., 2., 3.])
    np.testing.assert_array_equal(first["required_spatial_faces_nm"], [0., 1., 2., 3.])
    for branch, steps in (("radial", (2, 3)), ("spatial", (2, 3)), ("cross", (3, 4))):
        profiles = json.loads((tmp_path / f"{branch}-reference.json").read_bytes())
        for index, step in enumerate(steps):
            checkpoint = tmp_path / f"{branch}-{step}.h5"
            expected = tmp_path / f"{branch}-reference-{step}.h5"
            saved = read_linked_restart(checkpoint, block_bytes=128)
            assert saved["binding"]["step"] == step
            np.testing.assert_array_equal(saved["required_spatial_faces_nm"], [0., 1., 2., 3.])
            np.testing.assert_array_equal(saved["energy_axis"], first["energy_axis"])
            np.testing.assert_array_equal(saved["energy_weights"], first["energy_weights"])
            with h5py.File(checkpoint) as file, h5py.File(expected) as oracle:
                np.testing.assert_allclose(file["next"][:], oracle["next"][:], rtol=1e-10, atol=1e-13)

            profile = linked_current_profile(checkpoint.with_suffix(".json"))["current_density"]
            np.testing.assert_allclose(profile, profiles[index], rtol=1e-10, atol=1e-12)
            assert np.linalg.norm(profile) > 0
            if branch in ("radial", "cross"):
                history, = saved["binding"]["radial_history"]
                assert history["source_step"] == 1
                assert history["selected"]
                assert history["from_input_id"] == first["binding"]["input_id"]
                if branch == "radial":
                    assert history["target_input_id"] == saved["binding"]["input_id"]
                nodes = saved["radial_nodes_per_nm"]
                assert len(nodes) == 3
                np.testing.assert_array_equal(nodes[[0, 2]], [0., 1.])
                assert nodes[1] in (0.25, 0.60)
                edges = np.r_[0., (nodes[:-1] + nodes[1:]) / 2, 1.]
                np.testing.assert_allclose(saved["radial_weights"], np.diff(edges**2) / (4*np.pi))
                assert saved["disk_shape"][1] == 3
            else:
                np.testing.assert_array_equal(saved["radial_weights"], first["radial_weights"])
            if branch in ("spatial", "cross"):
                history, = saved["binding"]["spatial_history"]
                assert history["selected"]
                assert history["target_input_id"] == saved["binding"]["input_id"]
                np.testing.assert_array_equal(
                    saved["current_cuts_nm"], [0., .4, 1., 1.4, 2., 2.5, 3.]
                )
                assert len(profile) == 7
                assert history["max_weighted_trace_loss"] < 1e-10
                if branch == "spatial":
                    assert history["source_step"] == 1
                    assert history["selected_candidate_index"] == 2
                    assert history["diagnostics"]["status"] == "candidate_covers_probes"
                    assert "spatial cell budget" in history["diagnostics"]["candidate_rejections"]["1"]
                else:
                    assert history["source_step"] == 2
                    assert history["from_input_id"] == saved["binding"]["radial_history"][0]["target_input_id"]
            else:
                np.testing.assert_array_equal(saved["current_cuts_nm"], first["current_cuts_nm"])


    for projector in ("fixed", "uniform", "resonance", "distance"):
        direct = tmp_path / f"{projector}-direct.h5"
        selected = tmp_path / ("spatial-2.h5" if projector == "resonance" else f"{projector}-selected.h5")
        receipts = [read_linked_restart(path) for path in (direct, selected)]
        for receipt in receipts:
            binding = receipt["binding"]
            assert binding["recipe"]["projector"] == projector
            assert binding["step"] == 2
            assert binding["spatial_history"][0]["selected"]
            assert binding["spatial_history"][0]["target_input_id"] == binding["input_id"]
            np.testing.assert_array_equal(receipt["current_cuts_nm"], [0., .4, 1., 1.4, 2., 2.5, 3.])
        assert receipts[1]["binding"]["spatial_history"][0]["diagnostics"]["status"] == "candidate_covers_probes"
        with h5py.File(direct) as left, h5py.File(selected) as right:
            np.testing.assert_array_equal(left["next"][:], right["next"][:])
        profiles = [linked_current_profile(path.with_suffix(".json")) for path in (direct, selected)]
        for path, profile in zip((direct, selected), profiles, strict=True):
            result = json.loads(path.with_suffix(".json").read_bytes())
            assert result["mode"]["projector"] == projector
            np.testing.assert_allclose(profile["current_density"],
                                       result["metrics"]["projected_fresh"]["raw_profile_A_cm2"],
                                       rtol=1e-10, atol=1e-12)
        np.testing.assert_array_equal(profiles[0]["current_density"], profiles[1]["current_density"])

    for name, error in (
        ("legacy-duplicate-cut", "archive current cut coordinates"),
        ("radial-rejected", "linked restart input geometry differs"),
        ("spatial-rejected", "physical interface at 1.0 nm requires one distinct spatial face"),
        ("spatial-missing-radial", "physical radial nodes in both archives"),
    ):
        rejected = json.loads((tmp_path / f"{name}.json").read_bytes())
        assert rejected["status"] == "failed"
        assert rejected["dyson_node_solves"] == 0
        assert error in rejected["error"].lower()
        assert not (tmp_path / f"{name}.h5").exists()

    changed = tmp_path / "rehash-with-an-off-grid-boundary.h5"
    shutil.copyfile(tmp_path / "coarse-1.h5", changed)
    with h5py.File(changed, "r+") as file:
        payload = file["binding_toml"].asstr()[()].replace(
            "required_spatial_faces_nm = [0.0, 1.0, 2.0, 3.0]",
            "required_spatial_faces_nm = [0.0, 1.1, 2.0, 3.0]",
        )
        assert "required_spatial_faces_nm = [0.0, 1.1, 2.0, 3.0]" in payload
        # Julia writes a fixed-width string. HDF5 may truncate its last byte
        # when Python writes into that type, invalidating the negative control.
        del file["binding_toml"]
        file["binding_toml"] = payload
        assert file["binding_toml"].asstr()[()] == payload
        state = hashlib.sha256(payload.encode() + b"\0")
        for key in ("energy", "energy_weights", "radial_weights", "next"):
            state.update(file[key][:].tobytes())
        del file["state_sha256"]
        file["state_sha256"] = state.hexdigest()
    with pytest.raises(ValueError, match="layer boundary or interface does not match"):
        read_linked_restart(changed)
