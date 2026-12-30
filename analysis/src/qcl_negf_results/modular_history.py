"""Порядок подстановок Solver и контроль журнала свободного хвоста."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _current_profile, _require
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_replay import _CURRENT, _NUMBER, _POWER, _gap
from .modular_cell_consistency import verify_cell_consistency
from .modular_cell_history import verify_cell_history
from .modular_cell_panels import candidate_limit
from .modular_cell_support import support_mode
from .modular_models import DIAGONAL_BDD_IDS, representation_modes
from .modular_newton_score import direct_mode
from .modular_radial_history import radial_controls, radial_history
from .modular_resolved_la import joint_la, resolved_la
from .modular_observables import _OPTIONAL, _REQUIRED, metric_header

_HISTORY = {"request", "preparation", "checks"}
_FREE = {"step", "mode", "metrics", "mu", "failures", "tail", "current", "profile"}
_PREPARATION = {"step", "mode", "metrics", "mu", "mixing"}
_METRICS = _REQUIRED | _OPTIONAL | {"dyson", "continuity_max", "projected_loss"}


def step_checks(m, shift, *, from_saved_matrices=False):
    """Действующие критерии свободного шага в порядке исходных проверок."""
    checks = [("direct_number", abs(m["I"]-1.), 1e-10), ("poisson", m["rP"], 1e-9),
              ("mean", abs(m["mean"]), 1e-10), ("dU", m["dU"], 1e-7)]
    checks.extend((key, m[key], 1e-8) for key in ("wn", "wp", "width"))
    if not from_saved_matrices:
        checks.append(("dyson", m["dyson"], 1e-8))
    checks.extend((("psd", -m["psd_relative"], 1e-10), ("jump", m["jump"], 1e-10)))
    if not shift:
        checks.append(("kms", m["kms"], 1e-10))
        if "maximum_current" in m:  # Прежние журналы не запрашивали этот критерий.
            checks.append(("maximum_current", m["maximum_current"], .05))
    checks.extend((key, abs(m[key]), .05)
                  for key in ("spread", "seam_L1", "continuity_L1", "collision_used", "collision_fresh"))
    if not from_saved_matrices:
        checks.append(("continuity_max", abs(m["continuity_max"]), .05))
    checks.extend((key, abs(m[key]), 5e-5)
                  for key in ("field_plus_used", "field_plus_fresh", "energy_continuity", "seam_power"))
    checks.append(("window", m["window"], 1e-3))
    return checks


def solver_failures(m, shift):
    """Воспроизвести порядок отказов linked_modular_failures по записанным метрикам."""
    return [key for key, value, limit in step_checks(m, shift) if value > limit]


def _finite(x):
    return type(x) in (float, int) and math.isfinite(x)


def _row(row, step, mode, adaptive=False, radial=False):
    fields = _FREE if mode == "free" else _PREPARATION
    if adaptive:
        fields = fields | {"cell"}
    if radial:
        fields = fields | {"radial"}
    _require(isinstance(row, dict) and row.keys() == fields and identical(row["step"], step)
             and row["mode"] == mode and type(row["mu"]) is float and math.isfinite(row["mu"])
             and isinstance(row["metrics"], dict) and all(map(_finite, row["metrics"].values())),
             "modular history "+mode)
    return row["metrics"]


def _vectors(t, row):
    a, m = t["axes"], row["metrics"]
    current, profile = row["current"], row["profile"]
    _require(all(type(v) is list and len(v) == n and all(map(_finite, v))
                 for v, n in ((current, a["nz"]+1), (profile, a["nz"]))), "modular free vectors")
    cuts = _current_profile({"current_A_cm2": current}, a["faces_nm"])
    _gap(m["I"], math.fsum(profile), "modular free I", _NUMBER)
    _gap(m["spread"], cuts["current_span_A_cm2"], "modular free spread", _CURRENT)
    if "maximum_current" in m:
        # Максимум выбирается из того же вектора, без округления или интегрирования.
        _require(m["maximum_current"] == max(map(abs, current)), "modular zero current")
    _gap(m["current_mean"], cuts["mean_current_A_cm2"], "modular free mean current", _CURRENT)
    _gap(m["field"], t["voltage"]*a["energy_scale_eV"]*current[0], "modular free field", _POWER)


def _anderson_plan(t, steps):
    req, plan = t["request"], t.get("plan", {})
    _require(("anderson" in req) == ("anderson" in plan), "modular Anderson control")
    if "anderson" not in req:
        return
    h, method = req.get("history", 0), req["anderson"]
    _require(type(h) is int and 2 <= h <= 24 and method in ("joint", "joint_floor")
             and {"iteration", "environment", "operator", "storage"} <= t.keys()
             and identical(t["storage"]["history"], h), "modular Anderson method")
    z, e, k = (t["axes"][key] for key in ("nz", "ne", "nk"))
    matrix = 16*z*z*e*k
    packed = 16*(3*(z*(z+1)//2)*e*k+z)
    small = 8*(12*h*h+2*z*h+24*h+k+z*z+8*z)+2**17
    log = steps*(2048+64*(4*h+2*z+16))
    extra = max(0, (2*h+1)*packed-4*h*matrix)+small+3*log
    other = sum(plan.get(key, {}).get("extra_bytes", 0) for key in ("cell", "radial"))
    env = t["environment"]
    _require(identical(plan["anderson"], dict(method=method, history=h, steps=steps,
                                             extra_bytes=extra, log_bytes=log))
             and env["required_memory_bytes"] >= plan["required_bytes"] >= t["storage"]["required_bytes"]+extra+other
             and env["required_disk_bytes"] >= 2*log, "modular Anderson plan")


def _controls(t, mode, steps, free):
    """Сверить явные параметры и раскрытые Runner значения по умолчанию."""
    req = t["request"]
    limit = candidate_limit(t)
    coord = t["model"]["representation"] == "bdd_coordinates"
    blend, pairs = req.get("blend", .5), req.get("check_pairs", True)
    _require(_finite(blend) and 0 < blend <= 1 and type(pairs) is bool, "modular iteration options")
    iteration = dict(prepare=mode, steps=steps, free=free, blend=float(blend), check_pairs=pairs)
    if "accelerator" in req:
        accel = req["accelerator"]
        allowed = "diagonal" if t["model"]["covariance"] == "D" else "block"
        if not coord:
            allowed = "wannier"
        _require(accel == "none" or (accel == allowed and req.get("backend", "band") == "band"),
                 "modular accelerator")
        iteration["accelerator"] = accel
    _anderson_plan(t, steps)
    if "anderson" in req:
        iteration["anderson"] = req["anderson"]
    if "newton_acceptance" in req:
        iteration["newton_acceptance"] = req["newton_acceptance"]
    cell = {}
    if req.get("quadrature", "centres") == "adaptive":
        level, order = req.get("cell_level", 4), req.get("guard_order", 8)
        _require(type(level) is int and 2 <= level <= 8 and type(order) is int and 2 <= order <= 64
                 and {"iteration", "operator", "plan", "cell_files", "kernel_witness"} <= t.keys()
                 and req.get("accelerator", "none") in ("none", "diagonal")
                 and req.get("dispersion", "causal") == "causal" and mode != "transfer_newton"
                 and req.get("offset", False) is False and identical(req.get("mass_order", 0), 0)
                 and not {"offset", "mass"} & t.keys(), "modular adaptive controls")
        if "offgrid" in req:
            _require(identical(req["model"], t["model"]["id"]) and coord
                     and req["model"] in DIAGONAL_BDD_IDS
                     and type(req["offgrid"]) is int and req["offgrid"] in (3, 5)
                     and req.get("backend", "band") == "band" and pairs
                     and identical(req.get("history", 0), 0)
                     and (free == 1 or req.get("save_free") is True)
                     and not {"phase_power", "phase_start", "group_start", "start_fraction",
                              "anderson", "save_history", "radial_rule"} & req.keys()
                     and not {"anderson", "history_window"} & t["plan"].keys(),
                     "modular adaptive subcell configuration")
        cell = dict(quadrature="adaptive", cell_level=level, guard_order=order)
        if "cell_rule" in req:
            _require(req["cell_rule"] in ("fejer2", "edge_cubic")
                     or (req["cell_rule"] == "resonance" and level >= 5 and req.get("cell_moments") is True),
                     "modular cell rule")
            cell["cell_rule"] = req["cell_rule"]
        if "cell_moments" in req:
            _require(req["cell_moments"] is True, "modular cell moments")
            cell["cell_moments"] = True
        if "cell_support" in req:
            _require(req["cell_support"] in ("audit", "refine") and cell.get("cell_rule") == "resonance",
                     "modular cell support option")
            cell["cell_support"] = req["cell_support"]
        if "cell_candidate_limit" in req:
            cell["cell_candidate_limit"] = limit
        iteration.update(cell)
    else:
        _require(req.get("quadrature", "centres") == "centres"
                 and not {"cell_level", "guard_order", "cell_rule", "cell_moments", "cell_support",
                          "cell_candidate_limit"} & req.keys()
                 and "cell_files" not in t and "cell" not in t.get("plan", {}), "modular centre controls")
    radial = radial_controls(t)
    iteration.update(radial)
    _require("iteration" not in t or identical(t["iteration"], iteration), "modular iteration")
    phases, tails = req.get("phases", 17), req.get("tails", 0 if coord else 1)
    dispersion, backend = req.get("dispersion", "causal"), req.get("backend", "band")
    depth, seed = req.get("history", 0), req.get("seed_factor", 1.)
    _require(type(phases) is int and phases > 0 and phases % 2 == 1 and type(tails) is int
             and tails >= 0 and (not coord or tails == 0) and dispersion in ("causal", "truncated")
             and backend in ("band", "direct") and type(depth) is int and 0 <= depth <= 24
             and _finite(seed) and seed > 0, "modular operator options")
    if "operator" in t:
        periods = t["configuration"]["bdd_periods"]
        _require(type(periods) is int and periods >= 3 and periods % 2 == 1
                 and phases >= 3 and tails <= min(periods//2, phases//2), "modular tails or periods")
        expected = dict(phases=phases, tails=tails, dispersion=dispersion, periods=periods,
                        backend=backend, quadrature="centres")
        expected.update(cell)
        expected.update(radial)
        if "offgrid" in req:
            expected["offgrid"] = req["offgrid"]
        if resolved_la(t):
            expected["la_sampling"] = "resolved"
        _require(joint_la(t) == (bool(cell) and "la_sampling" in expected),
                 "modular joint LA plan")
        _require(identical(t["operator"], expected), "modular operator")
        if "plan" in t:
            a = t["axes"]
            pad = (periods//2)*abs(t["shift"]) if dispersion == "causal" else 0
            modes = representation_modes(t["model"]["representation"])
            plan = dict(nz=a["nz"], ne=a["ne"], nk=a["nk"], step=a["step"], periods=periods, modes=modes,
                        voltage=t["voltage"], shift=t["shift"], history=depth, pad=pad,
                        matrix=16*a["nz"]**2*a["ne"]*a["nk"])
            _require(all(identical(t["plan"][k], v) for k, v in plan.items()), "modular operator plan")
            if cell:
                from .modular_cells import verify_cell_plan

                verify_cell_plan(t)


def history(t, files):
    """Сверить журнал с последним сохранённым выходом, включая счётчик удачных шагов."""
    direct_mode(t)
    audit = support_mode(t)
    if not (_HISTORY | {"restart_mode", "iteration", "free_files", "newton", "cell_files", "radial_files", "radial_faces"}) & t.keys():
        candidate_limit(t)
        return dict(status="unavailable")
    _require(_HISTORY <= t.keys() and isinstance(t["request"], dict), "modular history fields")
    request, prep, checks = t["request"], t["preparation"], t["checks"]
    mode, steps, free = request.get("prepare", "none"), request.get("steps", 0), request.get("free", 1)
    assisted = mode == "transfer_newton"
    _require(assisted == ("newton" in t), "modular Newton presence")
    _require(("previous_sha256" in t) == ("restart_mode" in t)
             and t.get("restart_mode", "fresh") in ("fresh", "used", "history")
             and (t.get("restart_mode") != "history" or request.get("save_history") is True)
             and ("restart_mode" not in request or request["restart_mode"] == t.get("restart_mode")),
             "modular restart mode")
    _require(type(steps) is int and type(free) is int and 0 <= steps <= 1049 and 1 <= free <= 1050-steps
             and mode in ("none", "thermal", "charge", "transfer", "damped", "transfer_newton")
             and (mode == "none") == (steps == 0)
             and (mode != "thermal" or not t["shift"]) and (mode not in ("charge", "transfer") or t["shift"] != 0)
             and type(prep) is list and len(prep) <= steps and bool(prep) == bool(steps)
             and type(checks) is list and len(checks) == free, "modular history plan")
    _controls(t, mode, steps, free)
    save = request.get("save_free", False)
    _require(type(save) is bool and save == ("free_files" in t) and
             (not save or (isinstance(t["free_files"], list) and len(t["free_files"]) == free-1)),
             "modular free file count")
    prep_mode, prep_limit = mode, steps
    if assisted:
        from .modular_newton import WARMUP, verify_newton

        prep_mode, prep_limit = "transfer", min(WARMUP, steps)
        _require(len(prep) <= prep_limit and {"steps", "tail", "groups", "iteration"} <= t.keys(),
                 "modular Newton history")
    adaptive = "cell_files" in t
    radial = "radial_files" in t
    if adaptive:
        operator = dict(t["operator"], axes=t["axes"], channels=t["channels"])
    for i, row in enumerate(prep, 1):
        m = _row(row, i, prep_mode, adaptive, radial)
        _require(isinstance(row["mixing"], dict) and
                 ((mode == "thermal" and i < len(prep)) or identical(row["mu"], t["mu"])),
                 "modular preparation mu or mixing")
        ready = max(m["wn"], m["wp"], m["width"], m["dU"], m["rP"], abs(m["I"]-1.), m.get("dmu", 0.)) <= 1e-11
        if adaptive:
            verify_cell_history(operator, row, free=False, compact=request.get("accelerator") == "diagonal")
            ready = ready and row["cell"]["reason"] == "consistent"
        if radial:
            gates = radial_history(t, row, free=False)
            ready = ready and not gates
        _require((i == len(prep)) == (ready or i == prep_limit), "modular preparation stop")

    prepared = len(prep)
    if assisted:
        newton = verify_newton(t)
        prepared += newton["calls"]
    tail = 0
    phase_checks = []
    zero = t["shift"] == 0
    # Старые нулевые журналы не содержат максимума. В пределах одного
    # журнала состав метрик обязан совпадать с последним шагом.
    maximum = "maximum_current" in t["metrics"]
    allowed = _METRICS | {"maximum_current"} if zero else _METRICS
    for i, row in enumerate(checks, prepared+1):
        m = _row(row, i, "free", adaptive, radial)
        metric_header(m)
        _require(identical(row["mu"], t["mu"]), "modular free mu")
        _require(m.keys() <= allowed and ("kms" in m) == zero
                 and ("maximum_current" in m) == maximum, "modular free correction")
        _vectors(t, row)
        failures = solver_failures(m, t["shift"])
        if adaptive:
            failures.extend(verify_cell_history(operator, row, free=True, compact=False))
            phase_checks.append(verify_cell_consistency(t, row))
        if radial:
            failures.extend(radial_history(t, row, free=True))
        tail = 0 if failures else tail+1
        _require(identical(failures, row["failures"]) and identical(tail, row["tail"]),
                 "modular free failures or tail")
    last = checks[-1]
    _require(identical(last["metrics"], t["metrics"])
             and all(np.array_equal(last[k], files[k]) for k in ("current", "profile")),
             "modular free final output")
    _require(identical(t.get("tail", tail), tail) and identical(t.get("steps", i), i),
             "modular history totals")
    report = dict(status="checked", prepare=mode, prepared=prepared, free=free, tail=tail,
                  last_failures=last["failures"], matrix_steps_checked=1)
    from .modular_anderson import verify_anderson

    checked = verify_anderson(t)
    if checked:
        report["anderson"] = checked
    if adaptive:
        report["phase_balances"] = phase_checks
    if audit:
        report["support"] = dict(preparation_rows=len(prep), free_rows=free, saved_free_rows=len(t["cell_files"]),
                                 coverage_verified=False, phase_matrices_saved=False)
    if assisted:
        report["newton"] = newton
    return report
