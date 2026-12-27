"""Прямая свёртка сохранённых L, P и отдельный подсчёт переходов по парам состояний."""
from __future__ import annotations

import numpy as np

from .equilibrium import _require
from .equilibrium_bdd_replay import _CURRENT, _MATRIX, _POWER, _gap

_MOMENTS = ("collision", "power", "gain", "loss", "collision_L1", "power_L1")
_POWERS = {"power", "power_L1", "emission_power", "absorption_power", "power_error"}


def _charge(q, X):
    return np.einsum("i,ije,j->e", q, X.real, q)


def _diagonal(X):
    return X.diagonal(axis1=0, axis2=1).T


def _apply(out, X, C, probes, weight):
    if probes is not None:
        for q in probes:
            out += (weight*C[0, 0])*np.outer(q, q)[:, :, None]*_charge(q, X)
    elif C.shape[1] == 1:
        z = np.arange(len(C))
        out[z, z] += (weight*C)*_diagonal(X)
    else:
        out += (weight*C)[:, :, None]*X


def _event(L, P, C, probes):
    """След без сборки обеих инжекций. Пара относится к двум различным узлам (E,k)."""
    if probes is not None:
        return C[0, 0]*sum(_charge(q, L)@_charge(q, P) for q in probes)
    if C.shape[1] == 1:
        return np.einsum("i,ie,ie->", C[:, 0], _diagonal(L), _diagonal(P)).real
    return np.einsum("ij,ije,jie->", C, L, P).real


def _transfer(files, kernel, wk, ko, start, stop, scale, events):
    """По одному выходному кольцу и участку окна. Вне окна L и P равны нулю."""
    L, P = files["L"], files["P"]
    nz, _, ne, _ = L.shape
    n = np.zeros((nz, nz, stop-start), dtype=complex, order="F")
    p = np.zeros_like(n)
    probes = kernel.probes
    for ki, weight in enumerate(wk):
        pair = kernel.pair(ki, ko)
        factor = scale*wk[ko]*weight
        for r, m in enumerate(kernel.shifts):
            C = kernel.covariance[:, :, r, pair]
            if not C.any():
                continue
            em, ab = kernel.emission[r], kernel.absorption[r]
            for delta in ((m, -m) if m else (0,)):
                a, b = max(start, -delta), min(stop, ne-delta)
                if a >= b:
                    continue
                dst = slice(a-start, b-start)
                src = slice(a+delta, b+delta)
                x, y = L[:, :, src, ki], P[:, :, src, ki]
                wn, wp = (em, ab) if delta > 0 else (ab, em) if delta < 0 else (1., 1.)
                _apply(n[:, :, dst], x, C, probes, weight*wn)
                _apply(p[:, :, dst], y, C, probes, weight*wp)
                # Суммируем пару один раз от нижнего узла. При m=0 каждая
                # перестановка двух колец представляет один направленный переход.
                if delta >= 0:
                    up = _event(L[:, :, a:b, ko], y, C, probes)
                    if not m:
                        events[r, 0] += factor*up
                    else:
                        down = _event(x, P[:, :, a:b, ko], C, probes)
                        events[r, 1] += factor*ab*up
                        events[r, 2] += factor*em*down
    return n, p


def _direct(n, p, L, P, weight, en):
    gain = np.einsum("ije,ije->e", n.conj(), P).real
    loss = np.einsum("ije,ije->e", p.conj(), L).real
    current = weight*(gain-loss)
    power = en*current
    return (current.sum(), power.sum(), weight*gain.sum(), weight*loss.sum(),
            abs(current).sum(), abs(power).sum())


def _pairs(events, quanta, direct):
    elastic, absorption, emission = events.sum(axis=0)
    total = elastic+absorption+emission
    power = quanta@(events[:, 1]-events[:, 2])
    return dict(elastic=float(elastic), absorption=float(absorption), emission=float(emission),
                absorption_power=float(quanta@events[:, 1]), emission_power=float(quanta@events[:, 2]),
                power=float(power), gain_error=float(direct["gain"]-total), loss_error=float(direct["loss"]-total),
                power_error=float(direct["power"]-power))


