"""Сверка счётчиков Runner с журналом текущего вызова."""
from __future__ import annotations

import math

from .equilibrium import _require
from .equilibrium_bdd_checkpoint import identical


def _radial_usage(t, rows):
    plan = t["plan"]["radial"]
    poles = plan["radial_rule"] == "rational"
    inertia = plan.get("radial_inertia", False) and t["plan"]["modes"] > 0
    scope = ("poles_and_inertia" if inertia else "poles") if poles else ("inertia" if inertia else "inactive")
    modes = [r["rule"]["mode"] for step in t["radial_files"] for r in step["rings"]]
    return dict(rank_scope=scope, primary_node_budget=plan["use_poles"],
                preparation_fallback_rings=sum(r["radial"]["fallback"] for r in rows),
                free_fallback_rings=sum(r["radial"]["fallback"] for r in t["checks"]),
                saved_free_steps=len(t["radial_files"]), saved_rational_rings=modes.count("rational"),
                saved_gauss_rings=modes.count("gauss"), saved_fallback_rings=modes.count("direct"))


def _phase_mixing(rows, mixing):
    def spaced(m):
        indices = m.get("history_steps", [])
        return any(b-a > 1 for a, b in zip(indices, indices[1:]))

    _require(all(type(m.get("regularized", False)) is bool for m in mixing), "phase regularization flag")
    return dict(regularization_checks=sum("raw_peak" in m for m in mixing),
                regularized_steps=sum(m.get("regularized", False) for m in mixing),
                spaced_steps=sum(map(spaced, mixing)),
                number_predictions=sum("number_prediction" in m for m in mixing),
                odds_steps=sum("odds_iterations" in r["metrics"] for r in rows),
                odds_corrections=sum(r["metrics"].get("odds_iterations", 0) > 0 for r in rows))


def verify_method_usage(t, *, phase=False):
    """Префикс хранится для воспроизведения. Повторно его шаги не считаются."""
    if "method_usage" not in t:
        return None  # Архив без счётчиков. Отсутствие сведений не означает нулей.
    usage = t["method_usage"]
    prep = t.get("preparation", [])
    inherited = t.get("history_window", {}).get("inherited", 0)
    _require(type(inherited) is int and 0 <= inherited <= len(prep)
             and not (phase and "history_window" in t), "modular method usage prefix")
    rows = prep[inherited:]
    depth = t["request"].get("history", 0)
    flux = sum("flux_peak" in r["metrics"] for r in rows)
    blend = len(rows)-flux
    mixing = [r["mixing"] for r in rows]
    coeff = [m.get("coeff") for m in mixing]
    _require(all(isinstance(c, list) and c and all(type(x) in (float, int) and math.isfinite(x) for x in c)
                 and (depth >= 2 or c == [1.]) for c in coeff), "modular method usage coefficients")
    expected = dict(requested_steps=t["request"].get("steps", 0), inherited=inherited,
                    preparation_steps=len(rows), free_steps=len(t["checks"]), flux_steps=flux,
                    blend_steps=blend, history_depth=depth, linear_steps=blend if depth < 2 else 0,
                    history_steps=blend if depth >= 2 else 0, multi_column_steps=sum(len(c) > 1 for c in coeff),
                    combined_steps=sum(any(c[:-1]) for c in coeff), joint_steps=sum("joint" in m for m in mixing))
    if phase:
        _require(isinstance(usage.get("phase"), dict) and flux == t.get("flux_steps", 0),
                 "phase method usage")
        # Вызовы ядра и коррекции заряда проверяются отдельно по записям каждого шага.
        actual = usage["phase"]
        fields = _phase_mixing(rows, mixing)
        reserved = {"operator_counts", "common_la_calls", "blocked_la_calls", "reused_pairs", "charge"}
        _require(identical({k: v for k, v in actual.items() if k not in reserved}, fields),
                 "phase method usage mixing")
        expected["phase"] = actual
    else:
        if "newton" in t:
            expected["newton"] = {k: t["newton"][k] for k in ("status", "calls", "f_calls", "jv_calls", "accepted")}
        if "radial" in t.get("plan", {}):
            expected["radial"] = _radial_usage(t, rows)
    _require(identical(usage, expected), "modular method usage")
    return usage
