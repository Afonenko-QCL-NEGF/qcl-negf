"""Проверка правил, истории смены порядков и применённых мер пяти каналов БДД."""
from __future__ import annotations

import hashlib
import math

import numpy as np

from .equilibrium import _impurity_model, _impurity_witness, _require, _same
from .equilibrium_annular import annular_faces
from .equilibrium_bdd_checkpoint import _digest, identical

_STATIC = ("lo_angle", "lo_qz", "impurity", "ifr")
_ACOUSTIC = ("la_angle", "la_qz")
_DETAILED = ("qcl-negf-bdd-layout/v2", "qcl-negf-bdd-layout/v3")


def _tolerance(settings):
    a, r, depth = (settings[k] for k in ("atol", "rtol", "max_depth"))
    _require(type(depth) is int and 0 <= depth <= 12 and all(type(v) in (float, int) for v in (a, r))
             and math.isfinite(a) and a >= 0 and 0 <= r < 1 and max(a, r) > 0, "BDD quadrature tolerance")


def _rules(options, cfg):
    paired = options["impurity_radial"] == "cell_pair"
    controls = options["controls"]
    _require(controls.keys() <= set(_STATIC+_ACOUSTIC), "BDD quadrature controls")
    _tolerance(options)

    def rule(key, n, method, control, cap, minimum=2):
        v = controls.get(key, {})
        _require(v.keys() <= {"initial", "maximum", "max_depth", "atol", "rtol"}, "BDD quadrature "+key)
        initial = v.get("initial", n)
        vals = {k: v.get(k, options[k]) for k in ("max_depth", "atol", "rtol")}
        _tolerance(vals)
        _require(type(initial) is int and minimum <= initial <= cap
                 and (key in ("lo_angle", "ifr") or initial == n), "BDD quadrature initial "+key)
        scale = 2**vals["max_depth"]
        limit = (initial-1)*scale+1 if key == "lo_qz" else initial*scale
        maximum = v.get("maximum", min(limit, cap))
        _require(type(maximum) is int and initial <= maximum <= cap, "BDD quadrature maximum "+key)
        return dict(initial=initial, maximum=maximum, method=method, control=control, **vals)

    if options["lo_longitudinal"] == "continuum":
        _require("lo_qz" not in controls, "BDD quadrature continuum")
        axial = dict(initial=0, maximum=0, method="analytic", control="analytic", max_depth=0, atol=0., rtol=0.)
    else:
        axial = rule("lo_qz", cfg["qz_nodes"], "trapezoid", "midpoint", 131073, 3)
    return dict(lo_angle=rule("lo_angle", cfg["angles"], "uniform", "gauss_squared", 1024),
                lo_qz=axial, ifr=rule("ifr", cfg["angles"], "uniform", "gauss_squared", 1024),
                la_angle=rule("la_angle", options["nangle"], "midpoint", "gauss", 1024, 1),
                la_qz=rule("la_qz", options["order"], "gauss", "bisected_gauss", 128),
                impurity=rule("impurity", options["impurity_order"], "cell_pair" if paired else "gauss_squared",
                              "pair_moments" if paired else "gauss_cubic", 128, 16 if paired else 2))


