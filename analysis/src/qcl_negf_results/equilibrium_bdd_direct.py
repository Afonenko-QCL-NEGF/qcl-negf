"""Подстановка всех пяти каналов на обеих линиях поля БДД.

Функции Грина приходят с запасом в один фонон LO с каждой стороны.
На вещественной линии полный G, две положительные кинетики L, P.
На верхней линии полная комплексная Y. Нулевые G0, Y0 принадлежат
тому же тепловому решению, что и частоты Мацубары.
"""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _CHANNELS, _E, _HBAR, _require, _same, _values
from .equilibrium_contour import _grid, _regular, _vertices
from .equilibrium_matsubara_sources import _sites, operator_source


def _adjoint(a):
    return a.swapaxes(-1, -2).conj()


def _fermi(x):
    # Вычислять оба малых хвоста отдельно. На верхней линии x комплексен.
    left = x.real <= 0
    ratio = np.exp(np.where(left, x, -x))
    return np.where(left, 1., ratio)/(1.+ratio)


def _cauchy(lag, height):
    """Cπ на целых лагах. На самой оси половина скачка берётся явно."""
    if height == 0:
        return np.divide(lag % 2, np.pi*lag, out=np.full(lag.shape, -.5j),
                         where=lag != 0, dtype=complex)
    parity = 1-2*(lag % 2)
    return (1-parity*math.exp(-np.pi*height))/(2*np.pi*(lag+1j*height))


def _band(lag, height, cutoff):
    z = height+1j*lag
    return np.divide(-np.expm1(-cutoff*z), 2*np.pi*z,
                     out=np.full_like(z, cutoff/(2*np.pi)), where=z != 0)


def _dispersion(x, d, y, cutoff):
    """Линейная свёртка двух берегов и полного скачка одного кольца."""
    m = len(d)
    size = 2*m
    lag = np.arange(size)
    lag[m:] -= size

    def convolve(kernel, transformed):
        return np.fft.ifft(np.fft.fft(kernel)[:, None, None]*transformed, axis=0)[:m]

    # K(h,-j)=K(h,j)* позволяет сопрягать результат второй свёртки.
    # Нижний берег не совпадает с поэлементным сопряжением верхнего.
    lower, upper = np.zeros_like(d), np.zeros_like(d)
    _require(x.shape == d.shape, "BDD contour pair shape")
    for k in range(0, d.shape[1], 4):
        sl = slice(k, k+4)
        a = np.fft.fft(x[:, sl], n=size, axis=0)
        b = np.fft.fft(d[:, sl], n=size, axis=0)
        for height, out in ((0., lower), (y, upper)):
            out[:, sl] += convolve(_cauchy(lag, height), b)-convolve(_band(lag, y-height, cutoff), a)
            out[:, :, sl] -= _adjoint(convolve(_band(lag, y+height, cutoff), a))
    jump = float(np.max(abs(1j*(lower-_adjoint(lower))-d)/np.maximum(1., abs(d))))
    _require(jump <= 1e-10, "BDD Cauchy jump")
    return lower, upper, jump


def _split(rule, mu, kt):
    """Два берега, добавки опорного решения и веса текущей резольвенты."""
    h, pad, y = rule["step"], rule["pad"], rule["y"]
    first, cut, tau = rule["first"]-pad, rule["cut"], rule["tau"]
    z = (np.arange(first, first+rule["length"]+2*pad)+rule["phase"])*h
    upper = z+1j*y*h
    cutoff = min(np.pi, 2*y*h/tau)
    f, fb = _fermi((z-mu)/kt), _fermi((mu-z)/kt)
    fy = _fermi((upper-mu)/kt)
    left, weight = f*_fermi((z-cut)/tau), f*_fermi((cut-z)/tau)
    ly, wy = fy*_fermi((upper-cut)/tau), fy*_fermi((cut-upper)/tau)
    return (z, left, weight), (upper, ly, wy), fb, cutoff


