"""Независимое чтение блоков БДД по позиции или кольцу."""
import math

import numpy as np

from .equilibrium import _require


class HermitianBlocks:
    """Файл Float64 с диагональю и парами Re, Im верхнего треугольника."""

    def __init__(self, data):
        self.data = data
        self.shape = data.shape
        self.ndim = data.ndim
        _require(data.ndim == 5 and data.shape[0] == data.shape[1] and data.dtype.kind == "f"
                 and data.dtype.itemsize == 8, "BDD packed dimensions")

    def __getitem__(self, key):
        # Обе матричные оси всегда читаются целиком. Последние оси
        # выбираются на диске раньше восстановления комплексных чисел.
        if key[0] is Ellipsis:
            key = (slice(None),)*(self.ndim+1-len(key))+key[1:]
        _require(key[:2] == (slice(None),)*2, "BDD partial matrix")
        raw = self.data[key]
        r = self.shape[0]
        rows = raw.reshape((r*r, *raw.shape[2:]), order="F")
        out = np.empty(raw.shape, dtype=np.complex128, order="F")
        for j in range(r):
            out[j, j] = rows[j]
            start = r+j*(j-1)
            stop = start+2*j
            out[:j, j].real = rows[start:stop:2]
            out[:j, j].imag = rows[start+1:stop:2]
            out[j, :j] = out[:j, j].conj()
        return out


def _charge(q):
    fields = {"before", "thermal", "response", "amount", "raw_n", "raw_p", "delta_n", "delta_p"}
    _require(isinstance(q, dict) and set(q) == fields | {"channel"}
             and all(type(q[k]) is float and math.isfinite(q[k]) for k in fields)
             and min(q[k] for k in ("raw_n", "raw_p", "delta_n", "delta_p")) >= 0
             and q["thermal"] >= -1e-10 and q["before"] >= -1.-1e-10 and abs(q["amount"]) <= 1.,
             "BDD charge preparation")
    before = q["before"]
    if abs(before) <= 1e-14:
        _require(q["channel"] == "none" and q["response"] == q["amount"] == q["delta_n"] == q["delta_p"] == 0.,
                 "BDD zero charge correction")
    else:
        response = 1.+before if before > 0 else q["thermal"]
        _require(q["channel"] == ("occupied" if before > 0 else "thermal") and response > 1e-12
                 and q["response"] == response and q["amount"] == -before/response,
                 "BDD charge response")


def verify_transfer(t, nodes, *, plan):
    requested = "verify_transfer" in t["causal"]
    charge = "prepare_charge" in t["causal"]
    kinetic = "prepare_kinetic" in t["causal"]
    constrained = "prepare_constrained" in t["causal"]
    if constrained:
        _require(requested and not charge and not kinetic and t["causal"]["prepare_constrained"] is True
                 and t["causal"]["mode"] == "driven" and t["causal"].get("drive_boundary") == "shared_paired"
                 and t["causal"].get("limiter") == "continuous", "BDD constrained preparation mode")
    if kinetic:
        _require(requested and not charge and t["causal"]["prepare_kinetic"] is True
                 and t["causal"]["mode"] == "driven" and t["causal"].get("drive_boundary") == "shared_paired",
                 "BDD kinetic preparation mode")
    if charge:
        _require(requested and t["causal"]["prepare_charge"] is True and t["causal"]["mode"] == "driven",
                 "BDD charge preparation mode")
    _require(("transfer" in t) == (requested and not plan), "BDD transfer presence")
    if not requested:
        return
    _require(t["causal"]["verify_transfer"] is True and t["causal"]["mode"] in ("free", "driven")
             and nodes and "previous_sha256" in t, "BDD transfer mode")
    if plan:
        return
    report = t["transfer"]
    fields = {"stride", "correction", "rows", "passed"}
    if charge:
        fields.add("charge")
        _charge(report.get("charge"))
    if kinetic:
        from .equilibrium_bdd_kinetic import verify_kinetic
        fields.add("kinetic")
        verify_kinetic(t, report.get("kinetic"), nodes)
    if constrained:
        from .equilibrium_bdd_constrained import verify_constraint
        fields.add("constrained")
        verify_constraint(t, report.get("constrained"), nodes)
    _require(set(report) == fields
             and type(report["stride"]) is int and report["stride"] == t["causal"].get("drive_shift", 0)
             and report["correction"] is (charge or kinetic or constrained)
             and isinstance(report["rows"], list) and len(report["rows"]) == len(nodes),
             "BDD transfer axes")
    rule = t["rule"]
    tile = max(1, min(rule["length"], max(256, 2*rule["pad"]))-1)
    for j, (row, node) in enumerate(zip(report["rows"], nodes, strict=True), 1):
        _require(set(row) == {"j", "phase", "tile", "density", "rn", "rp", "power", "current", "passed"}
                 and type(row["j"]) is int and row["j"] == j
                 and type(row["phase"]) is float and row["phase"] == rule["phase"]+node["phase"]
                 and type(row["tile"]) is int and row["tile"] == tile, "BDD transfer position")
        values = [row[key] for key in ("density", "rn", "rp", "power", "current")]
        _require(all(type(x) is float and math.isfinite(x) and x >= 0 for x in values),
                 "BDD transfer residual")
        _require(row["passed"] is (max(values[:4]) <= 1.e-12 and values[4] <= 1.e-9),
                 "BDD transfer verdict")
    _require(report["passed"] is all(row["passed"] for row in report["rows"]), "BDD transfer verdict")
