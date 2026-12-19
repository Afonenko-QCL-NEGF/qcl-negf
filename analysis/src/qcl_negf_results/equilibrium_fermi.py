"""Безразмерное правило для диагонали тепловой меры на мнимой оси."""
from __future__ import annotations

import hashlib
import math
from fractions import Fraction as Q
from pathlib import Path

import numpy as np

_SHA = "2ce25427325026a27fe3c729b91ebc9aaf1a45ed85e7db149d6616117ef718d2"
_TAIL = (52, 58, 64, 70, 76, 82, 88, 94)


def _rule():
    data = Path(__file__).with_name("fermi_standard.txt").read_bytes()
    if hashlib.sha256(data).hexdigest() != _SHA:
        raise ValueError("Fermi standard rule SHA-256")
    pi, *rows = data.decode("ascii").splitlines()
    indices, weights = zip(*(s.split() for s in rows), strict=True)
    return [Q(pi)*(2*int(i)+1) for i in indices], list(map(Q, weights))


def _upper(value):
    v = float(value)
    return math.nextafter(v, math.inf) if v < value else v


def thermal_measure(grid, kt, omega, diagonal, weights, *, moment_radius=None):
    """Проверка по старшим моментам без повторной инверсии. Оси k × ω × z.

    Предел условный для положительных диагональных мер единичной массы.
    moment_radius ограничивает ошибку каждой компоненты ωG. Допустимы
    число либо массив (Re/Im, k, ω, z) в binary64. Сходимость SCBA сама
    по себе такого ограничения не даёт.
    """
    if grid != "standard":
        return {"status": "unavailable", "reason": "unsupported_grid"}
    ref, coeff = _rule()
    axis = np.asarray(omega)
    if not (math.isfinite(kt) and kt > 0):
        raise ValueError("Fermi energy or uncertainty")
    if axis.shape != (len(ref),):
        return {"status": "unavailable", "reason": "frequency_count"}
    if not np.isrealobj(axis) or not np.isfinite(axis).all() or min(axis) <= 0:
        raise ValueError("Fermi frequencies")
    w = [Q(float(v)) for v in axis]
    u = [v/Q(float(kt)) for v in w]
    shift = [abs(a-b) for a, b in zip(ref, u, strict=True)]
    rel = [d/min(a, b) for d, a, b in zip(shift, ref, u, strict=True)]
    if max(rel) > Q(1, 2**49):
        return {"status": "unavailable", "reason": "frequency_mismatch",
                "max_shift_kT": _upper(max(shift)), "max_relative_shift": _upper(max(rel))}
    # |d[ux/(x²+u²)]/d log u| ≤ 1/4. Для W используем отношение
    # произведений при исходных и фактических частотах по каждому множителю.
    change = sum(abs(c)*d for c, d in zip(coeff, rel, strict=True))/4
    gate = Q(51, 100)*math.prod(max(1, (u[i]/ref[i])**2) for i in _TAIL)
    square = [w[i]**2 for i in _TAIL]
    beta = [math.prod(s/(s-t) for t in square if t != s) for s in square]
    gain = sum(map(abs, coeff))+gate*sum(map(abs, beta))
    a = [c*v for c, v in zip(coeff, w, strict=True)]
    b = [v*w[i] for i, v in zip(_TAIL, beta, strict=True)]
    g = np.asarray(diagonal)
    wk = np.asarray(weights)
    if (g.ndim != 3 or not g.shape[0] or not g.shape[2] or g.shape[1] != len(w)
            or not np.isfinite(g).all() or wk.shape != (g.shape[0],) or not np.isrealobj(wk)
            or not np.isfinite(wk).all() or min(wk) <= 0):
        raise ValueError("Fermi diagonal or weights")
    if moment_radius is None:
        return {"status": "unavailable", "reason": "missing_moment_radius"}
    radius = np.asarray(moment_radius)
    if (radius.shape not in ((), (2, *g.shape)) or radius.dtype.kind not in "iuf"
            or radius.dtype.itemsize > 8 or (radius.dtype.kind != "f" and np.max(radius) > 2**53)
            or not np.isfinite(radius).all() or np.min(radius) < 0):
        raise ValueError("Fermi uncertainty")
    re, im = np.broadcast_to(radius, (2, *g.shape))
    tail = rounding = mass = real_error = imag_error = Q(0)
    fail = 0
    values = []
    for k, (weight, ring) in enumerate(zip(wk, g, strict=True)):
        scale = Q(float(weight))
        row = []
        for n, v in enumerate(ring.T):
            centre = Q(1, 2)+sum(c*Q(float(s)) for c, s in zip(a, v.real, strict=True))
            rem = 1+sum(c*Q(float(v[i].imag)) for i, c in zip(_TAIL, b, strict=True))
            real_error += scale*sum(abs(c)*Q(float(y)) for c, y in zip(coeff, re[k, :, n], strict=True))
            err = sum(abs(c)*Q(float(im[k, i, n])) for i, c in zip(_TAIL, beta, strict=True))
            imag_error += gate*scale*err
            if rem < -err or rem > 1+err:
                fail += 1
            q = scale*centre
            row.append(float(q))
            rounding += abs(q-Q(row[-1]))
            tail += scale*max(0, rem)
            mass += scale
        values.append(row)
    profile = [math.fsum(t) for t in zip(*values, strict=True)]
    number = math.fsum(profile)
    # Округление выходов и суммирования координат учитываем по факту.
    rounding += sum(abs(Q(y)-sum(map(Q, x))) for y, x in zip(profile, zip(*values, strict=True), strict=True))
    rounding += abs(Q(number)-sum(map(Q, profile)))
    fixed = mass*(Q(31, 10**19)+change)+gate*tail+rounding
    return {
        "status": "inconsistent" if fail else "conditional",
        "premise": "positive_unit_diagonal_measure_with_componentwise_omega_G_error",
        "rule_sha256": _SHA, "tail_violations": fail, "moment_radius": float(np.max(radius)),
        "moment_scope": "uniform" if not radius.ndim else "individual_real_imaginary",
        "real_error_L1": _upper(real_error), "imag_error_L1": _upper(imag_error),
        "max_shift_kT": _upper(max(shift)), "max_relative_shift": _upper(max(rel)),
        "frequency_bound_L1": _upper(mass*change), "tail_bound_L1": _upper(gate*tail),
        "roundoff_L1": _upper(rounding), "amplification": _upper(mass*gain),
        "bound_L1": _upper(fixed+real_error+imag_error),
        "number": number, "profile": profile, "by_ring": values,
    }


def compare_anchor(check, probe):
    """Только исходная опора того же теплового состояния. Статус поля не меняется."""
    if check["status"] != "conditional":
        return {"status": "unavailable", "reason": "thermal_measure"}
    result = {k: probe[k] for k in ("kms", "identity", "retarded")}
    if max(result["kms"], result["identity"]) > 1e-10 or result["retarded"] > 128*np.finfo(float).eps:
        return {**result, "status": "inconsistent"}
    q = np.asarray(check["by_ring"])
    delta, direct, contour = (np.asarray(probe[k]) for k in ("residual", "direct", "contour"))
    if not all(v.shape == q.shape and np.isfinite(v).all() for v in (delta, direct, contour)):
        raise ValueError("Fermi probe shape or values")
    joint = q+delta
    profile = [math.fsum(t) for t in joint.T]
    result.update(status="conditional", number=math.fsum(profile), profile=profile, by_ring=joint.tolist(),
                  residual_L1=math.fsum(abs(delta).flat), direct_number=math.fsum(direct.flat),
                  direct_L1=math.fsum(abs(joint-direct).flat), contour_L1=math.fsum(abs(joint-contour).flat))
    return result