def _thermal(rule, mu, kt, omega, files, G, L, P, Y, G0, Y0):
    """Два полных вклада к нечётной части фононного оператора."""
    (z, left, weight), (upper, ly, wy), fb, cutoff = _split(rule, mu, kt)
    mats = files["matsubara_G"].transpose(3, 2, 0, 1)
    moment = files["matsubara_moment"]
    real, high = np.empty_like(G), np.empty_like(Y)
    error = 0.
    for k in range(len(G)):
        x = wy[:, None, None]*(Y[k]-Y0[k])
        a0 = 1j*(G0[k]-_adjoint(G0[k]))
        d = (fb+left)[:, None, None]*L[k]-weight[:, None, None]*P[k]-left[:, None, None]*a0
        r, s, jump = _dispersion(x, d, rule["y"], cutoff)
        error = max(error, jump)
        for dest, axis, b, w, ref, live, change in (
                (real, z, left, weight, G0, G, r), (high, upper, ly, wy, Y0, Y, s)):
            dest[k] = _regular(axis, mu, omega, moment, mats[k:k+1])[0]
            dest[k] += b[:, None, None]*ref[k]+(w-.5)[:, None, None]*live[k]+change
    return real, high, error


def _lift(a, row, frame):
    """Одна строка в координатах, все входные кольца и энергии."""
    v = np.einsum("i,keij->kej", row, a)
    return np.ascontiguousarray((v @ frame.T).transpose(2, 0, 1))


def _accumulate(target, a, row, frame):
    # По кольцам, чтобы временная матрица не занимала весь объём выхода.
    for dst, source in zip(target, a.transpose(1, 2, 0), strict=True):
        dst += row[:, None]*(source @ frame)[:, None, :]


def _outside(g, rate, shifts, i, pad):
    """Только переходы из внешних полос. Без вычитания двух больших сумм."""
    right = np.zeros_like(g[:, :, :pad])
    left = np.zeros_like(right)
    for shift, t, kernel in shifts:
        if shift:
            k = kernel[:, :, i].transpose(2, 0, 1)
            right[:, :, -shift:] += .5*(1+rate*t)*(k @ g[:, :, -pad:][:, :, :shift])
            left[:, :, :shift] += .5*(1-rate*t)*(k @ g[:, :, pad-shift:pad])
    return np.concatenate((left, right), axis=-1)


def _shift(g, odd, symbols, pad):
    """Дисперсия, центральные строки без циклического шва."""
    total = np.einsum("xijk,xjk->xik", symbols.real, np.fft.fft(g))
    total += 2j*np.einsum("xijk,xjk->xik", symbols.imag, np.fft.fft(odd))
    return np.fft.ifft(total)[:, :, pad:-pad]


def _acoustic_rates(g, rate, kernels, shifts, pad):
    # В хвостах спектра ошибка БПФ превышает сами положительные слагаемые.
    # Складываем только физические переходы к данному узлу. Общий индекс
    # произведения — пара (сдвиг, входное кольцо).
    m, nk, ne = g.shape
    n = ne-2*pad
    ng = len(shifts)
    if not ng:
        return np.zeros((m, nk, n), complex)
    work = np.empty((m, ng, nk, n), complex)
    for i, (d, t, _) in enumerate(shifts):
        hi, lo = pad+d, pad-d
        np.multiply(g[:, :, hi:hi+n], .5*(1+rate*t), out=work[:, i])
        work[:, i] += .5*(1-rate*t)*g[:, :, lo:lo+n]
    weights = kernels.swapaxes(-1, -2).reshape(m, nk, ng*nk)
    packed = work.reshape(m, ng*nk, n).view(float)
    return (weights @ packed).view(complex)


def _rates(g, opposite, rate, kernels, shifts, pad, traces):
    """Два точных сдвига LO, тождественная передача II, сумма сдвигов LA."""
    n = g.shape[-1]-2*pad
    ii = kernels[..., 0] @ g[:, :, pad:-pad]
    t_lo = shifts[1][1]
    moved = .5*((1+rate*t_lo)*g[:, :, 2*pad:]+(1-rate*t_lo)*g[:, :, :n])
    lo = kernels[..., 1] @ moved
    la = _acoustic_rates(g, rate, kernels[..., 2:], shifts[2:], pad)
    # Tr[(QᵀΣQ)G] = Tr[Σ(QGQᵀ)]. Храним только след каждого канала.
    partner = opposite[:, :, pad:-pad].conj()
    for channel, part in (("LO", lo), ("acoustic", la), ("impurity", ii)):
        traces[channel] += rate*np.einsum("xke,xke->ke", part, partner).real
    return ii+lo+la


