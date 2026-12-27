"""Независимый сдвинутый шаг БДД с диагональными инжекциями. Оси (E,k,z)."""
import numpy as np

from .equilibrium import _require
from .equilibrium_bdd_causal_direct import _defect
from .equilibrium_bdd_chain import _fermi
from .modular_green import _geometry


def plan(t, kernels, max_bytes, max_work):
    a, op = t["axes"], t["operator"]
    nz, ne, nk, shift = a["nz"], a["ne"], a["nk"], t["shift"]
    periods = op["periods"]
    _require(nz >= 3 and ne >= 2 and nk >= 1 and type(shift) is int and abs(shift) < ne
             and t["voltage"] == shift*a["step"] and a["step"] > 0 and a["kT"] > 0
             and len(a["wk"]) == nk and np.all(np.asarray(a["wk"]) > 0), "modular offset grid")
    _require(type(periods) is int and periods >= 3 and periods % 2 == 1
             and periods == t["configuration"]["bdd_periods"] and op["tails"] == 0
             and op["quadrature"] == "centres" and op["dispersion"] in ("causal", "truncated"),
             "modular offset chain geometry")
    pad = (periods//2)*abs(shift) if op["dispersion"] == "causal" else 0
    _require("plan" not in t or t["plan"]["pad"] == pad, "modular offset pad")
    fft = 1 << (2*(ne+pad)-2).bit_length()
    # Рабочие массивы без отображённых входных файлов. На каждую фазу
    # нужны лишь диагонали, поверхности и одна порция полных блоков.
    fixed = 384*nz*ne*nk+48*fft*nz*nk+512*ne*nk
    unit = 16*(18*nz**2+32*nz+64)
    batch = min(512, ne*nk, (max_bytes-fixed)//unit)
    shifts = sum(len(k.shifts) for k in kernels.values())
    span = ne+(periods-1)*(abs(shift) or ne)
    work = 2*nk*nz*(3*ne*nz**2+span*2+2*fft*fft.bit_length()+4*shifts*nk*ne)
    _require(batch >= 1 and work <= max_work, "modular offset memory or work budget")
    return dict(pad=pad, fft=fft, batch=batch, estimated_bytes=fixed+unit*batch, estimated_work=work)


def diagonals(files, side):
    """Допустим только точно диагональный источник. Молча отсекать элементы нельзя."""
    out = []
    for key in ("n", "p"):
        x = files[side+"_"+key]
        d = x.diagonal(axis1=0, axis2=1)
        _require(np.count_nonzero(x) == np.count_nonzero(d) and not d.imag.any(),
                 "modular offset non-diagonal or complex "+side+"_"+key)
        out.append(d.real)
    return np.stack(out)


def carry(x, offset):
    """Перенос вдоль первой оси с нулевым соседом за сеткой."""
    f = abs(offset)
    y = (1-f)*x
    if offset > 0:
        y[:-1] += f*x[1:]
    else:
        y[1:] += f*x[:-1]
    return y


def move(pair, offset, occupation):
    x = carry(pair.swapaxes(0, 1), offset).swapaxes(0, 1)
    if occupation is not None:
        x = occupation[:, :, None, None]*x.sum(axis=0)
    return x


def thermal(t, en):
    if t["shift"]:
        return None
    x = (en-t["mu"])/t["axes"]["kT"]
    return np.stack((_fermi(x), _fermi(-x)))


def _dispersion(width, pad, fft):
    """Нечётное ядро Коши для целой ячейки. За окном сохраняется только дисперсия."""
    ne = len(width)
    lag = np.arange(1, ne+pad)
    kernel = np.zeros(fft)
    kernel[lag] = np.arctanh(.5/lag)/np.pi
    kernel[-lag] = -kernel[lag]
    freq = np.fft.rfft(width, n=fft, axis=0)
    freq *= np.fft.rfft(kernel)[:, None, None]
    real = np.fft.irfft(freq, n=fft, axis=0)[np.arange(-pad, ne+pad)]
    sigma = real.astype(complex)
    sigma[pad:pad+ne].imag = -.5*width
    return sigma


def _ends(t, en, pair, geometry, sigma, pad):
    """Входящие поверхности слева и справа на каждой измеряемой энергии.

    Храним g=u/v и кинетики s/|v|². Общая нормировка позволяет пройти
    через полюс отдельной полуцепи без искусственного уширения.
    """
    diagonal, links, (hop, wall_l, wall_r) = geometry
    ne, nk, nz = pair.shape[1:]
    h, shift = t["operator"]["periods"]//2, t["shift"]
    stride = abs(shift) or ne
    endpoints = np.empty((2, ne, nk, 4), complex)
    center = np.empty((ne, nk, nz), complex)
    # Классы одной длины и все кольца проходят рекурсию одновременно.
    lanes = np.arange(stride)
    counts = 1+(ne-1-lanes)//stride
    for count in np.unique(counts):
        first = lanes[counts == count]+((count-1)*stride if shift < 0 else 0)
        origin = first+(count//2)*shift
        energy = en[origin, None, None]
        for side in (0, 1):
            u = np.zeros((len(first), nk), complex)
            v, s = np.ones_like(u), np.zeros((2, len(first), nk))
            order = range(-h, count) if not side else range(count+h-1, -1, -1)
            sites = range(nz) if not side else range(nz-1, -1, -1)
            bonds = np.r_[hop, links] if not side else np.r_[links, hop]
            for j in order:
                e = first+j*shift
                if 0 <= j < count:
                    endpoints[side, e, :, 0] = u
                    endpoints[side, e, :, 1] = v
                    endpoints[side, e, :, 2:] = np.moveaxis(s, 0, -1)
                bare = diagonal.T-(j-count//2)*t["voltage"]
                if j == -h:
                    bare[:, 0] += wall_l
                if j == count+h-1:
                    bare[:, -1] += wall_r
                b = (energy-bare).astype(complex)
                inside = not shift or 0 <= j < count
                if inside or pad:
                    b -= sigma[e+pad]
                if not side and 0 <= j < count:
                    center[e] = b
                if j == (0 if side else count-1):
                    break
                source = pair[:, e] if inside else None
                for i in sites:
                    hop2 = bonds[i]**2
                    new = b[:, :, i]*v-hop2*u
                    norm = np.maximum(abs(v), abs(new))
                    s *= hop2
                    if inside:
                        s += source[:, :, :, i]*abs(v)**2
                    s /= norm
                    s /= norm
                    u, v = v/norm, new/norm
    _require(np.isfinite(endpoints).all() and np.isfinite(center).all(), "modular offset surfaces")
    return center, endpoints


def _blocks(diag, contact, pair, links, hop):
    """Разрешаем только один период. Соседи входят через два скалярных шва."""
    nz = len(links)+1
    idx = np.arange(nz)
    b = np.broadcast_to(-np.diag(links, 1)-np.diag(links, -1), (*diag.shape, nz)).astype(complex)
    b[:, idx, idx] = diag
    source = pair.copy()
    for i, endpoint in zip((0, -1), contact, strict=True):
        u, v = endpoint[:, 0], endpoint[:, 1]
        b[:, i] *= v[:, None]
        b[:, i, i] -= hop**2*u
        source[:, :, i] *= abs(v)**2
        source[:, :, i] += hop**2*endpoint[:, 2:].real.T
    inverse = np.linalg.solve(b, np.broadcast_to(np.eye(nz), b.shape))
    corr = (inverse[None]*source[:, :, None, :])@inverse.conj().swapaxes(1, 2)
    corr = .5*(corr+corr.conj().swapaxes(2, 3))
    G = inverse
    for i, endpoint in zip((0, -1), contact, strict=True):
        G[:, :, i] *= endpoint[:, 1, None]
    L, P = corr
    face = np.empty((len(diag), nz+1))
    face[:, 1:-1] = 2*(links*L.diagonal(offset=1, axis1=1, axis2=2).imag)
    for i, sign, endpoint in zip((0, -1), (-1, 1), contact, strict=True):
        u, v, filled = endpoint[:, 0], endpoint[:, 1], endpoint[:, 2].real
        # На полюсе невозмущённой внешней полуцепи обе кинетики
        # и мнимая часть равны нулю. Сквозного потока там нет.
        numerator = G[:, i, i].imag*filled+L[:, i, i].real*(u.conj()*v).imag
        denominator = abs(v)**2
        _require(np.all((denominator > 0) | ((filled == 0) & (u.imag == 0))), "modular offset singular seam")
        face[:, i] = sign*2*hop**2*np.divide(numerator, denominator, where=denominator > 0,
                                            out=np.zeros_like(numerator))
    return G, L, P, face


def response(t, files, en, pair, occupation, budget):
    geometry = _geometry(t, files)
    _, links, (hop, _, _) = geometry
    ne, nk, nz = pair.shape[1:]
    sigma = _dispersion(pair.sum(axis=0), budget["pad"], budget["fft"])
    center, contact = _ends(t, en, pair, geometry, sigma, budget["pad"])
    pop = np.empty((2, ne*nk, nz))
    currents = np.empty((ne*nk, nz+1))
    jump = kms = 0.
    for start in range(0, ne*nk, budget["batch"]):
        sl = slice(start, min(start+budget["batch"], ne*nk))
        G, L, P, currents[sl] = _blocks(center.reshape(-1, nz)[sl], contact.reshape(2, -1, 4)[:, sl],
                                       pair.reshape(2, -1, nz)[:, sl], links, hop)
        for i, x in enumerate((L, P)):
            pop[i, sl] = x.diagonal(axis1=1, axis2=2).real
        spectral = 1j*(G-G.conj().swapaxes(1, 2))
        if occupation is not None:
            f, fb = occupation[:, np.arange(sl.start, sl.stop)//nk]
            k, j = _defect(L, P, f, fb, spectral)
            kms, jump = max(kms, k), max(jump, j)
        else:
            den = np.maximum(1., np.linalg.norm(spectral, axis=(1, 2)))
            jump = max(jump, float(np.max(np.linalg.norm(L+P-spectral, axis=(1, 2))/den)))
    _require(np.isfinite(pop).all() and np.isfinite(currents).all(), "modular offset nonfinite response")
    return pop.reshape(2, ne, nk, nz), currents.reshape(ne, nk, nz+1), jump, kms


def scatter(t, kernels, pop):
    """Свернуть диагонали двух кинетик с фактическими передачами, включая упругую."""
    wk = t["axes"]["wk"]
    result = np.zeros_like(pop)
    for kernel in kernels.values():
        for ko in range(len(wk)):
            for ki, weight in enumerate(wk):
                pair = kernel.pair(ki, ko)
                for r, m in enumerate(kernel.shifts):
                    c = kernel.covariance[:, 0, r, pair]
                    if not c.any():
                        continue
                    if not m:
                        result[:, :, ko] += weight*c*pop[:, :, ki]
                    else:
                        a = weight*np.array([kernel.emission[r], kernel.absorption[r]])[:, None, None]*c
                        result[:, :-m, ko] += a*pop[:, m:, ki]
                        result[:, m:, ko] += a[::-1]*pop[:, :-m, ki]
    return result