def _plan(t, plan, expect):
    cfg, p = t["configuration"], t["passport"]
    extra = cfg["bdd_quadrature"]
    _require(extra.keys() <= {"atol", "rtol", "max_depth", "impurity_order", "controls"}, "BDD quadrature options")
    defaults = dict(atol=1.e-12, rtol=1.e-6, max_depth=2, impurity_order=24, controls={})
    a = p["acoustic"]
    options = dict(rank=cfg["rank"], max_bytes=2**63-1, vertex=a["vertex"], nangle=cfg.get("la_nangle", 32),
                   order=cfg.get("la_order", 16), phase_limit=cfg.get("la_phase_limit", 8.),
                   workers=a["workers"], roughness=cfg["roughness"], lo_longitudinal=p["lo_longitudinal"],
                   impurity_radial=cfg.get("impurity_radial", "node"), grid=cfg["matsubara_grid"], **(defaults | extra))
    if "ifr_vertex" in cfg:
        options["ifr_vertex"] = cfg["ifr_vertex"]
    markers = _impurity_model(cfg, p)
    if markers:
        options["impurity_model"] = markers["impurity_model"]
    key = "impurity_debye_nm_inv"
    _require((key in plan["axes"]) == bool(markers) and "impurity_model" not in plan["axes"] and
             (not markers or identical(plan["axes"][key], markers[key])), "BDD quadrature impurity screening")
    expect(plan["options"], options, "quadrature.options")
    rules = _rules(options, cfg)
    expect(plan["controls"], rules, "quadrature.controls")
    layout = t["bdd_layout"]
    axes = layout["axes"]
    arrays = dict(energy=axes["energy"]["nodes"], radial=axes["k"]["nodes"], weights=axes["k"]["weights"])
    if "centres_L0" in layout:
        arrays.update(positions=layout["centres_L0"], widths=layout["widths_L0"])
    for key, data in arrays.items():
        raw = np.asarray(data, dtype=">f8" if t.get("mode_endian") == "big" else "<f8")
        _require(hashlib.sha256(raw.tobytes()).hexdigest() == plan["axes"][key], "BDD quadrature digest "+key)
    unchecked = sorted({"positions", "widths"} - arrays.keys())
    for key in unchecked:
        _digest(plan["axes"][key])
    _same(plan["axes"]["qmax"], axes["qz"].get("nodes", [0.])[-1], "BDD quadrature qmax")
    memory = plan["bytes"]
    dimensions = dict(rank=cfg["rank"], nz=sum(cfg["cells"]), nk=cfg["rings"], ne=len(p["energy_meV"]),
                      step=a["step"], stride=cfg["lo_steps"], cutoff_meV=a["cutoff_meV"], groups=a["shifts"]+1,
                      max_bytes=options["max_bytes"])
    expect({k: plan[k] for k in dimensions}, dimensions, "quadrature.plan")
    sizes = [memory[k] for k in ("static", "acoustic", "imaginary")]
    _require(all(type(v) is int and v > 0 for v in sizes)
             and sum(sizes) == memory["required_bytes"] == plan["required_bytes"]
             and plan["fits"] is (sum(sizes) <= plan["max_bytes"]), "BDD quadrature budget")
    return rules, unchecked


def _next(key, order, rule):
    return min(rule["maximum"], 2*order-1 if key == "lo_qz" else
               32 if key == "impurity" and order == 24 else 2*order)


def _error(err, plan, key):
    numerics = ("absolute", "relative", "ratio", "weighted_sum")
    _require(all(type(err[k]) in (int, float) and math.isfinite(err[k]) and err[k] >= 0 for k in numerics)
             and err["passed"] is (err["ratio"] <= 1), "BDD quadrature error "+key)
    _require(all(type(err[k]) is int for k in ("incoming", "outgoing", "group"))
             and 0 <= err["group"] < (plan["groups"] if key in _ACOUSTIC else 1)
             and (1 <= err["incoming"] <= err["outgoing"] <= plan["nk"] if err["ratio"] else
                  err["incoming"] == err["outgoing"] == err["group"] == 0), "BDD quadrature location "+key)


def _history(q, plan, rules, name, keys):
    rows = q[name]
    _require(0 < len(rows) <= 1+sum(rules[k]["max_depth"] for k in keys), "BDD quadrature depth "+name)
    orders = {k: rules[k]["initial"] for k in keys}
    depths = dict.fromkeys(keys, 0)
    for i, row in enumerate(rows):
        _require(identical(row["orders"], orders) and identical(row["depths"], depths)
                 and set(row["checks"]) == set(keys), f"BDD quadrature {name} row {i}")
        more = False
        for key in keys:
            err, rule = row["checks"][key], rules[key]
            _error(err, plan, key)
            if not err["passed"] and depths[key] < rule["max_depth"]:
                next_order = _next(key, orders[key], rule)
                if next_order != orders[key]:
                    orders[key] = next_order
                    depths[key] += 1
                    more = True
        _require(more == (i+1 < len(rows)), "BDD quadrature stop "+name)
    return orders, depths, rows[-1]["checks"]


