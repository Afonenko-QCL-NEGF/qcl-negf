"""Обратные переходы у второго конца токовой вершины БДД."""
from __future__ import annotations

import numpy as np

from .equilibrium import _require
from .equilibrium_bdd_direct import _accumulate, _adjoint, _cauchy, _lift, _symbols
from .equilibrium_matsubara_sources import _sites


def _transform(source, frame, vertices, pad, modes):
    """Маска действует на вход. На выходе сохраняются и внешние энергии.

    Полный сдвиг Kn равен Even+Odd/2, полный Kp равен Even−Odd/2.
    При добавлении с каждой стороны pad нулей циклический поворот
    ни при одном сдвиге не возвращает ненулевой источник в окно.
    """
    shifts, rough, alloy = vertices
    nk, n, r, _ = source.shape
    m = n+2*pad
    _require(n >= 2*pad > 0 and max(d for d, _, _ in shifts) == pad, "BDD vertex band")
    phase = _symbols(shifts, m)
    centre = slice(pad, pad+n)
    outside = np.r_[0:pad, n+pad:m]
    result = {}
    for key in modes:
        length = n if key in ("electron", "hole") else 2*pad if key in ("ML", "MP") else m
        out = result[key] = np.zeros((nk, length, r, r), complex)
        if key in ("even", "electron", "hole"):
            dest = out[:, centre] if key == "even" else out
            for start in range(0, n, 32):
                sl = slice(start, start+32)
                for site in (rough, alloy):
                    dest[:, sl] += _sites(source[:, sl], *site)
    # Отдельная координатная строка. Две ориентации матриц сохраняются
    # и для неэрмитова результата. Внешние ML и MP нужны только на поясах.
    block = min(8, max(1, 2**25//(16*m*nk*nk)))
    for i, row in enumerate(frame):
        g = _lift(source, row, frame)
        wave = np.fft.fft(np.pad(g, ((0, 0), (0, 0), (pad, pad))))
        spatial = np.stack([k[:, :, i].transpose(2, 0, 1) for _, _, k in shifts], axis=-1)
        total = {key: np.empty((len(frame), nk, a.shape[1]), complex) for key, a in result.items()}
        for start in range(0, len(frame), block):
            sl = slice(start, start+block)
            kernel = (spatial[sl] @ phase.view(float)).view(complex)
            for key, dest in total.items():
                if key == "even":
                    multiplier, keep = kernel.real, slice(None)
                elif key == "odd":
                    multiplier, keep = 2j*kernel.imag, slice(None)
                elif key in ("electron", "hole"):
                    multiplier, keep = kernel.conj() if key == "hole" else kernel, centre
                else:
                    multiplier, keep = kernel.conj() if key == "ML" else kernel, outside
                x = np.einsum("xijk,xjk->xik", multiplier, wave[sl])
                dest[sl] = np.fft.ifft(x)[:, :, keep]
        for key, dest in result.items():
            _accumulate(dest, total[key], row, frame)
    return tuple(result[key] for key in modes)


def _outer(rule, g, l, y, f, fy):
    """Коэффициент снятой внешней ширины. Оба берега до взятия Re.

    Суммируем j по всему внутреннему окну. Индекс приёмника i
    нужен лишь там, откуда сдвиг достигает внешнего партнёра.
    """
    n, pad = rule["length"], rule["pad"]
    skin = np.r_[0:pad, n-pad:n]
    lag = np.arange(n)[:, None]-skin
    c = _cauchy(lag, 0.)
    cy = _cauchy(lag, rule["y"])
    out = np.zeros_like(g)
    for k in range(len(g)):
        # Коэффициенты линейной дисперсии транспонируются без сопряжения.
        a = (c*f[:, None]).T @ g[k].reshape(n, -1)
        a -= (cy*fy[:, None]).T @ y[k].reshape(n, -1)
        shape = (2*pad, *l.shape[-2:])
        a = a.reshape(shape)
        d = (c.real.T @ l[k].reshape(n, -1)).reshape(shape)
        out[k, skin] = d-1j*(a-_adjoint(a))
    return out


def _routed(frame, vertices, rule, weights, green, *, energy=None):
    """Энергия первого конца умножает входные строки до передачи второму."""
    pad = rule["pad"]
    centre = slice(pad, -pad)
    g, l, y = (green[key][:, centre] for key in ("G", "L", "Y"))
    f, fy = (line[2][centre] for line in weights[:2])
    if energy is not None:
        e, ey = energy
        g, l, y = e*g, e*l, ey*y

    def both(source):
        return _transform(source, frame, vertices, pad, ("even", "odd"))

    e0, o0 = both(f[:, None, None]*g+.5j*l)
    ey, oy = both(fy[:, None, None]*y)
    hp, = _transform(.5*(g+_adjoint(g)), frame, vertices, pad, ("hole",))
    edge = _outer(rule, g, l, y, f, fy)
    ml, mp = _transform(edge, frame, vertices, pad, ("ML", "MP"))
    result = dict(E0=e0, O0=o0, Ey=ey, Oy=oy, Hp=hp, ML=ml, MP=mp)
    if energy is not None:
        # У второго конца E относится к партнёру до сдвига. Его нельзя
        # вынести за сумму по LO и LA, даже для следа столкновения.
        del g, y, edge
        result["KnL"], = _transform(l, frame, vertices, pad, ("electron",))
        result["KpP"], = _transform(e*green["P"][:, centre], frame, vertices, pad, ("hole",))
    return result
