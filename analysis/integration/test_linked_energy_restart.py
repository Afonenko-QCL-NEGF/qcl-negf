"""Linked Core continuation, Runner restart and independent current readback."""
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


def test_linked_refined_energy_restart(tmp_path):
    julia = os.environ.get("JULIA") or shutil.which("julia")
    assert julia, "Julia is required for the linked restart integration"
    project = os.environ.get("QCL_NEGF_SOLVER_PROJECT", str(RUNNER))
    # Четыре независимых запуска Julia проверяют CLI и воспроизводимость состояния.
    # Сокращаем время JIT-компиляции для малых входов во всех четырёх процессах.
    base = [julia, "-O0", "--startup-file=no", "--threads=2", "--check-bounds=yes", f"--project={project}"]
    env = {**os.environ, "QCL_NEGF_PROJECT": project, "OPENBLAS_NUM_THREADS": "1"}
    archive, expected = tmp_path / "input", tmp_path / "continuous.json"

    def invoke(*args, ok=True):
        process = subprocess.run([*base, *map(str, args)], env=env, capture_output=True, text=True, timeout=240)
        if (process.returncode == 0) != ok:
            (tmp_path / "failure.log").write_text(process.stdout + process.stderr, encoding="utf-8")
        assert (process.returncode == 0) == ok, process.stdout + process.stderr
        return process

    invoke(Path(__file__).with_name("linked_energy_continuation.jl"), archive, expected)
    first, second = (tmp_path / f"step{i}.json" for i in (1, 2))
    first_checkpoint, second_checkpoint = (tmp_path / f"step{i}.h5" for i in (1, 2))
    cli = Path(project) / "bin/qcl-negf"
    if not cli.is_file():
        cli = RUNNER / "bin/qcl-negf"
    passport = ("--layer-passport", tmp_path / "layer-passport.toml")
    invoke(cli, "run-linked", archive, first, "--checkpoint", first_checkpoint, "--mixing", "0.4",
           "--lo-displacement", "0.35", "--shape-rtol", "0.3", "--shape-atol", "1e-5",
           "--max-energy-nodes", "36", "--subdivisions", "3", "--workers", "1", *passport)
    first_result = json.loads(first.read_bytes())
    first_read = read_linked_restart(first_checkpoint, block_bytes=128)
    assert first_read["binding"]["step"] == 1
    assert first_read["producer_core"] == first_result["core"]
    assert first_read["producer_core_verified"]
    assert "source_tree_sha256" not in first_read["producer_core"]
    assert first_read["state_sha256"] == first_result["linked_step"]["receipt"]["state_sha256"]
    assert first_read["disk_shape"][2] > 5
    np.testing.assert_array_equal(first_read["radial_nodes_per_nm"], [0.0])
    np.testing.assert_array_equal(first_read["current_cuts_nm"], [0, 1, 2, 3])
    assert first_result["linked_step"]["energy_adaptation"]["inserted_nodes"] > 0

    invoke(cli, "run-linked", archive, second, "--checkpoint", second_checkpoint, "--resume", first_checkpoint,
           "--chunk-workers", "2", *passport)
    continuous = json.loads(expected.read_bytes())
    second_read = read_linked_restart(second_checkpoint)
    result = json.loads(second.read_bytes())
    assert second_read["binding"]["step"] == 2
    expected_checkpoint = expected.with_suffix(".json.step2.h5")
    expected_check = read_linked_restart(expected_checkpoint)
    assert second_read["binding"] == expected_check["binding"]
    with h5py.File(expected_checkpoint) as direct, h5py.File(second_checkpoint) as restarted:
        for dataset in ("energy","energy_weights","radial_weights","next"):
            np.testing.assert_array_equal(direct[dataset][:],restarted[dataset][:])
    assert result["state"] == continuous["current"]
    profile = linked_current_profile(second)["current_density"]
    np.testing.assert_allclose(profile, continuous["profile"], atol=1e-13, rtol=1e-11)
    assert np.linalg.norm(profile) > 0

    damaged = tmp_path / "damaged.h5"
    shutil.copyfile(first_checkpoint, damaged)
    with h5py.File(damaged, "r+") as file:
        file["next"][0, 0, 0, 0, 0] += 0.5
    with pytest.raises(ValueError, match="state failed SHA-256"):
        read_linked_restart(damaged)
    new_checkpoint = tmp_path / "rejected.h5"
    failure = invoke(cli, "run-linked", archive, tmp_path / "rejected.json",
                     "--checkpoint", new_checkpoint, "--resume", damaged, *passport, ok=False)
    assert "state failed SHA-256" in failure.stderr
    assert not new_checkpoint.exists()