def _axes(q, t, orders, expect):
    p, layout = t["passport"], t["bdd_layout"]["axes"]
    axes = q["axes"]
    expected = dict(radial=layout["k"]["nodes"], weights=layout["k"]["weights"], measure="k_dk_over_2pi")
    if t["bdd_layout"].get("schema") in _DETAILED or "alloy" in axes:
        expected["alloy"] = dict(method="local_width", weights=np.diff(p["faces_nm"])/(1e9*p["L0_m"]),
                                 control="full_matrix")
    for key in ("lo_angle", "ifr"):
        n = orders[key]
        expected[key] = dict(nodes=2*math.pi*np.arange(n)/n, weights=np.full(n, 1./n))
    n = orders["lo_qz"]
    if n:
        limit = layout["qz"]["nodes"][-1]
        weights = np.full(n, 2*limit/(n-1))
        weights[[0, -1]] /= 2.
        expected["lo_longitudinal"] = dict(axis=np.linspace(-limit, limit, n), weights=weights)
    else:
        expected["lo_longitudinal"] = dict(method="continuum", axis=[], weights=[])
    if q["accepted"]:
        _require(identical(p["longitudinal_quadrature"], axes["lo_longitudinal"]), "BDD quadrature LO witness")
    nodes, weights = np.polynomial.legendre.leggauss(orders["impurity"])
    if p.get("impurity_radial", "node") == "node":
        u = .5*(nodes+1)
        expected["impurity"] = dict(method="gauss_squared", nodes=np.pi*u**2, weights=u*weights)
    else:
        faces = annular_faces(layout["k"]["nodes"], layout["k"]["weights"])
        expected["impurity"] = dict(method="cell_pair", faces=faces, rule=dict(nodes=nodes, weights=weights),
                                    panels="tangencies_and_endpoints")
    markers = _impurity_model(t["configuration"], p)
    _impurity_witness(axes["impurity"], markers, "quadrature", axis=True)
    if markers:
        expected["impurity"].update(model=markers["impurity_model"], debye_nm_inv=markers["impurity_debye_nm_inv"])
    a = p["acoustic"]
    n = orders["la_angle"]
    nodes, weights = np.polynomial.legendre.leggauss(orders["la_qz"])
    x = np.arange(1, a["shifts"]+1)*(a["step"]/a["kT"])
    emission = np.r_[.5, -.5*x/np.expm1(-x)]
    expected["la"] = dict(angle_nodes=np.pi*(np.arange(n)+.5)/n, angle_weights=np.full(n, 1./n),
                          order=orders["la_qz"], phase_limit=orders["phase_limit"], panels="hat_phase_and_bend",
                          rule=dict(nodes=nodes, weights=weights), zero_radius_angles=1, cap=a["cutoff"],
                          step=a["step"], vertex=a["vertex"], emission=emission,
                          absorption=np.r_[.5, emission[1:]*np.exp(-x)])
    expect(axes, expected, "quadrature.axes")


def _comparisons(q, plan, orders):
    """Отличие LO от всей прямой не входит в ошибку конечного окна."""
    finite = orders["lo_qz"] > 0
    _require(("lo_continuum_difference" in q) == finite, "BDD LO continuum comparison")
    if finite:
        _error(q["lo_continuum_difference"], plan, "lo_qz")
    test = q["impurity"]
    paired = plan["options"]["impurity_radial"] == "cell_pair"
    order = orders["impurity"]
    other = _next("impurity", order, plan["controls"]["impurity"])
    if paired and other == order:
        other = max(16, order-8)
    _require(identical(test["comparison_order"], other) and ("alternate" in test) is not paired,
             "BDD impurity comparison")
    worst = test["order_check"]
    _error(worst, plan, "impurity")
    if not paired:
        alternate = test["alternate"]
        _error(alternate, plan, "impurity")
        if alternate["ratio"] > worst["ratio"]:
            worst = alternate
    _require(identical(worst, q["errors"]["impurity"]), "BDD impurity error selection")


