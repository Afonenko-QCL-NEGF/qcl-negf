"""Independently verify and classify returned V843 operator measurements."""

import argparse
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import shutil
from tempfile import TemporaryFile
import re
import tomllib
from zipfile import ZipFile


HERE = Path(__file__).resolve().parent
PROTOCOL = tomllib.loads((HERE / "protocol.toml").read_text())
CASE_INVENTORY = json.loads((HERE / "cases.json").read_text())
CASE_ROWS = CASE_INVENTORY["cases"] if isinstance(CASE_INVENTORY, dict) else CASE_INVENTORY
ID = re.compile(r"[A-Z0-9_]+\Z")
SHA256 = re.compile(r"[0-9a-f]{64}\Z")
MAX_ENTRY_BYTES = 192 * 1024**2
MAX_TOML_BYTES = 24 * 1024**2


class MissingMeasurement(ValueError):
    """The process returned a packet but omitted a scientific observation."""


@dataclass(frozen=True)
class Packet:
    path: Path
    receipt: dict
    measurement: dict | None
    sha256: str


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def metric(value, label):
    require(isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value), f"Invalid numeric measurement {label}")
    return value


def hash_stream(stream):
    sha = hashlib.sha256()
    while chunk := stream.read(1024**2):
        sha.update(chunk)
    return sha.hexdigest()


def packet(path, *, source_sha256=None):
    with path.open("rb") as source:
        sha = hash_stream(source)
    with ZipFile(path) as zip_:
        entries = zip_.infolist()
        require(len(entries) <= 32 and len({item.filename for item in entries}) == len(entries),
                "Too many or repeated ZIP entries")
        require(all(item.file_size <= MAX_ENTRY_BYTES and "/" not in item.filename
                    and "\\" not in item.filename for item in entries), "Invalid ZIP entry")
        receipt = json.loads(zip_.read("status.json"))
        require(receipt["schema"] == "v843-worker-receipt-v1", "Wrong receipt schema")
        case = receipt["case_id"]
        attempt = receipt["attempt"]
        require(ID.fullmatch(case) and isinstance(attempt, int) and attempt >= 1,
                "Bad case identity")
        require(path.name == f"{case}.a{attempt:02}.zip", "Case/attempt differs from the name")
        require(receipt["family"] == case.split("_", 1)[0] or case.startswith("READY_"),
                "Wrong family in receipt")
        if source_sha256 is not None:
            require(receipt["source_sha256"] == source_sha256, "Unexpected frozen archive")
        for name, digest in receipt["artifacts"].items():
            require(bool(SHA256.fullmatch(digest)), f"Malformed checksum of {name}")
            with zip_.open(name) as stream:
                require(hash_stream(stream) == digest, f"Artifact hash mismatch for {name}")
        if not receipt["ok"]:
            return Packet(path, receipt, None, sha)
        for item in ("case_sha256", "source_sha256"):
            require(receipt[item] == receipt[f"{item}_observed"], f"Identity mismatch at {item}")
        require(receipt["classification"] == "completed", "Inconsistent process receipt")
        if "result.toml" not in receipt["artifacts"]:
            raise MissingMeasurement("missing result.toml")
        require(receipt["result_sha256"] == receipt["artifacts"]["result.toml"],
                "Receipt result hash mismatch")
        require(zip_.getinfo("result.toml").file_size <= MAX_TOML_BYTES, "Oversize result TOML")
        result = tomllib.loads(zip_.read("result.toml").decode("utf-8"))
        return Packet(path, receipt, result, sha)


def classify_quadrature(error, refinement, limit, refinement_limit):
    if abs(error - limit) <= refinement or refinement >= refinement_limit:
        return "unresolved"
    return "pass" if error <= limit else "reject"


