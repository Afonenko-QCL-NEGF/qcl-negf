"""Проверка двух свободных участков и переноса из теплового нуля БДД."""
from __future__ import annotations

import math

from .equilibrium import _require, _same

_RESIDUALS = ("r_sigma", "r_n", "r_p", "r_excess", "r_width", "r_upper", "r_green", "r_l", "r_u")
_DEFECTS = ("r_sigma", "r_n", "r_p", "r_width")
GAUSS = ("r_P", "mean", "delta_U", "linear", "neutrality")
AMPS = ("spread", "seam_L1", "continuity_L1", "collision_used", "collision_fresh")
POWER = ("energy_continuity", "seam_power", "field_plus_used", "field_plus_fresh")
BALANCE = (*AMPS, *POWER, "field", "used", "fresh")
_SCALARS = (*_RESIDUALS, *GAUSS, *BALANCE, "current", "jump_error", "before", "amount", "number",
            "direct_number", "direct_difference")


def _counts(a, *keys):
    for k in keys:
        _require(type(a[k]) is int and a[k] >= 0, "BDD count "+k)


def _numbers(a, keys):
    for k in keys:
        _require(type(a[k]) in (int, float) and math.isfinite(a[k]), "BDD number "+k)


def _vector(v, n, label):
    _require(isinstance(v, list) and len(v) == n
             and all(type(x) in (float, int) and math.isfinite(x) for x in v), "BDD "+label)


def lower_history(lower, budget):
    """На вещественной оси в нуле требуются ровно восемь свободных шагов."""
    rows = lower["history"]
    _require(set(lower) == {"passed", "history", "free_count"} and isinstance(rows, list)
             and 1 <= len(rows) <= budget, "BDD lower history")
    free, count = False, 0
    values = ("r_sigma", "r_green", "minimum_S", "minimum_G", "fraction")
    for step, row in enumerate(rows, 1):
        _require(set(row) == {"step", "mode", "free_count", *values}, "BDD lower keys")
        _counts(row, "step", "free_count")
        _numbers(row, values)
        rs, rg = row["r_sigma"], row["r_green"]
        _require(row["step"] == step and row["mode"] == ("free" if free else "prepare")
                 and (step > 1 or rg == 1) and 0 <= min(rs, rg) <= max(rs, rg) <= 2+1e-12
                 and min(row["minimum_S"], row["minimum_G"]) >= -1e-10, "BDD lower step")
        count = count+1 if free and max(rs, rg) <= 1e-8 else 0
        stop = count >= 8 or step == budget
        free = free or (rs < 3e-11 and rg < 2e-9)
        choices = {1} if free or stop else {0, *(.5**i for i in range(8))}
        _require(row["fraction"] in choices and row["free_count"] == count
                 and stop == (step == len(rows)), "BDD lower mixing or stop")
    _counts(lower, "free_count")
    _require(lower["free_count"] == count and lower["passed"] is (count >= 8), "BDD lower verdict")


def zero_audit_passed(a):
    return bool(max(a["reciprocity"], a["split_error"], *a["channel_kms"]) <= 1e-10
                and max(a["fA"], a["fbA"], *a["channel_fA"], *a["channel_fbA"],
                        *a["channel_identity"]) <= 1e-8
                and min(a["minimum_psd"], *a["channel_minimum_psd"]) >= -1e-10)


def _check_zero_audit(a):
    scalars = ("reciprocity", "fA", "fbA", "split_error", "minimum_psd")
    vectors = ("channel_kms", "channel_fA", "channel_fbA", "channel_identity", "channel_minimum_psd")
    _require(isinstance(a, dict) and set(a) == {"passed", *scalars, *vectors}, "BDD zero audit keys")
    _numbers(a, scalars)
    for k in vectors:
        _vector(a[k], 5, "zero audit "+k)
    _require(all(a[k] >= 0 for k in scalars[:-1]) and all(min(a[k]) >= 0 for k in vectors[:-1])
             and all(-1 <= v <= 1 for v in [a["minimum_psd"], *a["channel_minimum_psd"]]),
             "BDD zero audit residuals")
    _require(a["passed"] is zero_audit_passed(a), "BDD zero audit verdict")


