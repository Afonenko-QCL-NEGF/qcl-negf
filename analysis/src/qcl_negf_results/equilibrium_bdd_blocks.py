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


def verify_transfer(t, nodes, *, plan):
    requested = "verify_transfer" in t["causal"]
    _require(("transfer" in t) == (requested and not plan), "BDD transfer presence")
    if not requested:
        return
    _require(t["causal"]["verify_transfer"] is True and t["causal"]["mode"] in ("free", "driven")
             and nodes and "previous_sha256" in t, "BDD transfer mode")
    if plan:
        return
    report = t["transfer"]
    _require(set(report) == {"stride", "correction", "rows", "passed"}
             and type(report["stride"]) is int and report["stride"] == t["causal"].get("drive_shift", 0)
             and report["correction"] is False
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