def q_hdf5(item, fields):
    import h5py
    import numpy as np

    with ZipFile(item.path) as archive, archive.open("measurement.h5") as member, TemporaryFile() as tmp:
        shutil.copyfileobj(member, tmp, length=1024**2)
        tmp.seek(0)
        with h5py.File(tmp) as h5:
            require(h5["schema"].asstr()[()] == "v843-fullq-observables/1", "Wrong Q HDF5 schema")
            require(h5["case_id"].asstr()[()] == item.receipt["case_id"], "Wrong Q HDF5 case")
            names = list(h5["field_names"].asstr()[:])
            require(names == [field["name"] for field in fields], "Wrong Q HDF5 field axis")
            weights = h5["radial_weights_core"][:]
            k = h5["radial_k_nm_inverse"][:]
            require(weights.shape == k.shape == (17,) and np.all(weights > 0) and np.all(np.isfinite(weights)),
                    "Wrong Q HDF5 radial measure")
            np.testing.assert_allclose(k, np.linspace(0, 0.6, 17), atol=1e-12, rtol=0)
            rule = item.measurement["quadrature"]
            np.testing.assert_allclose(h5["angular_nodes_rad"][:], rule["angles_rad"], atol=0, rtol=0)
            np.testing.assert_allclose(h5["angular_weights_normalized"][:], rule["normalized_weights"], atol=0, rtol=0)
            raw = h5["test_fields_local_Q_real"]
            imag = h5["test_fields_local_Q_imag"]
            require(raw.shape == imag.shape == (2, 17, 30, 30), "Wrong Q test-field shape")
            amplitude = 1.0 + 0.5 * np.cos(np.linspace(0.0, math.pi, 30))
            expected_diagonal = ((1.0 + k[:, None]/k[-1]) * (amplitude/amplitude.sum()))
            expected = np.zeros((17, 30, 30))
            indices = np.arange(30)
            expected[:, indices, indices] = expected_diagonal
            diagonal = raw[0]
            require(np.count_nonzero(imag[0]) == 0, "Imaginary diagonal test field")
            defect = np.linalg.norm(diagonal - expected)/np.linalg.norm(expected)
            require(defect <= PROTOCOL["q"]["algebra_relative"], "Diagonal field changed")
            for i, name in enumerate(("diagonal", "coherent")):
                words = np.empty((*raw[i].shape, 2), dtype="<f8")
                words[..., 0], words[..., 1] = raw[i], imag[i]
                require(hashlib.sha256(words.tobytes()).hexdigest()
                        == item.measurement["input"][f"local_{name}_frames_sha256"],
                        "Serialized Q test field differs from recorded identity")
            counts = h5["kernel_evaluations_by_pair"][:]
            require(counts.shape == (17, 17) and np.all(counts == len(rule["angles_rad"])),
                    "Wrong Q HDF5 kernel budget")
            for i, field in enumerate(fields):
                def action(name):
                    real = h5[f"action/{name}_real"]
                    imag = h5[f"action/{name}_imag"]
                    require(real.shape == imag.shape == (2, 17, 30, 30), "Wrong Q action shape")
                    return real[i] + 1j * imag[i]

                def norm(array):
                    return np.sqrt(np.dot(weights, np.sum(np.abs(array)**2, axis=(-1, -2))))

                core = action("core")
                for name, fine_n, coarse_n in (("updated", 4096, 2048), ("historical", 2048, 1024)):
                    fine = action(f"reference_uniform_{fine_n}")
                    coarse = action(f"reference_uniform_{coarse_n}")
                    expected = field[name]
                    np.testing.assert_allclose([norm(core-fine), norm(fine), norm(coarse-fine)],
                                               [expected[key] for key in ("absolute", "reference_norm", "refinement_absolute")],
                                               rtol=1e-9, atol=1e-25)
                pairs = h5["pairs/updated/relative"]
                require(pairs.shape == (2, 17, 17), "Wrong Q pair matrix shape")
                values = pairs[i]
                require(np.isfinite(values).all(), "Nonfinite Q pair diagnostic")
                incoming, outgoing = np.unravel_index(values.argmax(), values.shape)
                worst = field["worst_pair"]
                require((outgoing + 1, incoming + 1) == (worst["outgoing_index"], worst["incoming_index"]),
                        "Wrong Q worst radial pair")
                np.testing.assert_allclose([values[incoming, outgoing], values[-1, -1]],
                                           [worst["relative"], field["endpoint_pair"]["relative"]], rtol=1e-12)


