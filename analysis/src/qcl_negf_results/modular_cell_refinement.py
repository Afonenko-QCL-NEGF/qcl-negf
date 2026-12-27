"""Перепроверка одного повторного выбора панелей без переноса отклика с другого шага."""
from __future__ import annotations

import hashlib

from .equilibrium import _require
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_measurement import _array
from .modular_cell_limits import verify_cell_limits
from .modular_cell_panels import (
    DEFAULT_CANDIDATE_LIMIT, _candidate, candidate_limit, candidate_plan, panel_rules, pilot_plan, retained_count,
)
from .modular_cell_reselect import verify_cell_reselect

_KINDS = ("line", "split", "edge")


def _stats(info, axes):
    data = info["refinement"]
    _require(type(data) is dict and data.keys() == {"limits", "gap", "invalid", "decision"}
             and type(data["limits"]) is list and type(data["invalid"]) is int
             and 0 <= data["invalid"] <= (axes["nz"]+1)*axes["ne"]*axes["nk"],
             "modular cell pilot counters")
    for p in [*data["limits"], data["gap"]]:
        addr = tuple(p[k] for k in ("e", "k", "component"))
        _require(all(type(x) is int for x in addr)
                 and 1 <= addr[0] <= axes["ne"] and 1 <= addr[1] <= axes["nk"] and 0 <= addr[2] <= axes["nz"]
                 and (addr == (1, 1, 1) or (p.get("cap") != 1. and p.get("flag") is not False)),
                 "modular cell pilot address")
    return {k: data[k] for k in ("limits", "gap", "invalid")}


def pilot_history(info, axes, *, cell_candidate_limit=DEFAULT_CANDIDATE_LIMIT):
    """Проверить также краткие записи без сохранённых пробных значений."""
    stats = _stats(info, axes)
    selected, level = info["refinement"]["decision"], info["level"]
    capacity, _ = candidate_plan(axes["nz"], axes["ne"], axes["nk"], cell_candidate_limit=cell_candidate_limit)
    verify_cell_reselect(info["panels"], None, stats, selected, level,
                         nodes=info.get("nodes"), weights=info.get("weights"), candidate_capacity=capacity)
    return panel_rules(selected["bounds"], selected["orders"], level)


def _signed(area, record, field, shape):
    name = "pilot_"+field
    p = area/(name+".bin")
    _require(type(record) is dict and record.keys() == {"shape", "element", "sha256"}
             and record["element"] == "Float64" and identical(record["shape"], shape)
             and p.is_file() and not p.is_symlink(), "modular pilot "+name)
    if shape == [6, 0]:
        _require(p.stat().st_size == 0 and record["sha256"] == hashlib.sha256(b"").hexdigest(),
                 "modular pilot empty candidates")
        return ()
    return _array(area, name, record, "little")


def _catalog(area, saved, info, axes, capacity):
    s = info["panels"]["summary"]
    n = retained_count(s, capacity)
    _require(s["count"] <= (3*axes["nz"]+2)*axes["ne"]*axes["nk"],
             "modular pilot candidate limit")
    table = _signed(area, saved["candidates"], "candidates", [6, n])
    edge = info["history"][0]["moments"]["edge"]
    points = []
    for j in range(n):
        phase, spread, score, e, k, code = table[:, j].tolist()
        _require(e.is_integer() and k.is_integer() and code in (1., 2., 3.), "modular pilot candidate index")
        c = {"phase": phase, "spread": spread, "score": score, "e": int(e), "k": int(k), "kind": _KINDS[int(code)-1]}
        _candidate(c, axes, edge)
        points.append(c)
    return points


def verify_pilot(t, area, saved, low, high, moments, direct, info):
    """Независимо проверить две дуги и решение по фактически записанным наблюдениям.

    Согласие сводок и ограничений на всех узлах не заменяет повтор всех
    вещественных обращений G. Выбор самих кандидатов сверяется отдельно.
    """
    axes, plan = t["axes"], t["plan"]["cell"]
    stats = _stats(info, axes)
    p = info["panels"]
    base = panel_rules(p["bounds"], p["orders"], info["level"])
    z, e, k = (axes[key] for key in ("nz", "ne", "nk"))
    capacity, reserve = candidate_plan(z, e, k, cell_candidate_limit=candidate_limit(t))
    nodes, pilot = pilot_plan(z, e, k, info["level"], capacity)
    _require(identical(plan["candidate_capacity"], capacity) and identical(plan["candidate_bytes"], reserve)
             and identical(plan["pilot_nodes"], nodes) and identical(plan["pilot_bytes"], pilot),
             "modular pilot candidate plan")
    _require(type(saved) is dict and saved.keys() == {"values", "candidates"}
             and len(base.low) == len(stats["limits"]) <= nodes, "modular pilot records")
    points = _catalog(area, saved, info, axes, capacity)
    dims = [z+1, e, k, len(base.low)]
    values = _signed(area, saved["values"], "values", dims)
    check = verify_cell_limits(t, low, high, moments, direct, values, base, stats, scale=info["guard"]["scale"])
    decision = info["refinement"]["decision"]
    selected = verify_cell_reselect(p, points, stats, decision, info["level"],
                                    nodes=info["nodes"], weights=info["weights"], candidate_capacity=capacity)
    result = {"verification": check["verification"] and selected["verification"],
                  "limits": check, "selection": selected, "pilot_values_recomputed": False, "coverage_verified": False}
    return result, points
