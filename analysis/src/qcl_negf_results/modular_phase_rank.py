"""Строки (11) drift28 и смена интерполяции Γ на сохранённом состоянии."""
from __future__ import annotations

from fractions import Fraction
from functools import lru_cache
import math
from pathlib import Path

import numpy as np

from .equilibrium import _require
from .modular_phase_drift import _read
from .modular_phase_run import _arrays, _digest, _rule


_EPS = np.finfo(float).eps


def _rank(squares, columns):
    # Носители по фазам не пересекаются. Матрица Грама диагональна,
    # её корни в порядке фаз дают все сингулярные числа без сборки строк.
    s = np.sqrt(squares)
    _require(np.isfinite(s).all() and s.max() <= np.finfo(float).max, "phase row norms")
    cutoff = float(max(len(s), columns)*_EPS)
    rank = int(np.count_nonzero(s > s.max()*cutoff))
    return dict(rank=rank, lost_rank=rank < len(s), nonzero_rank=int(np.count_nonzero(s)),
                relative_threshold=cutoff, singular_values=s.astype(float).tolist(),
                condition=float(s.max()/s.min()) if rank == len(s) else None)


def _rows(v, axes):
    """Меры (1) на входе и ω на выходе. Вес ω каждой строки сокращается."""
    nz, ne, nk, na = v["L"].shape
    wk = np.asarray(axes["wk"], dtype=np.longdouble)
    q = wk*axes["spin"]*axes["step"]/(2*np.pi*axes["target_dimless"])
    _require(q.shape == (nk,) and np.all(q > 0) and np.isfinite(q).all(), "phase row measure")
    full, fixed, filling, residual, transfer, broadening = np.zeros((6, na), dtype=np.longdouble)
    undefined = 0
    sign_radius = np.inf
    for a in range(na):
        for k in range(nk):
            for start in range(0, ne, 8192):
                def block(name):
                    return np.asarray(v[name][:, start:start+8192, k, a], dtype=np.longdouble)
                l, p = block("L"), block("P")
                n0, p0 = block("used_n"), block("used_p")
                dn, dp = block("fresh_n")-n0, block("fresh_p")-p0
                for value, delta in ((n0, dn), (p0, dp)):
                    radius = np.divide(value, abs(delta), where=delta != 0,
                                       out=np.full_like(value, np.inf))
                    sign_radius = min(sign_radius, radius.min())
                full[a] += q[k]*np.sum(l*l+p*p)
                # Изометрическая координата (δn,δp)=(h,-h)/√2.
                fixed[a] += q[k]*np.sum(np.square(l+p))/2
                # Отдельно координата δf при δn=Γδf, δp=−Γδf.
                filling[a] += q[k]*np.sum(np.square((l+p)*(n0+p0)))
                residual[a] += q[k]*np.sum(p*dn-l*dp)
                # Вариация доли при фиксированной Γ и ширины при фиксированной доле.
                width = n0+p0
                undefined += int(np.count_nonzero((width == 0) & ((dn != 0) | (dp != 0))))
                f = np.divide(n0, width, out=np.zeros_like(n0), where=width > 0)
                transfer[a] += q[k]*np.sum((l+p)*((1-f)*dn-f*dp))
                broadening[a] += q[k]*np.sum((p*f-l*(1-f))*(dn+dp))
    size = nz*ne*nk*na
    _require(np.isfinite(residual.astype(float)).all(), "phase residual projection")
    return dict(full=_rank(full, 2*size+nz), fixed_gamma=_rank(fixed, size),
                filling=_rank(filling, size), residual_projection=residual.astype(float).tolist(),
                undefined_splits=undefined,
                sign_radius=float(sign_radius) if sign_radius <= np.finfo(float).max else None,
                transfer_projection=None if undefined else transfer.astype(float).tolist(),
                width_projection=None if undefined else broadening.astype(float).tolist())