def test_linked_restart_contract_from_independent_hdf5(tmp_path):
    path = tmp_path / "receipt.h5"

    def write(*, packed_entries=4, cuts=(0, 1, 2, 3), duplicate_revision="recorded",
              bind_producer=True, acoustic_metadata=""):
        binding = f"""
schema = "qcl-negf-linked-restart/v1"
julia_next_order = ["packed_hermitian", "kinetic_component", "energy", "ring", "channel"]
channels = ["LO", "acoustic", "impurity", "IFR", "alloy"]
kinetic_components = ["lesser", "greater"]
current_cuts_nm = {list(cuts)}
{acoustic_metadata}

[recipe]
mixing = 0.4

"""
        if bind_producer:
            binding += '\n[producer.core]\nrevision = "recorded"\n'
        arrays = {
            "energy": np.array([-1., 1.], dtype="<f8"),
            "energy_weights": np.array([1., 1.], dtype="<f8"),
            "radial_weights": np.array([0.75], dtype="<f8"),
            "next": np.zeros((5, 1, 2, 2, packed_entries), dtype="<f8"),
        }
        receipt = hashlib.sha256(binding.encode("utf-8") + b"\0")
        with h5py.File(path, "w") as file:
            file["binding_toml"] = binding
            if duplicate_revision is not None:
                file["producer_core_toml"] = f'revision = "{duplicate_revision}"'
            for name, array in arrays.items():
                file[name] = array
                receipt.update(array.tobytes(order="C"))
            file["state_sha256"] = receipt.hexdigest()

    write()
    result = read_linked_restart(path)
    assert result["producer_core"] == {"revision": "recorded"}
    assert result["producer_core_verified"]
    assert result["disk_shape"] == (5, 1, 2, 2, 4)
    np.testing.assert_array_equal(result["current_cuts_nm"], [0, 1, 2, 3])
    with h5py.File(path, "r+") as file:
        del file["producer_core_toml"]
        file["producer_core_toml"] = 'revision = "different"'
    with pytest.raises(ValueError, match="producer Core differs from the verified binding"):
        read_linked_restart(path)
    write(duplicate_revision=None)
    bound_only = read_linked_restart(path)
    assert bound_only["producer_core"] == {"revision": "recorded"}
    assert bound_only["producer_core_verified"]
    write(bind_producer=False)
    legacy = read_linked_restart(path)
    assert legacy["producer_core"] == {"revision": "recorded"}
    assert not legacy["producer_core_verified"]
    for cuts in ((0, 1, 1, 3), (0, 2, 1, 3)):
        write(cuts=cuts)
        with pytest.raises(ValueError, match="invalid linked current cuts"):
            read_linked_restart(path)
    write(packed_entries=3)
    with pytest.raises(ValueError, match="packing axis must equal rank squared"):
        read_linked_restart(path)

    # Each changed binding carries its own valid SHA-256.
    write(acoustic_metadata='acoustic_model = "elastic"\nacoustic = {elastic=true, model="elastic"}')
    assert read_linked_restart(path)["binding"]["acoustic"]["elastic"]
    for metadata in ('acoustic_model = "inelastic"', 'origin.la = {}', 'la_cutoff_meV = 19.0',
                     'model = [[{inelastic_la=false}]]', 'restart.acoustic = {elastic=1}',
                     'acoustic = {elastic=false}', 'steps = [{acoustic={model="inelastic"}}]'):
        write(acoustic_metadata=metadata)
        with pytest.raises(ValueError, match="cannot represent inelastic LA"):
            read_linked_restart(path)