def q_outcome(item, *, verify_hdf5=False):
    result, receipt = item.measurement, item.receipt
    protocol = PROTOCOL["q"]
    frozen_inputs = {"frozen_plan_sha256": protocol["source_plan_sha256"],
                     "historical_basis_sha256": protocol["source_basis_sha256"],
                     **{key: protocol[key] for key in ("coordinate_frame_sha256", "local_coherent_frames_sha256")}}
    require(all(result["input"][key] == want for key, want in frozen_inputs.items()), "Wrong frozen Q inputs")
    runtime_kernel = result["runtime"].get("kernel", result["runtime"].get("operating_system"))
    linux_diagonal = protocol["local_diagonal_frames_sha256"]
    windows_diagonal = protocol["validated_windows_diagonal_frames_sha256"]
    diagonal = result["input"]["local_diagonal_frames_sha256"]
    if runtime_kernel in ("NT", "Windows", "WINDOWS"):
        require(diagonal in {windows_diagonal, linux_diagonal}, "Unverified Windows diagonal-field realization")
    elif runtime_kernel in ("Linux", "LINUX"):
        require(diagonal == linux_diagonal, "Linux diagonal input differs from preflight")
    else:
        require(diagonal == linux_diagonal, "Unverified diagonal-field realization")
    if receipt["case_id"] == "Q_REF":
        require(result["schema"] == "v843-fullq-reference/1", "Wrong Q reference schema")
        require(result["references_h5_sha256"] == receipt["artifacts"]["references.h5"],
                "Q reference auxiliary hash mismatch")
        require(result["science_status"] == "pass", "Reference serialization check failed")
        require(result["reference_shape_julia"] == [30, 30, 17, 17, 2, 3]
                and result["reference_nodes"] == [1024, 2048, 4096]
                and result["actual_distinct_kernel_evaluations_per_pair"] == 4096, "Wrong Q reference grid")
        if verify_hdf5:
            import h5py
            import numpy as np

            with ZipFile(item.path) as archive, archive.open("references.h5") as member, TemporaryFile() as tmp:
                shutil.copyfileobj(member, tmp, length=1024**2)
                tmp.seek(0)
                with h5py.File(tmp) as h5:
                    require(list(h5["node_counts"][:]) == [1024, 2048, 4096], "Wrong Q reference nodes")
                    for part in ("real", "imag"):
                        dataset = h5[f"pair_action_{part}"]
                        require(dataset.shape == (3, 2, 17, 17, 30, 30), "Wrong Q reference array shape")
                        require(all(np.isfinite(dataset[i]).all() for i in range(3)), "Nonfinite Q reference")
        return "reference_ready", {}

    require(result["schema"] == "v843-fullq-measurement/1", "Wrong Q measurement schema")
    require(result["case_id"] == receipt["case_id"], "Unexpected Q case ID")
    source_case = HERE / "q_cases" / f"{result['case_id']}.toml"
    require(result["case_sha256"] == hashlib.sha256(source_case.read_bytes()).hexdigest(),
            "Q worker measured a different quadrature case")
    require(result["measurement_h5_sha256"] == receipt["artifacts"]["measurement.h5"],
            "Q auxiliary measurement hash mismatch")
    angular = result["quadrature"]
    frozen_path = HERE / "inputs/q_angles.toml"
    if frozen_path.exists():
        frozen = tomllib.loads(frozen_path.read_text())["rules"][result["case_id"]]
        for name in ("angles_rad", "normalized_weights", "sectors", "sector_half_width_rad"):
            require(angular[name] == frozen[name], f"Frozen quadrature changed at {name}")
    require(len(angular["angles_rad"]) == angular["actual_kernel_evaluations_per_pair"]
            and len(angular["angles_rad"]) == len(angular["normalized_weights"]), "Q kernel budget mismatch")
    require(all(weight > 0 for weight in angular["normalized_weights"])
            and math.isclose(math.fsum(angular["normalized_weights"]), 1.0, abs_tol=1e-14), "Q normalized weights changed")
    fields = result.get("fields", [])
    if len(fields) != 2 or {field["name"] for field in fields} != {"local diagonal", "local coherent"}:
        raise MissingMeasurement("Q diagonal and coherent fields are both required")
    if verify_hdf5:
        try:
            q_hdf5(item, fields)
        except AssertionError as error:
            raise ValueError(f"Q HDF5 differs from summary: {error}") from error
    results = {}
    for field in fields:
        defects = [metric(field[key], key) for key in ("same_discretization_relative",
                   "hermiticity_relative", "packed_vs_sum_pairs_relative", "same_discretization_worst_pair_relative")]
        defects.append(-metric(field["minimum_psd_relative"], "minimum_psd_relative"))
        algebra_ok = max(defects) <= protocol["algebra_relative"]
        if receipt["case_id"] == "Q_U128":
            algebra_ok &= metric(field["dag154_reproduction_absolute_difference"], "DAG 154 baseline") <= protocol["algebra_relative"]
        metrics = {}
        for name in ("updated", "historical", "worst_pair", "endpoint_pair"):
            saved = field[name]
            for k in ("absolute", "reference_norm", "relative", "refinement_relative"):
                metric(saved[k], f"{name}.{k}")
            threshold = protocol["worst_pair_limit" if name.endswith("pair")
                                 else "weighted_action_limit"]
            status = classify_quadrature(saved["relative"], saved["refinement_relative"],
                                         threshold, protocol["reference_refinement_limit"])
            metrics[name] = {**saved, "reader_status": status}
        results[field["name"]] = {"algebra_ok": algebra_ok, **metrics}
    weighted = [value["updated"]["reader_status"] for value in results.values()]
    if not all(value["algebra_ok"] for value in results.values()):
        status = "scientific_algebra_reject"
    elif "reject" in weighted:
        status = "scientific_reject"
    elif "unresolved" in weighted:
        status = "scientific_unresolved"
    else:
        status = "scientific_pass"
    return status, results


