"""Две дополнительные полосы той же полевой цепи. Их сумма не замыкает весь спектр."""
import math

from .equilibrium import _require
from .equilibrium_bdd_checkpoint import identical

NEAR = ("near_left", "near_right")
EXTREMA = ("left_norm", "right_norm", "minimum_psd", "extended_window")


def check_near_records(t, saved):
    enabled = "mass_near" in t["request"]
    rows, metrics = saved["by_ring"], saved["metrics"]
    _require(all(type(record) is dict and ("near" in record) == enabled for record in [*rows, metrics]),
             "modular field mass near presence")
    if not enabled:
        return
    for row in rows:
        values = row["near"]
        _require(type(values) is dict and values.keys() == {"left_trace", "right_trace", *EXTREMA}
                 and all(type(v) is float and math.isfinite(v) for v in values.values())
                 and min(values["left_norm"], values["right_norm"], values["extended_window"]) >= 0.,
                 "modular field mass near ring")
    near = metrics["near"]
    _require(type(near) is dict and near.keys() == {"lo", "hi", "cells", "periods", "variation", *EXTREMA}
             and type(near["variation"]) is float and 0. <= near["variation"] < math.inf
             and (t["plan"]["modes"] != 0 or near["variation"] == 0.), "modular field mass near metrics")
    for key in EXTREMA:
        extreme = min if key == "minimum_psd" else max
        _require(identical(near[key], extreme(r["near"][key] for r in rows)),
                 "modular field mass near aggregate "+key)


def near_layout(t, metrics, bands):
    """Проверить классы остатков на внешних срезах, в том числе при убывании E."""
    shift, ne = t["shift"], t["axes"]["ne"]
    d, h = abs(shift), t["operator"]["periods"]//2
    cells, width = h*d, h*abs(t["voltage"])
    a, b = metrics["lo"]-width, metrics["hi"]+width
    m = metrics["near"]
    _require(-math.inf < a < metrics["lo"] < metrics["hi"] < b < math.inf and ne+cells < 2**63
             and identical(m["lo"], a) and identical(m["hi"], b) and identical(m["cells"], cells)
             and identical(m["periods"], h), "modular field mass near edges")
    count = 0
    for band in bands:
        first, last = sorted(band["origin"]+shift*band[side] for side in ("first_centre", "last_centre"))
        lanes = band["last"]-band["first"]+1
        _require(first == band["first"] and 1-cells <= first-cells and first+lanes-1-d <= 0
                 and last+d > ne and last+lanes-1+cells <= ne+cells
                 and band["periods"] == band["count"]+2*h, "modular field mass near bands")
        count += h*lanes
    _require(count == cells, "modular field mass near cells")
    return dict(lo=a, hi=b, periods=h, cells=cells, variation=m["variation"])
