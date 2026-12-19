"""Small signed-field continuation from a real thermal source pair."""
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


def _card(folder, runner):
    device = runner / "examples/config/reference-2019-70k.yaml"
    (folder / "point.yaml").write_text(json.dumps({
        "schema": "qcl-negf-study-v2", "kind": "study", "id": "thermal-field-continuation",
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
    card = folder / "field.toml"
    card.write_text("""schema="qcl-negf-equilibrium/v1"
study="point.yaml"
donor_center_nm=23.0
roughness="exponential"
cells=[2,4,1,4,2,3]
periods=3
modes=2
rank=16
rings=2
angles=8
qz_nodes=33
kmax_nm_inv=0.6
qmax_nm_inv=10.0
energy_lo_min=-2
energy_lo_max=4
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
dump_sources=true
acoustic_model="inelastic"
la_cutoff_meV=19.0
field_steps=14
field_stride=-1
field_kinetics="packed"
field_audit_period=6
field_phase_check=true
field_quadrature="paired"
""")
    return card


def test_field_matrix_replay(tmp_path):
    runner = Path(__file__).resolve().parents[2] / "runner"
    julia = os.environ.get("JULIA") or shutil.which("julia")
    assert julia
    project = os.environ.get("QCL_NEGF_SOLVER_PROJECT", str(runner))
    card, folder = _card(tmp_path, runner), tmp_path / "result"
    run = subprocess.run([julia, "-O0", "--startup-file=no", "--threads=2", "--check-bounds=yes",
                          f"--project={project}", runner / "bin/qcl-negf", "equilibrium", card, folder],
                         capture_output=True, text=True, timeout=600,
                         env={**os.environ, "QCL_NEGF_PROJECT": project, "OPENBLAS_NUM_THREADS": "1"})
    assert run.returncode == 0, run.stdout + run.stderr
    assert "QCL_FIELD steps=14 stride=-1" in run.stdout
    assert "QCL_FIELD_CHANNELS limit_A_cm2=0.05" in run.stdout
    assert "QCL_FIELD_PHASE resolved=2 requested=2 physical_validation=pending" in run.stdout
    assert "source_status=mismatch" in run.stdout
    assert "QCL_FIELD_QUADRATURE resolved=2 requested=2 physical_validation=pending" in run.stdout
    _check_field(card, folder)


def _check_field(card, folder):
    check = verify_equilibrium(card, folder)["field"]
    assert check["physical_validation"] == "pending"
    assert check["voltage_V"] == pytest.approx(-.035/4)
    methods = [r["method"] for r in check["history"]]
    assert methods[0] == "direct" and "packed" in methods[1:5] and methods[5:] == ["direct"]*9
    assert check["free_tail"]["observed_steps"] == 14
    assert "per_channel_decisions" in check["checked"]
    assert len(check["channel_screen"]["used"]["violations_by_channel"]) == 5
    assert check["free_tail"]["missing"]["charge_fraction"] == 14
    matrices = check["last_matrices"]
    assert len(matrices["current_A_cm2"]) == len(matrices["energy_flux_W_cm2"]) == 17
    assert max(matrices["sources"]["applied_relative"]) < 1e-9
    assert len(matrices["sources"]["r_retarded"]) == 5
    assert "Gamma" in matrices["sources"]["residuals"]["impurity"]

    summary = folder / "summary.toml"
    original = summary.read_text()
    report = tomllib.loads(original)
    phases = check["phase_check"]
    assert phases["coverage"] == "partial" and phases["physical_validation"] == "pending"
    assert phases["source_status"] == "mismatch" and phases["max_source_residual"] > phases["source_limit"]
    assert phases["input_sha256"] == report["field"]["history"][-1]["input_sha256"]
    assert {row["phase"] for row in phases["samples"]} == {-.25, .25}
    for row in phases["samples"]:
        assert row["status"] == "ok" and len(row["current_A_cm2"]) == 17
        assert len(row["r_source_n_p_gamma"]) == 3 and row["r_identity"] < 1e-8
        assert row["max_gamma_error"] < 1e-10
    quadrature = check["quadrature_check"]
    assert quadrature["input_sha256"] == phases["input_sha256"]
    assert quadrature["physical_validation"] == "pending" and quadrature["comparison"]
    assert [(r["order"], r["power"], len(r["samples"])) for r in quadrature["rules"]] == [
        (12, 4, 24), (18, 3, 36)]
    for rule in quadrature["rules"]:
        assert rule["status"] == "ok" and len(rule["spectral_error_by_ring"]) == 2
        assert len(rule["current_A_cm2"]) == 17 and rule["values"]["r_Sn"] > 1e-8
        assert 0. < rule["r_P_charge_floor"] <= rule["r_P"]+1.e-12
        for branch in ("Sn", "Sp", "Gamma"):
            location = rule["source_localization"][branch]
            peak = location["peak_interval"]
            assert 0 < peak["squared_fraction"] <= 1
            assert peak["r_contribution"] == pytest.approx(
                rule["values"]["r_"+branch]*np.sqrt(peak["squared_fraction"]))
            assert peak["ring_index"] in (0, 1)
            assert location["lo_neighbors"]
            assert 0. <= location["r_outside_peak_and_lo"] <= rule["values"]["r_"+branch]
            assert location["intervals_to_remove_at_fixed_norm"] > 0
            for other in location["lo_neighbors"]:
                assert abs(other["index"]-peak["index"]) == 4
    assert quadrature["profile_gap_L1_fraction"] >= 0
    probe = matrices["sources"]["spectral_probe"]
    assert probe["state_sha256"] == report["field"]["history"][-1]["input_sha256"]
    assert probe["coverage"] == "partial" and not probe["physical_totals_changed"]
    assert probe["anchor_relative"] < 1e-8 and probe["metric_nullity"] == 10
    first_hash = report["mode_files"]["source_fresh"]["sha256"]
    assert first_hash == report["field"]["initial_sha256"]
    summary.write_text(original.replace(f'initial_sha256 = "{first_hash}"', 'initial_sha256 = "' + "a"*64 + '"'))
    with pytest.raises(ValueError, match="field initial source"):
        verify_equilibrium(card, folder)
    # Alter the Hamiltonian and its digest together. The slope must still fail.
    h = folder / "field_hamiltonian.bin"
    old = h.read_bytes()
    dtype = "<c16" if report["mode_endian"] == "little" else ">c16"
    changed = np.frombuffer(old, dtype=dtype).copy()
    changed[0] += .005
    new = changed.tobytes()
    h.write_bytes(new)
    summary.write_text(original.replace(hashlib.sha256(old).hexdigest(), hashlib.sha256(new).hexdigest()))
    with pytest.raises(ValueError, match="field tilt"):
        verify_equilibrium(card, folder)
    h.write_bytes(old)
    # Even a consistent output hash cannot hide a change to the fresh Sn block.
    src = folder / "field_source_fresh.bin"
    old = src.read_bytes()
    changed = np.frombuffer(old, dtype="<f8" if report["mode_endian"] == "little" else ">f8").copy()
    changed[0] += 1.
    new = changed.tobytes()
    src.write_bytes(new)
    summary.write_text(original.replace(hashlib.sha256(old).hexdigest(), hashlib.sha256(new).hexdigest()))
    with pytest.raises(ValueError, match="source residual LO Sn"):
        verify_equilibrium(card, folder)
    src.write_bytes(old)
    summary.write_text(original)
    previous = folder / "field_previous.bin"
    before = previous.read_bytes()
    previous.write_bytes((folder / "field_occupation.bin").read_bytes())
    with pytest.raises(ValueError, match="field_previous SHA-256"):
        verify_equilibrium(card, folder)
    previous.write_bytes(before)
    # A self-consistent checksum cannot replace the independent replay of
    # shifted source moments. Keep both the free trajectory and its SHA intact.
    shifted = folder / "field_phase_minus_fresh.bin"
    before = shifted.read_bytes()
    pair = np.frombuffer(before, dtype="<f8" if report["mode_endian"] == "little" else ">f8").copy()
    pair[0] += 1.
    after = pair.tobytes()
    shifted.write_bytes(after)
    summary.write_text(original.replace(hashlib.sha256(before).hexdigest(),
                                        hashlib.sha256(after).hexdigest()))
    with pytest.raises(ValueError, match="field phase fresh"):
        verify_equilibrium(card, folder)
    shifted.write_bytes(before)
    summary.write_text(original)


@pytest.mark.parametrize("contour", [False, True])
def test_matsubara_replay(tmp_path, contour):
    """Проверить короткий бюджет, полный нуль и отказ при подмене исходных матриц."""
    runner = Path(__file__).resolve().parents[2] / "runner"
    julia = os.environ.get("JULIA") or shutil.which("julia")
    assert julia
    project = os.environ.get("QCL_NEGF_SOLVER_PROJECT", str(runner))
    card, folder = _card(tmp_path, runner), tmp_path / "thermal"
    common = card.read_text().split("field_steps=", 1)[0].splitlines()
    changes = dict(phase="0.0", mix="0.5", free_steps="8", poisson_steps="5", max_dress="2")
    if contour:
        changes.update(poisson_steps="40", max_dress="620", matsubara_contour="true")
    lines = [line for line in common if line.partition("=")[0] not in changes]
    card.write_text("\n".join(lines + [f"{k}={v}" for k, v in changes.items()]) + """
poisson_mix=1.0
matsubara_grid="standard"
bdd_periods=3
interface_count=0
matsubara_compress=true
""")
    run = subprocess.run([julia, "-O0", "--startup-file=no", "--threads=2", "--check-bounds=yes",
                          f"--project={project}", runner / "bin/qcl-negf", "equilibrium", card, folder],
                         capture_output=True, text=True, timeout=600,
                         env={**os.environ, "QCL_NEGF_PROJECT": project, "OPENBLAS_NUM_THREADS": "1"})
    assert run.returncode == 0, run.stdout + run.stderr
    check = verify_equilibrium(card, folder)
    assert check["kind"] == "matsubara"
    assert check["physical_validation"] == "pending" and check["discrete_stationary"] is False
    if contour:
        assert check["status"] == "converged" and check["control"]["checked_passed"]
        assert check["contour"]["passed"] and len(check["contour"]["rules"]) == 2
        assert check["contour"]["profile_L1"] <= 1e-10
    else:
        assert "QCL_MATSUBARA status=budget free=0" in run.stdout
        assert check["status"] == "budget" and "contour" not in check
        assert check["control"] is None and check["steps"] == 2
    assert check["projection_error"] < 1e-10
    assert not check["operator"]["unchecked_channels"]
    assert len(check["operator"]["fixed_point_residuals"]) == 5
    json.dumps(check, allow_nan=False)
    summary = folder / "summary.toml"
    original = summary.read_text()
    report = tomllib.loads(original)
    path = folder / "bdd_diagonal.bin"
    old = path.read_bytes()
    dtype = "<f8" if report["mode_endian"] == "little" else ">f8"
    changed = np.frombuffer(old, dtype=dtype).copy()
    changed[0] += .005
    new = changed.tobytes()
    path.write_bytes(new)
    summary.write_text(original.replace(hashlib.sha256(old).hexdigest(), hashlib.sha256(new).hexdigest()))
    with pytest.raises(ValueError, match="BDD diagonal"):
        verify_equilibrium(card, folder)
    path.write_bytes(old)
    if contour:
        summary.write_text(original.replace('status = "converged"', 'status = "budget"'))
    else:
        summary.write_text(original.replace('status = "budget"', 'status = "converged"'))
    with pytest.raises(ValueError):
        verify_equilibrium(card, folder)
