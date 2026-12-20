"""Среднее по периоду и отдельная граница B6. Все токи даны в А/см²."""
from __future__ import annotations

from fractions import Fraction as Q

from .equilibrium import _require
from .equilibrium_bdd_bounds import _q
from .equilibrium_bdd_faces import face_metrics
from .equilibrium_bdd_integral import _bounds, _criterion
from .equilibrium_bdd_replay import _CURRENT


def _means(z, j):
    _require(len(z) == len(j) >= 2 and z[0] == 0 and all(x < y for x, y in zip(z, z[1:])),
             "BDD current faces")
    area = sum((b-a)*(x+y) for a, b, x, y in zip(z, z[1:], j, j[1:]))
    return area/(2*z[-1])


def cut_integrals(row):
    """Пересчитать поправки с обоих концов без округления промежуточных сумм."""
    audit = face_metrics(row)
    trace = row["face_trace"]
    z, j, a, b = [tuple(map(_q, trace[key])) for key in ("faces_nm", "bdd", "first", "second")]
    correction = [Q(0)]
    for x, y in zip(a[::-1], b[::-1], strict=True):
        correction.append(correction[-1]+(x+y)/2)
    corrected = tuple(x+y for x, y in zip(j, reversed(correction), strict=True))
    out = {}
    for key, values, metric in (("bdd", j, "spread"), ("corrected", corrected, "vertex_spread")):
        mean, spread = _means(z, values), max(values)-min(values)
        _require(abs(_q(audit[metric])-spread) <= _q(_CURRENT), "BDD arithmetic current spread")
        out[key] = dict(mean_A_cm2=_bounds(mean, mean),
                        spread_A_cm2=_criterion(spread, spread, Q(".05")))
    return out


def grid_verdict(last=None):
    """Повтор того же входа и размах на гранях не оценивают погрешность по сеткам."""
    return dict(stage="B6", verdict="unknown", target_A_cm2=10, error_bound_A_cm2=None,
                signed_last_period_means_A_cm2=None if last is None else
                {key: v["mean_A_cm2"] for key, v in last.items()},
                missing=["separate_refinements", "joint_refinement", "mean_current_grid_enclosure"])
