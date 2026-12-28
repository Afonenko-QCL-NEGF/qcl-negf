"""Независимый отклик цепи для фазовых диагональных инжекций."""
from __future__ import annotations

import numpy as np

from .modular_green import _geometry
from .modular_phase_continuous import Cauchy, _basis, _pair_origins, coefficients, degree_of


def _constant_sigma(y, pad, offset):
    """Точное преобразование прямоугольников, ширина панели за единицу."""
    n = len(y)
    grid = np.arange(-pad, n+pad)
    lags = np.arange(1-n-pad, n+pad)
    size = 1 << (len(lags)-1).bit_length()
    kernel = np.zeros(size)
    z = lags+offset
    kernel[lags] = np.log(np.abs((z+.5)/(z-.5)))/(2*np.pi)
    transformed = np.fft.rfft(kernel)[:, None]*np.fft.rfft(y, n=size, axis=0)
    sigma = np.fft.irfft(transformed, n=size, axis=0)[grid].astype(complex)
    sigma[pad:pad+n] -= .5j*y
    return sigma


def _pair_at(n, p, c, offset, *, limited_filling=None):
    if limited_filling is not None and not 0 <= limited_filling <= 1:
        raise ValueError("invalid bounded occupation")
    # Интерполируем каждую инжекцию. Обе доли считаем делением. Когда
    # ограничители двух полиномов расходятся, для всего сегмента берём
    # линейное заполнение в коэффициентах заданной Γ.
    d = c.d
    a, b = coefficients(n, d), coefficients(p, d)
    total = a+b
    mismatch = (np.abs(total-c.c) > 256*np.spacing(1.)*np.maximum(total, c.c)).any(axis=1)
    t = np.linspace(0., 1., d+1)[:, None]
    u = offset if offset >= 0 else 1+offset
    w = _basis(u, d)
    out = []
    for index, (line, rate) in enumerate(((n, a), (p, b))):
        s = np.divide(line, n+p, out=np.full_like(n, .5), where=(n+p) > 0)
        f = (1-t)*s[:-1, None]+t*s[1:, None]
        if limited_filling is not None:
            # Строго внутри спорного сегмента. Значения n,p на обоих
            # концах и дисперсия не меняются при любом выборе заполнения.
            f[:, 1:-1] = limited_filling if index == 0 else 1-limited_filling
        fraction = np.divide(rate, total, out=np.zeros_like(rate), where=total > 0)
        rate = np.where(mismatch[:, None], f, fraction)
        if np.min(rate) < 0 or np.max(rate) > 1:
            raise ValueError("unphysical subinterval filling")
        inside = np.einsum("a,eaz->ez", w, c.c*rate)
        out.append(np.vstack((inside, line[-1])) if offset >= 0 else np.vstack((line[0], inside)))
    return *out, int(mismatch.sum())


