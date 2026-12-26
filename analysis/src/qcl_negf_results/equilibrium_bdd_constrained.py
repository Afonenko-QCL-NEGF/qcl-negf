"""Независимая проверка ограничения числа на паре источников."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _E, _HBAR, _require
from .equilibrium_bdd_chain import _fermi
from .equilibrium_bdd_replay import _CURRENT, _MATRIX, _NUMBER, _RATE, _gap, _kinetic_relative
from .equilibrium_matsubara import _relative


_RAW = ("raw_n", "raw_p", "raw_width")
_SAMPLE = (*_RAW, "direct", "thermal", "vacancy")
_NORMS = (*_RAW, "input_n", "input_p", "width_change", "rhs", "max_trace", "absolute")


def verify_constraint(t, q, nodes):
    """Проверить также на рестарте интегралы в записи предыдущего шага."""
    numbers = {*_NORMS, "before", "loss", "gain", "response", "alpha", "scale", "reference",
               "lambda", "gap", "signed"}

    def finite(row, keys):
        return all(type(row[k]) is float and math.isfinite(row[k]) for k in keys)

    _require(isinstance(q, dict) and set(q) == numbers | {"positions", "key"} and finite(q, numbers)
             and isinstance(q["positions"], list) and len(q["positions"]) == len(nodes) > 0
             and min(q[k] for k in _NORMS) >= 0. and q["before"] >= -1.-_NUMBER
             and min(q["gain"], q["loss"]) >= -_NUMBER and q["width_change"] <= _MATRIX
             and q["response"] > 1.e-12 and abs(q["alpha"]) <= 1.
             and q["scale"] > np.finfo(float).eps*q["reference"] > 0.
             and abs(q["gap"]) <= _CURRENT and abs(q["signed"]) <= q["absolute"]+1.e-8
             and abs(t["metrics"]["I"]-1.) <= _NUMBER and t["metrics"]["psd"] >= -_MATRIX,
             "BDD constrained response")
    rows = q["positions"]
    for row in rows:
        _require(isinstance(row, dict) and set(row) == set(_SAMPLE) and finite(row, _SAMPLE)
                 and min(row[k] for k in _RAW) >= 0.
                 and min(row["direct"], row["thermal"], row["vacancy"]) >= -_NUMBER,
                 "BDD constrained position")
    loss = q["before"] >= 0.
    _require(q["key"] == ("vacancy" if loss else "thermal")
             and q["response"] == q["loss" if loss else "gain"]
             and q["alpha"] == q["before"]/q["response"] and q["lambda"] == q["signed"]/q["scale"]
             and all(q[k] == max(row[k] for row in rows) for k in _RAW), "BDD constrained direction")
    for key, value in (("vacancy", q["loss"]), ("thermal", q["gain"]), ("direct", 1.+q["before"])):
        total = math.fsum(node["weight"]*row[key] for node, row in zip(nodes, rows, strict=True))
        _gap(value, total, "constrained integral "+key, _NUMBER)


def constraint_pair(rule, mu, kt, raw, used, q):
    """Взвешивать обе инжекции до рекурсии по контактам. Хвост дырок считается отдельно."""
    energy = (np.arange(rule["length"])+rule["first"]+rule["phase"])*rule["step"]
    x = ((energy-mu)/kt)[None, None, :, None]
    columns = dict(vacancy=_fermi(-x)*raw["n"], thermal=_fermi(x)*raw["p"])
    step = q["alpha"]*columns[q["key"]]
    for key, expected in (("n", raw["n"]-step), ("p", raw["p"]+step)):
        _require(float(_relative(used[key], expected).max()) <= 1.e-13, "BDD constrained pair "+key)
        for k in range(expected.shape[-1]):
            err = _kinetic_relative(used[key][..., k], expected[..., k])
            _require(float(err.max()) <= _RATE, "BDD constrained tail "+key)
    return columns


def constraint_trace(p, rule, wk, raw, used, column, rates, green):
    """Полные следы F(X)−X и F(X)−Y с теми же L, P, в А/см²."""
    unit = p["spin"]*rule["step"]*_E**2*p["E0_eV"]/(2*np.pi*_HBAR*1.e4*p["L0_m"]**2)
    pad, n = rule["pad"], rule["length"]
    total = np.zeros((4, len(wk), n))
    for k, weight in enumerate(wk):
        l, h = (green[key][k, pad:pad+n] for key in ("L", "P"))

        def inner(a, b):
            return np.einsum("eij,eij->e", a.conj(), b).real*(unit*weight)

        for j, state in enumerate((used, raw)):
            dn = rates["n"][k]-state["n"][..., k].transpose(2, 0, 1)
            dp = rates["p"][k]-state["p"][..., k].transpose(2, 0, 1)
            total[j, k] = inner(dn, h)-inner(dp, l)
        total[2, k] = inner(column[..., k].transpose(2, 0, 1), l+h)
        total[3, k] = inner((raw["n"][..., k]+raw["p"][..., k]).transpose(2, 0, 1), l+h)
    signed, prior, scale, reference = (math.fsum(a.ravel()) for a in total)
    return dict(signed=signed, prior=prior, scale=scale, reference=reference,
                rhs2=float(np.sum(total[0]**2)), absolute=math.fsum(abs(total[0]).ravel()))


def constraint_check(q, samples, number):
    """Проверить запись по результатам новых обращений для Y, X и двух направлений."""
    for row, (_, s) in zip(q["positions"], samples, strict=True):
        for k in _SAMPLE:
            _gap(row[k], s[k], "constrained sample "+k, _MATRIX)
        _gap(s["direct"]-q["alpha"]*s[q["key"]], s["number"], "constrained measured I", _NUMBER)

    def total(k):
        return math.fsum(w*s[k] for w, s in samples)

    direct, loss, gain = map(total, ("direct", "vacancy", "thermal"))
    response = loss if q["key"] == "vacancy" else gain
    scale, reference, signed = map(total, ("scale", "reference", "signed"))
    _require(abs(number-1.) <= _NUMBER and scale > np.finfo(float).eps*reference > 0.
             and response > 1.e-12, "BDD constrained measured response")
    obs = dict(before=direct-1., loss=loss, gain=gain, response=response, scale=scale,
               reference=reference, signed=signed, absolute=total("absolute"),
               max_trace=max(abs(s["signed"]) for _, s in samples), rhs=math.sqrt(total("rhs2")),
               gap=total("prior")-signed+q["alpha"]*scale)
    for k in (*_RAW, "input_n", "input_p", "width_change"):
        obs[k] = max(s[k] for _, s in samples)
    for k, v in obs.items():
        limit = _CURRENT if k in ("scale", "reference", "signed", "absolute", "max_trace", "rhs", "gap") else _MATRIX
        _gap(q[k], v, "constrained "+k, limit)
    _gap(q["alpha"]*response, direct-1., "constrained linearity", _NUMBER)
    _gap(q["lambda"]*scale, signed, "constrained multiplier", _CURRENT)
    _require(abs(obs["gap"]) <= _CURRENT, "BDD constrained full trace")
    return {**obs, "lambda": signed/scale, "alpha": (direct-1.)/response, "I": number}