def bridge_passed(b):
    return bool(b["residual"] <= 1e-8 and b["minimum_psd"] >= -1e-10 and abs(b["number"]-1) <= 1e-10
                and b["profile_L1"] <= 1e-10 and b["r_P"] <= 1e-9 and abs(b["mean"]) <= 1e-10
                and b["delta_U"] <= 1e-7 and b["maximum_current"] <= .05
                and ("optical" not in b or b["optical"]["passed"])
                and ("zero_audit" not in b or b["kms"] <= 1e-10 and zero_audit_passed(b["zero_audit"])))


def check_bridge(b):
    keys = ("kms", "residual", "number", "profile_L1", "minimum_psd", "maximum_current",
            "r_P", "mean", "delta_U")
    expected = {"passed", "stage", *keys}
    if "optical" in b:
        from .equilibrium_bdd_optical import check_optical

        expected.add("optical")
        check_optical(b["optical"])
    if "free_zero" in b:
        expected.add("free_zero")
    if "zero_audit" in b:
        expected.add("zero_audit")
        _check_zero_audit(b["zero_audit"])
    _require(set(b) == expected and b["stage"] == "bridge", "BDD bridge keys")
    _numbers(b, keys)
    _require(0 <= b["kms"] <= b["residual"] and -1 <= b["minimum_psd"] <= 1
             and min(b["profile_L1"], b["maximum_current"], b["r_P"], b["delta_U"]) >= 0,
             "BDD bridge residuals")
    _require(b["passed"] is bridge_passed(b), "BDD bridge verdict")


def _quality(q, joint):
    if "skipped" in q:
        _require(joint and set(q) == {"skipped"} and q["skipped"] in ("singular", "unresolved"),
                 "BDD kinetic skip")
        return
    _require(set(q) == {"error", "scale", "mass", "peak", "step"}, "BDD kinetic quality keys")
    _numbers(q, q)
    factor = 1. if joint else min(1., .15/max(q["peak"], 1e-31))
    _require(0 <= q["error"] < 1e-6 and abs(q["mass"]) < 1e-10 and q["peak"] >= 0
             and q["step"] == factor, "BDD kinetic quality")


def _blocks(b, row, n):
    _require(set(b) == {"count", "accepted", "steps", "inner", "worst"}, "BDD block keys")
    _counts(b, "count", "accepted", "steps", "inner")
    _numbers(b, ["worst"])
    tol = min(1e-8, max(1e-14, 1e-5*max(row["r_sigma"], row["r_n"], row["r_p"])))
    count = min(n, 32)
    _require(b["count"] == count and b["accepted"] <= count and b["steps"] <= 16*count
             and b["inner"] <= 22*(b["steps"]+2*count) and 0 <= b["worst"] < max(2e-11, 50*tol)
             and (b["accepted"] or b["worst"] == 0), "BDD elastic blocks")


def _joint(defects):
    if defects[-1] >= .15:
        return True
    if len(defects) <= 30:
        return False
    earlier = min(defects[-21:-11])
    return earlier > 2e-10 and min(defects[-11:]) >= .9*earlier


def _prediction(row, n, nk, defects, joint, refreshed, divided=0):
    """Смена производной сбрасывает историю. Проверяем причину раннего перехода."""
    p, step = row["prediction"], row["step"]
    keys = {"refresh", "joint", "spectral", "peak", "coeff", "clipped", "amount"}
    _require(type(p["joint"]) is bool, "BDD joint prediction")
    switch = p["joint"] and not joint
    if "entry_peak" in p:
        keys.add("entry_peak")
        _numbers(p, ("entry_peak",))
        _require(switch and step > 10 and not _joint(defects) and p["entry_peak"] > 1,
                 "BDD kinetic transfer before joint correction")
    if step <= 10:
        _require(not p["joint"], "BDD premature joint correction")
    else:
        _require(p["joint"] or not (joint or _joint(defects)), "BDD omitted joint correction")
        keys.add("quality")
        _quality(p["quality"], p["joint"])
        if p["joint"]:
            keys.add("blocks")
            _blocks(p["blocks"], row, n)
    joint = p["joint"]
    refresh = step > 10 and (switch or refreshed == 0 or step-refreshed >= (16 if joint else 64))
    _require(set(p) == keys and p["refresh"] is refresh, "BDD prediction or refresh")
    if refresh:
        refreshed = step
    depth = min(10, step-max(1, refreshed, divided)+1)
    _vector(p["coeff"], depth, "prediction depth")
    _numbers(p, ("spectral", "peak", "amount"))
    _counts(p, "clipped")
    _require(p["clipped"] <= 2*n*nk and p["amount"] >= 0 and (p["clipped"] or p["amount"] == 0)
             and p["spectral"] >= 0 and (step > 10 and not joint or p["spectral"] == 0),
             "BDD prediction corrections")
    coeff = p["coeff"]
    if p["peak"] > 50:
        _require(coeff == [0.]*(depth-1)+[1.], "BDD mixing fallback")
    else:
        _require(abs(math.fsum(coeff)-1) <= 1e-11 and p["peak"] == max(map(abs, coeff)),
                 "BDD mixing coefficients")
    return joint, refreshed


