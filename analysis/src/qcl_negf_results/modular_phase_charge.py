"""Подготовка поля и независимый контроль числа по первым прямым откликам."""
from __future__ import annotations

import math

from .equilibrium import _require, _same
from .equilibrium_bdd_checkpoint import identical
from .modular_phase_krylov import DRIFT_PLAN, check_drift_trial, drift_report


_DERIVATIVES = ("krylov", "drift_krylov", "filling")
_METHODS = ("anderson", "metric", "constrained", *_DERIVATIVES)
_NORMS = ("wn", "wp", "width", "dU", "rP")


def charge_parent(t, old, *, reference=False):
    """История метода сохраняется при продолжении без новых поправок."""
    origin = old.get("charge_origin")
    method = old.get("charge_method")
    rule = old["request"].get("phase_rule")
    if rule is not None:
        _require(rule.get("charge_method", "legacy") == old.get("charge_method", "legacy"),
                 "phase charge parent card")
    if method is not None:
        _require(origin is None and method in _METHODS, "ambiguous phase charge source")
        charge_usage(old)
        origin = method
    elif origin is not None:
        _require(origin in _METHODS and "previous_sha256" in old and old["iteration"]["prepare"] == "none",
                 "phase charge source")
    if reference or t["iteration"]["prepare"] == "none":
        _require(origin == t.get("charge_origin"), "phase charge origin")
    elif origin is not None:
        _require(origin == t.get("charge_method"), "different phase charge method")


def _constrained(row, history):
    c = row["charge"]
    d = c.get("detail", {})
    numbers = [z["metrics"]["before"]-1. for z in history]
    _require(identical(d.get("numbers"), numbers) and type(d.get("rank")) is int and
             d["rank"] in (1, 2) and d.get("bracketed") is (min(numbers) <= 0. <= max(numbers)),
             "phase constrained charge history")
    if "coeff" in d:
        coeff = d["coeff"]
        _require(len(coeff) == len(numbers), "phase constrained coefficients")
        predicted = math.fsum(a*b for a, b in zip(coeff, numbers, strict=True))
        _same(d["prediction"], predicted, "phase constrained prediction",
              atol=2.e-14*math.fsum(abs(a*b) for a, b in zip(coeff, numbers, strict=True)))
    if c["accepted"]:
        _require(d["rank"] == 2 and d["bracketed"] and "coeff" in d and max(map(abs, d["coeff"])) <= 50.
                 and d["constraint_rcond"] > math.sqrt(math.ulp(1.))
                 and (len(numbers) <= 2 or d["projected_rcond"] > 1.e-12)
                 and d["coeff"] == row["mixing"]["coeff"] and row["mixing"]["clipped"] == 0
                 and abs(math.fsum(d["coeff"])-1.) <= 1.1e-12
                 and abs(d["prediction"]) <= 1.e-12*max(map(abs, numbers)),
                 "phase constrained acceptance")


def _derivative(c):
    d = c["detail"]
    if "alpha" in d:
        _require(d["DIu"] > 0., "phase charge direction")
        _same(d["alpha"], -d["initial_Q"]/d["DIu"], "phase filling correction")
    if "predicted_Q" in d:
        _same(d["predicted_Q"], d["initial_Q"]+d["DI"], "phase linear charge")
        _same(d["predicted_D"], d["initial_D"]+d["DD"], "phase linear drift")
    if not c["accepted"]:
        return
    _require(abs(d["gauge"]) <= 1.e-11 and d["branch_inverse"] < 1.
             and abs(d["predicted_Q"]) <= 1.e-12 and d["base"] <= .1
             and d["trial_frozen"] <= max(1.e-11, d["initial_residual"])
             and d["vector_error"] <= 1.e-12+.1*max(d["initial_residual"], d["predicted_residual"]),
             "phase charge derivative response")
    if c["method"] in ("krylov", "drift_krylov"):
        _require(0 < d["rank"] == d["columns"] and 0. < d["fraction"] <= 1.
                 and d["smin"] > math.sqrt(math.ulp(1.))*max(1., d["smax"])
                 and d["base"] + d["fraction"]*d["free"] <= .1 + 1.e-14,
                 "phase charge Krylov rank or step")
    else:
        _require("columns" not in d, "unexpected Krylov solve in filling control")


def _trial(c):
    d = c.get("detail", {})
    _require(d.get("accepted") is c["accepted"] and d["reason"] == c["reason"]
             and d["tangent_calls"] == c["tangent_calls"] and d["raw_calls"] <= c["raw_calls"],
             "phase charge trial status")
    for key in ("Q", "D", "residual"):
        if c["accepted"]:
            _same(c[key], d["trial_"+key], "phase nonlinear response")
            _require(abs(c[key]) <= max(1.e-11, abs(d["initial_"+key])), "phase charge growth")
        elif "initial_"+key in d:
            _same(c[key], d["initial_"+key], "phase charge fallback")