def h_measurements(item):
    row = item.measurement
    require(row["schema"] == "v843-common-anchor-h-v1", "Wrong H measurement schema")
    expected_id = f"H_B{row['periods']}_R{row['rank']}_Z{row['nodes_per_period']}"
    require(expected_id == item.receipt["case_id"], "Wrong H case parameters")
    settings = PROTOCOL["h"]
    require(row["physical_scale_eV"] == settings["physical_scale_eV"], "Wrong H scale")
    require(row["anchor"]["sha256"] == settings["anchor_sha256"], "Unexpected H anchor")
    require(row["anchor"]["central_alignment"]["status"] in {"pass", "unresolved"}, "Invalid central alignment")
    data = {"historical_comparison": row["historical_comparison"],
            "central_alignment": row["anchor"]["central_alignment"],
            "coordinate_action_gate": row["coordinate_action_gate"]}
    for sign in ("minus", "plus"):
        pair = row["pairs"][sign]
        rings = pair["k_results"]
        if len(rings) != settings["radial_nodes"]:
            raise MissingMeasurement(f"{sign}: expected all original H radial nodes")
        clipping = metric(pair["anchor_clipped_probability_fraction"], "anchor clipping")
        require(-1e-14 <= clipping <= 1, "Invalid clipped probability")
        require(pair["anchor_alignment_status"] in {"pass", "unresolved"}, "Invalid alignment status")
        records = []
        for ring in rings:
            low = ring["common_L"]
            records.append({
                "k_nm_inv": metric(ring["k_nm_inverse"], "radial k"),
                "neighbor_eV": metric(low["neighbor_minus_translated"]["abs_frobenius_eV"], "LL"),
                "pure_shift_eV": metric(low["pure_shift"]["abs_frobenius_eV"], "pure shift"),
                "coordinate_eV": metric(low["coordinate_action_discrepancy_eV"], "LL oracle"),
                "historical": ring["historical"],
                "added_blocks": {key: value for key, value in ring["added_blocks"].items()
                                 if key in ("status", "residual_squared_LL_LJ_plus_JL_JJ_eV2",
                                            "residual_squared_total_eV2", "singular_values_J_overlap")},
                "local_probe_connected_vs_disconnected": {frame: row["connected_vs_disconnected"]
                                                           for frame, row in ring["gaussian_local"].items()},
            })
        require(all(math.isclose(record["k_nm_inv"], 0.6*i/16, abs_tol=1e-12, rel_tol=0)
                    for i, record in enumerate(records)), "Wrong H radial axis")
        data[sign] = {"rings": records, "clipping": clipping,
                      "alignment": pair["anchor_alignment_status"]}
    return data


