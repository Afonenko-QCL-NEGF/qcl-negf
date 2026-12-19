"""Screen a complete, uncorrected field trajectory for drift and missing evidence."""
from __future__ import annotations

import re

from .resolution import LIMITS, _SIGNED, _number


# Strict BDD field checks in research/archive/thursday.md. Both charge estimates
# are tested for neutrality, which is tighter than kinetic stationarity alone.
_LIMITS = {k: v for k, v in LIMITS.items() if k != "zero_max_current_A_cm2"} | {
    "node_charge_fraction": LIMITS["charge_fraction"],
    "r_Sigma": 1e-8,
    "change_L": 1e-8,
    "change_U": 1e-8,
    "r_P": 1e-9,
    "seam_L1_A_cm2": LIMITS["current_span_A_cm2"],
    "continuity_A_cm2": LIMITS["current_span_A_cm2"],
    "max_collision_A_cm2": LIMITS["current_span_A_cm2"],
}
_SIGNED_TAIL = _SIGNED | {"node_charge_fraction", "continuity_A_cm2"}
_MIN_STEPS = 8
_RAW_SHEET_KINETIC_LIMIT = 1e-8


def _check_limit(observations, limit):
    bad = [step for step, value in observations if abs(value) > limit]
    return {"limit": limit, "measured": len(observations),
            "first_violation": bad[0] if bad else None, "violations": len(bad)}, bad


def audit_free_tail(rows: list[dict], *, first_step: int, expected_steps: int) -> dict:
    """Check all saved free steps against fixed scalar limits, with no window search.

    Supply the planned first step and length independently of the observed rows.
    Each row contains source_sha256 (one verified trajectory), step, free=True
    and values. The caller verifies the source, common measure and free flags.
    charge_fraction and node_charge_fraction are signed N/N0 - 1 from the
    continuous integral and node sum respectively. Omit unmeasured values.

    Both estimates are screened at the strict neutrality limit. The separate
    raw_sheet_kinetic count uses the looser raw-sheet criterion alone and
    does not affect the status or imply that the kinetic equations hold.
    Extra steps are always checked. Missing counts cover only recorded steps.
    Drift is signed endpoint change per iteration over the measured interval.
    This test cannot establish quadrature accuracy or physical convergence.
    """
    if any(type(n) is not int or n < 1 for n in (first_step, expected_steps)):
        raise ValueError("expected positive integer first_step and expected_steps")
    if not isinstance(rows, list) or not rows:
        raise ValueError("expected a nonempty list of free steps")
    source = None
    samples = {key: [] for key in _LIMITS}
    for step, row in enumerate(rows, first_step):
        if not isinstance(row, dict) or row.keys() != {"source_sha256", "step", "free", "values"}:
            raise ValueError("expected source_sha256, step, free and values")
        digest = row["source_sha256"]
        if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError("invalid source digest")
        if source is not None and digest != source:
            raise ValueError("different trajectory sources")
        source = digest
        if type(row["step"]) is not int or row["step"] != step or row["free"] is not True:
            raise ValueError(f"expected consecutive free step {step}")
        values = row["values"]
        if not isinstance(values, dict) or not values or values.keys() - _LIMITS.keys():
            raise ValueError("unknown or missing field observable with units")
        for key, value in values.items():
            samples[key].append((step, _number(value, key not in _SIGNED_TAIL)))

    violations = set()
    metrics = {}
    missing = {}
    raw_sheet_kinetic = None
    for key, observations in samples.items():
        if len(observations) < len(rows):
            missing[key] = len(rows) - len(observations)
        if not observations:
            continue
        start, first = observations[0]
        end, last = observations[-1]
        counts, bad = _check_limit(observations, _LIMITS[key])
        violations.update(bad)
        metrics[key] = counts | {
            "first_step": start, "last_step": end, "first": first, "last": last,
            "max_abs": max(abs(x) for _, x in observations),
            "drift_per_step": _number((last - first) / (end - start), False) if end > start else None,
        }
        if key == "node_charge_fraction":
            raw_sheet_kinetic, _ = _check_limit(observations, _RAW_SHEET_KINETIC_LIMIT)
    premature = len(rows) < expected_steps
    incomplete = premature or len(rows) < _MIN_STEPS or bool(missing)
    return {
        "source_sha256": source, "first_step": first_step, "expected_steps": expected_steps,
        "observed_steps": len(rows), "minimum_steps": _MIN_STEPS, "premature_end": premature,
        "missing": missing, "incomplete": incomplete, "metrics": metrics,
        "raw_sheet_kinetic": raw_sheet_kinetic,
        "first_violation": min(violations, default=None), "violating_steps": len(violations),
        "status": "violation" if violations else "incomplete" if incomplete else "within_observed_margin",
        "physical_validation": "pending",
    }