def _symbols(shifts, m):
    """Чётный сдвиг cos(dθ) и половина нечётного i tanh(Ω/2kT) sin(dθ)."""
    d, t = np.asarray([(d, t) for d, t, _ in shifts]).T
    phase = np.exp((2j*np.pi/m)*np.remainder(d[:, None]*np.arange(m), m))
    phase.imag *= t[:, None]
    return phase


def _scatter(frame, vertices, pad, inputs, *, paired=True):
    """Поле с обеими кинетиками или одна верхняя линия теплового нуля."""
    shifts, rough, alloy = vertices
    nk, m, rank, _ = next(iter(inputs.values()))[0].shape
    n = m-2*pad
    # В _vertices первые два оператора — II и LO, остальные — группы LA.
    _require(n >= 2*pad > 0 and len(shifts) >= 2 and shifts[0][0] == 0 and
             shifts[1][0] == pad and all(0 <= d <= pad for d, _, _ in shifts),
             "BDD phonon shifts")
    fresh, removed = {}, {}
    traces = {key: np.zeros((nk, n)) for key in _CHANNELS}
    for name, (g, _, rate) in inputs.items():
        fresh[name] = np.zeros((nk, n, rank, rank), complex)
        if rate:
            removed[name] = np.zeros((nk, 2*pad, rank, rank), complex)
        for start in range(0, n, 32):
            sl = slice(pad+start, pad+min(n, start+32))
            for key, site in (("IFR", rough), ("alloy", alloy)):
                a = _sites(g[:, sl], *site)
                fresh[name][:, start:start+32] += a
                if rate:
                    partner = inputs["p" if rate > 0 else "n"][0][:, sl]
                    term = np.einsum("keij,keij->ke", a, partner.conj()).real
                    traces[key][:, start:start+32] += rate*term
    # Вход за обеими границами присутствует в дисперсии. В кинетике
    # учитываем только пары, для которых существует обратное уравнение.
    phase = _symbols(shifts, m)
    # Ограничиваем рабочую копию сдвинутых полос LA до 32 МиБ.
    block = min(8, max(1, 2**25//(16*len(shifts)*n*nk)))
    for i, row in enumerate(frame):
        lifted = {}
        for name, (a, odd, rate) in inputs.items():
            g = _lift(a, row, frame)
            if rate and paired:
                delta = _outside(g, rate, shifts, i, pad)
                _accumulate(removed[name], delta, row, frame)
                g[:, :, :pad] = g[:, :, -pad:] = 0
            lifted[name] = g, None if rate else _lift(odd, row, frame), rate
        spatial = np.stack([k[:, :, i].transpose(2, 0, 1) for _, _, k in shifts], axis=-1)
        total = {name: np.empty((len(frame), nk, n), complex) for name in inputs}
        for start in range(0, len(frame), block):
            sl = slice(start, start+block)
            k = spatial[sl]
            symbols = (k @ phase.view(float)).view(complex)
            for name, (g, odd, rate) in lifted.items():
                if rate:
                    other = lifted["p" if rate > 0 else "n"][0][sl]
                    total[name][sl] = _rates(g[sl], other, rate, k, shifts, pad, traces)
                else:
                    total[name][sl] = _shift(g[sl], odd[sl], symbols, pad)
        for name, value in total.items():
            _accumulate(fresh[name], value, row, frame)
    for group in (fresh, removed):
        for name, a in group.items():
            if name != "h":
                for ring in a:
                    ring[:] = .5*(ring+_adjoint(ring))
    return fresh, removed, traces


def _weights(p, wk, rule):
    scale = _E**2*p["E0_eV"]/(_HBAR*1e4*p["L0_m"]**2)
    return np.asarray(wk)*(p["spin"]*rule["step"]*scale/(2*np.pi))


def _channel_moments(p, wk, rule, voltage, L, P, fresh, traces):
    """Сверка с полными матрицами по каждой энергии до взятия моментов."""
    pad = rule["pad"]
    weights = _weights(p, wk, rule)[:, None]
    total = sum(traces.values())
    for k in range(len(L)):
        n, h = fresh["n"][k], fresh["p"][k]
        l, u = L[k, pad:-pad], P[k, pad:-pad]
        direct = np.einsum("eij,eji->e", n, u).real-np.einsum("eij,eji->e", h, l).real
        # Норма выражения до вычитания. При близких слагаемых относительная
        # ошибка по уже скомпенсированному следу теряет смысл.
        n0, h0, l0, u0 = (np.linalg.norm(x, axis=(-1, -2)) for x in (n, h, l, u))
        scale = np.maximum(1., n0*u0+h0*l0)
        _require(np.all(abs(total[k]-direct) <= 1e-10*scale), "BDD channel sum")
    x = (rule["first"]+np.arange(rule["length"])+rule["phase"])*rule["step"]
    volts = (x-.5*voltage)*p["E0_eV"]
    results = {}
    for key in _CHANNELS:
        atoms = weights*traces[key]
        results[key] = dict(collision_A_cm2=math.fsum(atoms.ravel()),
                            power_W_cm2=math.fsum((atoms*volts).ravel()))
    return results


def _boundary(p, wk, rule, L, P, fresh, removed):
    """Дисперсия исключённой ширины на обеих осях и ток в А/см²."""
    pad, n, y = rule["pad"], rule["length"], rule["y"]
    j = np.r_[0:pad, n-pad:n]
    lag = np.arange(-pad, n+pad)[:, None]-j
    principal = _cauchy(lag[pad:-pad], 0).real
    upper = _cauchy(lag, y)
    report = {}
    for key in ("n", "p"):
        a, b = fresh[key], removed[key]
        norm = math.hypot(np.linalg.norm(a[:, pad:-pad]), np.linalg.norm(a[:, j]+b))
        report[key] = float(np.linalg.norm(b)/max(norm, np.finfo(float).tiny))
    magnitude, current = 0., 0.
    for k, weight in enumerate(_weights(p, wk, rule)):
        dn, dp = removed["n"][k], removed["p"][k]
        current += weight*(np.vdot(dn, P[k, j+pad])-np.vdot(dp, L[k, j+pad])).real
        delta = (dn+dp).reshape(2*pad, -1)
        value = upper @ delta
        magnitude = max(magnitude, float(np.max(abs(value))))
        shape = fresh["r"][k].shape
        fresh["r"][k] -= (principal @ delta).reshape(shape)
        fresh["h"][k] -= value[pad:-pad].reshape(shape)
    return dict(**report, removed_current=float(current), dispersion=magnitude)


def field_fresh(t, cfg, measure, files, *, G, L, P, Y, G0, Y0, vertices=None):
    """Свежие r,n,p,h в E₀ на всех k,j. Порядок осей k,j,строка,столбец."""
    p, b = t["passport"], t["matsubara"]
    n, stride, mu, kt = _grid(t, measure)
    _same(b["continuation"]["mu"], mu, "BDD reference chemical potential")
    rule = b["contour"]["rules"][0]
    pad = rule["pad"]
    shape = (cfg["rings"], n+2*pad, cfg["rank"], cfg["rank"])
    for green in (G, L, P, Y, G0, Y0):
        _require(_values(green, shape).dtype.kind == "c" and green.dtype.itemsize == 16,
                 "BDD complex Green functions")
    frame = files["bdd_frame"]
    if vertices is None:
        vertices = _vertices(p, cfg, measure, frame, kt, stride, source=operator_source(t))
    real, high, jump = _thermal(rule, mu, kt, np.asarray(b["omega"]), files, G, L, P, Y, G0, Y0)
    inputs = dict(r=(G, real, 0), n=(L, None, 1), p=(P, None, -1), h=(Y, high, 0))
    paired = b["continuation"].get("shift") != 0
    fresh, removed, traces = _scatter(frame, vertices, pad, inputs, paired=paired)
    if paired:
        boundary = _boundary(p, measure[3], rule, L, P, fresh, removed)
    else:
        boundary = dict(n=0., p=0., removed_current=0., dispersion=0.)
    channels = _channel_moments(p, measure[3], rule, b["continuation"]["voltage"], L, P, fresh, traces)
    _require(all(np.isfinite(a).all() for a in fresh.values()) and
             all(math.isfinite(x) for x in boundary.values()), "BDD fresh scattering")
    return dict(**fresh, boundary=boundary, channels=channels, jump_error=jump)
