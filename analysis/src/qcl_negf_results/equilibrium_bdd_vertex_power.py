"""Энергетическая вершина и работа поля на гранях БДД в Вт/см²."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _EPS, _require, _same, _values
from .equilibrium_bdd_chain import _complex_flux
from .equilibrium_bdd_replay import _POWER, _gap

_CELLS = ("first_end", "second_end", "cells", "bath")
_FACES = ("bdd", "correction", "flux")
_WORK = ("work_bdd", "work_correction", "work_total", "hartree_bdd", "hartree_correction", "hartree_total")
_NUMBERS = ("continuity_L1", *_WORK)
_FIELDS = (*_CELLS, *_FACES, *_NUMBERS)


def energy_weights(field, scale):
    """Энергия первого конца до передачи, в эВ относительно середины периода."""
    _require(_complex_flux(field), "BDD power needs complex flux")
    r = field["rule"]
    x = r["step"]*(np.arange(r["length"])+r["first"]+r["phase"])
    real = (scale*(x-.5*field["voltage"]))[:, None, None]
    return real, real+1j*(scale*r["step"]*r["y"])


def _work(p, field, potential, vertex):
    faces = _values(p["faces_nm"])
    x = (faces[1:]+faces[:-1])/(2*faces[-1])
    u = _values(potential, x.shape)
    seam = .5*(u[0]+u[-1])
    applied = p["E0_eV"]*field["voltage"]*np.diff(np.r_[0., x, 1.])
    hartree = -p["E0_eV"]*np.diff(np.r_[seam, u, seam])
    # Здесь множитель при работе поля есть ток в А/см², а не поток энергии.
    result = {}
    for key, weight in (("work", applied), ("hartree", hartree)):
        bdd, change = (weight @ _values(vertex[k], faces.shape) for k in ("bdd", "correction"))
        result.update({key+"_bdd": bdd, key+"_correction": change, key+"_total": bdd+change})
    return result


def power_profile(p, field, potential, first, second, currents, vertex):
    """Событие переносит полусумму между ячейками, полуразность остаётся в среде."""
    cells, bath = .5*(first+second), .5*(first-second)
    correction = np.r_[np.cumsum(cells[::-1])[::-1], 0.]
    bdd = np.asarray(currents["flux"])
    flux = bdd+correction
    return dict(first_end=first, second_end=second, cells=cells, bath=bath,
                bdd=bdd, correction=correction, flux=flux,
                continuity_L1=math.fsum(abs(np.diff(flux)-bath)),
                **_work(p, field, potential, vertex))


def _traces(values, fresh):
    # Перестановка концов обращает знак первого момента столкновения.
    totals = [math.fsum(values[key]) for key in _CELLS]
    return _gap([fresh, -fresh, 0., fresh], totals, "power traces", _POWER)


def verify_power(field, p, potential):
    """Состав и арифметика до подстановки прямоугольных матриц."""
    v = field["vertex_power"]
    _require(_complex_flux(field) and "vertex" in field and field["shift"] != 0
             and field["status"] in ("stationary", "unbalanced")
             and set(v) == {*_FIELDS, "projection_error"}, "BDD power metadata")
    n = len(p["faces_nm"])-1
    for key in (*_CELLS, *_FACES):
        a = v[key]
        _require(isinstance(a, list) and all(type(x) in (float, int) for x in a), "BDD power "+key)
        _values(a, (n if key in _CELLS else n+1,))
    for key in (*_NUMBERS, "projection_error"):
        _require(type(v[key]) in (float, int) and math.isfinite(v[key]), "BDD power "+key)
    _require(0. <= v["projection_error"] <= 1e-8 and v["continuity_L1"] >= 0.
             and v["correction"][-1] == 0., "BDD power diagnostics")
    c = field["currents"]
    _same(v["bdd"], c["flux"], "BDD power original profile", rtol=0.)
    a, d = (np.asarray(v[k]) for k in ("first_end", "second_end"))
    expected = power_profile(p, field, potential, a, d, c, field["vertex"])
    rounding = 128*_EPS*max(1., math.fsum(abs(a)+abs(d)), math.fsum(abs(expected["flux"])))
    for key in ("cells", "bath", "correction", "flux", *_NUMBERS):
        _same(v[key], expected[key], "BDD power "+key, atol=rounding)
    error = _traces(v, c["balance"]["fresh"])
    return dict(v, verification="arithmetic_only", independent_replay=False,
                trace_error_W_cm2=error, peak_correction_W_cm2=float(max(abs(expected["correction"]))))


def _differences(saved, values):
    return {key: _gap(saved[key], values[key], "vertex power "+key, _POWER) for key in _FIELDS}


def compare_power(field, measured, fresh, audit):
    errors = _differences(field["vertex_power"], measured)
    errors["traces"] = _traces(measured, fresh)
    return dict(verification="direct_mixed_rows", independent_replay=True, errors_W_cm2=errors,
                replay_projection_error=audit["replay_projection_error"],
                thermal_projection_error=audit["thermal_projection_error"], inverse=audit["inverse"])


def compare_repeated_power(before, after, p, potential):
    _require("vertex_power" in before and "vertex_power" in after, "BDD restart power availability")
    saved = verify_power(before, p, potential)
    return _differences(saved, after["vertex_power"])
