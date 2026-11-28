"""Read the stationary production result and independently reconstruct its current."""

import argparse
import hashlib
import json
from pathlib import Path

from qcl_negf_results.current import committed_current_profile
from qcl_negf_results.presentation import inside, read_contract_json


def read_stationary(root: Path) -> dict:
    series = read_contract_json(root / "series_result.json", "qcl-negf-series-result-v4")
    if series["root_definition_id"] != "dupont-v843-stationary-production":
        raise ValueError("expected the V843 stationary production plan")
    (point,) = series["points"]
    observations = point["observables"]
    assessment = observations.get("scientific_assessment", {})
    report = {
        "point_id": point["id"],
        "process_status": point["status"],
        "solver_quality": point["quality"],
        "fixed_hartree_converged": assessment.get("fixed_hartree_converged"),
        "scba_iterations_in_final_cycle": observations.get("scba_iterations"),
        "poisson_iterations": observations.get("outer_iterations"),
        "outer_confirmation_count": assessment.get("outer_confirmation_count"),
        "iterative_converged": assessment.get("iterative_converged"),
        "physical_gates_passed": assessment.get("physical_gates_passed"),
        "stationary_candidate_accepted": assessment.get("stationary_candidate_accepted"),
        "discretization_verified": assessment.get("discretization_verified", "not_measured"),
        "current": None,
    }
    data = point["data"]
    if point["status"] == "completed" and data.get("full_state"):
        commit_path = inside(root, data["result_commit"])
        profile = committed_current_profile(commit_path.parent.parent)
        if profile["commit_sha256"] != hashlib.sha256(commit_path.read_bytes()).hexdigest():
            raise ValueError("point and profile refer to different artifact commits")
        if profile["units"] != "A/m^2":
            raise ValueError("unexpected native current units")
        values = [value / 1e4 for value in profile["current_density"]]
        spread = max(values) - min(values)
        report["current"] = {
            "commit_sha256": profile["commit_sha256"],
            "orientation": profile["orientation"],
            "z_nm": profile["z_nm"],
            "density_A_cm2": values,
            "spread_A_cm2": spread,
            "spread_limit_A_cm2": 1.0,
            "spread_passed": spread <= 1.0,
        }
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path)
    arguments = parser.parse_args()
    print(json.dumps(read_stationary(arguments.results), ensure_ascii=False, allow_nan=False, indent=2))