def _audit(check, nk):
    scalars = ("r_K_n", "r_K_p", "r_identity")
    _require(set(check) == {*scalars, "minimum_psd", "spectral_error_by_ring"}, "BDD free checks")
    _numbers(check, scalars)
    minima, spectrum = check["minimum_psd"], check["spectral_error_by_ring"]
    _vector(minima, 7, "PSD minima")
    _vector(spectrum, nk, "spectrum")
    _require(min(check[k] for k in scalars) >= 0 and min(spectrum) >= 0
             and max(map(abs, minima)) <= 1, "BDD free residuals")


def _score(row):
    return max(*(row[k] for k in _RESIDUALS), 100*abs(row["before"]), 10*row["r_P"],
               100*abs(row["mean"]), .1*row["delta_U"])


def _numerical(row):
    check = row["check"]
    return (row["amount"] == 0 and _score(row) <= 1e-8 and abs(row["number"]-1) <= 1e-10
            and max(check["r_K_n"], check["r_K_p"], check["r_identity"]) <= 1e-8
            and min(check["minimum_psd"]) >= -1e-10)


def _imbalance(b):
    return {k: b[k] for keys, limit in ((AMPS, .05), (POWER, 5e-5)) for k in keys if abs(b[k]) > limit}


def last_free_step(row, replay):
    """Пороги те же. Из-за отсутствия предыдущего G три нормы остаются из истории."""
    data = dict(row, **replay, **replay["charge"], **replay["gauss"])
    data["before"] = data["number"]-1
    valid = bool(_numerical(data))
    balanced = not _imbalance(replay["balance"])
    agrees = valid == _numerical(row) and balanced == (not _imbalance(row))
    return dict(numerical_passed=valid, balance_passed=balanced, agrees=agrees,
                from_history=["r_green", "r_l", "r_u"])


def _values(row, mode, volts, *, initial_step=1):
    _numbers(row, _SCALARS)
    errors = [row[k] for k in _RESIDUALS]
    _require(0 <= min(errors) <= max(errors) <= 2+1e-12 and 0 <= row["jump_error"] <= 1e-10
             and (row["step"] > initial_step or errors[-3:] == [1, 1, 1]), "BDD map residuals")
    _require(min(row[k] for k in (*AMPS[:3], "r_P", "delta_U", "linear", "neutrality")) >= 0,
             "BDD nonnegative residuals")
    before, amount, error = row["before"], row["amount"], row["number"]-1
    if mode == "prepare" and abs(before) > 1e-14:
        _require(0 < abs(amount) <= 1 and -before/amount > 1e-12 and abs(error) <= 1e-11,
                 "BDD applied charge transfer")
    else:
        _require(amount == 0 and before == error, "BDD unmodified charge")
    _same(row["neutrality"], abs(error), "BDD neutrality", atol=1e-12)
    _require(row["direct_difference"] >= 0 and
             row["direct_difference"]+1e-12 >= abs(row["number"]-row["direct_number"]),
             "BDD direct charge")
    edge = row["boundary"]
    _require(set(edge) == {"n", "p", "removed_current", "dispersion"}, "BDD boundary keys")
    _numbers(edge, edge)
    _require(min(edge["n"], edge["p"], edge["dispersion"]) >= 0, "BDD boundary signs")
    _same(row["field"], volts*row["current"], "BDD field power")
    for key in ("used", "fresh"):
        _same(row["field_plus_"+key], row["field"]+row[key], "BDD total power")
    _same(row["seam_power"], row["energy_continuity"]+row["field_plus_used"],
          "BDD seam power", atol=1e-11)


def _capacity(before, thermal):
    return thermal > 1e-12 and abs(before) <= thermal


