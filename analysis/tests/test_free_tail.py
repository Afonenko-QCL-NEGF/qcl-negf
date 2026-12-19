import json
import sys

import pytest

from qcl_negf_results.cli import main
from qcl_negf_results.free_tail import audit_free_tail
from qcl_negf_results.resolution import LIMITS


def _rows(n=8):
    values = {k: v for k, v in LIMITS.items() if k != "zero_max_current_A_cm2"} | {
        "charge_fraction": -1e-10, "node_charge_fraction": 1e-10,
        "r_Sigma": 1e-8, "change_L": 1e-8, "change_U": 1e-8, "r_P": 1e-9,
        "seam_L1_A_cm2": .05, "continuity_A_cm2": -.05, "max_collision_A_cm2": .05,
        "applied_balance_W_cm2": -5e-5,
    }
    return [{"source_sha256": "a"*64, "step": step, "free": True, "values": values.copy()}
            for step in range(31, 31+n)]


def test_complete_at_limits_is_diagnostic_only():
    rows = _rows()
    before = json.dumps(rows)
    report = audit_free_tail(rows, first_step=31, expected_steps=8)
    assert before == json.dumps(rows)
    assert report["status"] == "within_observed_margin" and not report["incomplete"]
    assert not report["missing"] and report["first_violation"] is None
    assert report["physical_validation"] == "pending"
    assert json.loads(json.dumps(report, allow_nan=False)) == report


def test_neither_a_short_plan_nor_a_clean_suffix_hides_violations():
    rows = _rows(19)
    rows[8]["values"].update(charge_fraction=-1.01e-10, fresh_balance_W_cm2=-5.01e-5)
    rows[9]["values"].update(node_charge_fraction=2e-10)
    rows[10]["values"].update(charge_fraction=1.5e-10)
    report = audit_free_tail(rows, first_step=31, expected_steps=8)
    assert report["status"] == "violation" and report["observed_steps"] == 19
    assert report["first_violation"] == 39 and report["violating_steps"] == 3
    checks = report["metrics"]
    assert checks["charge_fraction"]["violations"] == 2
    assert checks["charge_fraction"]["max_abs"] == 1.5e-10
    assert checks["node_charge_fraction"]["first_violation"] == 40
    assert checks["fresh_balance_W_cm2"]["violations"] == 1
    assert checks["applied_balance_W_cm2"]["violations"] == 0


def test_raw_sheet_kinetic_count_never_relaxes_neutrality(tmp_path, monkeypatch, capsys):
    rows = _rows()
    rows[2]["values"]["node_charge_fraction"] = 2e-9
    trajectory = dict(rows=rows, first_step=31, expected_steps=8)
    path = tmp_path / "tail.json"
    path.write_text(json.dumps(trajectory))
    monkeypatch.setattr(sys, "argv", ["qcl-negf-results", "audit-free-tail", str(path)])
    main()
    report = json.loads(capsys.readouterr().out)
    assert report == audit_free_tail(**trajectory)
    assert report["status"] == "violation" and report["physical_validation"] == "pending"
    assert report["violating_steps"] == 1 and report["first_violation"] == 33
    assert report["metrics"]["node_charge_fraction"]["limit"] == 1e-10
    assert report["raw_sheet_kinetic"] == {
        "limit": 1e-8, "measured": 8, "first_violation": None, "violations": 0}
    rows[3]["values"]["node_charge_fraction"] = -1e-8
    rows[4]["values"]["node_charge_fraction"] = -1.01e-8
    del rows[5]["values"]["node_charge_fraction"]
    report = audit_free_tail(**trajectory)
    assert report["raw_sheet_kinetic"] == {
        "limit": 1e-8, "measured": 7, "first_violation": 35, "violations": 1}
    assert report["violating_steps"] == 3 and report["missing"] == {"node_charge_fraction": 1}
    for row in rows:
        row["values"].pop("node_charge_fraction", None)
    assert audit_free_tail(**trajectory)["raw_sheet_kinetic"] is None


def test_missing_measurements_are_separate_from_failures_and_truncation():
    rows = _rows()
    for row in rows:
        del row["values"]["charge_fraction"]
        if row["step"] not in (32, 36):
            del row["values"]["r_P"]
        if row["step"] != 35:
            del row["values"]["change_L"]
    rows[1]["values"]["r_P"] = 1.8e-9
    report = audit_free_tail(rows, first_step=31, expected_steps=15)
    assert report["status"] == "violation" and report["incomplete"] and report["premature_end"]
    assert report["missing"] == {"charge_fraction": 8, "r_P": 6, "change_L": 7}
    checks = report["metrics"]
    assert "charge_fraction" not in checks and checks["node_charge_fraction"]["measured"] == 8
    assert checks["r_P"]["first_violation"] == 32
    assert checks["r_P"]["drift_per_step"] == pytest.approx(-2e-10, abs=1e-23)
    assert checks["change_L"]["drift_per_step"] is None
    rows[1]["values"]["r_P"] = 0.
    report = audit_free_tail(rows, first_step=31, expected_steps=8)
    assert report["status"] == "incomplete" and not report["premature_end"]


@pytest.mark.parametrize("saved,planned", [(7, 7), (8, 10)])
def test_short_plan_and_premature_end(saved, planned):
    report = audit_free_tail(_rows(saved), first_step=31, expected_steps=planned)
    assert report["status"] == "incomplete" and not report["missing"]
    assert report["premature_end"] == (saved < planned)


@pytest.mark.parametrize("change", [
    {"free": False}, {"free": 1}, {"step": 31}, {"step": 33}, {"step": 32.},
    {"source_sha256": "b"*64}, {"source_sha256": "corrupt"}, {"limit": 1.},
    {"values": {}}, {"values": {"dN": 0.}}, {"values": {"zero_max_current_A_cm2": 1.}},
    {"values": {"r_K": -1.}}, {"values": {"charge_fraction": True}},
    {"values": {"change_L": float("nan")}}, {"values": {"spectral_defect": float("inf")}},
    {"values": {"r_P": 10**400}},
])
def test_invalid_row_cannot_be_skipped(change):
    rows = _rows()
    rows[1].update(change)
    with pytest.raises(ValueError):
        audit_free_tail(rows, first_step=31, expected_steps=8)


@pytest.mark.parametrize("rows,first,planned", [
    ([], 31, 8), (_rows()[1:], 31, 8), (_rows(), 0, 8), (_rows(), 31, 0), (_rows(), 31, True),
])
def test_reject_ambiguous_intervals(rows, first, planned):
    with pytest.raises(ValueError):
        audit_free_tail(rows, first_step=first, expected_steps=planned)


def test_refuse_nonfinite_drift():
    rows = _rows()
    rows[0]["values"]["charge_fraction"] = -1.e308
    rows[-1]["values"]["charge_fraction"] = 1.e308
    with pytest.raises(ValueError):
        audit_free_tail(rows, first_step=31, expected_steps=8)
