"""Равновесие каждого канала на действительной оси до сложения источников."""
from __future__ import annotations

import numpy as np

from .equilibrium import _CHANNELS, _require
from .equilibrium_bdd_history import zero_audit_passed
from .equilibrium_matsubara_sources import _sites

_TINY = np.finfo(float).tiny


def _norm(a):
    return np.linalg.norm(a, axis=(-2, -1))


def _relative(a, b):
    return float(np.max(_norm(a-b)/np.maximum(np.maximum(_norm(a), _norm(b)), _TINY)))


def _jump(a):
    # Только при V=0. Взаимность проверяется отдельно на том же блоке.
    return -(a+a.swapaxes(-1, -2)).imag


def _minimum(a):
    eig = np.linalg.eigvalsh(a)
    return float(np.min(eig[..., 0]/np.maximum(np.max(abs(eig), axis=-1), _TINY)))


def _metrics(n, p, width, f, fb):
    kms = np.max(_norm(fb*n-f*p)/np.maximum(_norm(n)+_norm(p), _TINY))
    return (float(kms), _relative(n, f*width), _relative(p, fb*width), _relative(n+p, width),
            min(map(_minimum, (n, p, width))))


def _shift(data, channel, d, t, f, offset, count, pad):
    if d == 0:
        return data[:, :, pad:pad+count]
    if channel:
        plus, minus = .5*(1+channel*t), .5*(1-channel*t)
    else:
        # Ширина берётся из скачка R. Регулярная часть в нуле вещественна.
        plus = .5+t*(f[offset+d:offset+d+count]-.5)
        minus = .5-t*(f[offset-d:offset-d+count]-.5)
    return (plus*data[:, :, pad+d:pad+d+count]+minus*data[:, :, pad-d:pad-d+count])


def _channels(frame, vertices, g, rate, f, start, count, pad):
    """Два точных сдвига, обе физические координаты, затем обратная проекция."""
    shifts, rough, alloy = vertices
    nk, _, rank, _ = g.shape
    nz = len(frame)
    centre = slice(start+pad, start+pad+count)
    parts = {k: np.zeros((nk, count, rank, rank), g.dtype) for k in _CHANNELS[:3]}
    groups = (shifts[1:2], shifts[2:], shifts[:1])
    # До 32 МиБ на копии сдвинутых данных плюс одна строка при очень больших рангах.
    rows = min(8, max(1, 2**25//(nz*len(shifts)*nk*count*g.itemsize)))
    for i in range(0, nz, rows):
        xy = slice(i, i+rows)
        basis = frame[xy]
        m = len(basis)*nz
        lifted = basis @ g[:, start:start+count+2*pad] @ frame.T
        data = np.ascontiguousarray(lifted.transpose(2, 3, 0, 1)).reshape(m, nk, -1)
        for key, group in zip(_CHANNELS[:3], groups, strict=True):
            if not group:
                continue
            work = np.empty((m, len(group), nk, count), g.dtype)
            kernel = np.empty((m, nk, len(group), nk))
            for j, (d, t, k) in enumerate(group):
                kernel[:, :, j] = k[:, :, xy].transpose(2, 3, 0, 1).reshape(m, nk, nk)
                work[:, j] = _shift(data, rate, d, t, f, start+pad, count, pad)
            # У вещественных ядер две действительные колонки для комплексного элемента.
            packed = work.reshape(m, -1, count).view(float)
            y = (kernel.reshape(m, nk, -1) @ packed).view(g.dtype)
            block = y.reshape(len(basis), nz, nk, count).transpose(2, 3, 0, 1)
            parts[key] += basis.T @ (block @ frame)
            del work, packed
    for name, site in (("IFR", rough), ("alloy", alloy)):
        parts[name] = _sites(g[:, centre], *site)
    for k, x in parts.items():
        parts[k] = np.broadcast_to(.5*(x+x.swapaxes(-1, -2).conj()), (nk, count, rank, rank))
    return parts


def zero_audit(frame, vertices, pad, f, fb, sigma, green, fresh, *, spectrum=None):
    """Оси k, E, строка, столбец. f и обе кинетики включают полосы LO."""
    n = len(f)-2*pad
    shifts = vertices[0]
    _require(n > 0 and len(shifts) >= 2 and shifts[0][0] == 0 and shifts[1][0] == pad
             and all(0 <= d <= pad for d, _, _ in shifts), "BDD KMS shifts")
    label = ("channel_kms", "channel_fA", "channel_fbA", "channel_identity", "channel_minimum_psd")
    metrics = np.zeros((5, len(_CHANNELS)))
    metrics[-1] = 1.
    reciprocity = fa = fba = split = 0.
    minimum = 1.
    # Не переносим шум Im G с внешних полос в области без инжекции.
    if spectrum is None:
        a = np.zeros(green["G"].shape)
        a[:, pad:-pad] = _jump(green["G"][:, pad:-pad])
    else:
        a, minimum = spectrum
    for start in range(0, n, 48):
        count = min(n-start, 48)
        sl = slice(start, start+count)
        centre = slice(start+pad, start+pad+count)
        u, v = f[centre, None, None], fb[centre, None, None]
        g, s = green["G"][:, centre], sigma[:, sl]
        reciprocity = max(reciprocity, _relative(g, g.swapaxes(-1, -2)),
                          _relative(s, s.swapaxes(-1, -2)))
        fa = max(fa, _relative(green["L"][:, centre], u*a[:, centre]))
        fba = max(fba, _relative(green["P"][:, centre], v*a[:, centre]))
        minimum = min(minimum, _minimum(a[:, centre]))
        if spectrum is None:
            minimum = min(minimum, _minimum(_jump(s)))
        # Оптическая матрица эрмитова. Для ширин нужна её вещественная
        # симметричная часть. Взаимность проверяется до этого отдельно.
        electron, hole, width = (_channels(frame, vertices, x, rate, f, start, count, pad)
                                 for x, rate in ((green["L"], 1), (green["P"], -1), (a.real, 0)))
        for j, name in enumerate(_CHANNELS):
            values = _metrics(electron[name], hole[name], width[name], u, v)
            metrics[:-1, j] = np.maximum(metrics[:-1, j], values[:-1])
            metrics[-1, j] = min(metrics[-1, j], values[-1])
        for key, parts in (("n", electron), ("p", hole)):
            split = max(split, _relative(sum(parts.values()), fresh[key][:, sl]))
    result = dict(zip(label, metrics.tolist(), strict=True), reciprocity=reciprocity,
                  split_error=split, fA=fa, fbA=fba, minimum_psd=minimum)
    result["passed"] = zero_audit_passed(result)
    return result
