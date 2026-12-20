"""Два конца взаимодействия на каждом свободном шаге. Ток в А/см², мощность в Вт/см²."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _require, _same, _values
from .equilibrium_bdd_replay import _CURRENT, _POWER


def face_trace(measured, power, balance, faces):
    """Только после прямой пересборки вершин при фактических U, G и свежих источниках."""
    from .equilibrium_bdd_vertex_power import _traces

    _traces(power, balance["fresh"])
    return dict(faces_nm=list(faces), bdd=measured["bdd"].tolist(), first=measured["first_end"].tolist(),
                second=measured["second_end"].tolist(), flux=power["bdd"].tolist(),
                power_first=power["first_end"].tolist(), power_second=power["second_end"].tolist(),
                work_bdd=float(power["work_bdd"]), work_correction=float(power["work_correction"]))


def _vector(v, n):
    _require(isinstance(v, list) and all(type(x) in (float, int) for x in v), "BDD face values")
    return _values(v, (n,)).astype(float, copy=False)


def _ends(a, b, total, guard):
    _require(abs(math.fsum(a)-total) <= guard and abs(math.fsum(b)-total) <= guard,
             "BDD free vertex traces")
    return np.r_[np.cumsum((.5*(a+b))[::-1])[::-1], 0.]


def face_metrics(row):
    """Проверяем размах до и после поправки отдельно, на всех гранях включая шов."""
    s = row["face_trace"]
    balance = row["balance"]
    _require(set(s) == {"faces_nm", "bdd", "first", "second", "flux", "power_first", "power_second",
                        "work_bdd", "work_correction"}, "BDD free vertex keys")
    n = len(s["bdd"])-1
    _require(n > 0, "BDD face count")
    bdd, flux = (_vector(s[k], n+1) for k in ("bdd", "flux"))
    a, d, x, y = (_vector(s[k], n) for k in ("first", "second", "power_first", "power_second"))
    correction = _ends(a, d, balance["collision_fresh"], _CURRENT)
    _require(abs(math.fsum(x)-balance["fresh"]) <= _POWER and
             abs(math.fsum(y)+balance["fresh"]) <= _POWER, "BDD free power traces")
    energy = flux + np.r_[np.cumsum((.5*(x+y))[::-1])[::-1], 0.]
    faces = _vector(s["faces_nm"], n+1)
    _require(faces[0] == 0. and np.min(np.diff(faces)) > 0., "BDD free faces")
    centres = (faces[1:]+faces[:-1])/(2*faces[-1])
    applied = row["voltage_mV"]*1e-3*np.diff(np.r_[0., centres, 1.])
    powers = [math.fsum(applied*j) for j in (bdd, correction)]
    _same(powers, _vector([s["work_bdd"], s["work_correction"]], 2),
          "BDD vertex work", rtol=0., atol=_POWER)
    work = math.fsum(powers)
    _same(float(bdd[0]), row["current_A_cm2"], "BDD current at seam", atol=_CURRENT, rtol=0.)
    _same(np.ptp(bdd), balance["spread"], "BDD spread", atol=_CURRENT, rtol=0.)
    return dict(spread=float(np.ptp(bdd)), vertex_spread=float(np.ptp(bdd+correction)),
                correction_peak=float(np.max(abs(correction))),
                vertex_continuity=math.fsum(abs(np.diff(energy)-.5*(x-y))),
                vertex_work_used=abs(work+balance["used"]), vertex_work_fresh=abs(work+balance["fresh"]))
