"""Independent validation of a terminal run-plan series or a set of queue shards."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
from pathlib import Path

import h5py
import numpy as np

from qcl_negf_contracts.artifacts import digest_value
from qcl_negf_contracts.messages import ContractError, scientific_plan
from .commits import decode_json, read_json, safe_path
from .current import _read_current_profile
from .export import _collect
from .model import canonical_bytes
from .native import _text, validate_native_handle, validate_operator_diagnostics
from .transport import (axis, check_paired_measure, check_series_observables, compare_values,
                        quantity, scalar, thermal_occupation)


def _science_fingerprint(plan):
    """Recreate the placement-independent transport-contract-v3 identity."""
    def normalized(value):
        if isinstance(value, dict):
            return {k: normalized(v) for k, v in value.items()}
        if isinstance(value, list):
            return [normalized(v) for v in value]
        if type(value) is float and value.is_integer() and -(2**63) <= value < 2**63:
            return int(value)
        return value

    executions = []
    for row in plan["executions"]:
        config = {k: v for k, v in row["resolved_configuration"].items()
                  if k not in ("run", "output", "study")}
        config["execution"] = {"solver_backend": config["execution"]["solver_backend"]}
        config["production"] = {"verify_fft_roundoff": config["production"]["verify_fft_roundoff"]}
        config["physical"] = {k: v for k, v in config["physical"].items()
                              if k not in ("field_bias", "voltage_per_period", "lattice_temperature", "lo_temperature")}
        executions.append({
            **{k: row[k] for k in ("id", "effective_inputs", "purpose", "repetition", "operation")},
            "inputs": config, "policies": {k: row["policies"][k] for k in ("scba_to_poisson", "voltage")},
        })
    points = [{k: v for k, v in row.items() if k not in ("effective_inputs", "branch", "branch_id")}
              for row in plan["points"]]
    science = normalized({"model_revision": plan["model_revision"], "executions": executions, "points": points})
    return hashlib.sha256(canonical_bytes(science)).hexdigest()


def _implementation(plan, series):
    planned, actual = plan["implementation"], series["executing_implementation"]
    if "toolchain" in planned and planned != actual:
        raise ValueError("executing implementation differs from the strict frozen build")
    result = {}
    for role in ("core", "runner"):
        if actual[role]["uuid"] != planned[role]["uuid"]:
            raise ValueError(f"{role} package UUID differs from the plan")
        before, after = (x[role].get("source_tree_sha256") for x in (planned, actual))
        if after is not None:
            digest_value(after)
        result[role] = {"planned_sha256": before, "executed_sha256": after,
                        "same_source": before == after if before and after else None}
    return result


@contextmanager
def _verified_file(path, digest, size=None):
    """Hash and inspect the same descriptor, including after an atomic replacement."""
    with path.open("rb") as stream:
        if (hashlib.file_digest(stream, "sha256").hexdigest() != digest_value(digest)
                or size is not None and stream.seek(0, 2) != size):
            raise ValueError(f"{path.name} differs from the committed size or SHA-256")
        stream.seek(0)
        yield stream


def _artifact(commit, role):
    matching = [item for item in commit.artifacts if item.role == role]
    if len(matching) != 1:
        raise ValueError(f"expected exactly one committed {role} artifact")
    return matching[0]


@contextmanager
def _point_file(root, row, commit, role, field):
    item = _artifact(commit, role)
    path = safe_path(commit.path.parent, item.path)
    if path != safe_path(root, row["data"][field]):
        raise ValueError(f"series {field} points outside the committed generation")
    with _verified_file(path, item.sha256, item.size) as stream, h5py.File(stream, "r") as handle:
        validate_native_handle(handle, role, item.schema, scientific_status=commit.value["scientific_status"])
        key = "point_identity_json" if role == "physics.full" else "identity_json"
        identity = decode_json(handle[f"metadata/{key}"][()])
        if identity != commit.value["identity"]:
            raise ValueError(f"{role} belongs to another point or attempt")
        if decode_json(handle["metadata/operating_point_json"][()]) != row["observables"]["operating_point"]:
            raise ValueError(f"{role} has a different operating point")
        if _text(handle["metadata"].attrs.get("quality", "")) != row["quality"]:
            raise ValueError(f"{role} has a different quality")
        yield handle


def _optical_peak(record, row, margin, edge_tolerance):
    energies = axis(quantity(record, "optical/photon_energy_eV", "photon_energy", "eV")[:], "photon energy")
    frequencies, gain, trusted, loss = (
        quantity(record, f"optical/{key}", "photon_energy", units, energies.shape)[:]
        for key, units in (("frequency_Hz", "Hz"), ("gain_per_m", "m^-1"),
                           ("trusted", "boolean"), ("edge_loss", "dimensionless")))
    compare_values("optical frequencies", frequencies, energies * 1.602176634e-19/(2*np.pi*1.054571817e-34))
    expected = (energies <= margin + 10*np.spacing(margin)) & (loss <= edge_tolerance)
    if (not np.isfinite(gain).all() or not np.isfinite(loss).all()
            or np.any(loss < 0) or not np.array_equal(expected, trusted) or not expected.any()):
        raise ValueError("invalid or empty trusted optical mask")
    eligible = np.flatnonzero(expected)
    index = eligible[np.argmax(gain[eligible])]
    peak = {"gain_peak_per_cm": float(gain[index])/100, "gain_peak_energy_eV": float(energies[index]),
            "gain_peak_frequency_Hz": float(frequencies[index])}
    for key, value in peak.items():
        compare_values(key, row["observables"][key], value)
    return peak


def _check_optics(root, execution, row, commit, analysis, state):
    optical = row["postprocessing"]["optical"]["status"]
    if optical != "completed":
        if execution["outputs"]["optical"] or optical != "not_requested" or any(
                key.startswith("gain_peak_") for key in row["observables"]):
            raise ValueError("requested optical response is missing, failed or pending")
        return None
    status = row["scientific_status"]
    if (not execution["outputs"]["optical"] or row["converged"] is not True
            or status["physical_candidate"] != "passed" or status["iterative_convergence"] != "passed"):
        raise ValueError("optical response has no accepted stationary source")
    margin = scalar(state, "numerical_inputs/M_E_eV", "eV")
    tolerance = float(execution["resolved_configuration"]["study"]["optical_edge_tolerance"])
    data = row["data"]
    if data["optical"] == data["analysis_physics"]:
        return _optical_peak(analysis, row, margin, tolerance)
    with _verified_file(safe_path(root, data["optical"]), data["optical_sha256"]) as stream, h5py.File(stream, "r") as record:
        validate_native_handle(record, "physics.analysis", "qcl-negf-optical-v4")
        if _text(record["metadata"].attrs.get("source_sha256", "")) != _artifact(commit, "physics.full").sha256:
            raise ValueError("optical response belongs to another stationary state")
        return _optical_peak(record, row, margin, tolerance)


def _check_method(config, passport, state):
    declared = {name: value for name, value in config["algorithms"].items()
                if name not in ("anderson", "low_rank")}
    for section in ("anderson", "low_rank"):
        declared.update({section + "_" + k: v for k, v in config["algorithms"][section].items()})
    declared["solver_backend"] = config["execution"]["solver_backend"]
    if any(passport["algorithms"].get(k) != v for k, v in declared.items()):
        raise ValueError("operating algorithms differ from the frozen configuration")
    models = config["physical_models"]
    if any(passport["physical_models"].get(k) != v for k, v in models.items() if k != "electron_electron"):
        raise ValueError("physical models differ from the frozen configuration")
    if passport["physical_models"]["electron_electron"]["mode"] != models["electron_electron"]["mode"]:
        raise ValueError("electron-electron model differs from the frozen configuration")
    channels = {"LO": "lo_phonon", "IFR": "interface_roughness", "acoustic": "acoustic_phonon",
                "impurity": "ionized_impurity", "alloy": "alloy_disorder"}
    for channel, field in channels.items():
        switch = state["numerical_inputs/scattering_" + channel][()]
        if switch not in (0, 1) or bool(switch) is not config["scattering"][field]:
            raise ValueError(f"{channel} switch differs from the frozen configuration")
    # A requested kernel can vanish identically. Check the actual channels
    # against the stored self-energies and forbid unrequested contributions.
    active = sorted(set(state["selfenergy_dimensionless"]) - {"embedding_total", "embedding_minus", "embedding_plus"})
    if active != passport["channels"] or any(not config["scattering"][channels[name]] for name in active):
        raise ValueError("active channels differ from the stored scattering mechanisms")


def _stationary(root, execution, row, commit):
    status = row["scientific_status"]
    assessment = row["observables"]["scientific_assessment"]
    if (assessment["stationary_candidate_accepted"] is not (status["physical_candidate"] == "passed")
            or assessment["iterative_converged"] is not (status["iterative_convergence"] == "passed")
            or (status["physical_candidate"] == "passed" and status["iterative_convergence"] != "passed")):
        raise ValueError("series scientific status conflicts with the stationary assessment")
    with (_point_file(root, row, commit, "physics.analysis", "analysis_physics") as analysis,
          _point_file(root, row, commit, "physics.full", "full_state") as state):
        if bool(state["metadata"].attrs["converged"]) is not row["converged"]:
            raise ValueError("series convergence differs from the full state")
        check_series_observables(analysis, {**row["observables"], "coordinates": row["coordinates"]})
        for key, path, units in (("voltage_per_period_V", "V_period_V", "V"),
                                 ("temperature_K", "T_L_K", "K"), ("lo_temperature_K", "T_LO_K", "K")):
            compare_values(key, row["coordinates"][key], scalar(state, "inputs/" + path, units))
        mesh = execution["effective_inputs"]["spatial_mesh"]
        faces_nm = check_paired_measure(analysis, state, mesh)
        passport = row["observables"]["operating_point"]
        if passport["schema"] != "qcl-negf-operating-point-v1":
            raise ValueError("unsupported operating point")
        _check_method(execution["resolved_configuration"], passport, state)
        for key in ("temperature_K", "lo_temperature_K", "voltage_per_period_V"):
            compare_values(key, passport[key], row["coordinates"][key])
        quantum = scalar(state, "inputs/hbar_omega_LO_eV", "eV")
        compare_values("LO quantum", passport["lo_quantum_eV"], quantum)
        compare_values("thermal LO occupation", passport["lo_bath_occupation"],
                       thermal_occupation(quantum, row["coordinates"]["lo_temperature_K"]))
        compare_values("period length", passport["period_length_m"], faces_nm[-1]*1e-9)
        compare_values("field", passport["field_V_per_m"], scalar(state, "inputs/F_bias_V_per_m", "V/m"))
        compare_values("voltage", passport["field_V_per_m"]*passport["period_length_m"],
                       row["coordinates"]["voltage_per_period_V"])
        if (passport["energy_nodes"] != len(state["grids_dimensionless/energy"])
                or passport["longitudinal_nodes"] != len(state["grids_dimensionless/qz"])
                or passport["energy_shift_discretization"] !=
                _text(state["numerical_inputs"].attrs["energy_shift_discretization"])):
            raise ValueError("operating point differs from native discretization")
        profile = _read_current_profile(state, block_bytes=8*1024**2)
        published = scalar(analysis, "observables/current_density_A_per_m2", "A/m^2")
        currents = profile["current_density"]
        error = abs(published - currents[-1])
        bound = profile["seam_roundoff_A_per_m2"][-1]
        if error > bound:
            raise ValueError("right seam current disagrees with independently integrated Green state")
        sheet = scalar(analysis, "observables/sheet_density_per_m2", "m^-2")
        sheet_error = abs(sheet - profile["sheet_density_per_m2"])
        if sheet_error > profile["sheet_roundoff_per_m2"]:
            raise ValueError("sheet density disagrees with independently integrated Green state")
        volume = np.asarray(profile["density_per_m3"])
        length = scalar(state, "scales/L0_m", "m")
        native = quantity(state, "state_dimensionless/density", "z", "1", volume.shape)[:] / length**3
        for observed in (native, analysis["observables/density_per_m3"][:]):
            if not np.all(np.abs(observed - volume) <= profile["density_roundoff_per_m3"]):
                raise ValueError("volume density disagrees with independently integrated Green state")
        peak = _check_optics(root, execution, row, commit, analysis, state)
        return {"current_density_A_per_m2": published, "seam_error_A_per_m2": error,
                "seam_roundoff_bound_A_per_m2": bound, "faces": len(currents),
                "maximum_abs_current_A_per_m2": max(map(abs, currents)),
                "current_span_A_per_m2": max(currents) - min(currents),
                "sheet_density_per_m2": sheet, "sheet_error_per_m2": sheet_error,
                "sheet_roundoff_bound_per_m2": profile["sheet_roundoff_per_m2"],
                "optical_peak": peak}


def _verify_shard(root):
    plan = scientific_plan(read_json(safe_path(root, "scientific_plan.json"))[0])
    fingerprint = hashlib.sha256(canonical_bytes({k: v for k, v in plan.items() if k != "fingerprint"})).hexdigest()
    if plan["fingerprint"] != fingerprint:
        raise ValueError("frozen plan SHA-256 differs")
    if plan["scientific_fingerprint"] != _science_fingerprint(plan):
        raise ValueError("scientific fingerprint differs from the frozen configuration")
    commits, coverage, series = _collect(root)
    if not series or series["status"] not in ("completed", "completed_with_warnings"):
        raise ValueError("series did not complete successfully")
    if (series["plan_fingerprint"] != fingerprint
            or series["plan_scientific_fingerprint"] != plan["scientific_fingerprint"]):
        raise ValueError("series belongs to a different plan")
    implementation = _implementation(plan, series)
    by_sha = {commit.sha256: commit for commit in commits}
    selected = series.get("selected_execution_id")
    executions = {e["id"]: e for e in plan["executions"] if selected is None or e["id"] == selected}
    points = [p for p in plan["points"] if p["execution_id"] in executions]
    if (not points or len(points) != series["expected_point_count"]
            or series["available_point_count"] != len(series["points"])
            or [p["id"] for p in points] != [p["id"] for p in series["points"]]):
        raise ValueError("terminal series differs from planned point order or multiplicity")
    result = []
    for expected, row, entry in zip(points, series["points"], coverage, strict=True):
        if row["status"] not in ("completed", "completed_with_warnings"):
            raise ValueError("unfinished point in terminal series")
        if (row["execution_id"] != expected["execution_id"]
                or any(row["coordinates"][key] != expected[key] for key in
                       ("temperature_K", "lo_temperature_K", "voltage_per_period_V", "branch_id", "order", "branch"))):
            raise ValueError("series point coordinates differ from the frozen plan")
        digest = digest_value(row["data"].get("result_commit_sha256"))
        if digest != entry["commit_sha256"]:
            raise ValueError("series point commit SHA-256 differs")
        commit = by_sha[digest]
        if commit.value["quality"] != row["quality"]:
            raise ValueError("series quality differs from the committed point")
        execution = executions[row["execution_id"]]
        summary = {k: row[k] for k in ("id", "execution_id", "status", "quality", "converged",
                                      "scientific_status", "coordinates")}
        summary["commit_sha256"] = digest
        if execution["operation"] == "stationary":
            summary.update(_stationary(root, execution, row, commit))
        else:
            item = _artifact(commit, "science.comparison")
            with _verified_file(safe_path(commit.path.parent, item.path), item.sha256, item.size) as stream:
                validate_operator_diagnostics(decode_json(stream.read()), row["scientific_status"])
        result.append(summary)
    return plan, result, implementation


def verify_series(roots: list[Path], *, figures: Path | None = None):
    """Check selected executions. An absent queue shard remains an explicit gap."""
    if not roots:
        raise ValueError("at least one result directory is required")
    rows = {}
    fingerprint = None
    implementations = []
    try:
        for root in roots:
            plan, points, implementation = _verify_shard(root.resolve())
            implementations.append(implementation)
            if fingerprint is not None and fingerprint != plan["fingerprint"]:
                raise ValueError("cannot combine executions from different plans")
            fingerprint = plan["fingerprint"]
            for point in points:
                if point["id"] in rows:
                    raise ValueError("duplicate point ID across executions")
                rows[point["id"]] = point
    except (KeyError, TypeError, IndexError) as error:
        raise ContractError(f"malformed scientific record: {error}", "corrupt_result") from error
    ordered = [rows[p["id"]] for p in plan["points"] if p["id"] in rows]
    missing = [p["id"] for p in plan["points"] if p["id"] not in rows]
    result = {"plan_fingerprint": fingerprint, "verified_points": ordered,
              "implementation_by_shard": implementations,
              "plan_source_hashes_present": all("source_tree_sha256" in plan["implementation"][k]
                                                for k in ("runner", "core")),
              "missing_point_ids": missing, "all_points_present": not missing}
    if figures is not None:
        from .render import materialize_series
        result["figures"] = materialize_series(
            [{**point, "observables": {"current_density_A_per_m2": point.get("current_density_A_per_m2")}}
             for point in ordered], figures)
    return result