def _moment_closure(action, name):
    """Переданы нормы матриц. Сумма норм не заменяет норму их суммы."""
    row = action[name]
    fields = {"full", "kept", "discarded", "relative", "closure"}
    _require(row.keys() == fields and all(type(v) in (float, int) and math.isfinite(v) and v >= 0
                                           for v in row.values()), "BDD "+name)
    _same(row["relative"], row["discarded"]/max(row["full"], np.finfo(float).tiny), "BDD "+name+" relative")
    return row["closure"]


def _operator_passed(q, plan, layout, expect):
    action = q["matsubara"]
    ratios = list(action["relative"].values())
    _require(set(action["relative"]) == {"LO", "acoustic", "impurity", "IFR", "alloy"}
             and all(type(x) in (int, float) and math.isfinite(x) and x >= 0 for x in
                     (*ratios, action["interface_projection"], action["acoustic_balance"]))
             and identical(action["frame_rank"], plan["rank"]) and identical(action["lo_stride"], plan["stride"])
             and action["lo_reciprocal"] is True, "BDD quadrature action")
    ok = max(ratios) <= 1e-10 and action["interface_projection"] <= 1e-12 and action["acoustic_balance"] <= 1e-12
    if layout.get("schema") in _DETAILED:
        axes = layout["axes"]
        shifts = np.r_[plan["step"]*np.arange(plan["groups"]), axes["energy"]["phonon_energy"]]
        expect(action["shifts"], shifts, "quadrature.matsubara.shifts")
        expect(action["frequencies"], axes["imaginary"]["indices"], "quadrature.matsubara.frequencies")
        closure = max(_moment_closure(action, key) for key in ("ifr_moment", "alloy_moment"))
        ok = ok and closure <= 1e-12
    return ok


def verify_quadrature(t, *, planned, expect):
    plan = t["bdd_layout"]["quadrature"]
    rules, unchecked = _plan(t, plan, expect)
    if planned:
        return dict(status="planned", required_bytes=plan["required_bytes"], unchecked_source_digests=unchecked)
    q = t["bdd_applied"]["quadrature"]
    _require(identical(plan, q["plan"]), "BDD quadrature changed plan")
    stopped = t["matsubara"]["status"] == "quadrature_unresolved"
    _require(q["accepted"] is (not stopped), "BDD quadrature acceptance")
    if not plan["fits"]:
        _require(stopped and q["reason"] == "memory", "BDD quadrature memory")
        return dict(status="unresolved", reason="memory", required_bytes=plan["required_bytes"],
                    unchecked_source_digests=unchecked)
    orders, depths, errors = _history(q, plan, rules, "static", _STATIC)
    acoustic, levels, checks = _history(q, plan, rules, "acoustic", _ACOUSTIC)
    orders.update(acoustic, phase_limit=math.ldexp(plan["options"]["phase_limit"], -levels["la_qz"]))
    # Последние checks входят в исходную сводку и в печать рестарта.
    errors = errors | checks
    _require(identical(errors, q["errors"]), "BDD quadrature errors")
    failed = [k for k in (*_STATIC, *_ACOUSTIC) if not errors[k]["passed"]]
    if t["bdd_layout"].get("schema") in _DETAILED:
        _comparisons(q, plan, orders)
    ok = _operator_passed(q, plan, t["bdd_layout"], expect)
    reason = "operator" if not ok else "budget" if failed else "tolerance"
    _require(q["matsubara"]["passed"] is ok and q["failed"] == failed and q["reason"] == reason
             and q["accepted"] is (reason == "tolerance"), "BDD quadrature verdict")
    expect(q["applied"], orders, "quadrature.applied")
    if not stopped:
        a = t["passport"]["acoustic"]
        _require((a["order"], a["nangle"], a["phase_limit"]) ==
                 (orders["la_qz"], orders["la_angle"], orders["phase_limit"]), "BDD quadrature LA witness")
    _axes(q, t, orders, expect)
    return dict(status="unresolved" if stopped else "applied", reason=reason, failed=failed, applied=orders,
                depths=depths | levels, errors=errors, independent_error_bounds=False,
                unchecked_source_digests=unchecked)
