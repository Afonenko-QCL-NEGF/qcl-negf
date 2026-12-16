"""Public plan → run-plan → Python, plus hash-preserving semantic mutations."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

import h5py
import pytest

from qcl_negf_contracts import schema_validator
from qcl_negf_results.verify import verify_series

SOURCE = Path(__file__).resolve().parents[2] / "runner"
PROJECT = Path(os.environ.get("QCL_NEGF_SOLVER_PROJECT", SOURCE)).resolve()
RUNNER = PROJECT if (PROJECT / "bin/qcl-negf").is_file() else SOURCE


def _smoke(root):
    julia = os.environ.get("JULIA") or shutil.which("julia")
    assert julia
    cmd = [julia, "--startup-file=no", "--threads=2", "-O0", str(RUNNER / "bin/qcl-negf")]
    env = {**os.environ, "OPENBLAS_NUM_THREADS": "1", "QCL_NEGF_PROJECT": str(PROJECT)}
    plan = root / "plan.json"
    with plan.open("wb") as stream:
        subprocess.run([*cmd, "plan", RUNNER / "examples/config/stationary-smoke.yaml",
                        "--max-runs", "1"], env=env, stdout=stream, check=True, timeout=600)
    result = root / "result"
    subprocess.run([*cmd, "run-plan", plan, result], env=env, stdout=subprocess.PIPE,
                   check=True, timeout=600)
    return result


def test_stationary_series(tmp_path):
    result = _smoke(tmp_path)
    assert_series(result, tmp_path / "figures")


def assert_series(result, figures):
    path = result / "series_result.json"
    original = path.read_bytes()
    series = json.loads(original)
    schema_validator("scientific-plan.schema.json").validate(json.loads((result / "scientific_plan.json").read_bytes()))
    schema_validator("scientific-series-result.schema.json").validate(series)
    verified = verify_series([result], figures=figures)
    point, = verified["verified_points"]
    assert verified["all_points_present"] and verified["figures"]
    assert point["converged"] is False
    assert point["scientific_status"]["physical_candidate"] != "passed"
    assert point["seam_error_A_per_m2"] <= point["seam_roundoff_bound_A_per_m2"]
    assert point["sheet_error_per_m2"] <= point["sheet_roundoff_bound_per_m2"]
    assert point["faces"] == 49

    def change_summary(key, value, message):
        altered = json.loads(original)
        altered["points"][0].update({key: value})
        path.write_text(json.dumps(altered), encoding="utf-8")
        with pytest.raises(ValueError, match=message):
            verify_series([result])
        path.write_bytes(original)

    row = series["points"][0]
    change_summary("observables", {**row["observables"], "current_density_A_per_m2": 1.25}, "current_density")
    change_summary("data", {**row["data"], "result_commit_sha256": "0"*64}, "commit hash")
    change_summary("coordinates", {**row["coordinates"], "lo_temperature_K": 123.}, "coordinates")
    change_summary("converged", True, "convergence")
    change_summary("postprocessing", {"optical": {"status": "pending"}}, "pending")
    with pytest.raises(ValueError, match="duplicate point ID"):
        verify_series([result, result])

    # The byte and envelope hashes are recomputed, so the reader has to
    # compare the actual representation with the other physical records.
    for field, dataset, attr, value, reason in (
        ("analysis_physics", "axes/energy_eV", "units", "meV", "units eV"),
        ("analysis_physics", "observables/spectral", "axis_coordinate_paths_json",
         '["/axes/k_per_nm","/axes/energy_eV"]', "coordinate paths"),
        ("full_state", "state_dimensionless/GL/real", "logical_axis_order", "k,E,a,b", "axis annotation"),
        ("full_state", "inputs/interface_m", None, 1e-10, "heterointerfaces"),
        ("full_state", "grids_dimensionless/wk", None, .125, "annular weights"),
        ("full_state", "grids_dimensionless/wqz", None, .125, "qz weights"),
        ("full_state", "grids_dimensionless/trusted_energy", None, 1, "energy mask"),
        ("full_state", "numerical_inputs/scattering_IFR", None, 1, "IFR switch"),
        ("full_state", "state_dimensionless/density", None, 1., "volume density"),
        ("full_state", "selfenergy_dimensionless/embedding_plus/SG/imag", None, 1., "right seam current"),
    ):
        altered = json.loads(original)
        data = altered["points"][0]["data"]
        commit_file = result / data["result_commit"]
        commit_bytes = commit_file.read_bytes()
        commit = json.loads(commit_bytes)
        target = result / data[field]
        before = target.read_bytes()
        try:
            with h5py.File(target, "r+") as h5:
                if attr:
                    h5[dataset].attrs[attr] = value
                else:
                    h5[dataset][...] += value
            item, = [a for a in commit["artifacts"] if a["path"] == target.name]
            item.update(sha256=hashlib.sha256(target.read_bytes()).hexdigest(), bytes=target.stat().st_size)
            commit_file.write_text(json.dumps(commit), encoding="utf-8")
            data["result_commit_sha256"] = hashlib.sha256(commit_file.read_bytes()).hexdigest()
            for record in altered.get("attempt_history", []):
                if record["data"].get("result_commit") == data["result_commit"]:
                    record["data"]["result_commit_sha256"] = data["result_commit_sha256"]
            path.write_text(json.dumps(altered), encoding="utf-8")
            with pytest.raises(ValueError, match=reason):
                verify_series([result])
        finally:
            target.write_bytes(before)
            commit_file.write_bytes(commit_bytes)
            path.write_bytes(original)