def _preparation(row, mode):
    """Границы линейного переноса и журнал деления пробного шага."""
    if "occupied_transfer" in row:
        q = row["occupied_transfer"]
        _require(mode == "prepare" and isinstance(q, dict)
                 and set(q) == {"response", "thermal_response"}, "BDD occupied transfer")
        _numbers(q, q)
        err, change, response = row["before"], row["amount"], q["response"]
        _require(err > 1e-14 and -1 <= change < 0 and q["thermal_response"] >= -1e-10
                 and not _capacity(err, q["thermal_response"]) and _capacity(err, response)
                 and abs(err+change*response) <= 1e-11, "BDD occupied response")
        _same(row["direct_number"], (1+change)*response, "BDD remaining occupation",
              atol=1e-10, rtol=1e-10)
    if "halving" in row:
        h = row["halving"]
        _require(mode == "prepare" and row["step"] > 1 and isinstance(h, dict)
                 and set(h) == {"fraction", "rejected"} and isinstance(h["rejected"], list)
                 and 1 <= len(h["rejected"]) <= 8 and type(h["fraction"]) is float
                 and h["fraction"] == 2.**-len(h["rejected"]), "BDD trial halving")
        for item in h["rejected"]:
            _require(isinstance(item, dict) and set(item) == {"before", "thermal_response", "occupied"},
                     "BDD rejected trial")
            _numbers(item, item)
            err = item["before"]
            _require(abs(err) > 1e-14 and min(item["thermal_response"], item["occupied"]) >= -1e-10
                     and not _capacity(err, item["thermal_response"])
                     and (err < 0 or not _capacity(err, item["occupied"])), "BDD feasible trial rejected")


def field_history(field, cfg, energy_eV):
    """Восстанавливаем оба счётчика с нуля, включая новый отсчёт после рестарта."""
    rows, resume = field["history"], field["resume"]
    n, nk, target = field["rule"]["length"], cfg["rings"], cfg["free_steps"]
    _require(isinstance(rows, list) and 1 <= len(rows) <= cfg["field_steps"], "BDD history")
    free, joint = resume, False
    count = numerical = refreshed = divided = 0
    defects = []
    first_imbalance = None
    for step, row in enumerate(rows, 1):
        mode = "replay" if resume and step == 1 else "free" if free else "prepare"
        _counts(row, "step", "free_count")
        _require(row["step"] == step and row["mode"] == mode, "BDD step or mode")
        keys = {"step", "mode", "free_count", "boundary", *_SCALARS}
        if "window_rule" in field:
            keys.add("flux")
            _require("flux" in row, "BDD window missing flux")
            _numbers(row, ("flux",))
        _values(row, mode, field["voltage"]*energy_eV)
        _preparation(row, mode)
        if "occupied_transfer" in row:
            keys.add("occupied_transfer")
        if "halving" in row:
            keys.add("halving")
            divided = step
        score = _score(row)
        defects.append(max(row[k] for k in _DEFECTS))
        if mode == "free":
            keys.add("check")
            _audit(row["check"], nk)
            valid = _numerical(row)
        else:
            valid = False
        violations = _imbalance(row)
        if valid and violations and first_imbalance is None:
            first_imbalance = dict(step=step,
                                   current_A_cm2={k: v for k, v in violations.items() if k in AMPS},
                                   power_W_cm2={k: v for k, v in violations.items() if k in POWER})
        numerical = numerical+1 if valid else 0
        count = count+1 if valid and not violations else 0
        drift = mode == "free" and not valid
        stop = numerical >= target or step == cfg["field_steps"] or drift
        _require(row["free_count"] == count and stop == (step == len(rows)), "BDD count or stop")
        if not stop:
            if free or score < 2e-10:
                free = True
            else:
                keys.add("prediction")
                joint, refreshed = _prediction(row, n, nk, defects, joint, refreshed, divided)
        _require(set(row) == keys, "BDD row keys")
    status = ("stationary" if count >= target else "drift" if drift else
              "unbalanced" if numerical >= target else "budget")
    _require(field["status"] == status and field["free_count"] == count
             and field["checkpoint"] is free, "BDD field verdict")
    return dict(numerical_free_count=numerical, numerical_tail_passed=numerical >= target,
                steps=len(rows), final_score=score, first_imbalance=first_imbalance)
