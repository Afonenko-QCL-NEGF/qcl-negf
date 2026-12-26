"""Контроль журнала совместных проб и операндов последней подстановки."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _measure, _require
from .equilibrium_contour import _grid

_OPTIONS = ("source_steps", "source_history", "source_budget")
_RAW = ("raw_n", "raw_p", "raw_width", "input_n", "input_p")
_MAP = ("wn", "wp", "width", "rP")
_TRANSFER = ("before", "alpha", "lambda")
_METRICS = (*_MAP, "dU", "L1", "I", "H", "psd")
_BALANCE = ("spread", "field_plus_used", "field_plus_fresh")
_NORMS = (*_RAW, *_MAP, "score", "rejected_score", "change", "dU", "L1", "spread")
_SCALARS = {*_NORMS, *_METRICS, *_TRANSFER, *_BALANCE, "signed"}
_FIELDS = {*_SCALARS, "j", "trials", "accepted", "rejected", "coefficients", "count", "input", "output", "current"}


def _finite(x):
    return type(x) is float and math.isfinite(x)


def _vector(v, size):
    return isinstance(v, list) and len(v) == size and all(map(_finite, v))


def _observe(row, kt, z, cells):
    _require(isinstance(row, dict) and set(row) == _FIELDS and all(_finite(row[k]) for k in _SCALARS)
             and min(row[k] for k in _NORMS) >= 0. and abs(row["I"]-1.) <= 1.e-10
             and row["psd"] >= -1.e-10 and abs(row["alpha"]) <= 1.
             and type(row["count"]) is int and 0 <= row["count"] <= cells
             and _vector(row["input"], z) and _vector(row["output"], z)
             and _vector(row["current"], z+1), "BDD source observables")
    du = max(abs(x-y) for x, y in zip(row["input"], row["output"], strict=True))
    spread = max(row["current"])-min(row["current"])
    score = max(*(abs(row[k]) for k in (*_TRANSFER, *_RAW, *_MAP)), row["dU"]/kt, abs(row["I"]-1.))
    _require(abs(du-row["dU"]) <= 1.e-10 and abs(spread-row["spread"]) <= 1.e-8
             and math.isclose(score, row["score"], rel_tol=1.e-12, abs_tol=1.e-16), "BDD source score")


def _history(row, prev, retained, depth, budget):
    trials = prev["trials"] if prev else 0
    prior = prev["score"] if prev else math.inf
    c = row["coefficients"]
    _require(isinstance(c, list) and c and all(map(_finite, c)) and abs(math.fsum(c)-1.) <= 1.e-10
             and math.fsum(map(abs, c)) <= 16.+1.e-10, "BDD source prediction")
    accelerated = len(c) > 1
    reason = row["rejected"]
    rejected = reason != "none"
    accepted = accelerated and not rejected
    _require(reason in ("none", "score", "range") and row["accepted"] is accepted
             and (not accelerated or (len(c) == retained and trials+2 <= budget))
             and (accelerated or (not rejected and row["count"] == 0 and row["change"] == 0.))
             and type(row["trials"]) is int and row["trials"] == trials+1+int(rejected) <= budget
             and prior > 1.e-11 and (not accepted or row["score"] < prior)
             and (row["rejected_score"] >= prior if reason == "score" else row["rejected_score"] == 0.)
             and (not prev or accepted or row["input"] == prev["output"]), "BDD source history")
    return min(depth, 1 if rejected else retained+1)


def _trajectory(t, kt):
    steps, depth, budget = (t["causal"][key] for key in _OPTIONS)
    z = t["dimensions"]["cells"]
    cells = t["rule"]["length"]*t["dimensions"]["rings"]*len(t["nodes"])
    p = t["source_preparation"]
    _require(isinstance(p, dict) and set(p) == {"initial_U", "initial_mu", "reason", "log"}
             and _finite(p["initial_mu"]) and p["initial_mu"] == t["used_mu"] and _vector(p["initial_U"], z)
             and isinstance(p["log"], list) and 1 <= len(p["log"]) <= steps, "BDD source initial state")
    prev, retained = None, 0
    for j, row in enumerate(p["log"], 1):
        _observe(row, kt, z, cells)
        _require(type(row["j"]) is int and row["j"] == j, "BDD source step")
        retained = _history(row, prev, retained, depth, budget)
        prev = row
    _require(p["initial_U"] == p["log"][0]["input"], "BDD initial source potential")
    reason = "residual" if prev["score"] <= 1.e-11 else "steps" if len(p["log"]) == steps else "budget"
    _require(reason == p["reason"] and (reason != "budget" or prev["trials"] == budget), "BDD source stop")
    for target, keys, tol in ((t["transfer"]["constrained"], (*_TRANSFER, *_RAW, "signed"), 1.e-10),
                              (t["metrics"], _METRICS, 1.e-10), (t["currents"]["balance"], _BALANCE, 1.e-8)):
        _require(all(abs(prev[k]-target[k]) <= tol for k in keys), "BDD source final values")
    _require(np.max(np.abs(np.subtract(prev["current"], t["currents"]["current"]))) <= 1.e-8,
             "BDD source final current")


def source_controls(t, src, *, plan):
    op = t["causal"]
    fields = set(_OPTIONS) & op.keys()
    _require(("source_preparation" in t) == (bool(fields) and not plan), "BDD source record")
    if fields:
        _require(fields == set(_OPTIONS) and all(type(op[k]) is int for k in fields)
                 and op["mode"] == "driven" and "previous_sha256" in t and op.get("prepare_constrained") is True
                 and op.get("drive_boundary") == "shared_paired", "BDD source controls")
        steps, depth, budget = (op[k] for k in _OPTIONS)
        cfg = t["configuration"]
        _require(0 <= depth <= steps <= budget <= cfg["field_steps"]-cfg["free_steps"]
                 and steps > 0 and depth != 1, "BDD source budget")
        if not plan:
            _trajectory(t, _grid(src, _measure(src["configuration"], src["passport"]))[3])
    return fields


def source_potential(t, used, fresh):
    last = t["source_preparation"]["log"][-1]
    _require(np.array_equal(last["input"], used["U"])
             and np.max(np.abs(np.subtract(last["output"], fresh["U"]))) <= 1.e-10, "BDD source potentials")


def source_input(t, previous, used, candidate):
    """Возвращает Y до переноса. При единственной пробе Y совпадает с выходом родителя."""
    for key in ("n", "p"):
        a = candidate[key]
        _require(a.shape == previous[key].shape, "BDD source axes")
        for j in range(a.shape[4]):
            for k in range(a.shape[3]):
                block = a[..., k, j]
                _require(np.isfinite(block).all(), "BDD source candidate")
                if len(t["source_preparation"]["log"]) == 1:
                    _require(np.array_equal(block, previous[key][..., k, j]), "BDD source first pair")
    return dict(candidate, U=used["U"], mu=previous["mu"])
