"""Идентичности БДД v1. Каноническая запись чисел и таблиц Runner TOML.print(sorted=true)."""
from __future__ import annotations

import hashlib
import json
import re

import numpy as np

from .equilibrium import _require


def _scalar(value):
    if isinstance(value, list):
        return "[" + ", ".join(map(_scalar, value)) + "]"
    if isinstance(value, float) and value and not 1e-4 <= abs(value) < 1e6:
        _require(np.isfinite(value), "BDD identity number")
        return np.format_float_scientific(value, trim="0", exp_digits=1).replace("e+", "e")
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def _table(value):
    return isinstance(value, dict) or (isinstance(value, list) and value and isinstance(value[0], dict))


def _lines(data, prefix="", depth=0, first=True):
    """Только используемое в паспорте подмножество TOML с простыми ключами."""
    for name in sorted(data):
        _require(re.fullmatch(r"[a-zA-Z0-9_-]+", name), "BDD identity key")
        if not _table(data[name]):
            yield "    "*max(0, depth-1) + name + " = " + _scalar(data[name])
            first = False
    for name in sorted(data):
        value = data[name]
        if not _table(value):
            continue
        path = prefix + name
        if isinstance(value, dict) and value and all(map(_table, value.values())):
            yield from _lines(value, path+".", depth, False)
            continue
        if not first:
            yield ""
        first = False
        count = 2 if isinstance(value, list) else 1
        for row in value if count == 2 else [value]:
            yield "    "*depth + "["*count + path + "]"*count
            yield from _lines(row, path+".", depth+1)


def _digest(record):
    return hashlib.sha256("".join(line+"\n" for line in _lines(record)).encode()).hexdigest()


def identities(t):
    p = t["passport"]
    model = {k: p[k] for k in ("resolved_physics", "donor_center_nm", "roughness", "spin", "sheet_cm2")}
    model["LA"] = {k: p["acoustic"][k] for k in ("model", "vertex", "cutoff_meV")}
    if "ifr_vertex" in p:
        model["ifr_vertex"] = p["ifr_vertex"]
    if "impurity_model" in p:
        model["impurity_model"] = p["impurity_model"]
    if p.get("donor_profile") == "layer":
        model["donor_profile"] = "layer"
    exclude = {"study", "donor_center_nm", "roughness", "la_vertex", "la_cutoff_meV", "ifr_vertex",
               "donor_profile", "impurity_model", "dump_modes", "dump_sources"}
    algorithm = {k: v for k, v in t["configuration"].items() if k not in exclude}
    return dict(input=t["input_sha256"], model=_digest(model), algorithm=_digest(algorithm),
                implementation=_digest(t["source_identity"]))
