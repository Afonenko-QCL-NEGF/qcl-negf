import json
import sys

import pytest

from qcl_negf_results.cli import main
from qcl_negf_results.resolution import compare_integrals, field_power_residuals, read_integrals


def _record(rule, **values):
    return {"state_sha256": "d"*64, "measure": "2 dE/(2pi) k dk/(2pi)", "rule": rule, "values": values}


def test_compare_integrals_cli(tmp_path, monkeypatch, capsys):
    a = _record("GL8", charge_fraction=9.969e-11, fresh_balance_W_cm2=-.000642, current_span_A_cm2=.03739)
    b = _record("GL14", charge_fraction=1.132e-10, fresh_balance_W_cm2=-.000641, current_span_A_cm2=.03740)
    first, second = tmp_path / "a.json", tmp_path / "b.json"
    first.write_text(json.dumps(a))
    second.write_text(json.dumps(b))
    monkeypatch.setattr(sys, "argv", ["qcl-negf-results", "compare-integrals", str(first), str(second)])
    main()
    result = json.loads(capsys.readouterr().out)
    assert result["physical_validation"] == "pending" and "r_Sn" in result["unchecked"]
    assert result["power"]["violations"] == ["fresh_balance_W_cm2"]
    assert "applied_balance_W_cm2" in result["power"]["unchecked"]
    assert not result["local_errors_provided"]
    assert {k: v["signal"] for k, v in result["observations"].items()} == {
        "charge_fraction": "refine", "fresh_balance_W_cm2": "violation",
        "current_span_A_cm2": "within_observed_margin"}
    second.write_text(json.dumps(dict(b, state_sha256="b"*64)))
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2 and "different states" in capsys.readouterr().err
    second.write_text('{"values": {}, "values": {}}')
    with pytest.raises(ValueError, match="duplicate"):
        read_integrals(second)


def test_observed_gap_and_local_error_can_change_a_decision():
    a = _record("coarse", current_span_A_cm2=.0499, charge_fraction=1.1e-10)
    b = _record("fine", current_span_A_cm2=.04995, charge_fraction=-1.1e-10)
    for row in (a, b):
        row["absolute_errors"] = {"current_span_A_cm2": .00004, "charge_fraction": 0.}
    out = compare_integrals(a, b)
    assert out["local_errors_provided"]
    assert all(x["signal"] == "refine" for x in out["observations"].values())
    a, b = _record("nodes", current_span_A_cm2=.041742), _record("GL", current_span_A_cm2=.070644)
    assert compare_integrals(a, b)["observations"]["current_span_A_cm2"]["signal"] == "refine"


@pytest.mark.parametrize("change", [
    {"state_sha256": "12"}, {"measure": "without spin"}, {"rule": "coarse"}, {"rule": "coarse "},
    {"values": {}}, {"values": {"dN": 0.}}, {"values": {"r_K": 1.}},
    {"values": {"r_Sn": -1.}}, {"values": {"r_Sn": True}}, {"values": {"r_Sn": float("inf")}},
    {"absolute_errors": {}}, {"absolute_errors": {"r_Sn": -1.}}, {"limit": 1.},
    {"values": {"r_Sn": 10**400}}, {"absolute_errors": {"r_Sn": 10**400}}])
def test_refuse_mismatched_comparisons(change):
    with pytest.raises(ValueError):
        compare_integrals(_record("coarse", r_Sn=.2), _record("fine", r_Sn=.2) | change)


def test_refuse_overflow_in_estimated_error():
    a = _record("GL12", applied_balance_W_cm2=1e308)
    b = _record("GL18", applied_balance_W_cm2=-1e308)
    with pytest.raises(ValueError):
        compare_integrals(a, b)
    for row in (a, b):
        row["values"]["applied_balance_W_cm2"] = 0.
        row["absolute_errors"] = {"applied_balance_W_cm2": 1e308}
    with pytest.raises(ValueError):
        compare_integrals(a, b)


@pytest.mark.parametrize("polarity", [-1, 1])
def test_field_power_needs_both_sources_and_fluxes(polarity):
    inputs = dict(period_mV=polarity*.5, entry_current_A_cm2=polarity*14.,
                  entry_flux_W_cm2=.043, exit_flux_W_cm2=.036,
                  applied_W_cm2=-.007, fresh_W_cm2=-.00764)
    a = _record("GL12", **field_power_residuals(**inputs))
    b = _record("GL18", **field_power_residuals(**inputs))
    assert a["values"]["fresh_balance_W_cm2"] == pytest.approx(-.00064)
    result = compare_integrals(a, b)
    assert result["power"] == {"status": "violation", "violations": ["fresh_balance_W_cm2"],
                               "refine": [], "unchecked": []}
    for row in (a, b):
        row["values"]["fresh_balance_W_cm2"] = -.00001
    assert compare_integrals(a, b)["power"]["status"] == "within_observed_margin"
    b["values"]["fresh_balance_W_cm2"] = .000049
    assert compare_integrals(a, b)["power"]["status"] == "refine"
    for row in (a, b):
        del row["values"]["fresh_balance_W_cm2"]
    assert compare_integrals(a, b)["power"]["status"] == "incomplete"
    for row in (a, b):
        row["values"] = field_power_residuals(**(inputs | {"exit_flux_W_cm2": .035, "fresh_W_cm2": -.007}))
    assert compare_integrals(a, b)["power"]["violations"] == [
        "energy_continuity_W_cm2", "seam_energy_defect_W_cm2"]
    with pytest.raises(ValueError):
        field_power_residuals(**(inputs | {"period_mV": float("nan")}))
