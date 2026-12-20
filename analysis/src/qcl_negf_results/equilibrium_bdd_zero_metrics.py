"""Независимая свёртка в мере κ dκ/(2π) и двух контрольных сдвигах Гаусса."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _require
from .equilibrium_bdd_zero_arrays import ROLES, digest
from .equilibrium_bdd_zero_measure import moments

_TERMS = ("n", "p", "width", "K_n", "K_p")
_GAP = dict(number=1e-10, profile=1e-10, current=.05, flux=5e-5, power=5e-5)
_FAILURES = ("number", "direct_number", "number_difference", "profile_difference", "closure", "contour",
             "neutrality", "r_P", "mean", "delta_U")


def finite(x, *, positive=False):
    _require(type(x) in (float, int) and math.isfinite(x) and (not positive or x >= 0),
             "adaptive zero finite scalar")
    return x


def close(x, y, label, atol=1e-14):
    _require(math.isclose(finite(x), finite(y), rel_tol=2e-11, abs_tol=atol), "adaptive zero "+label)


def _vector(x, n):
    _require(isinstance(x, list) and len(x) == n, "adaptive zero vector length")
    return [finite(t) for t in x]


def _axis(data, role, edges, cutoff):
    segments = np.asarray(edges)
    if role == "fine":
        segments = np.sort(np.r_[segments, (segments[1:]+segments[:-1])/2])
    x, w = np.polynomial.legendre.leggauss(3 if role == "check" else 2)
    widths = np.diff(segments)[:, None]
    k = cutoff*np.sqrt(segments[:-1, None]+widths*((1+x)/2))
    wk = widths*w*(cutoff**2/(8*math.pi))
    for name, expected in (("κ", k), ("wk", wk)):
        actual = _vector(data[name], expected.size)
        _require(np.allclose(actual, expected.ravel(), rtol=2e-14, atol=0), f"adaptive zero {role} {name}")
    return k.size


def _gap(data, k):
    spectral = _vector(data["spectral"], k)
    _require(min(spectral) >= 0, "adaptive zero spectral gap")
    score = max(max(spectral)/1e-3, *(finite(data[name], positive=True)/tol for name, tol in _GAP.items()))
    _require(data["passed"] is (score <= 1), "adaptive zero gap decision")
    return score


def _radial(data, panels):
    scores = [0.]*panels
    pairs = data["pairs"]
    _require(set(pairs) == {"coarse_fine", "fine_check", "coarse_check"}, "adaptive zero radial pairs")
    for item in pairs.values():
        _gap(item["total"], panels)
        _require(len(item["local_error"]) == panels, "adaptive zero panel count")
        for i, err in enumerate(item["local_error"]):
            scores[i] = max(scores[i], _gap(err, 1))
    for a, b in zip(scores, data["scores"], strict=True):
        close(a, b, "radial score")
    ok = all(p["total"]["passed"] for p in pairs.values())
    _require(data["passed"] is ok and type(data["worst"]) is int
             and data["worst"] == scores.index(max(scores))+1, "adaptive zero panel selection")
    return ok


def _ratio(group, key):
    # delta, old и new уже умножены на веса обеих квадратур.
    delta, old, new = (math.fsum(t[field] for t in group) for field in ("delta", "old", "new"))
    scale = old if key in ("K_n", "K_p") else max(old, new)
    _require(scale > 0 or delta == 0, "adaptive zero norm denominator")
    return math.sqrt(delta/scale) if delta else 0.


def _triangle(a, b, d):
    x, y, z = (math.sqrt(finite(v, positive=True)) for v in (a, b, d))
    _require(2*max(x, y, z) <= (x+y+z)*(1+1e-11), "adaptive zero inconsistent squared norms")


def _offgrid(data, nodes, k, levels):
    rows = data["rows"]
    _require(len(rows) == 2*len(nodes), "adaptive zero two held-out nodes per interval")
    for j, (a, b) in enumerate(zip(nodes, nodes[1:]+[1.], strict=True)):
        for side in (0, 1):
            t = rows[2*j+side]
            w = (b-a)/2
            _require(t["weight"] == w and t["phase"] == a+w*(1+(2*side-1)/math.sqrt(3))
                     and a < t["phase"] < b and t["edge"] == ("upper" if b == 1 else "none"),
                     "adaptive zero held-out phase or weight")
            digest(t["matrices"])
            _require(set(t["terms"]) == set(_TERMS), "adaptive zero held-out terms")
            for key, block in t["terms"].items():
                _require(set(block) == {"delta", "old", "new"}, "adaptive zero held-out norm")
                _triangle(block["old"], block["new"], block["delta"])
                if key.startswith("K_"):
                    close(_ratio([block], key), t["r_"+key], "local kinetic residual")
            for field in ("delta", "old", "new"):
                _triangle(*(t["terms"][key][field] for key in ("n", "p", "width")))
            for key in ("n", "p", "width"):
                levels[j] += t["terms"][key]["delta"]
            finite(t["transfer"], positive=True)
    residuals = {"r_"+key: _ratio([t["terms"][key] for t in rows], key) for key in _TERMS}
    residuals["r_identity"] = max(finite(t["r_identity"], positive=True) for t in rows)
    _require(residuals.keys() == data["residuals"].keys(), "adaptive zero residual keys")
    for key, value in residuals.items():
        close(value, data["residuals"][key], key)
    psd = min(finite(t["minimum_psd"]) for t in rows)
    close(psd, data["minimum_psd"], "PSD")
    passed = max(residuals.values()) <= 1e-8 and psd >= -1e-10
    _require(data["passed"] is passed, "adaptive zero offgrid decision")
    return dict(residuals=residuals, minimum_psd=psd, offgrid=passed, shifts=len(rows),
                gap_score=_gap(data["gap"], k))


def _energy(plan, q):
    nodes = plan["nodes"]
    n = len(nodes)
    _require(plan["method"] == "phase_moments" and 8 <= n <= q["max_phases"]
             and 2*n <= q["max_shifts"] and nodes == sorted(set(nodes))
             and all(0 <= finite(t) < 1 for t in nodes) and all(j/8 in nodes for j in range(8))
             and 0 < plan["required_bytes"] <= q["max_bytes"] and 0 <= plan["rules"] <= q["max_rules"],
             "adaptive zero phase plan")
    digest(plan["seal"])
    _require(plan["status"] in {"budget", "unresolved", "refine", "proposed"}
             and type(plan["unresolved"]) is int and plan["unresolved"] >= 0
             and (plan["status"] != "proposed" or
                  plan["reason"] == "measured" and plan["unresolved"] == 0 and plan["proxy"] <= 1e-10),
             "adaptive zero phase classification")
    finite(plan["proxy"], positive=True)
    for key in ("weights", "coarse"):
        w = _vector(plan[key], n)
        _require(min(w) >= 0 and abs(math.fsum(w)-1) <= 64*math.ulp(1.), "adaptive zero phase measure")
    _require(min(plan["weights"]) > 0 and plan["weights"] != plan["coarse"], "adaptive zero nested weights")
    moments(plan)
    return nodes


def _diagnostic(d, nodes, k, nz, levels):
    error = _vector(d["error"], k)
    profile = _vector(d["profile"], nz)
    _vector(d["next_U"], nz)
    close(math.fsum(profile), d["number"], "profile sum")
    n, ref = finite(d["number"]), finite(d["reference"])
    reasons = d["failures"]
    _require([key for key in _FAILURES if key in reasons] == reasons and d["charge"] is (not reasons)
             and min(error) >= 0 and d["window"] is (max(error) <= 1e-3), "adaptive zero failure order")
    for key, value in (("number", ref-1), ("direct_number", n-1), ("number_difference", n-ref)):
        _require((key in reasons) == (abs(value) > 1e-10), "adaptive zero "+key)
    _require(len(d["flows"]) == 3 and type(d["numerical"]) is bool, "adaptive zero face data")
    current = max(abs(v) for row in d["flows"][:2] for v in _vector(row, nz+1))
    _vector(d["flows"][2], nz+1)
    _vector(d["power"], 2)
    _require(not d["numerical"] or (current <= .05 and finite(d["residual"], positive=True) <= 1e-8),
             "adaptive zero reported numerical convergence")
    return dict(number_N0=n, reference_N0=ref, failures=reasons, spectrum_max=max(error),
                compared_score=_gap(d["comparison"], k), current_peak_A_cm2=current,
                **_offgrid(d["independent"], nodes, k, levels))


def next_nodes(nodes, proposed, levels, limit, length):
    slots = min(limit-len(nodes), len(nodes))
    if slots == 0:
        return nodes
    right = nodes[1:]+[1.]
    middle = [(x+y)/2 for x, y in zip(nodes, right, strict=True)]
    order = sorted(range(len(nodes)), key=lambda j: (-levels[j], nodes[j]-right[j], j))
    result = list(nodes)
    for x in [middle[order[0]], *proposed, *(middle[j] for j in order)]:
        _require(0 <= finite(x) < 1, "adaptive zero proposed node")
        if min(abs(finite(x)-y) for y in [*result, 1.]) > 128*math.ulp(1.)*length:
            result.append(x)
            if len(result) == len(nodes)+slots:
                break
    return sorted(result)


def audit_row(row, measure, q, turn):
    plan, edges = row["energy"], row["edges"]
    nodes = _energy(plan, q)
    _require(2 <= len(edges) <= q["max_rings"]//4+1 and edges[0] == 0 and edges[-1] == 1
             and edges == sorted(set(edges)) and row["axes"].keys() == row["diagnostics"].keys() == set(ROLES)
             and type(row["required"]) is int and 0 < row["required"] <= q["max_bytes"], "adaptive zero row")
    radial = _radial(row["radial"], len(edges)-1)
    levels = [0.]*len(nodes)
    metrics = {}
    for role in ROLES:
        k = _axis(row["axes"][role], role, edges, measure["cutoff"])
        metrics[role] = _diagnostic(row["diagnostics"][role], nodes, k, measure["cells"], levels)
    source = all(x["offgrid"] for x in metrics.values())
    energy = plan["status"] == "proposed" and all(max(x["compared_score"], x["gap_score"]) <= 1
                                                  for x in metrics.values())
    physical = all(x["numerical"] and x["charge"] and x["window"] for x in row["diagnostics"].values())
    if not radial and (turn == "radial" or energy and source):
        reason = "radial"
    else:
        reason = "offgrid" if not source else "energy" if not energy else "consistent" if physical else "equations"
    _require(row["reason"] == reason, "adaptive zero refinement decision")
    if reason == "radial":
        i = row["radial"]["worst"]
        edges = edges[:i]+[(edges[i-1]+edges[i])/2]+edges[i:]
        turn = "energy"
    elif reason in ("offgrid", "energy"):
        nodes = next_nodes(nodes, plan["next_phases"], levels, q["max_phases"], measure["length"])
        turn = "radial"
    return dict(round=row["round"], step=row["step"], replay=row["replay"], reason=reason,
                phases=len(plan["nodes"]), metrics=metrics), edges, nodes, turn
