"""Проверка сырых пар LA на исходной и уточнённой мере одной подстановки."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _EPS, _require, _same
from .equilibrium_bdd_checkpoint import identical
from .modular_la_group import _term
from .modular_la_support import _mask, _minimum_angles, _pairs
from .modular_resolved_la import _projection

_PAIR = {"id", "i", "j", "weight", "min_energy"}
_ROW = {"native_shift", "shift", "upper", "kinematic", "other_zeros", "opened_ids", "opened_count",
        "opened_weight", "zero_weight", "kinematic_weight"}


def _layout(support, count, shells):
    _require(support.keys() == {"pairs", "rows"} and type(support["pairs"]) is list
             and type(support["rows"]) is list and len(support["pairs"]) == count
             and len(support["rows"]) == shells, "modular LA support layout")
    for item in support["pairs"]:
        _require(item.keys() == _PAIR and type(item["weight"]) is float and type(item["min_energy"]) is float,
                 "modular LA support pair")
    for row in support["rows"]:
        _require(row.keys() == _ROW and all(type(row[key]) is float for key in
                 ("upper", "zero_weight", "opened_weight", "kinematic_weight")), "modular LA shell weights")


def _measure(area, meta, name, grouped, pairs, hv_nm, s):
    t, la = meta["plan"], meta["terms"]
    p, a = t["passport"], t["axes"]
    entry = name+"_rings"
    folder = area/entry
    _require(folder.is_dir() and not folder.is_symlink() and {x.name for x in folder.iterdir()} == {"kernels"}
             and la[entry]["covariance"].keys() == {"element", "shape", "sha256"}, "modular LA pair files")
    raw = _term(area, meta, entry, s)
    _require(all(identical(getattr(raw, k), getattr(grouped, k)) for k in ("shifts", "emission", "absorption")),
             "modular LA different thermal factors")
    support = la[name+"_support"]
    _layout(support, len(pairs), len(raw.shifts))
    observed = [(1+np.flatnonzero(~raw.covariance[:, 0, m].any(axis=0))).tolist()
                for m in range(len(raw.shifts))]
    step = t["plan"]["offgrid"]["step"] if name == "original" else a["step"]
    cap = p["acoustic"]["cutoff"]
    mask = _mask(support, pairs, raw.shifts, step, cap, observed_zeros=observed)
    _require(mask["active"] == [h for m, h in enumerate(raw.shifts) if grouped.covariance[:, 0, m].any()],
             "modular LA active shells")
    # Ядро хранит только верхний треугольник. Здесь независимо проходим
    # обе ориентации пары, используя именно веса электронного оператора.
    wk = np.asarray(a["wk"])/math.fsum(a["wk"])
    avg = np.zeros_like(grouped.covariance[..., 0])
    for i, wi in enumerate(wk):
        for j, wj in enumerate(wk):
            avg += wi*wj*raw.covariance[..., raw.pair(i, j)]
    _same(avg, grouped.covariance[..., 0], "modular LA ring average "+name, rtol=128*_EPS*len(wk))
    minimum = None
    if not mask["unresolved"]:
        minimum = _minimum_angles(p, pairs, hv_nm, step, cap)
        _require((minimum <= p["acoustic"]["nangle"]) == (mask["angular_only"] == 0),
                 "modular LA angular support")
    counts = {key: mask[key] for key in ("kinematic", "angular_only", "opened_count", "unresolved")}
    return raw.covariance[:, 0], dict(**counts, shells=len(raw.shifts), active_shells=len(mask["active"]),
                                     min_angles_for_support=minimum, last_upper_E0=support["rows"][-1]["upper"],
                                     last_native_shift=len(raw.shifts)-1, sha256=la[entry]["covariance"]["sha256"])


def verify_pairs(root, t, old, new):
    """Сверить носитель и обе группировки. Интеграл по материалу здесь не строится."""
    area = root/"la_pairs"
    terms, p, s = t["la_pairs"], t["passport"], t["request"]["offgrid"]
    names = {"original_rings", "fine_rings"}
    _require(area.is_dir() and not area.is_symlink() and {x.name for x in area.iterdir()} == names
             and terms.keys() == names | {"original_support", "fine_support", "hv"}
             and type(terms["hv"]) is float and 0. < terms["hv"] < math.inf
             and p["acoustic"]["algorithm"] == "direct" and p["acoustic"]["vertex"] == "cell",
             "modular LA original and fine rings")
    pairs, hv_nm = _pairs(p)
    _same(terms["hv"], hv_nm/(1.e9*p["L0_m"]), "modular LA sound energy scale")
    meta = dict(plan=t, diagnostic_plan=t["plan"]["la_sampling"], terms=terms)
    original, coarse = _measure(area, meta, "original", old, pairs, hv_nm, s)
    fine, resolved = _measure(area, meta, "fine", new, pairs, hv_nm, s)
    # Отдельная нормировка каждой пары выявляет ошибку в слабом хвосте,
    # которую можно скрыть в среднем компенсирующей заменой другой пары.
    projection = _projection(original, fine, s)
    worst, index, failures = -1., None, []
    verified = projection["verified"]
    for i in range(len(pairs)):
        part = _projection(original[..., i], fine[..., i], s)
        if part["relative"] > worst:
            worst, index = part["relative"], i+1
        verified = verified and part["verified"]
    if not verified:
        failures.append("la_pair_hat_projection")
    if coarse["unresolved"] or resolved["unresolved"]:
        failures.append("la_pair_threshold")
    if coarse["angular_only"] or resolved["angular_only"]:
        failures.append("la_angular_support")
    return dict(pair_version=1, count=len(pairs), hv=terms["hv"], original=coarse, fine=resolved,
                hat_projection=projection, max_pair_relative=worst, worst_pair=index, projection_verified=verified,
                support_verified=not (coarse["unresolved"] or resolved["unresolved"]),
                material_rebuilt=False, diagnostic_failures=failures)
