"""Ошибка центральной диагонали замороженной блочно-трёхдиагональной системы."""
from __future__ import annotations

import numpy as np


def _columns(full, isolated, ends, h):
    """Центральные столбцы и два набора откликов на единицу на контакте."""
    n = full.shape[-1]
    hop = ends[0]
    trial = np.empty((len(full), n+2*h, n), complex)
    trial[:, :n] = full.swapaxes(-1, -2)
    for side, (i, j) in enumerate(((0, -1), (-1, 0))):
        tau = ends[side+1]
        rows = trial[:, n+side*h:n+(side+1)*h]
        for depth in reversed(range(h)):
            ratio = tau/(1-isolated[:, i, i]*tau)*isolated[:, i, j]
            v = hop*(isolated[:, :, j]+isolated[:, :, i]*ratio[:, None])
            rows[:, depth] = v
            tau = hop*v[:, j]
        for depth in range(1, h):
            rows[:, depth] *= rows[:, depth-1, i, None]
    return trial


def _contact(v, y, n, h, ends):
    hop = ends[0]
    for side, (i, j) in enumerate(((0, -1), (-1, 0))):
        a, b = n+side*h, n+(side+1)*h
        if h:
            v[:, :n, i] += y[:, a, j, None]*y[:, :n, i]*hop
            v[:, a, j] += hop
            v[:, a+1:b, j] += y[:, a:b-1, i]*hop
            v[:, a:b-1, i] += y[:, a+1:b, j]*hop
            v[:, b-1, i] += y[:, b-1, i]*ends[side+1]
        else:
            v[:, :n, i] += y[:, :n, i]*ends[side+1]


def _size(x):
    return np.asarray(abs(x.real)+abs(x.imag), dtype=float)


def inverse_error(mu, omega, diagonal, u, links, ends, periods, q, source, full, isolated, *, observed=None):
    """Верхние границы для Re и Im ошибки ωG. Входы binary64, σ по частотам и каналам.

    Для Aᵀ=A и r=eᵢ−Ax имеем (A⁻¹)ᵢᵢ=xᵢ+xᵀr+rᵀA⁻¹r. Любой пробный
    столбец подходит. Число периодов 2h+1. Внешние столбцы пропорциональны
    соответствующему контактному значению центрального столбца.
    """
    n, m = q.shape
    h, channels = periods//2, source.shape[-1]
    if periods != 2*h+1 or h < 0 or max(n, m, channels, h) > 4096:
        return None
    trial = _columns(full, isolated, ends, h)
    obs = full.diagonal(axis1=1, axis2=2) if observed is None else np.asarray(observed)
    # Запасы для накопления ошибок и диапазона арифметики в положительных суммах.
    real = (omega, diagonal, u, links, q, np.asarray(ends), np.asarray(mu))
    if (np.finfo(np.longdouble).nmant not in (52, 63, 112)
            or any(a.dtype != np.float64 for a in real)
            or source.dtype != np.complex128 or obs.dtype != np.complex128
            or obs.shape != (len(omega), n)
            or not np.min(omega) >= 2.**-30
            or any(not np.max(abs(a), initial=0) <= 2.**30 for a in (*real, source, trial, obs))):
        return None
    # ‖Q‖² ≤ 1,001. Норма Фробениуса суммы модулей мнимых частей
    # ограничивает ‖Im Σ‖₂. Тогда ‖A⁻¹‖ ≤ 1/(ω·gap), с запасом на округление.
    amplitude = np.linalg.norm(np.abs(source.imag).sum(axis=-1), axis=(1, 2))
    gap = .999-1.01*amplitude/omega
    if (not np.array_equal(source, source.swapaxes(1, 2)) or np.max(abs(q)) > 2
            or np.linalg.norm(q.T@q-np.eye(m)) > .0001 or np.min(gap) <= 0):
        return None
    x = trial.astype(np.clongdouble)
    t = q.astype(np.longdouble)
    w = omega[:, None, None].astype(np.longdouble)
    z = np.longdouble(mu)-diagonal.astype(np.longdouble)-u.astype(np.longdouble)+1j*w
    raw = source.astype(np.clongdouble).sum(axis=-1)
    r = np.eye(n+2*h, n)-z*x
    r[:, :, :-1] += x[:, :, 1:]*links
    r[:, :, 1:] += x[:, :, :-1]*links
    _contact(r, x, n, h, ends)
    r += ((x@t)@raw)@t.T

    # Мажоранты путей округления, без вычитаний. Вещественные и мнимые
    # части учтены суммой модулей. Для обычной части достаточно 32u,
    # для трёх плотных произведений и свёрток достаточно β.
    a = _size(x)
    b = np.eye(n+2*h, n)+(abs(mu)+abs(diagonal)+abs(u)+omega[:, None, None])*a
    b[:, :, :-1] += a[:, :, 1:]*abs(links)
    b[:, :, 1:] += a[:, :, :-1]*abs(links)
    _contact(b, a, n, h, np.abs(ends))
    f = ((a@abs(q))@_size(source).sum(axis=-1))@abs(q).T
    eps = np.finfo(np.longdouble).eps/2
    beta = 4*(n+m+channels+h+20)*eps
    err = 32*eps*b+beta*f
    approx = (x*r).sum(axis=-1)
    norm = ((_size(r)+err)**2).sum(axis=-1)
    fuzz = (a*(err+beta*_size(r))).sum(axis=-1)
    for v, y in ((approx, x), (norm, a), (fuzz, a)):
        for side, i in enumerate((0, -1)):
            amp = y[:, :n, i]
            v[:, :n] += amp*amp*v[:, n+side*h:n+(side+1)*h].sum(axis=-1)[:, None]
    centre = x[:, :n].diagonal(axis1=1, axis2=2)
    diff = (centre-obs+approx[:, :n])*omega[:, None]
    margin = norm[:, :n]/gap[:, None]+omega[:, None]*(fuzz[:, :n]+8*eps*(_size(centre)+_size(obs)))
    # Положительные операции в binary64. Запас покрывает их округление и
    # переход в binary64, абсолютное слагаемое покрывает потерю порядка.
    upper = 1.01*(margin+np.stack([abs(diff.real), abs(diff.imag)]))+1e-150
    return np.asarray(upper, dtype=float)
