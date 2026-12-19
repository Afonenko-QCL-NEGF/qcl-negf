"""Compare integral estimates on one fixed state. No stationarity inference."""
from __future__ import annotations

import json
import math
from pathlib import Path
import re


# Thresholds for the strict transport check. The current limit applies to a
# span or a zero-bias residual, never to the magnitude of the driven current.
LIMITS = {
    "charge_fraction": 1e-10,
    "profile_L1_fraction": 1e-10,
    "current_span_A_cm2": .05,
    "zero_max_current_A_cm2": .05,
    "applied_balance_W_cm2": 5e-5,
    "fresh_balance_W_cm2": 5e-5,
    "energy_continuity_W_cm2": 5e-5,
    "seam_energy_defect_W_cm2": 5e-5,
    "spectral_defect": 1e-3,
    "r_Sn": 1e-8,
    "r_Sp": 1e-8,
    "r_Gamma": 1e-8,
    "r_K": 1e-8,
}
_POWER = ("applied_balance_W_cm2", "fresh_balance_W_cm2",
          "energy_continuity_W_cm2", "seam_energy_defect_W_cm2")
_SIGNED = {"charge_fraction", *_POWER}


def _number(x, nonnegative):
    if type(x) not in (int, float) or (nonnegative and x < 0):
        raise ValueError("invalid integral or error estimate")
    try:
        value = float(x)
    except OverflowError as error:
        raise ValueError("out-of-range integral or error estimate") from error
    if not math.isfinite(value):
        raise ValueError("invalid integral or error estimate")
    return value


def field_power_residuals(*, period_mV, entry_current_A_cm2, entry_flux_W_cm2,
                          exit_flux_W_cm2, applied_W_cm2, fresh_W_cm2) -> dict[str, float]:
    """Signed one-period balance. Positive scattering power adds energy to electrons.

    All moments must use the same state and quadrature. The electrical work
    uses the current at the entry face, not the spatial average.
    """
    voltage, current, entry, exit_, applied, fresh = (
        _number(x, False) for x in (period_mV, entry_current_A_cm2, entry_flux_W_cm2,
                                    exit_flux_W_cm2, applied_W_cm2, fresh_W_cm2))
    work = voltage * 1e-3 * current
    flow = exit_ - entry
    return {key: _number(value, False) for key, value in zip(
        _POWER, (work + applied, work + fresh, flow - applied, work + flow), strict=True)}


def _power_summary(observations):
    """Never infer closure from the balance of the applied sources alone."""
    missing = [k for k in _POWER if k not in observations]
    violated = [k for k in _POWER if k in observations and observations[k]["signal"] == "violation"]
    refine = [k for k in _POWER if k in observations and observations[k]["signal"] == "refine"]
    status = ("violation" if violated else "refine" if refine else "incomplete" if missing
              else "within_observed_margin")
    return {"status": status, "violations": violated, "refine": refine, "unchecked": missing}


def _check(record):
    required = {"state_sha256", "measure", "rule", "values"}
    if not isinstance(record, dict) or set(record) - {"absolute_errors"} != required:
        raise ValueError("expected state_sha256, measure, rule and values")
    for key in ("state_sha256", "measure", "rule"):
        if (not isinstance(record[key], str) or not record[key].strip()
                or record[key] != record[key].strip()):
            raise ValueError("invalid " + key)
    if not re.fullmatch("[0-9a-f]{64}", record["state_sha256"]):
        raise ValueError("invalid state digest")
    values = record["values"]
    if not isinstance(values, dict) or not values or values.keys() - LIMITS.keys():
        raise ValueError("unknown or missing observable with units")
    if "absolute_errors" in record:
        errors = record["absolute_errors"]
        if not isinstance(errors, dict) or errors.keys() != values.keys():
            raise ValueError("incomplete error estimates")
        for error in errors.values():
            _number(error, True)
    for key, x in values.items():
        _number(x, key not in _SIGNED)


def compare_integrals(first: dict, second: dict) -> dict:
    """Flag changes of decision, including differences close to a threshold.

    Compare signed values before taking absolute residuals. Use the smaller
    distance to the threshold. A discrepancy between rules is an empirical
    sensitivity, never a rigorous bound on an unresolved peak.
    """
    for item in (first, second):
        _check(item)
    if any(first[k] != second[k] for k in ("state_sha256", "measure")):
        raise ValueError("different states or measures")
    if first["rule"] == second["rule"] or first["values"].keys() != second["values"].keys():
        raise ValueError("need distinct rules for the same observables")
    observations = {}
    for key, a in first["values"].items():
        b, limit = second["values"][key], LIMITS[key]
        gap = _number(abs(a-b), True)
        errors = sum(float(row.get("absolute_errors", {}).get(key, 0.)) for row in (first, second))
        sensitivity = _number(gap + errors, True)
        margin = min(abs(abs(x)-limit) for x in (a, b))
        if sensitivity >= margin:
            signal = "refine"
        elif abs(b) > limit:
            signal = "violation"
        else:
            signal = "within_observed_margin"
        observations[key] = {"values": [a, b], "limit": limit, "gap": gap, "margin": margin,
                             "sensitivity": sensitivity, "signal": signal}
    return {"state_sha256": first["state_sha256"], "measure": first["measure"],
            "rules": [first["rule"], second["rule"]], "observations": observations,
            "power": _power_summary(observations),
            "local_errors_provided": all("absolute_errors" in row for row in (first, second)),
            "unchecked": sorted(LIMITS.keys() - observations.keys()), "physical_validation": "pending"}


def read_observations(path: Path) -> dict:
    def unique(pairs):
        data = dict(pairs)
        if len(data) != len(pairs):
            raise ValueError("duplicate observation field")
        return data

    record = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)
    if not isinstance(record, dict):
        raise ValueError("expected an observation object")
    return record


def read_integrals(path: Path) -> dict:
    return read_observations(path)
