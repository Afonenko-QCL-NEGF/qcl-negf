"""Контроль кинетической подготовки без повторного решения линейной задачи."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _E, _HBAR, _require
from .equilibrium_bdd_replay import _CURRENT, _MATRIX, _NUMBER, _RATE, _gap, _kinetic_relative
from .equilibrium_matsubara import _poisson, _relative


def _position(q, j, count, shift):
    real = {"direct", "distance", "before", "raw_n", "raw_p", "raw_width",
            "delta_n", "delta_p", "delta_width", "lambda", "lambda_x", "lambda_z", "original",
            "defect", "raw_x", "raw_z"}
    ints = {"j", "active", "frozen", "band", "bytes", "groups"}
    _require(isinstance(q, dict) and set(q) == real | ints | {"x"}
             and all(type(q[k]) is int for k in ints)
             and all(type(q[k]) is float and math.isfinite(q[k]) for k in real)
             and min(q[k] for k in real-{"before", "direct"}) >= 0
             and q["before"] >= -_NUMBER and q["j"] == j and 0 <= q["frozen"] <= q["active"] <= count
             and 0 < q["band"] < count and 0 < q["groups"] <= abs(shift), "BDD kinetic position")
    b = q["band"]
    original = count*(2*b+1)-b*(b+1)+count
    _require(q["bytes"] == 8*(original+count*(3*b+1))
             and max(q[k] for k in ("lambda", "lambda_x", "lambda_z", "delta_width")) <= _NUMBER
             and max(q[k] for k in ("defect", "original", "raw_x", "raw_z")) <= _CURRENT,
             "BDD kinetic linear report")
    x = q["x"]
    _require(isinstance(x, list) and len(x) == count
             and all(type(v) is float and abs(v) <= 1.+_NUMBER for v in x), "BDD kinetic direction")


def verify_kinetic(t, q, nodes):
    """Запись множителей, единиц, числа и долей по всем позициям."""
    keys = {"before", "H", "rP", "rhs", "signed", "max_trace", "wn", "wp", "width",
            "target", "direct", "free", "alpha", "distance"}
    _require(isinstance(q, dict) and set(q) == keys | {"positions"}
             and all(type(q[k]) is float and math.isfinite(q[k]) for k in keys)
             and min(q[k] for k in ("rP", "rhs", "max_trace", "wn", "wp", "width", "distance")) >= 0
             and 0 <= q["free"] <= 1 and q["before"] >= -1.-_NUMBER and q["target"] == -q["before"]
             and abs(q["direct"]-q["target"]) <= _NUMBER and abs(t["metrics"]["I"]-1.) <= _NUMBER
             and isinstance(q["positions"], list) and len(q["positions"]) == len(nodes),
             "BDD kinetic response")
    count = t["configuration"]["rings"]*t["rule"]["length"]
    rows = q["positions"]
    for j, row in enumerate(rows, 1):
        _position(row, j, count, t["causal"]["drive_shift"])

    def total(k):
        return math.fsum(a["weight"]*b[k] for a, b in zip(nodes, rows, strict=True))

    _require(abs(total("before")-1.-q["before"]) <= _NUMBER and abs(total("direct")-q["direct"]) <= _NUMBER
             and math.isclose(total("distance"), q["distance"], rel_tol=1.e-13, abs_tol=1.e-30)
             and all(q[k] == max(row["raw_"+name] for row in rows)
                     for k, name in (("wn", "n"), ("wp", "p"), ("width", "width"))),
             "BDD kinetic integral")


def kinetic_pair(row, raw, used):
    """Проверить знак, порядок k и физическую долю, включая слабые блоки."""
    n, nk = raw["n"].shape[-2:]
    x = np.asarray(row["x"]).reshape(n, nk)
    step = x*(raw["n"]+raw["p"])
    for name, value in (("n", raw["n"]+step), ("p", raw["p"]-step)):
        _require(float(_relative(used[name], value).max()) <= 1.e-13, "BDD kinetic corrected "+name)
        for k in range(nk):
            errors = _kinetic_relative(used[name][..., k], value[..., k])
            _require(float(errors.max()) <= _RATE, "BDD kinetic tail "+name)


def kinetic_trace(p, rule, wk, raw, rates, green):
    """Свежий минус использованный интеграл столкновений в каждой ячейке."""
    scale = p["spin"]*rule["step"]*_E**2*p["E0_eV"]/(2*np.pi*_HBAR*1.e4*p["L0_m"]**2)
    pad, n = rule["pad"], rule["length"]
    rhs = np.zeros((len(wk), n))
    for k, w in enumerate(wk):
        for key, name, sign in (("n", "P", 1.), ("p", "L", -1.)):
            delta = rates[key][k]-raw[key][..., k].transpose(2, 0, 1)
            g = green[name][k, pad:pad+n]
            rhs[k] += sign*w*scale*np.einsum("eij,eij->e", delta.conj(), g).real
    return dict(rhs=float(np.linalg.norm(rhs)), signed=math.fsum(rhs.ravel()))


def kinetic_check(q, samples, number, p, potential):
    """Восстановить исходные интегралы, сырые метрики и отклик при том же U."""
    def weighted(key):
        return math.fsum(w*s[key] for w, s in samples)

    for (_, obs), row in zip(samples, q["positions"], strict=True):
        for key in ("before", "direct", "raw_n", "raw_p", "raw_width", "delta_n", "delta_p", "delta_width"):
            _gap(row[key], obs[key], "kinetic "+key, _MATRIX)
    before = weighted("before")
    profile = sum(w*s["profile"] for w, s in samples)
    _, gauss = _poisson(p, potential, profile)
    _gap(q["rP"], gauss["r_P"], "kinetic potential", _MATRIX+gauss["r_P_roundoff_bound"])
    _gap(q["H"], weighted("H"), "kinetic H", _NUMBER)
    _gap(1.+q["before"], before, "kinetic input", _NUMBER)
    _gap(q["direct"], number-before, "kinetic response", _NUMBER)
    _require(abs(number-1.) <= _NUMBER, "BDD kinetic direct number")
    rhs = math.sqrt(math.fsum(w*s["rhs"]**2 for w, s in samples))
    signed = weighted("signed")
    peak = max(abs(s["signed"]) for _, s in samples)
    for name, value in (("rhs", rhs), ("signed", signed), ("max_trace", peak)):
        _gap(q[name], value, "kinetic "+name, _CURRENT)
    return dict(before=before, direct=number-before, profile=profile.tolist(), H=weighted("H"),
                rhs=rhs, signed=signed, max_trace=peak, rP=gauss["r_P"])
