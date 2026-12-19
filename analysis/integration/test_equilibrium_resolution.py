"""Replay a live last-step energy split through the public thermal path."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tomllib

import numpy as np
import pytest

from qcl_negf_results.equilibrium import verify_equilibrium


def test_thermal_energy_split(tmp_path):
    julia = os.environ.get("JULIA") or shutil.which("julia")
    assert julia
    runner = Path(__file__).resolve().parents[2] / "runner"
    project = os.environ.get("QCL_NEGF_SOLVER_PROJECT", str(runner))
    device = runner / "examples/config/reference-2019-70k.yaml"
    (tmp_path / "point.yaml").write_text(json.dumps({
        "schema": "qcl-negf-study-v2", "kind": "study", "id": "thermal-resolution",
        "purpose": "diagnostic", "operation": "stationary",
        "configuration": {"sources": [str(device)], "overrides": {
            "physical": {"alloy_potential": "0.6 eV", "primitive_cell_volume": "0.045 nm^3",
                         "reference_energy": "12 meV", "lo_phonon_energy": "35 meV"},
            "scales": {"energy": "0.2 eV"},
            "physical_models": {"screening": "density_temperature", "screening_temperature_K": 140.,
                                "screening_mass_ratio": .067},
            "scattering": {"alloy_disorder": True}}},
        "axes": {"temperatures": {"values": [140], "unit": "K"}, "lo_thermostat": "lattice",
                 "voltages": {"values": [0], "unit": "mV"}}}))
    card, folder = tmp_path / "thermal.toml", tmp_path / "result"
    card.write_text("""schema="qcl-negf-equilibrium/v1"
study="point.yaml"
donor_center_nm=23.0
roughness="exponential"
cells=[2,4,1,4,2,3]
periods=3
modes=2
rank=16
rings=3
angles=8
qz_nodes=33
kmax_nm_inv=0.6
qmax_nm_inv=10.0
energy_lo_min=-2
energy_lo_max=10
lo_steps=4
phase=0.25
seed_meV=0.5
eta_meV=0.0
mix=0.55
projection_limit=0.001
max_dress=1
tolerance=1e-8
free_steps=3
poisson_steps=0
dump_modes=true
""")
    run = subprocess.run([julia, "-O0", "--startup-file=no", "--threads=2", "--check-bounds=yes",
                          f"--project={project}", runner / "bin/qcl-negf", "equilibrium", card, folder],
                         capture_output=True, text=True, timeout=600,
                         env={**os.environ, "QCL_NEGF_PROJECT": project, "OPENBLAS_NUM_THREADS": "1"})
    assert run.returncode == 0, run.stdout + run.stderr
    assert "QCL_RESOLUTION status=refine" in run.stdout
    check = verify_equilibrium(card, folder)
    assert check["physical_validation"] == "pending"
    assert check["resolution"]["matrix_replay"]
    assert "profile_split" in check["resolution"]["reasons"]
    sources = check["last_matrices"]["sources"]
    assert set(sources["residuals"]) == set(check["channels"])
    assert sources["applied_relative"] < 1e-10
    assert "last_channel_powers" in check["checked"]
    assert "last_kinetic_replay" in check["checked"]
    assert "last_dyson_replay" in check["checked"]
    assert sources["r_dyson"] < 1e-10
    assert sources["spectral_probe"]["coverage"] == "partial"
    assert "Gamma" in sources["residuals"]["impurity"]
    json.dumps(check, allow_nan=False)
    summary = folder / "summary.toml"
    raw = summary.read_text()
    assert tomllib.loads(raw)["resolution"]["status"] == "refine"
    summary.write_text(raw.replace('status = "refine"', 'status = "passed"'))
    with pytest.raises(ValueError, match="resolution decision"):
        verify_equilibrium(card, folder)
    summary.write_text(raw)
    h0 = folder / "H0.bin"
    original = h0.read_bytes()
    vals = np.frombuffer(original, dtype=np.complex128).copy()
    vals[0] += .01
    altered = vals.tobytes()
    h0.write_bytes(altered)
    summary.write_text(raw.replace(hashlib.sha256(original).hexdigest(), hashlib.sha256(altered).hexdigest()))
    with pytest.raises(ValueError, match="thermal Dyson"):
        verify_equilibrium(card, folder)
    h0.write_bytes(original)
    summary.write_text(raw)
    used = folder / "source_used.bin"
    fresh = folder / "source_fresh.bin"
    actual = used.read_bytes()
    before = hashlib.sha256(actual).hexdigest()
    after = hashlib.sha256(fresh.read_bytes()).hexdigest()
    assert before != after
    used.write_bytes(fresh.read_bytes())
    with pytest.raises(ValueError, match="source_used SHA-256"):
        verify_equilibrium(card, folder)
    summary.write_text(raw.replace(before, after))
    with pytest.raises(ValueError, match="(source residual|applied source)"):
        verify_equilibrium(card, folder)
    used.write_bytes(actual)
    summary.write_text(raw.replace('components = ["Sn", "Sp"]', 'components = ["Sp", "Sn"]'))
    with pytest.raises(ValueError, match="source pair"):
        verify_equilibrium(card, folder)
    summary.write_text(raw)
