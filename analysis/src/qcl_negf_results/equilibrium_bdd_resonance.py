"""Арифметика --probes на фиксированном X. Узловые значения в отчёт не входят."""
from __future__ import annotations

from functools import lru_cache
import math

import numpy as np

from .equilibrium import _CHANNELS, _EPS, _require, _same, _values
from .equilibrium_annular import annular_faces
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_history import _numbers

_ADDITIVE = ("number", "profile", "current", "power")
_ALL = (*_ADDITIVE, "spectrum")
_SCOPE = "selected_cells_at_fixed_sources"


def _components(v, keys, dim):
    z, r = dim["cells"], dim["rank"]
    _require(set(v) == set(keys), "probe components")
    _numbers(v, ("number", "power"))
    out = dict(v, profile=_values(v["profile"], (z,)), current=_values(v["current"], (z+1,)))
    if "spectrum" in keys:
        # Julia сериализует по столбцам.
        matrix = [[complex(a["re"], a["im"]) for a in col] for col in v["spectrum"]]
        out["spectrum"] = _values(matrix, (r, r)).T
    return out


def _norm(k, x):
    if k == "profile":
        return math.fsum(abs(x))
    if k == "current":
        return float(max(abs(x)))
    return float(np.linalg.norm(x)) if k == "spectrum" else abs(x)


def _errors(v, keys):
    _numbers(v, keys)
    _require(set(v) == set(keys) and min(v.values()) >= 0, "probe error estimates")


def _limits(value, atol, rtol):
    return {k: atol+rtol*_norm(k, v) for k, v in value.items()}


def _score(error, limits):
    return max(error[k]/lim for k, lim in limits.items())


def _request(c, control, t):
    k, j, o = c["k"], c["j"], c["options"]
    rule = t["rule"]
    _require(identical(control, dict(k=k, j=j, options=o))
             and set(o) == {"axis", "method", "order", "scan", "max_depth", "max_evaluations", "atol", "rtol"}
             and all(type(i) is int for i in (k, j, o["order"], o["scan"], o["max_depth"], o["max_evaluations"]))
             and 1 <= k <= t["dimensions"]["rings"] and 1 <= j <= rule["length"]
             and o["axis"] in ("energy", "k2") and o["method"] in ("auto", "direct")
             and 2 <= o["order"] <= 32 and 1 <= o["scan"] <= 1024 and 0 <= o["max_depth"] <= 64
             and o["max_evaluations"] >= 0, "probe request")
    _numbers(o, ("atol", "rtol"))
    _require(o["atol"] > 0 and 0 <= o["rtol"] < 1 and identical(c["index"], rule["first"]+j-1),
             "probe tolerance or physical index")
    _same(c["energy"], (c["index"]+rule["phase"])*rule["step"], "probe energy")
    return o["axis"], k, j


@lru_cache(maxsize=32)
def _rule(n, trapezoid):
    """Независимые веса на [0,1] из моментов многочленов Чебышёва."""
    i = np.arange(n)
    if trapezoid:
        w = np.ones(n)/(n-1)
        w[[0, -1]] /= 2
        return i/(n-1), w
    x = -np.cos(np.pi*i/(n-1))
    moments = np.zeros(n)
    moments[::2] = 1/(1-i[::2]**2)
    matrix = np.polynomial.chebyshev.chebvander(x, n-1)
    return (x+1)/2, np.linalg.solve(matrix.T, moments)


