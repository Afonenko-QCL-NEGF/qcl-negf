"""Подготовка Γ на общей мере. Сама история на следующий шаг не переносится."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _E, _require
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_floor import CONTOUR_METRICS, FLOOR_METRICS, FloorAudit
from .equilibrium_bdd_root import root_log
from .equilibrium_matsubara import _poisson


def width_controls(t, *, plan):
    op = t["causal"]
    enabled = "prepare_steps" in op
    _require(enabled == ("prepare_history" in op) and ("preparation" in t) == (enabled and not plan),
             "BDD width preparation presence")
    if "prepare_metric" in op:
        _require(enabled and op["prepare_metric"] in ("joint", "guarded", "root", "contour", *FLOOR_METRICS)
                 and type(op["prepare_history"]) is int
                 and op["prepare_history"] > 0, "BDD preparation metric")
        if op["prepare_metric"] in FLOOR_METRICS:
            contour = op["prepare_metric"] in CONTOUR_METRICS
            _require((op.get("contour_charge") is True and "thermal_scattering" not in op) if contour
                     else "contour_charge" not in op, "BDD preparation floor measure")
    if not enabled:
        return False
    steps, depth = op["prepare_steps"], op["prepare_history"]
    _require(type(steps) is int and type(depth) is int and 0 <= depth <= steps and steps > 0
             and op.get("mode") == "neutral" and op.get("area_rule") == "midpoint"
             and "area_order" in op and "width_mix" not in op and "area_refine" not in op
             and "previous_sha256" in t, "BDD width preparation controls")
    if op.get("prepare_metric") == "root":
        _require(depth == 3 and "thermal_scattering" not in op, "BDD root preparation controls")
        if not plan:
            root_log(t, steps)
    elif not plan:
        _check_log(t, steps, depth)
    return True


def _check_log(t, steps, depth):
    p = t["preparation"]
    z = t["dimensions"]["cells"]
    points = t["rule"]["length"]*len(t["nodes"])*t["dimensions"]["rings"]

    def finite(x):
        return type(x) is float and math.isfinite(x)

    def vector(v, n):
        return type(v) is list and len(v) == n and all(map(finite, v))

    _require(set(p) == {"log", "initial_mu", "initial_U"} and finite(p["initial_mu"])
             and vector(p["initial_U"], z) and type(p["log"]) is list and len(p["log"]) == steps,
             "BDD preparation log")
    mu, u = p["initial_mu"], np.array(p["initial_U"])
    mixed = []
    numbers = {"mu_in", "mu", "Iold", "I", "rP", "residual", "check", "psd"}
    fields = numbers | {"j", "extra", "accepted", "limited", "c", "profile", "raw_U", "U"}
    joint = "prepare_metric" in t["causal"]
    guarded = t["causal"].get("prepare_metric") == "guarded"
    contour = t["causal"].get("prepare_metric") in CONTOUR_METRICS
    floor = None
    if t["causal"].get("prepare_metric") in FLOOR_METRICS:
        fields.add("floor")
        floor = FloorAudit(t["passport"], z, depth)
    if contour:
        fields.add("contour")
    if guarded:
        fields.update(("guard_reference", "guard_proposal"))
    if joint:
        diagnostics = {"wn_thermal", "wp_thermal", "dU", "profile_L1"}
        fields.update(diagnostics)
        numbers.update(diagnostics)
    if joint or "backtracks" in p["log"][0]:
        fields.add("backtracks")
    for j, row in enumerate(p["log"], 1):
        m = max(1, min(j, depth))
        _require(set(row) == fields
                 and all(finite(row[k]) for k in numbers) and identical(row["j"], j)
                 and identical(mu, row["mu_in"]) and type(row["limited"]) is int and 0 <= row["limited"] <= points
                 and row["rP"] >= 0 and row["residual"] >= 0 and 0 <= row["check"] <= 1e-10
                 and row["psd"] >= -1e-10 and abs(row["I"]-1) <= 1e-10
                 and all(vector(row[k], z) for k in ("profile", "raw_U", "U"))
                 and abs(math.fsum(row["profile"])-row["I"]) <= 1e-10, "BDD preparation step")
        c, extra, accepted = row["c"], row["extra"], row["accepted"]
        if contour:
            a = row["contour"]
            values = {"T", "B", "left", "right", "side_bound", "direct_I", "direct_L1"}
            _require(set(a) == values | {"side_order"} and identical(a["side_order"], 8)
                     and all(finite(a[k]) for k in values) and min(a["direct_L1"], a["side_bound"]) >= 0
                     and abs(math.fsum(a[k] for k in ("T", "B", "left", "right"))-row["I"]) <= 1e-10
                     and abs(a["direct_I"]-row["I"]) <= a["direct_L1"]+1e-10, "BDD contour preparation")
        _require(type(extra) is bool and type(accepted) is bool and (not extra or m > 1)
                 and vector(c, m) and abs(math.fsum(c)-1) <= 1e-10 and math.fsum(map(abs, c)) <= 16+1e-10
                 and (extra and any(c[:-1]) if accepted else c == [0.]*(m-1)+[1.]),
                 "BDD preparation Anderson decision")
        compared = False
        if guarded:
            ref, trial = row["guard_reference"], row["guard_proposal"]
            if ref == [] and trial == []:
                _require(not accepted, "BDD preparation guard missing comparison")
            else:
                _require(extra and vector(ref, 7) and vector(trial, 7)
                         and min(ref) >= 0 and min(trial) >= 0
                         and accepted == all(x <= y for x, y in zip(trial, ref)),
                         "BDD preparation guard comparison")
                compared = True
        if "backtracks" in row:
            n = row["backtracks"]
            _require(type(n) is int and 0 <= n <= 4 and (n == 0 or extra and (accepted or n == 4 or compared)),
                     "BDD preparation backtracks")
            if accepted and n:
                # Восстанавливаем веса до делений по c' = (c + e_m)/2.
                original = [math.ldexp(x, n) for x in c[:-1]] + [1+math.ldexp(c[-1]-1, n)]
                _require(math.fsum(map(abs, original)) <= 16+1e-10, "BDD preparation backtracks norm")
        delta, gauss = _poisson(t["passport"], u, row["profile"])
        _require(np.max(abs(u+delta-row["raw_U"])) <= 1e-10
                 and abs(gauss["r_P"]-row["rP"]) <= 1e-10+gauss["r_P_roundoff_bound"],
                 "BDD preparation Poisson")
        if joint:
            # Скачки смещения на физических гранях дают ошибку листа в Кл/м².
            dose = _E*t["passport"]["sheet_cm2"]*1e4
            defect = math.fsum(map(abs, gauss["cell_imbalance_C_m2"]))/dose
            _require(0 <= row["wn_thermal"] <= 2+1e-10 and 0 <= row["wp_thermal"] <= 2+1e-10
                     and row["dU"] == np.max(abs(row["raw_U"]-u))
                     and abs(row["dU"]-gauss["delta_U"]) <= 1e-10
                     and row["profile_L1"] >= 0 and abs(row["profile_L1"]-defect) <= 1e-10,
                     "BDD joint preparation diagnostics")
            if floor is not None:
                floor.check(row, u, gauss)
        mixed.append(.5*(u+row["raw_U"]))
        expected = np.asarray(c) @ np.asarray(mixed[-m:])
        mu, u = row["mu"], np.array(row["U"])
        _require(np.max(abs(expected-u)) <= 1e-10, "BDD preparation potential")


def unpack_width(packed, n, q, r, k):
    """Колонки верхнего треугольника в Julia совпадают со строками нижнего."""
    i, j = np.tril_indices(r)
    w = np.empty((n, q, r, r), dtype=np.complex128)
    w[:, :, i, j] = w[:, :, j, i] = packed[:, :, k].reshape(n, q, -1)
    return w