def result_entry(path, source_sha256, *, verify_hdf5=False):
    try:
        item = packet(path, source_sha256=source_sha256)
        result = {"packet": str(path), "sha256": item.sha256, "receipt": item.receipt}
        if item.measurement is None:
            return {**result, "status": "technical", "error": item.receipt.get("error")}
        if item.receipt["case_id"].startswith("READY_"):
            return {**result, "status": "fixture", "data": item.measurement}
        if item.receipt["family"] == "H":
            data = h_measurements(item)
            gate = data["coordinate_action_gate"]
            historical = data["historical_comparison"]
            expected_historical = item.receipt["case_id"] in ("H_B11_R11_Z288", "H_B11_R14_Z288")
            if expected_historical and historical["status"] not in ("matched", "mismatch"):
                raise MissingMeasurement("H historical baseline comparison")
            if gate["status"] != "pass" or historical["status"] == "mismatch":
                status = "scientific_algebra_reject"
            elif data["central_alignment"]["status"] != "pass" or any(
                    data[sign]["alignment"] != "pass" for sign in ("minus", "plus")):
                status = "scientific_unresolved"
            else:
                status = "operator_measured"
        else:
            status, data = q_outcome(item, verify_hdf5=verify_hdf5)
        return {**result, "status": status, "data": data}
    except (MissingMeasurement, KeyError) as error:
        return {"packet": str(path), "status": "missing_measurement", "error": str(error)}
    except (OSError, ValueError, TypeError, ImportError) as error:
        return {"packet": str(path), "status": "technical", "error": str(error)}


def resolve_contrast(coarse, fine, bound):
    resolution = abs(coarse - fine) + bound
    direction = "unresolved"
    if abs(coarse) > resolution and coarse * fine > 0:
        direction = "decreases" if coarse < 0 else "increases"
    return {"delta_Z288": coarse, "delta_Z384": fine, "resolution": resolution,
            "direction": direction}


def h_window_contrasts(report):
    def lookup(b, r, z, sign, k):
        entry = report.get(f"H_B{b}_R{r}_Z{z}", {})
        pair = entry.get("data", {}).get(sign, {})
        if entry.get("status") != "operator_measured" or pair.get("alignment") != "pass":
            return None
        ring = next(row for row in pair["rings"] if math.isclose(row["k_nm_inv"], k, abs_tol=1e-12))
        return {**ring, "clipping": pair["clipping"]}

    result = []
    settings = PROTOCOL["h"]
    k = settings["primary_k_nm_inv"]
    for rank in settings["ranks"]:
        for sign in ("minus", "plus"):
            needed = [lookup(b, rank, z, sign, k) for z in (288, 384) for b in (11, 15)]
            if any(row is None for row in needed):
                continue
            original, expanded, original_fine, expanded_fine = needed
            eV_bound = sum(row["coordinate_eV"] for row in needed)
            eV_bound += settings["old_algebra_relative"] * settings["physical_scale_eV"]
            clipping_bound = settings["old_algebra_relative"]
            contrast = {}
            for key, bound in (("neighbor_eV", eV_bound), ("pure_shift_eV", eV_bound),
                               ("clipping", clipping_bound)):
                contrast[key] = resolve_contrast(expanded[key] - original[key],
                                                 expanded_fine[key] - original_fine[key], bound)
            result.append({"rank": rank, "direction": sign, "k_nm_inv": k,
                           "B11_to_B15": contrast,
                           "supports_boundary": all(value["direction"] == "decreases"
                                                    for value in contrast.values())})
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("returned", type=Path)
    cli.add_argument("--source-sha256")
    cli.add_argument("--out", type=Path)
    cli.add_argument("--verify-hdf5", action="store_true", help="recompute Q norms from the primary arrays")
    args = cli.parse_args()
    entries = {}
    for path in sorted(args.returned.glob("*.zip")):
        case = path.name.split(".", 1)[0]
        entries.setdefault(case, []).append(result_entry(path, args.source_sha256, verify_hdf5=args.verify_hdf5))
    selected = {}
    for case, attempts in entries.items():
        ordered = sorted(attempts, key=lambda a: a.get("receipt", {}).get("attempt", 0), reverse=True)
        complete = [a for a in ordered if a["status"] not in ("technical", "missing_measurement")]
        selected[case] = (complete or ordered)[0]
    expected = {row["id"] for row in CASE_ROWS}
    report = {"cases": selected, "missing_cases": sorted(expected - entries.keys()),
              "multiple_attempts": {case: values for case, values in entries.items() if len(values) > 1},
              "h_window_contrasts": h_window_contrasts(selected)}
    data = json.dumps(report, indent=2, allow_nan=False) + "\n"
    if args.out:
        args.out.write_text(data, encoding="utf-8")
    else:
        print(data, end="")


if __name__ == "__main__":
    main()