def _measure(c, t, faces):
    o, m, panels = c["options"], c["measure"], c["panels"]
    k, a, b = c["k"]-1, c["lo"], c["hi"]
    step = t["rule"]["step"]
    wk = t["bdd_layout"]["axes"]["k"]["weights"][k]
    radial = o["axis"] == "k2"
    bounds = faces[k:k+2]**2 if radial else c["energy"]+step*np.array([-.5, .5])
    width = 2*math.pi*wk if radial else step
    tol = 128*_EPS*max(abs(a), abs(b), width)
    _same([a, b], bounds, "probe interval", atol=tol)
    _require(a < b and m["rule"] == ("d_k2_over_2" if radial else "d_energy"), "probe measure")
    _same([m["step"], m["wk"], m["expected"]], [step, wk, width], "probe scaling")
    if not panels:
        _require("weights" not in m and "applied" not in m, "probe absent weights")
        return
    trap = c["rule"] == "trapezoid"
    n = min(o["scan"], (o["max_evaluations"]-1)//2) if trap else o["order"]
    _require(n > 0, "probe panel order")
    points, weights = _rule(2*n+1, trap)
    left, total = a, []
    for p in panels:
        right = p["hi"]
        x, w = _values(p["nodes"]), _values(p["weights"])
        _require(p["lo"] == left < right and type(p["depth"]) is int and 0 <= p["depth"] <= o["max_depth"]
                 and x.ndim == 1 and x.shape == w.shape and x[0] == left and x[-1] == right
                 and np.all(np.diff(x) >= 0) and np.all(w > 0), "probe panel")
        amount = (right-left)*(.5 if radial else 1.)
        _same(x, left+(right-left)*points, "probe panel nodes", atol=tol)
        _same(w, amount*weights, "probe panel weights", atol=128*_EPS*amount)
        total.append(math.fsum(w))
        left = right
    _require(left == b, "probe coverage")
    _same(m["weights"], math.fsum(total), "probe rule weights", rtol=128*_EPS*len(panels))
    _same(m["weights"], width, "probe integral measure", atol=tol, rtol=128*_EPS*len(panels))
    applied = m["weights"]
    if "rule_candidate" in c:
        rule = c["rule_candidate"]
        x, w = _values(rule["nodes"]), _values(rule["weights"])
        _require(w.shape == x.shape == (2*o["order"],) and a <= x[0] <= x[-1] <= b
                 and np.all(np.diff(x) >= 0) and np.all(w > 0), "probe pole nodes")
        _same(math.fsum(w), width, "probe pole weights", rtol=1.e-9, atol=tol)
        if c["method"] == "poles":
            applied = math.fsum(w)
    _same(m["applied"], applied, "probe applied weights")


def _budget(c):
    o, panels = c["options"], c["panels"]
    n, cap, count = o["order"], o["max_evaluations"], c["evaluations"]
    pole, candidate = c["method"] == "poles", "rule_candidate" in c
    _require(type(count) is int and 0 <= count <= cap and c["method"] in ("poles", "direct")
             and type(c["unresolved"]) is int and c["unresolved"] >= 0, "probe budget")
    if cap < 3:
        _require(not panels and not candidate and not pole and count == 0 and c["rule"] == "none"
                 and c["fallback"] == c["reason"] == "budget" and c["accepted"] is False
                 and not {"value", "error", "numerical_error", "signed", "shift"} & c.keys(),
                 "probe missing value")
        return
    pilot = 2*min(o["scan"], (cap-1)//2)+1
    trap = c["rule"] == "trapezoid"
    _require(panels and ("shift" in c) == (not trap), "probe rule size")
    # Обязательное разбиение задают уже найденные метки. Даже при
    # малой оценке после трапеций должна быть видна нехватка бюджета.
    a, b = c["lo"], c["hi"]
    marks = [*c["peaks"], *c["hints"]]
    marks.extend(z["re"] for z in c["poles"] if abs(z["im"]) < (b-a)/4 and a < z["re"] < b)
    if c["unresolved"]:
        marks.extend(a+(b-a)*i/16 for i in (3, 7, 11, 15))
    cuts, tol = [a], 32*_EPS*max(abs(a), abs(b))
    for x in sorted(marks):
        _require(a <= x <= b, "probe mark")
        if x-cuts[-1] > tol and x < b-tol:
            cuts.append(x)
    # Каждое деление заменяет одну уже измеренную панель двумя новыми.
    cost = 4*n+3
    roots = math.fsum(2.**-p["depth"] for p in panels)
    _require(trap == (pilot+cost*len(cuts) > cap)
             and (len(panels) == roots == 1 if trap else
                  roots == len(cuts) and set(cuts) <= {p["lo"] for p in panels})
             and count == pilot+(0 if trap else cost*(2*len(panels)-len(cuts)))+3*n*candidate,
             "probe evaluation count")
    if o["method"] == "direct":
        _require(not c["poles"] and not c["hints"] and c["unresolved"] == 0, "direct probe poles")
        fallback = {"requested"}
    elif c["unresolved"]:
        fallback = {"incomplete_poles"}
    elif not c["poles"]:
        fallback = {"no_poles"}
    elif len(c["poles"]) >= n:
        fallback = {"too_many_poles"}
    elif not c["accepted"]:
        fallback = {"control"}
    elif candidate:
        fallback = {"none"} if pole else {"disagreement"}
    else:
        fallback = {"candidate_budget" if count+3*n > cap else "pole_rule"}
    _require(c["fallback"] in fallback and candidate == (c["fallback"] in ("none", "disagreement"))
             and pole == (c["rule"] == "gauss") == (c["fallback"] == "none")
             and c["rule"] in ("gauss", "clenshaw_curtis", "trapezoid"), "probe fallback")
    limit = _limits(c["value"], o["atol"], o["rtol"])
    if trap:
        reason = "budget"
    elif _score(c["error"], limit) <= 1:
        reason = "tolerance"
    elif _score(c["numerical_error"], limit) > 1:
        reason = "numerical_error"
    else:
        choices = [p for p in panels if p["depth"] < o["max_depth"]]
        if choices:
            p = max(choices, key=lambda x: _score(x["error"], limit))
            mid = p["lo"]+(p["hi"]-p["lo"])/2
            reason = "resolution" if mid in (p["lo"], p["hi"]) else "budget"
            _require(reason == "resolution" or count+2*cost > cap, "probe premature stop")
        else:
            reason = "depth"
    _require(c["reason"] == reason and c["accepted"] is (reason == "tolerance"), "probe cell decision")


def _cell(c, t, faces):
    _measure(c, t, faces)
    if "value" not in c:
        _budget(c)
        _require(not c["panels"], "probe omitted integral")
        return c
    components = ("value", "signed") if c["rule"] == "trapezoid" else ("value", "signed", "shift")
    v = {k: _components(c[k], _ALL, t["dimensions"]) for k in components}
    value = v["value"]
    _same(value["number"], math.fsum(value["profile"]), "probe charge",
          atol=128*_EPS*_norm("profile", value["profile"]))
    parts = [dict(p, seen={}) for p in c["panels"]]
    for p in (c, *parts):
        _errors(p["error"], _ALL)
        _errors(p["numerical_error"], _ALL)
        _require(all(p["numerical_error"][k] <= p["error"][k] for k in _ALL), "probe numerical errors")
    if c["method"] == "poles":
        # Вклад сравнения полюсного правила с прямым относится ко всей ячейке.
        num = {k: max(0., c["numerical_error"][k]-math.fsum(p["numerical_error"][k] for p in parts))
               for k in _ALL}
        delta = {k: num[k]+max(_norm(k, v[s][k]) for s in ("signed", "shift")) for k in _ALL}
        parts.append(dict(lo=c["lo"], hi=c["hi"], error=delta, numerical_error=num, candidate=True, seen={}))
    for label in ("error", "numerical_error"):
        for k in _ALL:
            _same(c[label][k], math.fsum(p[label][k] for p in parts), "probe "+label,
                  rtol=128*_EPS*max(1, len(parts)))
    result = dict(c, **v, parts=parts)
    _budget(result)
    return result


def _active(group, cells, keys, limits, dim):
    terms = [(c, p) for c in cells for p in c["parts"]]
    terms.sort(key=lambda t: _score(t[1]["error"], limits), reverse=True)
    for item, (c, p) in zip(group["influential"], terms[:8], strict=True):
        label = dict(axis=c["options"]["axis"], channel=c["channel"], ring=c["k"], j=c["j"],
                     index=c["index"], lo=p["lo"], hi=p["hi"])
        _require(identical({k: item[k] for k in label}, label) and "signed" in item
                 and ("shift" in item) == ("shift" in c),
                 "probe influential interval")
        _errors(item["error"], keys)
        # Одна панель может входить в две восьмёрки. Разности с их
        # знаками должны совпадать на пересечении обоих наборов величин.
        differences = ("signed", "shift") if "shift" in item else ("signed",)
        for s in differences:
            for k, x in _components(item[s], keys, dim).items():
                _same(x, p["seen"].setdefault((s, k), x), "probe active sign")
        for k in keys:
            tol = 128*_EPS*c["error"][k] if p.get("candidate") else 0.
            _same(item["error"][k], p["error"][k], "probe influential error", atol=tol)
            change = max(_norm(k, p["seen"][s, k]) for s in differences)
            _same(item["error"][k], change+p["numerical_error"][k], "probe signed norm", atol=tol)
    _errors(group["remainder"], keys)
    for k in keys:
        left = math.fsum(p["error"][k] for _, p in terms[8:])
        _same(group["remainder"][k], left, "probe remainder", rtol=128*_EPS*len(terms),
              atol=128*_EPS*group["error"][k] if any(p.get("candidate") for _, p in terms[8:]) else 0.)


def _signed(c):
    # При неполном наборе подписанных разностей невидимая часть
    # ограничена суммой абсолютных оценок оставшихся интервалов.
    if "parts" not in c:
        return
    parts = c["parts"][-1:] if c["method"] == "poles" else c["parts"]
    for s in ("signed", "shift"):
        for k, total in c.get(s, {}).items():
            visible = sum(p["seen"].get((s, k), 0.) for p in parts)
            bound = math.fsum(p["error"][k]-p["numerical_error"][k]
                              for p in parts if (s, k) not in p["seen"])
            _require(_norm(k, total-visible) <= bound+128*_EPS*len(parts)*c["error"][k],
                     "probe signed remainder")


def _group(g, cells, keys, dim):
    a, r = (min(c["options"][k] for c in cells) for k in ("atol", "rtol"))
    missing = next((i for i, c in enumerate(cells, 1) if not c["accepted"]), None)
    _require(identical(g["atol"], a) and identical(g["rtol"], r) and identical(g["count"], len(cells))
             and identical(g.get("first_failure"), missing)
             and not {"measurement_change", "solution_change"} & g.keys(), "probe group controls")
    failure = None
    if missing:
        c = cells[missing-1]
        failure = dict(ring=c["k"], channel=c["channel"], j=c["j"], index=c["index"], reason=c["reason"])
    _require(identical(g.get("failure"), failure), "probe first failure")
    usable = [c for c in cells if "value" in c]
    partial = len(usable) < len(cells)
    _require(("partial" in g) == (partial and bool(usable)), "probe partial result")
    summary = dict(axis=g["axis"], count=len(cells), measured=len(usable), failure=failure)
    if "k" in g:
        summary.update(k=g["k"], channel=g["channel"])
    else:
        summary["channels"] = g["channels"]
    if partial:
        _require(not {"value", "error", "numerical_error", "remainder"} & g.keys()
                 and g["influential"] == [], "probe incomplete total")
    reason = "incomplete"
    if usable:
        ref = g["partial"] if partial else g
        if partial:
            _require(set(ref) == {"count", "value", "error", "numerical_error", "influential", "remainder"}
                     and identical(ref["count"], len(usable)), "probe partial count")
        saved = _components(ref["value"], keys, dim)
        value = {k: sum(c["value"][k] for c in usable) for k in keys}
        for k in keys:
            scale = math.fsum(_norm(k, c["value"][k]) for c in usable)
            _same(saved[k], value[k], "probe integrated value", atol=128*_EPS*len(usable)*scale)
        for field in ("numerical_error", "error"):
            _errors(ref[field], keys)
            total = {k: math.fsum(c[field][k] for c in usable) for k in keys}
            for k in keys:
                _same(ref[field][k], total[k], "probe total "+field, rtol=128*_EPS*len(usable))
            summary[field] = total
        limits = _limits(value, a, r)
        _active(ref, usable, keys, limits, dim)
        active = [{k: p[k] for k in ("ring", "channel", "j", "index", "lo", "hi", "error")}
                  for p in ref["influential"]]
        summary.update(remainder=ref["remainder"], influential=active)
        if missing is None:
            reason = "tolerance" if _score(summary["error"], limits) <= 1 else "total"
    accepted = reason == "tolerance"
    _require(g["reason"] == reason and g["accepted"] is accepted, "probe group decision")
    return dict(summary, accepted=accepted, reason=reason)


def _report(t, report, faces, *, injections=False):
    channels = _CHANNELS if injections else ["total"]
    scope = "separate_contributions" if injections else "combined_sources_only"
    _require(report["scope"] == _SCOPE and report["channel_scope"] == scope
             and report["spectrum_scope"] == "per_ring", "probe scope")
    requests = ((opt, ch) for opt in t["replay"]["controls"] for ch in channels)
    cells, seen = [], set()
    for c, (opt, ch) in zip(report["cells"], requests, strict=True):
        key = (*_request(c, opt, t), ch)
        _require(c["channel"] == ch and key not in seen, "probe channel order or duplicate")
        seen.add(key)
        cells.append(_cell(c, t, faces))
    result = dict(scope=_SCOPE, verified=True, cells=len(cells), accepted=True,
                  channel_scope=scope, spectrum_scope="per_ring")
    for name, keys in (("by_axis_and_ring", _ALL), ("by_axis", _ADDITIVE)):
        groups = {}
        for c in cells:
            axis = c["options"]["axis"]
            tag = (axis, c["k"], c["channel"]) if keys == _ALL else (axis,)
            groups.setdefault(tag, []).append(c)
        result[name] = []
        for g, tag in zip(report[name], sorted(groups), strict=True):
            identity = (dict(axis=tag[0], k=tag[1], channel=tag[2]) if keys == _ALL
                        else dict(axis=tag[0], channels=sorted(channels)))
            labels = {k: g[k] for k in ("axis", "k", "channel", "channels") if k in g}
            _require(identical(labels, identity), "probe group identity")
            out = _group(g, groups[tag], keys, t["dimensions"])
            result[name].append(out)
            result["accepted"] &= out["accepted"]
    for c in cells:
        _signed(c)
    _require(report["accepted"] is result["accepted"], "probe total decision")
    return result, cells


def _change(entry, old, updated, parts, dim):
    label = dict(axis=old["options"]["axis"], k=old["k"], j=old["j"])
    _numbers(entry, ("source_error",))
    _require(entry.keys() <= {*label, "source_error", "original", "measurement_change", "solution_change"}
             and identical({k: entry[k] for k in label}, label) and 0 <= entry["source_error"] <= 1.e-10,
             "probe comparison input")
    original = _components(entry["original"], _ALL, dim)
    _same(original["number"], math.fsum(original["profile"]), "probe original number",
          atol=128*_EPS*_norm("profile", original["profile"]))
    result = dict(label, index=old["index"], source_error=entry["source_error"])
    before, after = old.get("value"), updated.get("value")
    for name, low, high in (("measurement_change", original, before), ("solution_change", before, after)):
        _require((name in entry) == (low is not None and high is not None), "probe availability "+name)
        if name not in entry:
            continue
        saved = _components(entry[name], _ALL, dim)
        delta = {k: high[k]-low[k] for k in _ALL}
        for k in _ALL:
            _same(saved[k], delta[k], "probe "+name+" "+k)
        result[name] = dict(number=delta["number"], power=delta["power"], current=delta["current"].tolist(),
                            profile_L1=_norm("profile", delta["profile"]),
                            spectrum_Frobenius=_norm("spectrum", delta["spectrum"]))
    # На каждом кольце L_c + P_c аддитивны при общей G. Правила на
    # разных инжекциях выбираются независимо. Разрыв не меняет решение.
    if after is not None and all("value" in p for p in parts):
        result["injection_gap"] = {k: _norm(k, after[k]-sum(p["value"][k] for p in parts)) for k in _ALL}
        result["injection_error_sum"] = {k: math.fsum(p["error"][k] for p in [updated, *parts]) for k in _ALL}
    return result


def _comparison(t, comparison, faces, used, cells):
    _require(t["channels"] == _CHANNELS and comparison["scope"] == "one_full_update"
             and all("comparison" not in comparison[k] for k in ("updated", "injections")),
             "probe comparison scope")
    updated, fresh = _report(t, comparison["updated"], faces)
    injections, channels = _report(t, comparison["injections"], faces, injections=True)
    accepted = used["accepted"] and updated["accepted"] and injections["accepted"]
    _require(comparison["accepted"] is accepted, "probe comparison decision")
    n = len(_CHANNELS)
    changes = [_change(row, a, b, channels[i*n:(i+1)*n], t["dimensions"])
               for i, (row, a, b) in enumerate(zip(comparison["changes"], cells, fresh, strict=True))]
    return dict(scope="one_full_update", accepted=accepted, updated=updated,
                injections=injections, changes=changes)


def verify_resonances(t) -> dict:
    """Сверить веса, суммы и решение по выбранным ячейкам, без новой квадратуры."""
    try:
        report, replay = t["resonances"], t["replay"]
        raw = report["cells"]
        compare = replay.get("compare_update", False)
        _require(replay["mode"] == "step" and raw and report["scope"] == _SCOPE
                 and compare is ("comparison" in report), "probe request scope")
        if set(report) == {"scope", "cells", "accepted", "by_axis_and_ring"}:
            tags = {_request(c, opt, t) for c, opt in zip(raw, replay["controls"], strict=True)}
            _require(len(tags) == len(raw) and all("measure" not in c and "channel" not in c for c in raw),
                     "probe legacy schema")
            return dict(verified=False, scope="legacy_probe_metadata_only", cells=len(raw))
        grid = t["bdd_layout"]["axes"]["k"]
        faces = annular_faces(grid["nodes"], grid["weights"])
        result, cells = _report(t, report, faces)
        result.update(physical_validation="pending", limitations=[
            "no_node_values", "no_pole_search_replay", "only_ranked_signed_intervals"])
        if compare:
            result["comparison"] = _comparison(t, report["comparison"], faces, result, cells)
            result["limitations"].append("reported_central_value_and_source_error")
        else:
            result["limitations"].extend(("no_change_of_solution", "no_separate_channels"))
        return result
    except (AttributeError, ArithmeticError, IndexError, KeyError, TypeError) as error:
        raise ValueError(f"malformed resonance report: {error}") from error
