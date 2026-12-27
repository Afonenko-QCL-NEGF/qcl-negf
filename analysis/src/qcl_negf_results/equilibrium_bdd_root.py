"""Нейтральный корень на каждом шаге Γ. Промежуточные матрицы отсутствуют."""
import math

import numpy as np

from .equilibrium import _require
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_potential import verify_trace
from .equilibrium_matsubara import _poisson


def potential_factors(row, metrics=None):
    """Доли полных поправок между решениями прямого уравнения по числу."""
    if "potential_factors" not in row:
        return None
    _require("potential_trace" not in row, "BDD root conflicting potential histories")
    a = row["potential_factors"]
    n = (row if metrics is None else metrics)["roots"]
    _require(type(n) is int and 3 <= n <= 20 and type(a) is list and len(a) == n-1
             and identical(a[0], 1.) and all(type(x) is float and .05 <= x <= 1. for x in a)
             and min(a) < 1., "BDD root potential factors")
    return a


def root_log(t, steps):
    p = t["preparation"]
    z = t["dimensions"]["cells"]

    def finite(x):
        return type(x) is float and math.isfinite(x)

    def vector(v, n):
        return type(v) is list and len(v) == n and all(map(finite, v))

    rows = p["log"]
    _require(set(p) == {"log", "initial_mu", "initial_U"} and finite(p["initial_mu"])
             and vector(p["initial_U"], z) and type(rows) is list and 1 <= len(rows) <= steps+1,
             "BDD root preparation log")
    previous, score = p["initial_mu"], math.inf
    norms = {"rP", "wn", "wp", "width", "kms", "jump", "L1", "area"}
    numbers = norms | {"I", "psd", "mu", "mu_in"}
    fields = numbers | {"roots", "j", "reset", "c", "direction", "halvings", "status", "U", "raw_U", "profile"}
    for j, row in enumerate(rows, 1):
        factors = potential_factors(row)
        _require(set(row) - {"potential_factors", "potential_trace"} == fields and identical(row["j"], j)
                 and all(finite(row[k]) for k in numbers) and min(row[k] for k in norms) >= 0
                 and identical(previous, row["mu_in"]) and type(row["roots"]) is int and 1 <= row["roots"] <= 20
                 and max(row["kms"], row["jump"], abs(row["I"]-1)) <= 1e-10
                 and row["psd"] >= -1e-10 and row["rP"] <= 1e-9
                 and all(vector(row[k], z) for k in ("U", "raw_U", "profile"))
                 and abs(math.fsum(row["profile"])-row["I"]) <= 1e-10, "BDD root step")
        move, c, n = row["direction"], row["c"], row["halvings"]
        _require(move in ("initial", "anderson", "direct", "stalled") and (j == 1) == (move == "initial")
                 and type(row["reset"]) is bool and (not row["reset"] or j >= 3 and move in ("direct", "stalled"))
                 and type(n) is int and 0 <= n <= 4 and (j != 1 or n == 0) and (move != "stalled" or n == 4)
                 and vector(c, len(c)) and abs(math.fsum(c)-1) <= 1e-10 and math.fsum(map(abs, c)) <= 16+1e-10
                 and (2 <= len(c) <= min(3, j-1) and any(c[:-1]) if move == "anderson" else c == [1.]),
                 "BDD root search direction")
        new = max(row["wn"], row["wp"], row["width"])
        status = ("stalled" if move == "stalled" else "sources" if new <= 1e-8 else
                  "limit" if j > steps else "continue")
        _require((new == score if move == "stalled" else new < score)
                 and row["status"] == status and (status != "continue") == (j == len(rows)),
                 "BDD root decision")
        if move == "stalled":
            _require(identical(factors, rows[j-2].get("potential_factors"))
                     and identical(row.get("potential_trace"), rows[j-2].get("potential_trace"))
                     and all(identical(row[k], rows[j-2][k]) for k in fields - {
                "mu_in", "j", "reset", "c", "direction", "halvings", "status"}), "BDD restored root")
        if "potential_trace" in row:
            verify_trace(t["passport"], row["potential_trace"], row["roots"], row["mu"],
                         row["U"], row["raw_U"], row["profile"])
        u = np.asarray(row["U"])
        delta, gauss = _poisson(t["passport"], u, row["profile"])
        _require(np.max(abs(u+delta-row["raw_U"])) <= 1e-10
                 and abs(gauss["r_P"]-row["rP"]) <= 1e-10+gauss["r_P_roundoff_bound"],
                 "BDD root Poisson")
        previous, score = row["mu"], new
    _require(identical(rows[-1].get("potential_factors"), potential_factors(t, t["metrics"]))
             and ("potential_trace" in rows[-1]) == ("potential_trace" in t)
             and identical(rows[-1].get("potential_trace"), t.get("potential_trace"))
             and identical(previous, t["used_mu"]) and all(identical(rows[-1][k], t["metrics"][k])
             for k in (norms-{"area"}) | {"roots", "psd", "I"}), "BDD root result")


def root_arrays(t, used, fresh, data):
    last = t["preparation"]["log"][-1]
    _require(np.array_equal(last["U"], used["U"]) and np.array_equal(last["raw_U"], fresh["U"])
             and np.max(np.abs(np.sum(data["I"], axis=1)-last["profile"])) <= 1e-10
             and abs(np.sum(np.abs(data["T"]-data["FA"]))-last["area"]) <= 1e-10,
             "BDD root arrays")
