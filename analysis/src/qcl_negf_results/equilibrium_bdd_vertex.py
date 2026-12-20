"""Два конца токовой вершины на том же входе, что и ток БДД."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _EPS, _require, _same, _values
from .equilibrium_bdd_chain import _geometry
from .equilibrium_bdd_direct import _adjoint, _split, _thermal, _weights
from .equilibrium_bdd_replay import _CURRENT, _gap
from .equilibrium_bdd_vertex_rows import _projection, _rows, _thermal_rows
from .equilibrium_bdd_vertex_scattering import _routed
from .equilibrium_matsubara_sources import operator_source
from .equilibrium_contour import _grid, _vertices

_CELLS = ("first_end", "second_end", "cells")
_FACES = ("bdd", "correction", "current")


def _profile(v, key, n):
    x = v[key]
    _require(isinstance(x, list) and all(type(a) in (float, int) for a in x), "BDD vertex "+key)
    return _values(x, (n,)).astype(float, copy=False)


def verify_vertex(field, nz):
    """Дешёвая проверка до обращения цепи и свёрток в replay_vertex."""
    v = field["vertex"]
    _require(field["status"] in ("stationary", "unbalanced")
             and set(v) == {*_CELLS, *_FACES, "projection_error", "spread"}, "BDD vertex metadata")
    a, b, cells = (_profile(v, key, nz) for key in _CELLS)
    bdd, correction, current = (_profile(v, key, nz+1) for key in _FACES)
    _require(type(v["projection_error"]) in (int, float) and 0 <= v["projection_error"] <= 1e-8
             and type(v["spread"]) in (int, float) and 0 <= v["spread"] < math.inf,
             "BDD vertex diagnostics")
    c = field["currents"]
    _same(bdd, c["current"], "BDD vertex uncorrected profile", rtol=0.)
    _same(np.ptp(bdd), c["balance"]["spread"], "BDD vertex uncorrected spread")
    _same(cells, .5*(a+b), "BDD vertex two ends")
    # Индикатор правой части периода. На правой грани он пуст,
    # на левой грани участвуют все ячейки, без вычитания среднего.
    expected = np.r_[np.cumsum(cells[::-1])[::-1], 0.]
    rounding = 64*_EPS*max(1., math.fsum(abs(cells)))
    _same(correction, expected, "BDD vertex right half", atol=rounding)
    _require(correction[-1] == 0., "BDD vertex right edge")
    _same(current, bdd+correction, "BDD vertex current")
    _same(v["spread"], np.ptp(current), "BDD vertex spread")
    # При суммировании по всему периоду след каждого коммутатора
    # исчезает. У обоих концов остаётся след свежего столкновения.
    collision = c["balance"]["collision_fresh"]
    totals = [math.fsum(a), math.fsum(b), correction[0], math.fsum(c["collision"][1])]
    _same(totals, [collision]*4, "BDD vertex full traces", atol=_CURRENT, rtol=0.)
    _same(bdd[[0, -1]], [math.fsum(side) for side in c["seam"]], "BDD vertex seams",
          atol=_CURRENT, rtol=0.)
    return dict(v, verification="arithmetic_only", independent_replay=False,
                bdd_spread_A_cm2=float(np.ptp(bdd)), peak_correction_A_cm2=float(max(abs(correction))),
                trace_error_A_cm2=max(abs(x-collision) for x in totals))


def compare_vertex(before, after, nz):
    """У одинаковых завершённых участков сверяем и два конца до полусуммы."""
    _require("vertex" in before and "vertex" in after, "BDD restart vertex availability")
    original = verify_vertex(before, nz)
    observed = after["vertex"]
    return {key: _gap(original[key], observed[key], "repeated vertex "+key, _CURRENT)
            for key in (*_CELLS, *_FACES, "spread")}


def _product(q, a, g):
    """Диагональ (Q a Qᵀ) G† при известной GQ. Возвращаем сумму по энергиям."""
    def piece(sl):
        return np.einsum("eij,eij->ei", q @ a[sl], g[sl].conj()).sum(0)
    return sum(piece(slice(i, i+64)) for i in range(0, len(a), 64))


def _comm(q, a, g, ga):
    """Re diag([Q a Qᵀ, G]) при заданных GQ и G†Q."""
    def piece(sl):
        left = np.einsum("eij,eij->ei", q @ a[sl], ga[sl].conj()).real
        right = np.einsum("eij,ij->ei", g[sl] @ a[sl], q).real
        return (left-right).sum(0)
    return sum(piece(slice(i, i+64)) for i in range(0, len(a), 64))


def _ends(q, rule, weights, rows, fresh, route, *, energy=None):
    """Первый конец целиком. На втором ещё нужны коммутаторы с W на двух линиях."""
    n, pad = rule["length"], rule["pad"]
    inside, edge = slice(pad, pad+n), np.r_[0:pad, n+pad:n+2*pad]
    g, a, y, ya, l, p = (rows[key][inside] for key in ("G", "A", "Y", "YA", "L", "P"))
    sn, sp, r, h = (fresh[key] for key in "nprh")
    f, fy = (line[2][inside, None, None] for line in weights[:2])
    if energy is not None:
        e, ey = energy
        sn, sp, r, h = e*sn, e*sp, e*r, ey*h
    s = r-.5j*(sn+sp)
    collision = _product(q, sn, p).real-_product(q, sp, l).real
    first = collision+2*_product(q, r, l).imag+_product(q, sn, g+a).imag
    first += 2*(_comm(q, fy*h, y, ya)-_comm(q, f*s, g, a))

    if energy is not None:
        collision = _product(q, route["KnL"], p).real-_product(q, route["KpP"], l).real
    second = collision+2*_product(q, route["Hp"], l).imag
    second += 2*(_comm(q, route["Ey"], rows["Y"], rows["YA"])
                 -_comm(q, route["E0"], rows["G"], rows["A"]))
    # Удаляем оба вклада внешней ширины. Собственно столкновение
    # уже ограничено центральным окном в парных sn и sp.
    for name, key in (("ML", "L"), ("MP", "P")):
        second -= 2*_product(q, route[name], rows[key][edge]).imag
    return first, second


def _odd(q, b, k, files, weights, rows, routes, green):
    """Второй конец, нечётная часть. Прямой перенос W до извлечения Re."""
    field = b["continuation"]
    rule, mu, omega = field["rule"], field["mu"], np.asarray(b["omega"])
    moment = files["matsubara_moment"]
    result = np.zeros((len(routes), len(q)))
    projected = {key: np.zeros_like(green["G"][k]) for key in ("G", "A", "Y", "YA")}
    for name, sl, w, wa in _thermal_rows(rule, mu, omega, moment, weights, rows):
        key, adj, sign = ("O0", "A", 2.) if name == "G" else ("Oy", "YA", -2.)
        # Одинаковые W и W† в обоих измерениях. Энергией уже взвешены
        # входные строки оператора, приёмник остаётся прежним.
        for out, route in zip(result, routes, strict=True):
            out[sl] += sign*_comm(q[sl], route[key], w, wa)
        projected[name] += q[sl].T @ w
        projected[adj] += q[sl].T @ wa
    # Независимый от прямоугольных строк оператор прямой подстановки
    # работает в квадратной раме. Проверяем все энергии обеих ориентаций.
    poles = dict(matsubara_moment=moment, matsubara_G=files["matsubara_G"][..., k:k+1])
    local = {key: a[k:k+1] for key, a in green.items()}
    w0, wy, _ = _thermal(rule, mu, b["kT"], omega, poles, **local)
    gap = max(_projection(projected[key], expected)
              for key, expected in (("G", w0[0]), ("A", _adjoint(w0[0])),
                                    ("Y", wy[0]), ("YA", _adjoint(wy[0]))))
    return result, gap


def _ring_ends(k, b, files, used, fresh, geometry, green, weights, routed, *, power=None):
    q = geometry[0]
    rows, projection, inverse = _rows(k, b, files, used, geometry, green)
    source = {key: fresh[key][..., k].transpose(2, 0, 1) for key in "rnph"}
    rules = [(None, routed)] if power is None else [(None, routed), power]
    routes = [{key: a[k] for key, a in operators.items()} for _, operators in rules]
    odd, thermal = _odd(q, b, k, files, weights, rows, routes, green)
    pairs = []
    for (energy, _), route, extra in zip(rules, routes, odd, strict=True):
        first, second = _ends(q, b["continuation"]["rule"], weights, rows, source, route, energy=energy)
        pairs.append((first, second+extra))
    ends = pairs[0] if power is None else np.stack(pairs, axis=1)
    return *ends, projection, thermal, inverse


def _measure_vertex(t, cfg, measure, files, used, fresh, green, currents):
    """В публичном чтении берём новую Σ из прямой подстановки replay_field.

    Пересчитываем два вектора независимо от сохранённой вершины.
    Мера, профиль БДД и столкновения относятся к той же использованной цепи.
    """
    p, b = t["passport"], t["matsubara"]
    rule = b["continuation"]["rule"]
    _, stride, mu, kt = _grid(t, measure)
    geometry = _geometry(b, cfg, measure, files, used)
    q = geometry[0]
    weights = _split(rule, mu, kt)
    vertices = _vertices(p, cfg, measure, q, kt, stride, source=operator_source(t))
    routed = _routed(q, vertices, rule, weights, green)
    power = None
    if "vertex_power" in b["continuation"]:
        from .equilibrium_bdd_vertex_power import energy_weights

        energy = energy_weights(b["continuation"], p["E0_eV"])
        power = energy, _routed(q, vertices, rule, weights, green, energy=energy)
    a, d = np.zeros((2, len(q)) if power is None else (2, 2, len(q)))
    projection = thermal = inverse = 0.
    for k, scale in enumerate(_weights(p, measure[3], rule)):
        x, y, gap, loss, err = _ring_ends(k, b, files, used, fresh, geometry, green, weights, routed,
                                         power=power)
        a += scale*x
        d += scale*y
        projection, thermal, inverse = max(projection, gap), max(thermal, loss), max(inverse, err)
    if power is not None:
        (a, ea), (d, ed) = a, d
    cells = .5*(a+d)
    correction = np.r_[np.cumsum(cells[::-1])[::-1], 0.]
    bdd = np.asarray(currents["current"])
    current = bdd+correction
    trace = currents["balance"]["collision_fresh"]
    measured = dict(first_end=a, second_end=d, cells=cells, correction=correction,
                    bdd=bdd, current=current, spread=np.ptp(current))
    error = _gap([trace, trace], [math.fsum(a), math.fsum(d)], "vertex traces", _CURRENT)
    audit = dict(replay_projection_error=projection, thermal_projection_error=thermal,
                 inverse=inverse, trace_error_A_cm2=error)
    if power is not None:
        from .equilibrium_bdd_vertex_power import power_profile

        audit["vertex_power"] = power_profile(p, b["continuation"], used["U"], ea, ed, currents, measured)
    return measured, audit


def replay_vertex(t, cfg, measure, files, used, fresh, green, currents, *, trace=None, last=True):
    """Сверяем обе ориентации до полусуммы и все грани после её интегрирования."""
    measured, audit = _measure_vertex(t, cfg, measure, files, used, fresh, green, currents)
    if trace is not None:
        from .equilibrium_bdd_faces import face_trace

        trace.update(face_trace(measured, audit["vertex_power"], currents["balance"], t["passport"]["faces_nm"]))
    if not last:
        return None
    saved = t["matsubara"]["continuation"]["vertex"]
    errors = {key: _gap(saved[key], value, "vertex "+key, _CURRENT) for key, value in measured.items()}
    errors["traces"] = audit.pop("trace_error_A_cm2")
    if "vertex_power" in audit:
        from .equilibrium_bdd_vertex_power import compare_power

        audit["vertex_power"] = compare_power(t["matsubara"]["continuation"], audit["vertex_power"],
                                               currents["balance"]["fresh"], audit)
    return dict(verification="direct_mixed_rows", independent_replay=True, errors_A_cm2=errors, **audit)
