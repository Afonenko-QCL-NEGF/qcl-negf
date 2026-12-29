"""Независимая сверка малой задачи Крылова и исхода прямой пробы."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _require, _same

DRIFT_PLAN = dict(max_columns=3, raw_calls=2, tangent_calls=10, tolerance=1.e-11, reserve=.05)
_EPS = math.ulp(1.)
_ETA = DRIFT_PLAN["tolerance"]
_LIMITS = dict(wn=1.e-8, wp=1.e-8, width=1.e-8, rP=1.e-9, dU=1.e-7)


def _vector(d, key, size):
    v = d.get(key)
    _require(isinstance(v, list) and len(v) == size and all(type(x) is float and math.isfinite(x) for x in v),
             "phase drift "+key)
    return np.asarray(v)


def _slack(e, w, center, slope, gain, limit):
    """Опорные значения по двум знакам D при |Q|≤η, с поиском по монотонной производной."""
    speed = np.linalg.norm(w)
    mid = -float(e @ (w/speed))/speed if speed else 0.
    best = min(_ETA, max(-_ETA, mid))
    if np.linalg.norm(e+best*w) > limit:
        return None

    def edge(sign):
        # За пределами допустимой дуги ищем точку в сторону минимума R.
        left, right = -_ETA, _ETA
        for _ in range(64):
            q = (left+right)/2.
            r = e+q*w
            norm = np.linalg.norm(r)
            radius = math.sqrt(max(0., (limit-norm)*(limit+norm)))
            rising = q < best if norm > limit else sign*slope*radius > gain*(r @ w)
            if rising:
                left = q
            else:
                right = q
        return center+q*slope+sign*gain*radius

    return edge(-1.), edge(1.)


def _projection(d):
    """Сверить сохранённую SVD и оценить достижимость через полное QR."""
    n, rank = d["columns"], d["rank"]
    _require(type(n) is int and 1 <= n <= DRIFT_PLAN["max_columns"] and
             type(rank) is int and 0 <= rank <= n and d["beta"] > _EPS, "phase drift dimensions")
    basis = _vector(d, "basis_R", n*n).reshape(n, n, order="F")
    lengths = np.linalg.svd(basis, compute_uv=False)
    cutoff = math.sqrt(_EPS)*max(1., lengths[0])
    _require(not np.tril(basis, -1).any() and type(d["basis_rank"]) is int and
             d["basis_rank"] == np.count_nonzero(lengths > cutoff), "phase drift physical basis rank")
    _same(_vector(d, "basis_singular_values", n), lengths, "phase drift basis spectrum", atol=64*_EPS*lengths[0])
    _same(d["basis_limit"], cutoff, "phase drift basis limit")
    h = _vector(d, "hessenberg", n*(n+1)).reshape(n+1, n, order="F")
    col = _vector(d, "drift_columns", n)
    extra = _vector(d, "slack_column", n+2)
    _require(not np.tril(h, -2).any() and np.all(h.diagonal(-1) >= 0.) and extra[-1] >= 0.
             and np.all(_vector(d, "column_seconds", n+1) >= 0.), "phase drift Arnoldi data")
    _, s, vt = np.linalg.svd(h, full_matrices=False)
    threshold = math.sqrt(_EPS)*max(1., s[0])
    _same(_vector(d, "singular_values", n), s, "phase drift spectrum", atol=64*_EPS*s[0])
    _same([d["smin"], d["smax"], d["rank_limit"]], [s[-1], s[0], threshold],
          "phase drift singular limits", atol=64*_EPS*s[0])
    _require(rank == np.count_nonzero(s > threshold), "phase drift rank")
    _same(d["drift_lost"], np.linalg.norm(vt[rank:] @ col), "phase drift lost projection",
          atol=1.e-13*np.linalg.norm(col))
    _same(d["drift_offset"], d["initial_D"]+d["alpha"]*d["DDu"], "phase drift offset")
    if rank < n:
        _require(d["reason"] == "rank_deficient" and "linear_minimum" not in d, "phase drift rank failure")
        return
    _require(d["reason"] != "rank_deficient", "phase drift false rank failure")
    if d["reason"] == "nonfinite_prediction" and "linear_minimum" not in d:
        return
    # Последнее измерение содержит компоненту WA u / DI u вне базиса.
    # Нижние две строки после QR задают остаток при изменении Q.
    q, r = np.linalg.qr(np.vstack((h, np.zeros(n))), mode="complete")
    rhs = q[0]*d["beta"]
    a = q.T @ extra
    dual = np.linalg.solve(r[:n].T, col)
    gain = np.linalg.norm(dual)
    floor = 256*_EPS*max(1., np.linalg.norm(col))/s[-1]
    center = d["drift_offset"]-dual @ rhs[:n]
    slope = d["DDu"]/d["DIu"]-dual @ a[:n]
    residual = np.linalg.norm(rhs[n:])
    limit = d["initial_residual"]
    # Разные разложения чувствительны к обусловленности H. Масштаб
    # ошибки центра учитывает вычитание близких слагаемых.
    tol = 128*_EPS*s[0]/s[-1]
    err = tol*(abs(d["drift_offset"])+gain*d["beta"])
    _same(d["linear_minimum"], residual, "phase drift minimum norm", atol=tol*d["beta"])
    _same(d["minimum_D"], center, "phase drift minimum D", atol=err)
    _same([d["drift_gain"], d["drift_floor"]], [gain, floor], "phase drift gain", rtol=tol)
    _same(np.linalg.norm(rhs+d["initial_Q"]*a), limit, "phase drift initial norm", atol=tol*d["beta"], rtol=2.e-10)
    interval = _slack(rhs[n:], a[n:], center, slope, gain, limit)
    _require(d["drift_slack_feasible"] is (interval is not None), "phase drift slack feasibility")
    if interval is not None:
        _same([d["drift_slack_low"], d["drift_slack_high"]], interval, "phase drift slack interval",
              atol=err+tol*(gain*limit+abs(slope)*_ETA))
    else:
        _require("drift_slack_low" not in d and "drift_slack_high" not in d, "phase drift empty slack")
    distance = _choice(d, err+tol*gain*limit, tol)
    if "fraction" in d:
        # Укорочена только часть в ядре DI. Независимо от повторного
        # действия касательной проверяем норму шага и прогноз после него.
        _require(distance is not None, "phase drift step after refusal")
        y = -math.copysign(distance, d["minimum_D"])*(dual/gain) if distance else np.zeros(n)
        coeff = np.linalg.solve(r[:n], y-rhs[:n])
        step_err = tol*lengths[0]*(d["beta"]+limit)/s[-1]
        _same(d["free"], np.linalg.norm(basis @ coeff), "phase drift free direction", atol=step_err)
        if "predicted_D" in d:
            f = d["fraction"]
            after = math.hypot(residual, np.linalg.norm((1.-f)*rhs[:n]+f*y))
            _same(d["predicted_residual"], after, "phase drift shortened norm", rtol=2.e-10,
                  atol=1.e-12+tol*(d["beta"]+limit))
            _same(d["predicted_D"], (1.-f)*d["drift_offset"]+f*d["drift_target"],
                  "phase drift shortened prediction", atol=1.e-12+err, rtol=2.e-10)


def _choice(d, err, tol):
    limit, minimum, center, gain = (d[k] for k in ("initial_residual", "linear_minimum", "minimum_D", "drift_gain"))
    if minimum > limit:
        _require(d["reason"] == "residual_infeasible" and
                 all(k not in d for k in ("drift_radius", "drift_low", "drift_high", "drift_mode")),
                 "phase drift infeasible residual")
        return
    radius = math.sqrt((limit-minimum)*(limit+minimum))
    reach = gain*radius
    _same([d["drift_radius"], d["drift_low"], d["drift_high"]], [reach, center-reach, center+reach],
          "phase drift interval", atol=err)
    if abs(center) <= _ETA:
        mode, distance = "minimum", 0.
    elif gain <= d["drift_floor"]:
        _require(d["reason"] == "drift_rank" and "drift_mode" not in d, "phase drift lost direction")
        return
    elif abs(center)-_ETA <= reach:
        mode, distance = "band", (abs(center)-_ETA)/gain
    else:
        mode, distance = "reserve", radius*(1.-DRIFT_PLAN["reserve"])
    _require(d["reason"] not in ("residual_infeasible", "drift_rank"), "phase drift false refusal")
    if d["reason"] == "nonfinite_prediction" and "drift_mode" not in d:
        return
    _require(d["drift_mode"] == mode, "phase drift choice")
    _require((d["reason"] == "basis_rank") == (d["basis_rank"] < d["columns"]), "phase drift basis refusal")
    target = center-math.copysign(distance*gain, center)
    _same(d["drift_target"], target, "phase drift target", atol=err)
    _same(d["drift_residual"], math.hypot(minimum, distance), "phase drift selected norm",
          atol=tol*(d["beta"]+limit))
    return distance


def drift_report(row):
    """Различать выбор до ограничения шага, касательную и нелинейный ответ."""
    d = row["charge"]["detail"]
    report = dict(d, step=row["step"])
    if "predicted_D" in d:
        report["fraction_prediction_error"] = d["predicted_D"]-(
            d["drift_offset"]+d["fraction"]*(d["drift_target"]-d["drift_offset"]))
    if "trial_Q" in d:
        report.update(error_Q=d["trial_Q"]-d["predicted_Q"], error_D=d["trial_D"]-d["predicted_D"],
                      error_frozen=d["trial_frozen"]-d["predicted_residual"])
    return report


def _outcome(d):
    """Проверить порядок защит по двум прямым откликам на кандидатах."""
    _require(all(type(d[k]) is int and d[k] >= 0 for k in ("mask_changed", "mask_input", "mask_output"))
             and d["mask_changed"] == d["mask_input"]+d["mask_output"], "phase drift mask")
    if d["mask_changed"]:
        return "mask_change"
    r0 = d["initial_residual"]
    if (d["vector_error"] > 1.e-12+.1*max(r0, d["predicted_residual"]) or
            abs(d["trial_Q"]-d["predicted_Q"]) > 1.e-12+.1*abs(d["initial_Q"]) or
            abs(d["trial_D"]-d["predicted_D"]) > 1.e-12+.1*max(abs(d["initial_D"]), abs(d["DD"]))):
        return "prediction_mismatch"
    if d["trial_frozen"] > max(_ETA, r0):
        return "residual_growth"
    for key, cause in (("Q", "charge_growth"), ("D", "drift_growth"), ("residual", "residual_growth")):
        if abs(d["trial_"+key]) > max(_ETA, abs(d["initial_"+key])):
            return cause
    for k, limit in _LIMITS.items():
        before, after = d["initial_norms"][k], d["trial_norms"][k]
        if before <= _ETA < after or before <= limit < after:
            return "lost_tolerance"
    if not any(abs(d["trial_"+k]) < abs(d["initial_"+k]) for k in ("Q", "D", "residual")):
        return "no_progress"
    return "accepted"


def _check_detail(c, d):
    reason = d["reason"]
    _require(c["checked"] and c["accepted"] is (reason == "accepted") and
             type(d["raw_calls"]) is int and type(d["tangent_calls"]) is int and
             1 <= c["raw_calls"] == d["raw_calls"] <= DRIFT_PLAN["raw_calls"] and
             c["tangent_calls"] == d["tangent_calls"] <= DRIFT_PLAN["tangent_calls"] and d["initial_residual"] >= 0.,
             "phase drift trial status")
    _require(all(math.isfinite(x) for x in d.values() if type(x) is float), "phase drift nonfinite value")
    if reason == "numerical_failure":
        _require(isinstance(d.get("detail"), str) and d["detail"], "phase drift numerical failure")
    if "alpha" not in d:
        _require(reason in ("gauge", "charge_rank", "unreachable", "numerical_failure") and
                 "columns" not in d and "predicted_D" not in d and c["raw_calls"] == 1, "phase drift early stop")
        if reason == "charge_rank":
            _require(d["DIu"] <= 256*_EPS*max(1., 1.+d["initial_Q"]), "phase drift charge rank")
        if reason == "gauge":
            _require(abs(d["gauge"]) > _ETA, "phase drift gauge")
        return
    _require(abs(d["gauge"]) <= _ETA and d["DIu"] > 256*_EPS*max(1., 1.+d["initial_Q"]) and d["base"] >= 0.,
             "phase drift charge direction")
    if not d.get("columns"):
        _require(reason in ("zero_rhs", "nonfinite_prediction", "numerical_failure") or
                 (reason == "step_limit" and d["base"] > .1), "phase drift missing columns")
        _require(c["raw_calls"] == 1 and "predicted_D" not in d, "phase drift trial without columns")
        return
    _require(d["base"] <= .1, "phase drift base step")
    _projection(d)
    if "fraction" in d:
        _require("drift_mode" in d and d["free"] >= 0. and 0. <= d["fraction"] <= 1.
                 and d["base"]+d["fraction"]*d["free"] <= .1+1.e-14, "phase drift fraction")
        if d["fraction"] > math.sqrt(_EPS):
            _require(min(d["step_max_gamma"], d["step_max_U"]) >= 0., "phase drift physical step")
        else:
            _require(reason == "positivity", "phase drift failed step")
    else:
        _require(reason in ("step_limit", "residual_infeasible", "drift_rank", "rank_deficient", "basis_rank",
                            "nonfinite_prediction", "numerical_failure"), "phase drift incomplete step")
    if "predicted_D" not in d:
        _require(reason in ("gauge", "step_limit", "positivity", "rank_deficient", "drift_rank", "basis_rank",
                            "residual_infeasible", "nonfinite_prediction", "numerical_failure")
                 and c["raw_calls"] == 1 and "trial_Q" not in d, "phase drift missing forecast")
        if reason not in ("numerical_failure", "nonfinite_prediction"):
            _require(c["tangent_calls"] == 2*(d["columns"]+1), "phase drift column calls")
        return
    _require(d["fraction"] > math.sqrt(_EPS) and d["predicted_residual"] >= 0. and
             c["tangent_calls"] == 2*(d["columns"]+2) and d["branch_inverse"] >= 0.,
             "phase drift prediction")
    if d["branch_inverse"] >= 1. or abs(d["predicted_Q"]) > 1.e-12:
        _require(reason == ("gamma_branch" if d["branch_inverse"] >= 1. else "constraint") and
                 c["raw_calls"] == 1 and "trial_Q" not in d, "phase drift forecast refusal")
        return
    _require(c["raw_calls"] == 2, "phase drift missing direct call")
    if "trial_Q" not in d:
        _require(reason in ("nonfinite_response", "numerical_failure"), "phase drift missing direct result")
        return
    for k in _LIMITS:
        before, after = d["initial_norms"][k], d["trial_norms"][k]
        _require(all(type(x) is float and math.isfinite(x) and x >= 0. for x in (before, after))
                 and c[k] == (after if c["accepted"] else before), "phase drift retained norms")
    _require(min(d["trial_residual"], d["trial_frozen"], d["vector_error"]) >= 0.
             and reason == _outcome(d), "phase drift direct verdict")


def check_drift_trial(c):
    if not c["attempted"]:
        _require(not c["checked"] and not c["tangent_calls"] and "detail" not in c
                 and c["reason"] in ("warmup", "flux"), "phase drift warmup")
        return
    try:
        _check_detail(c, c["detail"])
    except (KeyError, TypeError, ArithmeticError, np.linalg.LinAlgError) as exc:
        raise ValueError("invalid phase drift trial data") from exc