@lru_cache(maxsize=4)
def _interior_stencil(degree):
    """Лагранж в степенном базисе, затем точная замена x^m на базис Бернштейна.

    Концы заданы самими узлами. Для выбора ветви нужны только 0 < b < d.
    """
    _require(degree in (1, 3, 7, 11), "positive Bernstein degree")
    grid = range(-(degree//2), degree//2+2)
    weights = np.empty((degree-1, degree+1))
    for j, node in enumerate(grid):
        powers, den = [1], 1
        for x in grid:
            if x == node:
                continue
            den *= node-x
            powers = [a-x*b for a, b in zip([0]+powers, powers+[0], strict=True)]
        for b in range(1, degree):
            weights[b-1, j] = float(sum(Fraction(powers[m]*math.comb(b, m),
                                               den*math.comb(degree, m)) for m in range(b+1)))
    weights.flags.writeable = False
    return weights


def _candidates(width, stencil):
    # Сохраняем порядок сложения pin12. Готовые coefficients() уже
    # заменили бы отрицательные кандидаты линейными отрезками.
    data = np.lib.stride_tricks.sliding_window_view(width, stencil.shape[1])
    c = np.zeros((stencil.shape[0], len(data)))
    scale = np.zeros_like(c)
    for j in range(stencil.shape[1]):
        p = stencil[:, j, None]*data[:, j]
        c += p
        scale += abs(p)
    _require(np.isfinite(c).all() and np.isfinite(scale).all(), "Bernstein candidate")
    return c, scale


def _index(z, k, i, phases):
    e, a = divmod(i, phases)
    return dict(z=z+1, ring=k+1, left_energy=e+1, left_phase=a+1)


def _branch_summary():
    return dict(internal_linear=0, negative_coefficients=0, near_zero_coefficients=0,
                uncertain_intervals=0, min_abs_coefficient=None, margin=None,
                relative_margin=None, closest=None)


def _count(stats, c, scale, stencil, location, guard):
    z, k, first, na = location
    tol = guard*np.spacing(scale)
    negative = c < 0
    active = np.any(negative, axis=0)
    stats["internal_linear"] += int(active.sum())
    stats["negative_coefficients"] += int(negative.sum())
    stats["near_zero_coefficients"] += int((abs(c) <= tol).sum())
    smallest = float(abs(c).min())
    if stats["min_abs_coefficient"] is None or smallest < stats["min_abs_coefficient"]:
        stats["min_abs_coefficient"] = smallest

    # Радиус до смены ветви в норме max по Γ. На полиномиальной ветви
    # достаточно потери одного знака. Для выхода из линейной ветви
    # должны исчезнуть все отрицательные коэффициенты одновременно.
    # Для неё максимум расстояний до полупространств даёт нижнюю оценку.
    safe = np.where(active[None, :], c+tol, c-tol)
    def radius(divisor):
        ratios = np.divide(safe, divisor, out=np.zeros_like(c), where=divisor > 0)
        minimum = ratios.min(axis=0)
        return np.maximum(0., np.where(active, -minimum, minimum))
    margins = radius(abs(stencil).sum(axis=1, keepdims=True))
    relative = float(radius(scale).min())
    i = int(margins.argmin())
    stats["uncertain_intervals"] += int(np.count_nonzero(margins == 0))
    if stats["margin"] is None or margins[i] < stats["margin"]:
        stats["margin"] = float(margins[i])
        stats["closest"] = _index(z, k, first+i, na)
    if stats["relative_margin"] is None or relative < stats["relative_margin"]:
        stats["relative_margin"] = relative
    return active


def _tangent(stats, c, scale, dc, dscale, location, guard):
    """Двусторонний запас при Γ + t (δn+δp). Сравним с касательной Solver."""
    margin = abs(c)-guard*np.spacing(scale)
    speed = np.where(dscale > 0, abs(dc)+guard*np.spacing(dscale), 0.)
    with np.errstate(over="ignore"):
        bound = np.divide(margin, speed, out=np.full_like(c, np.inf), where=speed > 0)
    bound[margin <= 0] = 0.
    negative = np.where(c < 0, bound, 0.).max(axis=0)
    radius = np.where(negative > 0, negative, bound.min(axis=0))
    i = int(radius.argmin())
    if np.isfinite(radius[i]) and (stats["radius"] is None or radius[i] < stats["radius"]):
        z, k, first, na = location
        stats.update(radius=float(radius[i]), closest=_index(z, k, first+i, na))


def _crossings(stats, before, after, a, b, location):
    """На отрезке used→fresh все внутренние коэффициенты аффинны по t."""
    stats["changed_branches"] += int(np.count_nonzero(a != b))
    # Если оба конца линейны, внутри может открыться полиномиальная ветвь.
    mask = (a | b) & ~np.any((before < 0) & (after < 0), axis=0)
    if not mask.any():
        return
    indices = np.flatnonzero(mask)
    x, y = before[:, indices], after[:, indices]
    lower = np.divide(-x, y-x, out=np.zeros_like(x), where=x < 0).max(axis=0)
    upper = np.divide(x, x-y, out=np.ones_like(x), where=y < 0).min(axis=0)
    valid = lower <= upper
    stats["intermediate_only"] += int(np.count_nonzero(valid & a[indices] & b[indices]))
    if valid.any():
        times = np.where(valid, np.where(a[indices], lower, upper), np.inf)
        j = int(times.argmin())
        t = float(times[j])
        if stats["first_switch"] is None or t < stats["first_switch"]["t"]:
            z, k, first, na = location
            i = int(indices[j])
            stats["first_switch"] = dict(t=t, from_linear=bool(a[i]), **_index(z, k, first+i, na))


def _bernstein(v, degree):
    nz, ne, nk, na = v["used_n"].shape
    count, lines = ne*na, nz*nk
    _require(count > degree, "Bernstein stencil length")
    # При кусочно-постоянной Γ нет полиномиальных интервалов и
    # ограничителя. Проверка самой ширины и знаков остаётся обязательной.
    stencil = _interior_stencil(degree) if degree else None
    guard = 4*degree+8
    stats = dict(degree=degree, edge_linear=2*(degree//2)*lines,
                 constant_half_steps=2*lines if degree else 0,
                 internal_segments=(count-degree)*lines if degree else 0,
                 changed_branches=0, intermediate_only=0, first_switch=None,
                 guard_ulps=guard, used=_branch_summary(), fresh=_branch_summary(),
                 tangent=dict(radius=None, closest=None))
    for k in range(nk):
        for z in range(nz):
            def widths(tag):
                n, p = (v[tag+"_"+key][z, :, k, :] for key in ("n", "p"))
                _require(min(n.min(), p.min()) >= 0, "phase width sign")
                # (e,a) в порядке C, фаза меняется быстрее.
                result = (n+p).ravel(order="C")
                _require(np.isfinite(result).all(), "phase width")
                return result
            used, fresh = widths("used"), widths("fresh")
            _require(np.array_equal(-used/2, v["sigma"][z, :, k, :].imag.ravel(order="C")),
                     "phase width differs from saved sigma")
            if degree <= 1:
                continue
            dn = v["fresh_n"][z, :, k, :]-v["used_n"][z, :, k, :]
            dp = v["fresh_p"][z, :, k, :]-v["used_p"][z, :, k, :]
            direction = (dn+dp).ravel(order="C")
            for start in range(0, count-degree, 32768):
                end = min(start+32768+degree, count)
                location = z, k, start+degree//2, na
                x, scale = _candidates(used[start:end], stencil)
                a = _count(stats["used"], x, scale, stencil, location, guard)
                dc, dscale = _candidates(direction[start:end], stencil)
                _tangent(stats["tangent"], x, scale, dc, dscale, location, guard)
                y, scale = _candidates(fresh[start:end], stencil)
                b = _count(stats["fresh"], y, scale, stencil, location, guard)
                _crossings(stats, x, y, a, b, location)
    r = stats["tangent"]["radius"]
    stats["tangent"].update(unbounded=r is None, stable_to_fresh=r is None or r > 1.)
    return stats


def phase_rank(ref):
    """Проверить строки (11) и ветви Γ для (каталог, SHA-256 summary.toml, шаг от 1).

    Проверяется ранг самих строк в сохранённой точке.
    Утверждение о ядре якобиана подстановки требует гладкого корня.
    Полная норма инжекций использует q из (1), норма фазового выхода — ω.
    margin в E₀ и relative_margin по компонентам Γ учитывают guard_ulps × ulp(∑|WΓ|).
    tangent.radius — двусторонняя граница по t на направлении fresh−used,
    null при отсутствии ограничения от ветвей. Отдельный sign_radius даёт
    двустороннюю границу из неотрицательности n,p для той же вариации.
    Смена ветви вдоль fresh−used оценена по исходным знакам до ограничения.
    """
    t, row = _read(ref)
    path, digest, i = ref
    root = Path(path)
    step = root/f"step_{i}"
    rule, axes = t["operator"]["rule"], t["axes"]
    _require("phase_la" not in rule and not step.is_symlink(), "isolated phase rows")
    nodes, weights, _ = _rule(t)
    _require(len(row["rows"]) == len(nodes) and all(
        r["phase"] == x and r["weight"] == w for r, x, w in zip(row["rows"], nodes, weights)),
        "phase rank measure")
    shape = axes["nz"], axes["ne"], axes["nk"], len(nodes)
    v = _arrays(step, row, shape)
    result = dict(diagnostic_only=True, source=dict(sha256=digest, step=i), shift=t["shift"],
                  nodes=nodes.tolist(), weights=weights.tolist(), **_rows(v, axes),
                  bernstein=_bernstein(v, rule.get("gamma_degree", 0)))
    _require(_digest(root/"summary.toml") == digest, "changed phase rank source")
    return result
