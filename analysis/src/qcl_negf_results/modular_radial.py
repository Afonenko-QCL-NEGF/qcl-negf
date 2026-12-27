"""Независимая сверка обеих опор общей радиальной меры."""
from __future__ import annotations

import math

from .equilibrium import _require
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_replay import _CURRENT, _MATRIX, _NUMBER, _POWER, _gap
from .modular_cells import _distance
from .modular_observables import metric_header, replay
from .modular_radial_rule import verify_radial_rule
from .modular_scatter import scatter

_REASONS = {"memory", "sources", "coverage", "slope", "nonfinite", "spectrum", "residual",
            "defective", "noncausal", "unresolved"}
_FIELDS = {"complete", "measured", "residual", "count", "maximum_rank", "reason"}
_BALANCE = ("used", "fresh", "field_plus_used", "field_plus_fresh", "energy_continuity", "seam_power")


def _search(s, plan, rule):
    _require(isinstance(s, dict) and s.keys() == _FIELDS and type(s["complete"]) is bool
             and type(s["measured"]) is bool and type(s["count"]) is int
             and identical(s["maximum_rank"], plan["rank"]) and type(s["residual"]) is float
             and 0 <= s["residual"] < math.inf and (s["measured"] or s["residual"] == 0.),
             "modular radial search record")
    if s["complete"]:
        _require(plan["use_poles"] and s["count"] == plan["candidates"] and s["reason"] == "ok"
                 and s["measured"] and s["residual"] <= 1.e-11 and rule["reason"] != "incomplete_poles",
                 "modular radial spectrum counts")
    else:
        rational = plan["radial_rule"] == "rational"
        reasons = _REASONS if plan["use_poles"] else ({"rank"} if rational else {"disabled"})
        _require(s["count"] == 0 and s["reason"] in reasons and
                 (not rational or (rule["mode"] == "direct" and rule["reason"] == "incomplete_poles")),
                 "modular radial incomplete spectrum")


def _rules(t, info, rings):
    p, faces = t["plan"]["radial"], t["radial_faces"]
    _require(isinstance(rings, list) and len(rings) == len(faces)-1, "modular radial ring count")
    result = []
    for r, lo, hi in zip(rings, faces[:-1], faces[1:], strict=True):
        _require(isinstance(r, dict) and r.keys() == {"search", "rule", "control"}, "modular radial tables")
        check = verify_radial_rule(r["rule"], lo, hi, p["radial_order"], p["radial_rule"], p["radial_nodes"])
        control = verify_radial_rule(r["control"], lo, hi, p["control_order"], "gauss", p["control_order"])
        _search(r["search"], p, r["rule"])
        result.append(dict(search=r["search"], rule=check, control=control))
    _require(1+p["control_order"]+max(r["rule"]["nodes"] for r in result) == info["evaluations"]
             and sum(r["rule"]["direct_required"] for r in result) == info["fallback"],
             "modular radial count or fallback")
    return result


def _direct(t, files, inputs, point, saved, kernels):
    result = replay(point, saved)
    other = scatter(point, saved, kernels)
    distance, _ = _distance(t, files, saved)
    main, channels = inputs
    distance["power"] = max(abs(main["metrics"][k]-result["metrics"][k]) for k in _BALANCE)
    distance["channel"] = max(abs(row["power"]-other["channels"][key]["power"])
                              for key, row in channels["channels"].items())
    return dict(I=result["metrics"]["I"], current=result["mean_current_A_cm2"],
                failures=result["diagnostic_failures"]+other["pair_failures"],
                fresh_relative=other["fresh_relative"], difference=distance)


def verify_radial(root, t, files, i, read_arrays, *, kernels=None, green=False, inputs=None):
    """Проверить общую меру. Без inputs проверяем родительский комплект и связи файлов."""
    area = root/"radial"
    if "radial_files" not in t:
        _require(not area.exists() and not area.is_symlink(), "unexpected modular radial directory")
        return None
    _require(area.is_dir() and not area.is_symlink() and {p.name for p in area.iterdir()} == {"original", "control"},
             "modular radial directory")
    record = t["radial_files"][i-1 if "free_files" in t else 0]
    _require(record.keys() == {"step", "rings", "original", "control"} and identical(record["step"], i),
             "modular radial record")
    info = t["checks"][i-1]["radial"]
    rings = record["rings"]
    measures = _rules(t, info, rings)
    out = dict(status="checked", step=i, gates=info["gates"], measures=measures, coverage_verified=False,
               checked_arrays=24, evaluations=info["evaluations"], fallback=info["fallback"])
    if inputs is not None and green:
        from .modular_green import verify_green
        from .modular_radial_green import verify_radial_green

        out["samples"] = verify_radial_green(t, files, [r["rule"] for r in rings])
    for name, reference in (("original", "direct"), ("control", "change")):
        folder, item = area/name, record[name]
        _require(folder.is_dir() and not folder.is_symlink() and
                 item.keys() == {"metrics", "channels", "window", "mode_files"} and
                 item["metrics"].keys() == t["metrics"].keys() and item["channels"].keys() == t["channels"].keys()
                 and all(identical(t["mode_files"][key], item["mode_files"][key])
                         for key in ("used_n", "used_p", "used_U")), "modular radial comparison input")
        metric_header(item["metrics"])
        point = dict(t, **item)
        saved = read_arrays(folder, point)
        _require({p.name for p in folder.iterdir()} == {k+".bin" for k in saved}, "modular radial binary files")
        if inputs is None:
            continue
        _require(kernels is not None, "modular radial kernels")
        data = _direct(t, files, inputs, point, saved, kernels)
        for key, value in data["difference"].items():
            limit = dict(current=_CURRENT, power=_POWER, channel=_POWER, profile=_NUMBER).get(key, _MATRIX)
            _gap(info[reference][key], value, "radial "+reference+" "+key, limit)
        if green:
            data["samples"] = verify_green(point, saved) if name == "original" else verify_radial_green(
                point, saved, [r["control"] for r in rings])
        out[name] = data
    return out