def _pair_at_blocked(n, p, c, offset, *, limited_filling=None, block=2048):
    """Те же сегменты Γ и две инжекции. Соседи блока участвуют только в шаблоне."""
    if limited_filling is not None and not 0 <= limited_filling <= 1:
        raise ValueError("invalid bounded occupation")
    d = c.d
    if type(block) is not int or block < 1:
        raise ValueError("invalid segment count")
    w = _basis(offset if offset >= 0 else 1+offset, d)
    t = np.linspace(0., 1., d+1)[:, None]
    left = int(offset < 0)
    count = 0
    out = (np.empty_like(n), np.empty_like(p))
    for j, line in enumerate((n, p)):
        out[j][0 if left else -1] = line[0 if left else -1]
    for first in range(0, len(n)-1, block):
        last = min(len(n)-1, first+block)
        lo, hi = max(0, first-d//2), min(len(n), last+1+d//2)
        # У внешнего края участка должно хватать точек для степени d.
        lo = min(lo, len(n)-d-1)
        hi = max(hi, d+1)
        a, b = (coefficients(x[lo:hi], d)[first-lo:last-lo] for x in (n, p))
        total = a+b
        width = c.c[first:last]
        mismatch = (np.abs(total-width) > 256*np.spacing(1.)*np.maximum(total, width)).any(axis=1)
        limited = int(mismatch.sum())
        count += limited
        for j, pair in enumerate(((n, a), (p, b))):
            line, rate = pair
            fraction = np.divide(rate, total, out=np.zeros_like(rate), where=total > 0)
            if limited:
                den = n[first:last+1]+p[first:last+1]
                s = np.divide(line[first:last+1], den, out=np.full_like(den, .5), where=den > 0)
                f = (1-t)*s[:-1, None]+t*s[1:, None]
                if limited_filling is not None:
                    f[:, 1:-1] = limited_filling if j == 0 else 1-limited_filling
                fraction = np.where(mismatch[:, None], f, fraction)
            if np.min(fraction) < 0 or np.max(fraction) > 1:
                raise ValueError("unphysical subinterval filling")
            out[j][first+left:last+left] = np.einsum("a,eaz->ez", w, width*fraction)
    return *out, count


def _chain(bare, n, p, bonds, *, left=None):
    """Все диагонали и физические потоки для пакета скалярных цепей.

    Первая ось — подряд все координаты всех периодов. Используем
    поверхностные функции Грина, независимо от нормировки Solver.
    """
    if (bare.shape != n.shape or n.shape != p.shape or len(bonds)+1 != len(n)
            or n.min() < 0 or p.min() < 0):
        raise ValueError("invalid scalar chain")
    g, l, h = np.empty_like(bare), np.empty_like(n), np.empty_like(p)
    g[0] = 1/bare[0]
    l[0] = abs(g[0])**2*n[0]
    h[0] = abs(g[0])**2*p[0]
    for j, t2 in enumerate(bonds**2, 1):
        g[j] = 1/(bare[j]-t2*g[j-1])
        q = abs(g[j])**2
        l[j] = q*(n[j]+t2*l[j-1])
        h[j] = q*(p[j]+t2*h[j-1])
    if left is not None:
        np.copyto(left, g)
    # Вернуть вклад остальных узлов через соседнюю полную диагональ.
    # L[j,j+1] = t (l[j] conj(G[j+1]) + g[j] L[j+1]).
    current = np.empty_like(l[:-1])
    for j in range(len(bonds)-1, -1, -1):
        t2 = bonds[j]**2
        current[j] = 2*t2*(g[j].imag*l[j+1]-l[j]*g[j+1].imag)
        r = 1+2*t2*(g[j]*g[j+1]).real
        s = t2*abs(g[j])**2
        l[j] = r*l[j]+s*l[j+1]
        h[j] = r*h[j]+s*h[j+1]
        g[j] *= 1+t2*g[j]*g[j+1]
    if not all(np.isfinite(u).all() for u in (g, l, h, current)):
        raise ValueError("singular surface response")
    return g, l, h, current


def _retarded(bare, bonds):
    """Только диагонали запаздывающего отклика на комплексном контуре."""
    g = np.empty_like(bare)
    g[0] = 1/bare[0]
    for j, t2 in enumerate(bonds**2, 1):
        g[j] = 1/(bare[j]-t2*g[j-1])
    for j in range(len(bonds)-1, -1, -1):
        g[j] *= 1+bonds[j]**2*g[j]*g[j+1]
    if not np.isfinite(g).all():
        raise ValueError("singular retarded response")
    return g


def _lanes(energies, sigma, n, p, shift, h, geometry, *, spectral_sum=None, green_only=False):
    """Группы физических цепей с одинаковыми торцами. Сдвиг дан в узлах."""
    diag, links, ends = geometry
    hop, wall_l, wall_r = ends
    size, nk, nz = n.shape
    pad = h*abs(shift)
    if not (size > abs(shift) and h > 0 and n.shape == p.shape
            and sigma.shape == (size+2*pad, nk, nz) and len(energies) == len(sigma)):
        raise ValueError("inconsistent chain padding")
    stride = abs(shift) or size
    g = np.empty_like(n, dtype=complex)
    if green_only and spectral_sum is not None:
        raise ValueError("diagonal response cannot fill a matrix")
    if not green_only:
        l, r = np.empty_like(n), np.empty_like(p)
        faces = np.empty((size, nk, nz+1))
    count = 1+(size-1-np.arange(stride))//stride
    for length in np.unique(count):
        lanes = np.flatnonzero(count == length)
        periods = length+2*h
        bonds = np.tile(np.r_[links, hop], periods)[:-1]
        # Ограничиваем число одновременно рассматриваемых координат.
        batch = max(1, 2**20//(nz*periods*nk))
        for start in range(0, len(lanes), batch):
            base = lanes[start:start+batch]
            if shift < 0:
                base = base+(length-1)*stride
            ids = base[None, :]+shift*(np.arange(-h, length+h)[:, None])
            dest = ids[h:-h]
            ix = ids+pad
            d = energies[ix, None, None]-diag.T-sigma[ix]
            d[0, :, :, 0] -= wall_l
            d[-1, :, :, -1] -= wall_r

            def flatten(a):
                return a.transpose(0, 3, 1, 2).reshape(periods*nz, -1)

            def source(a):
                # В нуле одна энергия принадлежит каждому периоду.
                # В поле внешние периоды класса за пределами окна.
                if shift == 0:
                    return flatten(a[ids])
                return flatten(np.pad(a[dest], ((h, h), (0, 0), (0, 0), (0, 0))))

            def view(a):
                return a.reshape(periods, nz, len(base), nk)[h:-h].transpose(0, 2, 3, 1)

            if green_only:
                g[dest] = view(_retarded(flatten(d), bonds))
                continue
            prefix = None if spectral_sum is None else np.empty((periods*nz, len(base)*nk), complex)
            full, left, right, current = _chain(flatten(d), source(n), source(p), bonds, left=prefix)
            g[dest], l[dest], r[dest] = view(full), view(left), view(right)
            if prefix is not None:
                # Для i<j имеем G_ij = g^L_i t_i G_{i+1,j}. В БДД
                # матрица G симметрична, A_ij = -2 Im G_ij. Все
                # координаты центрального блока относятся к одной цепи.
                diag_g, surface = view(full), view(prefix)
                for j in range(nz):
                    column = diag_g[..., j].copy()
                    spectral_sum[j, j] -= 2*column.imag.sum(axis=(0, 1))
                    for i in range(j-1, -1, -1):
                        column *= links[i]*surface[..., i]
                        value = 2*column.imag.sum(axis=(0, 1))
                        spectral_sum[i, j] -= value
                        spectral_sum[j, i] -= value
            row = (np.arange(h, length+h)*nz)[:, None]+np.arange(-1, nz)[None, :]
            j = current[row].reshape(length, nz+1, len(base), nk)
            faces[dest] = j.transpose(0, 2, 3, 1)
    return g if green_only else (g, l, r, faces)


def phase_response(t, values, rule, offset=0., *, mass=False, limited_filling=None, blocked_pair=False, reuse_pairs=False):
    """Пересчитать n,p,Σ,Gᵢᵢ,Lᵢᵢ,Pᵢᵢ и все грани на сдвинутых узлах.

    Смещение в долях равномерного шага фаз. В поле отсутствует подстановка
    Ферми. Для нулевого смещения всегда читаются обе исходные инжекции.
    При расхождении ограничителей n и p параметр limited_filling позволяет
    исследовать крайние доли электронов в промежуточных коэффициентах Γ
    при неизменных концах сегмента. По умолчанию доли меняются линейно.
    """
    a, op = t["axes"], t["operator"]
    x, w, _ = rule
    ne, nz, nk, na = a["ne"], a["nz"], a["nk"], len(x)
    degree = degree_of(op["rule"], x, w, ne)
    if not (abs(offset) < .5 and op["dispersion"] == "causal" and op["tails"] == 0
            and op["backend"] == "band" and t["model"]["covariance"] == "D"
            and not t["configuration"]["eta_meV"] and op["periods"] % 2 == 1
            and np.max(np.abs(x-((np.arange(na)+.5)/na-.5))) <= 4*np.spacing(1.)
            and np.max(np.abs(w-1/na)) <= 4*np.spacing(1.)/na):
        raise ValueError("requires uniform causal phase inputs")
    if limited_filling is not None and (not degree or not t["shift"] or not 0 <= limited_filling <= 1):
        raise ValueError("requires positive degree, field and bounded occupation")
    h = op["periods"]//2
    shift = t["shift"]*na
    pad, size = h*abs(shift), ne*na
    dy = a["step"]/na
    energy = a["en"][0]-.5*a["step"]+dy*(np.arange(-pad, size+pad)+.5+offset)
    e = energy[pad:pad+size]
    sigma = np.empty((len(energy), nk, nz), complex)
    n, p = (values["used_"+s].transpose(1, 3, 2, 0).reshape(size, nk, nz).copy() for s in ("n", "p"))
    if n.min() < 0 or p.min() < 0 or not np.isfinite(n+p).all():
        raise ValueError("invalid injection")
    if type(reuse_pairs) is not bool:
        raise ValueError("invalid ring pair reuse flag")
    # Только тождественные источники на всём окне. Геометрия и обращение
    # остаются своими для каждого кольца, как и счётчик ограничений.
    origins = _pair_origins(values["used_n"], values["used_p"]) if reuse_pairs else range(nk)
    limited = 0
    counts = [0]*nk
    for k, j in enumerate(origins):
        if j != k:
            sigma[:, k] = sigma[:, j]
            n[:, k], p[:, k] = n[:, j], p[:, j]
            limited += counts[j]
            continue
        width = n[:, k]+p[:, k]
        if degree:
            c = Cauchy(width, degree, pad)
            sigma[:, k] = c.evaluate(offset)
            if offset and shift:
                interpolate = _pair_at_blocked if blocked_pair else _pair_at
                n[:, k], p[:, k], count = interpolate(
                    n[:, k], p[:, k], c, offset, limited_filling=limited_filling)
                counts[k] = count
                limited += count
            del c
        else:
            sigma[:, k] = _constant_sigma(width, pad, offset)
    if offset and not shift:
        x = (e-t["mu"])/a["kT"]
        width = -2*sigma[pad:pad+size].imag
        n = width*np.exp(-np.logaddexp(x, 0.))[:, None, None]
        p = width*np.exp(-np.logaddexp(-x, 0.))[:, None, None]
    spectrum = np.zeros((nz, nz, nk)) if mass else None
    g, l, r, current = _lanes(energy, sigma, n, p, shift, h, _geometry(t, values), spectral_sum=spectrum)

    def restore(u):
        return u.reshape(ne, na, nk, -1).transpose(3, 0, 2, 1)

    result = dict(used_n=restore(n), used_p=restore(p), sigma=restore(sigma[pad:pad+size]),
                  G=restore(g), L=restore(l), P=restore(r), face_current=restore(current),
                  limited=limited, energy=e.reshape(ne, na))
    if mass:
        result["mass"] = spectrum*(dy/(2*np.pi))
    return result
