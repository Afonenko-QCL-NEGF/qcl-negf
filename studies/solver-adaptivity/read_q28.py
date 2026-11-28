"""Check the published Q28 input or independently read a linked result directory."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import tomllib

import h5py
import numpy as np
from qcl_negf_results.current import linked_current_profile
from qcl_negf_results.linked_restart import read_linked_restart


def verify_input(path: Path) -> dict:
    receipt = Path(__file__).resolve().parent.parent / (
        "v843-discretization/evidence/run-525/summary.json"
    )
    published = json.loads(receipt.read_text())
    case = next(item for item in published["cases"] if item["case"] == "a2-s32_n256-a35")
    with path.open("rb") as stream:
        sha = hashlib.file_digest(stream, "sha256").hexdigest()
    if sha != case["file_sha256"]["checkpoint.h5"]:
        raise ValueError("checkpoint.h5 does not match the published DAG 525 receipt")
    with h5py.File(path) as file:
        if file["next_sha256"].asstr()[()] != case["observation"]["next_sha256"]:
            raise ValueError("published mixed source identifier differs")
        for name, shape in case["hdf5_shapes_disk"].items():
            if file[name].shape != tuple(shape):
                raise ValueError(f"published {name} shape differs")
    return {"dag": published["dag_id"], "case": case["case"], "checkpoint_sha256": sha,
            "next_sha256": case["observation"]["next_sha256"]}


def read_action(path: Path, receipt: dict) -> tuple:
    with h5py.File(path) as file:
        payload = file["binding_toml"].asstr()[()]
        binding = tomllib.loads(payload)
        if binding.get("schema") != "qcl-negf-linked-lo-action/v1" or binding.get("channel") != "LO":
            raise ValueError("unsupported LO action representation")
        if binding.get("julia_order") != ["packed_hermitian", "kinetic_component", "energy", "ring"]:
            raise ValueError("unknown LO action axes")
        arrays = tuple(np.asarray(file[name], dtype="<f8", order="C") for name in
                       ("energy", "energy_weights", "radial_weights", "lo_action"))
        digest = hashlib.sha256(payload.encode() + b"\0")
        for array in arrays:
            if not np.isfinite(array).all():
                raise ValueError("nonfinite LO action data")
            digest.update(array)
        if digest.hexdigest() != file["action_sha256"].asstr()[()] or digest.hexdigest() != receipt["sha256"]:
            raise ValueError("LO action content differs from its receipt")
    axis, energy_weights, radial_weights, field = arrays
    if (axis.ndim != 1 or len(axis) < 2 or energy_weights.shape != axis.shape
            or radial_weights.ndim != 1 or not len(radial_weights)
            or field.ndim != 4 or field.shape[:3] != (len(radial_weights), len(axis), 2)
            or np.any(np.diff(axis) <= 0) or np.any(energy_weights <= 0) or np.any(radial_weights <= 0)):
        raise ValueError("invalid LO action arrays")
    return binding["input_id"], axis, radial_weights, field


def read_case(root: Path, name: str) -> tuple:
    result_path = root / f"{name}.json"
    result = json.loads(result_path.read_text())
    current = linked_current_profile(result_path)
    recorded = result["metrics"]["projected_fresh"]["raw_profile_A_cm2"]
    if not np.allclose(current["current_density"], recorded, rtol=1e-10, atol=1e-8):
        raise ValueError(f"{name} independently reconstructed current differs")
    action = read_action(root / f"{name}.lo.h5", result["lo_action"])
    if action[0] != current["active_input_id"]:
        raise ValueError(f"{name} current and LO inputs differ")
    state_path = root / f"{name}.h5"
    if state_path.exists():
        state = read_linked_restart(state_path)
        if state["state_sha256"] != result["linked_step"]["receipt"]["state_sha256"]:
            raise ValueError(f"{name} saved state differs from its run receipt")
    return result, current, action


def compare(candidate: tuple, reference: tuple, *, require_matching_input=True) -> dict:
    _, j_test, (test_id, test_axis, test_wk, test_lo) = candidate
    _, j_ref, (ref_id, ref_axis, ref_wk, ref_lo) = reference
    if ((require_matching_input and test_id != ref_id) or j_test["z_nm"] != j_ref["z_nm"]
            or not np.array_equal(test_wk, ref_wk)
            or test_axis[0] != ref_axis[0] or test_axis[-1] != ref_axis[-1]
            or test_lo.shape[-1] != ref_lo.shape[-1]):
        raise ValueError("inputs, physical cuts, LO rank, energy band or radial weights differ")
    mapped = np.empty_like(ref_lo)
    rank = math.isqrt(ref_lo.shape[-1])
    if rank**2 != ref_lo.shape[-1]:
        raise ValueError("invalid packed Hermitian rank")
    for k,c,i in np.ndindex(len(ref_wk),2,rank**2):
        mapped[k,:,c,i] = np.interp(ref_axis,test_axis,test_lo[k,:,c,i])
    packed_metric = np.r_[np.ones(rank), np.full(rank**2-rank,2.0)]
    error = np.sqrt(((mapped-ref_lo)**2) @ packed_metric)
    scale = np.sqrt((ref_lo**2) @ packed_metric)
    with np.errstate(divide="ignore",invalid="ignore"):
        relative = np.divide(error,scale,out=np.zeros_like(error),where=scale >= 1e-14)
    current_error = np.abs(np.asarray(j_test["current_density"])-j_ref["current_density"])
    return {
        "max_lo_abs_LG_dimensionless": error.max(axis=(0,1)).tolist(),
        "max_lo_rel_LG_above_floor": relative.max(axis=(0,1)).tolist(),
        "max_lo_abs_LG_below_floor": np.where(scale < 1e-14,error,0).max(axis=(0,1)).tolist(),
        "lo_reference_floor": 1e-14,
        "lo_absolute_tolerance_below_floor": 1e-16,
        "lo_relative_tolerance_above_floor": 0.01,
        "max_current_error_A_cm2": float(current_error.max()),
        "current_error_on_seams_A_cm2": current_error[[0,-1]].tolist(),
        "current_tolerance_A_cm2": 1.0,
    }


def compare_kernels(candidate: tuple, reference: tuple) -> dict:
    def origin(record):
        event = record[0]
        continuation = event["continuation"]
        initial_id = event["input"]["id"]
        active_id = event["active_input_id"]
        transition = event.get("kernel_transition")
        if transition is None:
            if initial_id != active_id:
                raise ValueError("unrecorded change of the active linked input")
        elif (transition["from_input_id"] != initial_id or transition["target_input_id"] != active_id
              or transition["source_step"] != continuation["source_step"]):
            raise ValueError("kernel transition receipt differs from the restored input")
        return initial_id, continuation["source_step"], continuation["state_sha256"]

    if origin(candidate) != origin(reference):
        raise ValueError("kernel comparison requires the same sealed source and logical step")
    return compare(candidate,reference,require_matching_input=False)


def compare_mesh(candidate: tuple, reference: tuple) -> dict:
    test_event, test_current, (_, test_axis, test_weights, _) = candidate
    ref_event, ref_current, (_, ref_axis, ref_weights, _) = reference
    if any(test_event["continuation"][key] != ref_event["continuation"][key]
           for key in ("source_step", "state_sha256")):
        raise ValueError("mesh comparison requires the same sealed source and logical step")
    key = "source_geometry_model_sha256"
    if (test_event["input"][key] != ref_event["input"][key]
            or test_axis[0] != ref_axis[0] or test_axis[-1] != ref_axis[-1]):
        raise ValueError("mesh comparison requires the same declared physics and energy band")
    source_cuts = np.asarray(ref_current["z_nm"])
    target_cuts = np.asarray(test_current["z_nm"])
    locations = np.searchsorted(target_cuts,source_cuts).clip(0,len(target_cuts)-1)
    left = np.maximum(0,locations-1)
    locations = np.where(abs(target_cuts[left]-source_cuts) < abs(target_cuts[locations]-source_cuts),
                         left,locations)
    tolerance = 16*np.finfo(float).eps*max(abs(target_cuts).max(),np.ptp(target_cuts))
    if (len(np.unique(locations)) != len(source_cuts)
            or not np.all(abs(target_cuts[locations]-source_cuts) <= tolerance)):
        raise ValueError("target current does not contain all reference cuts")
    difference = np.asarray(test_current["current_density"])[locations]-ref_current["current_density"]
    return {
        "num_reference_cuts": len(source_cuts),
        "max_raw_current_difference_A_cm2": float(abs(difference).max()),
        "signed_seam_differences_A_cm2": difference[[0,-1]].tolist(),
        "source_radial_measure": float(sum(ref_weights)),
        "target_radial_measure": float(sum(test_weights)),
        "radial_measure_difference": float(sum(test_weights)-sum(ref_weights)),
        "transitions": test_event.get("linked_step"),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode",required=True)
    for mode in ("input","results"):
        modes.add_parser(mode).add_argument("path",type=Path)
    for mode in ("linked-results","mesh-results","kernel-results"):
        linked = modes.add_parser(mode)
        linked.add_argument("path",type=Path)
        linked.add_argument("--reference",required=True)
        linked.add_argument("--case",action="append",required=True)
    args = parser.parse_args()
    if args.mode == "input":
        report = verify_input(args.path)
    elif args.mode in ("linked-results","mesh-results","kernel-results"):
        reference = read_case(args.path,args.reference)
        compare_cases = {"linked-results":compare,"mesh-results":compare_mesh,
                         "kernel-results":compare_kernels}[args.mode]
        report = {
            f"{name} / {args.reference}": compare_cases(read_case(args.path,name),reference)
            for name in args.case
        }
    else:
        names = ("fixed","uniform","uniform_check","direct_lo","direct_lo_check",
                 "local","uniform_storage","direct_lo_storage","direct_lo_storage_check",
                 "local_storage","local_storage_restart")
        results = {name: read_case(args.path,name) for name in names}
        pairs = [("direct_lo","direct_lo_check"), ("fixed","uniform_check"),
                 ("uniform","uniform_check"), ("local","direct_lo_check"),
                 ("uniform_storage","local"), ("local_storage","local"),
                 ("direct_lo_storage","direct_lo_storage_check"),
                 ("local","direct_lo_storage_check"), ("uniform_storage","direct_lo_storage_check"),
                 ("local_storage","direct_lo_storage_check")]
        report = {f"{a} / {b}":compare(results[a],results[b]) for a,b in pairs}
        coarse = results["local"][0]["metrics"]["projected_input"]
        fine = results["uniform_storage"][0]["metrics"]["projected_input"]
        controls = ("sample_count_by_ring","pole_count_by_ring","per_ring_raw_sheet_cm2",
                    "raw_sheet_cm2","raw_holes_cm2","raw_profile_A_cm2",
                    "raw_greater_profile_A_cm2","energy_quadrature_estimates_by_ring")
        report["shared_input_quadrature"] = {field: coarse[field] == fine[field] for field in controls}
        reference_uncertainty = report["direct_lo / direct_lo_check"]
        reference_limit = 0.005
        direct_comparison = report["local / direct_lo_check"]
        error = direct_comparison["max_lo_rel_LG_above_floor"]
        uncertainty = reference_uncertainty["max_lo_rel_LG_above_floor"]
        tolerance = direct_comparison["lo_relative_tolerance_above_floor"]
        report["local_relative_lo_with_reference_uncertainty"] = [
            "uncertain" if band > reference_limit else
            "pass" if measured + band <= tolerance else
            "fail" if measured - band > tolerance else "uncertain"
            for measured, band in zip(error, uncertainty)
        ]
        resumed = results["local_storage_restart"][0]
        report["restart"] = {"continuation":resumed["continuation"],
                             "input":resumed["input"]["id"]}
    print(json.dumps(report,indent=2,allow_nan=False))


if __name__ == "__main__":
    main()