def charge_usage(t):
    rows = t.get("preparation", [])
    usage = t.get("method_usage", {}).get("phase", {})
    budget = t.get("phase_budget", {})
    if t.get("charge_method") == "drift_krylov":
        _require(identical(budget.get("drift_plan"), DRIFT_PLAN), "phase drift Krylov plan")
    else:
        _require("drift_plan" not in budget, "unexpected phase drift plan")
    if "charge_method" not in t:
        _require("charge" not in usage and not any("charge" in row for row in rows),
                 "unlabelled phase charge preparation")
        return
    method = t["charge_method"]
    flux = t.get("flux_steps", 0)
    rule = t["operator"]["rule"]
    _require(method in _METHODS and len(rows) > flux and t["shift"] and
             t["iteration"]["prepare"] == "transfer" and t.get("history_storage") == "real_diagonal" and
             rule["transfer"] == "resolved" and (method == "metric") == ("number_metric" in t)
             and ("phase_la" not in rule or method not in _DERIVATIVES)
             and "charge_origin" not in t and "charge" in usage, "phase charge settings")
    depth, steps = t["request"]["history"], t["iteration"]["steps"]
    attempts = applied = checked = raw_calls = tangent_calls = 0
    for j, row in enumerate(rows, 1):
        c, m = row.get("charge", {}), row["metrics"]
        _require(c.get("method") == method and
                 all(type(c.get(k)) is bool for k in ("ready", "exhausted", "checked", "attempted", "accepted"))
                 and all(type(c.get(k)) is int and c[k] >= 0 for k in ("raw_calls", "tangent_calls"))
                 and (not c["accepted"] or c["attempted"]) and (not c["attempted"] or j > flux),
                 "phase charge flags")
        attempts += c["attempted"]
        applied += c["accepted"]
        checked += c["checked"]
        raw_calls += c["raw_calls"]
        tangent_calls += c["tangent_calls"]
        _require(all(identical(c[k], n) for k, n in dict(attempts=attempts, applied=applied,
                 rejected=attempts-applied).items()), "phase charge counters")
        if c["checked"]:
            _require(all(type(c.get(k)) is float and math.isfinite(c[k]) for k in (*_NORMS, "Q", "D", "residual"))
                     and min(c[k] for k in (*_NORMS, "residual")) >= 0., "phase charge response")
        ready = c["checked"] and max(abs(c["Q"]), abs(c["D"]), *(c[k] for k in _NORMS)) <= 1.e-11
        legacy_stop = method == "anderson" and j > flux and max(
            abs(m["I"]-1.), *(m[k] for k in _NORMS)) <= 1.e-11
        _require(c["ready"] == ready and c["exhausted"] == (j == steps and not ready) and
                 c.get("legacy_stop", False) is legacy_stop, "phase charge stopping rule")
        stop = legacy_stop if method == "anderson" else ready
        _require((j == len(rows)) == (stop or j == steps), "phase charge first stop")
        derivative = method in _DERIVATIVES
        _require(c["attempted"] == (j > flux and (not derivative or j >= steps-1))
                 and (c["checked"] == (c["raw_calls"] > 0)) and (derivative or c["tangent_calls"] == 0),
                 "phase charge trial schedule")
        if method in ("anderson", "metric"):
            _require(c["attempted"] == c["accepted"], "phase charge mixing")
        if method == "metric" and j > flux:
            if j > flux+1:
                before = rows[j-2]["mixing"]["number_prediction"]
                _same(c["previous_prediction"], before, "phase prior prediction")
                _same(c["previous_prediction_error"], (m["before"]-1.)-before, "phase previous response")
            if c["checked"]:
                _same(c["prediction"], row["mixing"]["number_prediction"], "phase raw forecast")
                _same(c["prediction_error"], c["Q"]-c["prediction"], "phase raw response")
        if method == "drift_krylov":
            check_drift_trial(c)
        if (derivative or method == "constrained") and c["attempted"]:
            _trial(c)
            if derivative:
                _derivative(c)
            else:
                history = row["mixing"].get("history_steps", range(max(flux+1, j-depth+1), j+1))
                _constrained(row, [rows[i-1] for i in history])
        if c["checked"] and j < len(rows):
            _same(c["Q"], rows[j]["metrics"]["before"]-1., "phase next raw charge", atol=1.e-12)
    _require(c["checked"] and (ready or c["exhausted"] or legacy_stop), "incomplete phase charge response")
    counts = dict(method=method, attempts=attempts, applied=applied, rejected=attempts-applied, checked=checked,
                  raw_calls=raw_calls, tangent_calls=tangent_calls, ready=ready,
                  exhausted=c["exhausted"], legacy_stop=legacy_stop)
    _require(identical(usage["charge"], counts), "phase charge totals")


def charge_report(t, measured):
    """Для D нужны две соседние свободные строки, повтор из used не считается."""
    c = t["preparation"][-1]["charge"]
    numbers = [row["number"] for row in measured]
    q = [number-1. for number in numbers]
    d = [right-left for left, right in zip(numbers, numbers[1:])]
    _same(c["Q"], q[0], "phase direct charge", atol=1.e-12)
    _same(c["residual"], measured[0]["phase_audit"]["residual"], "phase direct residual",
          atol=1.e-12, rtol=2.e-10)
    if d:
        _same(c["D"], d[0], "phase direct drift", atol=2.e-12)
    report = dict(t["method_usage"]["phase"]["charge"], Q=q, D=d, drift_verified=bool(d),
                  response_Q=c["Q"], response_D=c["D"], reason=c["reason"])
    if t["charge_method"] == "metric":
        report.update(prediction=c["prediction"], direct_prediction_error=q[0]-c["prediction"])
    if t["charge_method"] == "drift_krylov":
        report["trials"] = [drift_report(row) for row in t["preparation"] if row["charge"]["attempted"]]
    return report
