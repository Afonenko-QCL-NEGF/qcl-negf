"""Физические отказы одной дискретизации, независимо от признака стационарности."""
from __future__ import annotations

from .equilibrium import _require
from .equilibrium_bdd_checkpoint import identical

RULE = "bdd-physical-v1"


def check_rule(f):
    """Старые результаты читаем без повтора расчёта или изменения их паспорта."""
    if "screen_rule" not in f:
        _require("screen" not in f, "BDD unexpected physical screen")
        return False
    _require(f["screen_rule"] == RULE and "screen" in f, "BDD physical screen rule")
    return True


def evaluate_screen(f):
    """Один свободный участок даёт контрпример приёмке, но не сертификат точности."""
    failed, missing, metrics = [], [], {}
    bridge = f.get("bridge")
    zero = (bridge or {}).get("free_zero")
    if bridge is None:
        missing.append("zero_bridge")
    elif not bridge["passed"]:
        failed.append("zero_bridge")
    if zero is None or zero["measured_count"] != 5:
        missing.append("zero_free")
    else:
        if not zero["numerical_passed"]:
            failed.append("zero_free")
        if not zero["charge_passed"]:
            failed.append("zero_charge")
        if not zero["spectral_window_passed"]:
            missing.append("zero_mass")
    rows = [r for r in f.get("history", []) if r["mode"] == "free"]
    if f["status"] == "drift":
        failed.append("free_drift")
    elif f["status"] not in ("stationary", "unbalanced") or len(rows) < 8:
        missing.append("free_field")
    if rows:
        quantities = (
            ("number", "N0", 1e-10, lambda r: abs(r["number"]-1)),
            ("direct_number", "N0", 1e-10, lambda r: abs(r["direct_number"]-1)),
            ("number_difference", "N0", 1e-10, lambda r: abs(r["number"]-r["direct_number"])),
            ("profile_L1", "N0", 1e-10, lambda r: r["direct_difference"]),
            ("poisson", "relative", 1e-9, lambda r: r["r_P"]),
            ("jump", "relative", 1e-10, lambda r: r["jump_error"]),
            ("minimum_psd_defect", "relative", 1e-10, lambda r: max(0., -min(r["check"]["minimum_psd"]))),
            ("sampled_mass_error", "relative", None, lambda r: max(r["check"]["spectral_error_by_ring"])),
        )
        for name, unit, limit, measure in quantities:
            worst = max(rows, key=measure)
            value = measure(worst)
            metrics[name] = dict(value=value, step=worst["step"], unit=unit)
            if limit is not None:
                metrics[name]["limit"] = limit
                if value > limit:
                    failed.append(name)
    w = f.get("vertex_window")
    if not w or w["status"] == "unknown":
        missing.append("current_power")
    elif not w["passed"]:
        failed.append("current_power")
    missing.extend(["spectral_mass_and_occupation", "resolved_integrals", "independent_read",
                    "restart", "second_start", "refinement"])
    return dict(verdict="rejected" if failed else "unknown", scope="single_discretization",
                measured_free_steps=len(rows), metrics=metrics, failed=failed, missing=missing)


def verify_screen(f):
    expected = evaluate_screen(f)
    if check_rule(f):
        _require(identical(f["screen"], expected), "BDD physical verdict or evidence")
    return expected