def _matrix_error(saved, calculated, name):
    # Относительная ошибка каждого (E,k), включая слабозаполненные хвосты.
    def norm(a):
        return np.linalg.norm(a, axis=(0, 1))

    # До возведения в квадрат приводим обе матрицы одной энергии к общей
    # степени двойки. Она не превосходит наибольшую компоненту, кроме
    # субнормального диапазона, где сохраняется прежний нижний предел tiny.
    peak = np.full(saved.shape[2:], np.finfo(float).tiny)
    for part in (saved.real, saved.imag, calculated.real, calculated.imag):
        np.maximum(peak, abs(part).max(axis=(0, 1)), out=peak)
    unit = np.ldexp(1., np.frexp(peak)[1]-1)
    a, b = saved/unit, calculated/unit
    scale = np.maximum(np.maximum(norm(a), norm(b)), 1.)
    error = float(np.max(norm(a-b)/scale))
    _require(error <= _MATRIX, "modular kernel fresh_"+name)
    return error


def _compare(saved, values, label, maximum):
    _require(saved.keys() == values.keys(), "modular kernel moments "+label)
    for key, value in values.items():
        unit = "W_cm2" if key in _POWERS else "A_cm2"
        bound = _POWER if key in _POWERS else _CURRENT
        error = _gap(saved[key], value, "modular kernel "+label+" "+key, bound)
        maximum[unit] = max(maximum[unit], error)


def scatter(t, files, kernels, *, final=True):
    """Сверить полную пару на каждом узле и энергию каждого механизма по двум формулам."""
    a = t["axes"]
    z, ne, wk = a["nz"], a["ne"], a["wk"]
    scale = a["spin"]*a["step"]*a["current_scale"]/(2*np.pi)
    en = (np.asarray(a["en"])-.5*t["voltage"])*a["energy_scale_eV"]
    sums = {name: np.zeros(len(_MOMENTS)) for name in kernels}
    events = {name: np.zeros((len(k.shifts), 3)) for name, k in kernels.items()}
    errors = dict(n=0., p=0.)
    # До одного МиБ на один временный массив при z ≤ 256, иначе одна матрица.
    block = max(1, 2**16//z**2)
    for ko, weight in enumerate(wk):
        for start in range(0, ne, block):
            stop = min(start+block, ne)
            sl = slice(start, stop)
            total_n = np.zeros((z, z, stop-start), dtype=complex, order="F")
            total_p = np.zeros_like(total_n)
            for name, kernel in kernels.items():
                n, p = _transfer(files, kernel, wk, ko, start, stop, scale, events[name])
                total_n += n
                total_p += p
                sums[name] += _direct(n, p, files["L"][:, :, sl, ko], files["P"][:, :, sl, ko],
                                      scale*weight, en[sl])
            for key, total in (("n", total_n), ("p", total_p)):
                saved = files["fresh_"+key][:, :, sl, ko]
                errors[key] = max(errors[key], _matrix_error(saved, total, key))

    maximum = dict(A_cm2=0., W_cm2=0.)
    failures, channels = [], {}
    check_pairs = t.get("request", {}).get("check_pairs", True)
    for name, kernel in kernels.items():
        direct = dict(zip(_MOMENTS, sums[name].tolist(), strict=True))
        quanta = np.asarray(kernel.shifts)*(a["step"]*a["energy_scale_eV"])
        pairs = _pairs(events[name], quanta, direct)
        if final:
            saved = t["channels"][name]
            _require(("pairs" in saved) == check_pairs, "modular kernel pair presence "+name)
            _compare({k: v for k, v in saved.items() if k != "pairs"}, direct, name, maximum)
            if check_pairs:
                _compare(saved["pairs"], pairs, name+" pairs", maximum)
        for key in ("gain_error", "loss_error", "power_error"):
            if abs(pairs[key]) > (_POWER if key in _POWERS else _CURRENT):
                failures.append(name+"_"+key)
        channels[name] = dict(direct, pairs=pairs)
    total = dict(collision_fresh=sum(x["collision"] for x in channels.values()),
                 power=sum(x["power"] for x in channels.values()))
    _compare(dict(collision_fresh=t["metrics"]["collision_fresh"], power=t["metrics"]["fresh"]),
             total, "total", maximum)
    return dict(status="checked", fresh_relative=errors, channels=channels, pair_failures=failures,
                saved_pairs_checked=final and check_pairs, max_moment_error=maximum,
                checked_arrays=sum(1+int(k.probes is not None) for k in kernels.values()))
