"""Прямое правило Ньютона в единицах действующих допусков полевой точки."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _require
from .equilibrium_bdd_checkpoint import identical
from .modular_offgrid import _point_disk

_READINGS = ("I", "rP", "mean", "dU", "wn", "wp", "width", "dyson", "psd_relative", "jump",
             "spread", "seam_L1", "continuity_L1", "collision_used", "collision_fresh", "continuity_max",
             "field_plus_used", "field_plus_fresh", "energy_continuity", "seam_power", "window")
_NONNEGATIVE = ("rP", "dU", "wn", "wp", "width", "dyson", "jump", "spread", "seam_L1",
                "continuity_L1", "continuity_max", "window")
_CONFLICT = {"start_fraction", "group_start", "phase_start", "phase_power", "offgrid", "la_sampling",
             "anderson", "save_history", "mass_near", "radial_rule"}
_DIRECT = "newton_acceptance"
_MISSING = ("dyson", "continuity_max")


def direct_mode(t):
    """Связать все метки даже при чтении предка без исходной карточки."""
    req, it, plan = (t.get(k, {}) for k in ("request", "iteration", "plan"))
    n = t.get("newton", {})
    active = _DIRECT in req
    _require(type(n) is dict and active == (_DIRECT in it) == (_DIRECT in plan) == ("acceptance" in n)
             == ("initial_direct" in n) == ("direct" in n)
             and not any(_DIRECT in x for x in (t, t.get("operator", {}), t.get("storage", {}), n)),
             "modular Newton direct markers")
    if active:
        _require(req[_DIRECT] == it[_DIRECT] == n["acceptance"] == "direct"
                 and req["prepare"] == it["prepare"] == "transfer_newton",
                 "modular Newton acceptance")
    return active


def verify_direct_plan(t, warmup, krylov):
    """Все 224 действия зарезервированы даже при ранней остановке разогрева."""
    req, it, op, p, env = (t[k] for k in ("request", "iteration", "operator", "plan", "environment"))
    steps = req["steps"]
    _require(req.get("dispersion", "causal") == op["dispersion"] == "causal"
             and req.get("quadrature", "centres") == op["quadrature"] == "centres"
             and req.get("backend", "band") == op["backend"] == "band"
             and req.get("accelerator") == it["accelerator"] == "diagonal"
             and req["model"] == t["model"]["id"] and identical(req["shift"], t["shift"])
             and identical(p["shift"], t["shift"]) and identical(it["steps"], steps)
             and req.get("check_pairs", True) is True and it["check_pairs"] is True
             and req.get("save_free") is True and identical(req["free"], 8) and identical(it["free"], 8)
             and type(steps) is int and warmup < steps <= 1042
             and req.get("offset", False) is False and identical(req.get("mass_order", 0), 0)
             and not _CONFLICT.intersection(req)
             and not {"history_window", "mass_near", "anderson", "cell", "group_start", "radial",
                      "phase_power", "offgrid", "la_sampling"}.intersection(p)
             and not {"history_window", "offset", "mass", "fill_start", "external_used"}.intersection(t)
             and {"kernel_witness", "storage", "free_files"} <= t.keys()
             and type(t["free_files"]) is list and len(t["free_files"]) == 7 and len(t["checks"]) == 8,
             "modular Newton direct controls")
    z, e, k = (p[key] for key in ("nz", "ne", "nk"))
    shift, workers, periods = abs(t["shift"]), env["julia_threads"], op["periods"]
    _require(all(type(x) is int and x > 0 for x in (z, e, k, shift, workers, periods))
             and 0 < shift < e and periods >= 3 and periods % 2 == 1
             and identical(p["lengths"], sorted({e//shift, (e+shift-1)//shift}))
             and identical(p["classes"], shift) and identical(p["pad"], (periods//2)*shift),
             "modular Newton direct classes")
    # Пик Jv складывается из двух компактных дисперсий, выходов,
    # двух лент по 48 байт на узел, гамильтонианов и Пуассона.
    frames = [n+periods-1 for n in p["lengths"]]
    tangent = (32*z*(e+2*p["pad"])*k+32*z*e*k+96*z*max(p["lengths"])*min(workers, shift*k)
               +16*z*(k*sum(frames)+max(frames)+3)+8*(z+1)*(5*z+16))
    size = 2*z*e*k+z
    dim = min(krylov, size, max(0, steps-warmup-2))
    work = 8*size*(dim+16)+8*(dim+2)*(6*dim+16)
    logs = dict(extra_bytes=2**24, disk_bytes=2**24)
    memory = p["required_bytes"]+work+logs["extra_bytes"]
    disk = _point_disk(t, None)+logs["disk_bytes"]
    _require(identical(p[_DIRECT], logs)
             and identical(t["storage"]["matrix"], p["matrix"])
             and all(type(x) is int and 0 < x < 2**63 for x in
                     (p["kernel_bytes"], p["required_bytes"], t["storage"]["required_bytes"],
                      env["additional_safe_bytes"], env["available_disk_bytes"]))
             and max(tangent, t["storage"]["required_bytes"]) <= p["required_bytes"]
             and identical(env["required_memory_bytes"], memory) and memory <= env["additional_safe_bytes"]
             and identical(env["required_disk_bytes"], disk) and disk <= env["available_disk_bytes"],
             "modular Newton direct budget")


def verify_direct_input(t, files, kernels, result):
    """Проверить реальный вход, на котором повторили последнюю удержанную оценку."""
    from .modular_group_start import _base_plan
    from .modular_groups import _support

    _require(kernels is not None, "modular Newton direct paired kernels")
    _base_plan(t, kernels)
    graph = _support(t, kernels)[0]
    _require(graph["groups"] == graph["rings"]["groups"] == 1 and not graph["rings"]["split"],
             "modular Newton direct graph")
    # Первое состояние развёрнуто из двух диагональных неотрицательных
    # инжекций после реального ограничения пробного шага по знаку.
    for key in ("used_n", "used_p"):
        x = files[key]
        diag = x.diagonal(axis1=0, axis2=1)
        _require(np.count_nonzero(x) == np.count_nonzero(diag) and not diag.imag.any()
                 and np.all(diag.real >= 0.), "modular Newton direct sign or diagonal "+key)
    checked = result["replay_errors"]["metrics"]
    missing = [k for k in _READINGS if k not in checked]
    _require(tuple(missing) == _MISSING, "modular Newton direct first measurements")
    # Не подставляем две недоступные невязки из журнала в независимый R.
    # Сравниваем только один и тот же поднабор. Переход через границу
    # выявляем до округления результата деления на допуск.
    actual = _score({k: float(result["metrics"][k]) for k in _READINGS if k not in missing},
                    from_saved_matrices=True)
    saved = t["newton"]["direct"]
    before = {k: saved["ratios"][k] for k in actual["ratios"]}
    after = actual["ratios"]
    transitions = []
    for key in (*after, "window"):
        old, new = key in saved["failures"], key in actual["failures"]
        if old != new:
            transitions.append(dict(criterion=key, recorded_failed=old, replay_failed=new,
                                    recorded_ratio=before.get(key, saved["W"]),
                                    replay_ratio=after.get(key, actual["W"])))
    return dict(checked_arrays=len(files), checked_readings=len(actual["metrics"]), checked_ratios=len(after),
                unverified_metrics=missing, diagonal_nonnegative=True, R=actual["R"], W=actual["W"],
                recorded_R_same_subset=max(before.values()), recorded_W=saved["W"],
                worst=max(after, key=after.get), failures=actual["failures"], threshold_changes=transitions)


def _score(m, *, from_saved_matrices=False):
    # Ровно те же допуски и порядок, что у свободного шага. Список
    # отказов определяется до деления, даже вблизи порога округления.
    from .modular_history import step_checks

    fields = set(_READINGS).difference(_MISSING) if from_saved_matrices else set(_READINGS)
    _require(type(m) is dict and m.keys() == fields
             and all(type(v) is float and math.isfinite(v) for v in m.values())
             and all(m[key] >= 0. for key in _NONNEGATIVE if key in fields), "modular Newton direct metrics")
    checks = step_checks(m, 1, from_saved_matrices=from_saved_matrices)
    ratios = {key: (max(0., v) if key == "psd" else v)/limit for key, v, limit in checks}
    _require(all(math.isfinite(x) and x >= 0. for x in ratios.values()), "modular Newton direct ratios")
    failures = [key for key, v, limit in checks if v > limit]
    window = ratios.pop("window")
    return dict(metrics=m, ratios=ratios, R=max(ratios.values()), W=window, failures=failures)


def verify_direct(d, metrics):
    """Сохранить знак исходных величин и независимо восстановить все отношения."""
    _require(type(d) is dict and "metrics" in d, "modular Newton direct record")
    actual = _score(d["metrics"])
    _require(identical(actual, d) and all(identical(d["metrics"][k], v) for k, v in metrics.items()),
             "modular Newton direct score or raw metrics")
    return actual


def direct_improved(before, after, alpha):
    """Не терять уже пройденное окно и строго снижать R при каждом принятии."""
    return ((before["W"] > 1. or after["W"] <= 1.) and after["R"] < before["R"]
            and (after["R"] <= (1.-1.e-4*alpha)*before["R"] or after["R"] <= 1.))


def direct_tail(t):
    """Сверить фактический первый свободный вызов и показать динамику всех восьми."""
    n = t["newton"]
    free = []
    for row in t["checks"]:
        d = _score({k: row["metrics"][k] for k in _READINGS})
        _require(identical(d["failures"], row["failures"]), "modular Newton direct free gates")
        if not free:
            _require(identical(d, n["direct"]), "modular Newton direct first free")
        free.append(dict(step=row["step"], R=d["R"], W=d["W"],
                         worst=max(d["ratios"], key=d["ratios"].get), failures=d["failures"]))
    return dict(acceptance="direct", initial_R=n["initial_direct"]["R"], initial_W=n["initial_direct"]["W"],
                R=n["direct"]["R"], W=n["direct"]["W"], R8=max(r["R"] for r in free),
                W8=max(r["W"] for r in free), first_free_identical=True, free_scores=free,
                free_unverified_metrics=list(_MISSING))
