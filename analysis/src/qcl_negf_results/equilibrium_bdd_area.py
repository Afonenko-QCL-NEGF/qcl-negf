"""Две линии и фактическая ширина на общей положительной квадратуре."""
from __future__ import annotations

import numpy as np

from .equilibrium import _require
from .equilibrium_bdd_replay import _MATRIX
from .equilibrium_bdd_smooth import _continuous_factor
from .equilibrium_bdd_width import unpack_width
from .equilibrium_matsubara import _relative


def area_nodes(t):
    op = t["causal"]
    if "limiter" in op:
        _require(op["limiter"] == "continuous" and op.get("interpolation") == "hermite5",
                 "BDD Hermite limiter")
    if "width_mix" in op:
        alpha = op["width_mix"]
        _require("area_order" in op and op.get("mode") == "neutral"
                 and type(alpha) is float and 0 < alpha < 1, "BDD width mixing")
    if "area_refine" in op:
        _require(op["area_refine"] is True and op.get("mode") == "neutral" and "width_mix" not in op
                 and op.get("area_rule") == "midpoint" and op.get("area_order") in (4, 8, 12, 16, 24),
                 "BDD quadrature refinement")
    if "area_order" not in op:
        _require("nodes" not in t and "area_rule" not in op and "area_stencil" not in op,
                 "BDD unexpected quadrature")
        return ()
    order = op["area_order"]
    rule, stencil = op.get("area_rule", "gauss"), op.get("area_stencil", 5)
    custom = (rule, stencil) != ("gauss", 5)
    _require(("area_rule" in op) == ("area_stencil" in op) == custom
             and rule in ("gauss", "midpoint") and type(stencil) is int and stencil in (5, 7),
             "BDD quadrature options")
    _require(type(order) is int and (order in (2, 4, 6, 8) or (rule == "midpoint" and order in (12, 16, 24)))
             and op["interpolation"] == "hermite5" and "previous_sha256" in t,
             "BDD quadrature order")
    if rule == "midpoint":
        phase = (np.arange(2*order)+.5)/(2*order)-.5
        weights = np.full(2*order, 1./(2*order))
    else:
        x, w = np.polynomial.legendre.leggauss(order)
        phase, weights = np.r_[-(x[::-1]+1), x+1]/4, np.r_[w[::-1], w]/4
    nodes = t["nodes"]
    _require(isinstance(nodes, list) and len(nodes) == 2*order, "BDD quadrature length")
    for v, delta, weight in zip(nodes, phase, weights, strict=True):
        _require(set(v) == {"phase", "weight"} and all(type(a) is float for a in v.values())
                 and abs(v["phase"]-delta) < 3e-15 and abs(v["weight"]-weight) < 3e-15,
                 "BDD quadrature node")
    return nodes


def _derivatives(w, phase, stencil=5, limiter="dyadic"):
    """Разности по пяти или семи узлам, один множитель для обеих производных."""
    _require(type(stencil) is int and stencil in (5, 7), "BDD derivative stencil")
    _require(limiter in ("dyadic", "continuous"), "BDD Hermite limiter")
    radius = stencil//2
    n, q, r, _ = w.shape
    d, f = np.zeros_like(w), np.zeros_like(w)
    extended = np.pad(w.reshape(-1, r, r), ((radius, radius), (0, 0), (0, 0)))
    for i, t in enumerate(phase):
        periods, ids = np.divmod(i+np.arange(-radius, radius+1), q)
        x = phase[ids]+periods-t
        a = np.linalg.inv(np.vander(x, stencil, increasing=True))
        for j in range(stencil):
            values = extended[i+j:i+j+n*q:q]
            d[:, i] += a[1, j]*values
            f[:, i] += 2*a[2, j]*values
    width = np.diff(np.r_[phase, 1.+phase[0]])
    scales = np.zeros((n, q))
    for scale in 2.**(-np.arange(7)):
        e, s = np.where(scales == 0)
        if not len(e):
            break
        for i in range(0, len(e), 512):
            a, b = e[i:i+512], s[i:i+512]
            good = np.ones(len(a), dtype=bool)
            for h in (-width[b-1], width[b]):
                step = h[:, None, None]
                slope = step*scale/5*d[a, b]
                for control in (slope, 2*slope+step**2*scale/20*f[a, b]):
                    good &= np.linalg.eigvalsh(w[a, b]+control)[:, 0] > 0
            scales[a[good], b[good]] = scale
        if limiter == "continuous":
            for j, k in zip(*np.where(scales == 0), strict=True):
                scales[j, k] = _continuous_factor(w[j, k], d[j, k], f[j, k], width[k-1], width[k])
            break
    d *= scales[..., None, None]
    f *= scales[..., None, None]
    return (w, d, f), scales


def _basis(u):
    return np.stack((1+3*u+6*u*u, u*(1+3*u), u*u/2), axis=-1)*(1-u[..., None])**3


def _half(z, h, x, quadrature):
    """Интегралы по половине носителя. На полюсе вычитаем значение полинома."""
    v = z/h
    b = _basis(x)
    factors = np.sign(h)*np.array([1., h, h*h])
    mask = ((v.imag == 0) & (v.real > -.5) & (v.real < 1.5)
            & (v.real != 0) & (v.real != 1))
    values = np.empty((len(v), 3), complex)
    values[~mask] = (quadrature/(v[~mask, None]-x)) @ b
    if mask.any():
        a = v[mask].real
        c = _basis(a)
        # Полюс может попасть точно в узел вспомогательной квадратуры.
        # После вычитания остаётся полином степени четыре.
        coeff = np.array([[1, 0, 0], [0, 1, 0], [0, 0, .5],
                          [-10, -6, -1.5], [15, 8, 1.5], [-6, -3, -.5]])
        integrals = c*np.log(abs(a/(1-a)))[:, None]
        for j in range(1, 6):
            integrals -= sum(a**k/(j-k) for k in range(j))[:, None]*coeff[j]
        values[mask] = integrals
    return values*factors


def _kernel(n, phase, output, height):
    """Базис Коши от неравномерных входных узлов к каждой позиции."""
    x, weights = np.polynomial.legendre.leggauss(40)
    x, weights = (x+1)/2, weights/2
    q = len(phase)
    gap = np.diff(np.r_[phase, 1.+phase[0]])
    lag = np.arange(1-n, n)
    kernel = np.zeros((2*n, len(output), 3, q), complex)
    for i, u in enumerate(phase):
        left, right = gap[i-1], gap[i]
        for j, v in enumerate(output):
            z = lag+(v-u)+1j*height
            values = _half(z, -left, x, weights)+_half(z, right, x, weights)
            # У конечного узла есть общий главный предел с обеих сторон.
            if u == v and height == 0:
                values[n-1] = (np.log(left/right), -.4*(left+right), .025*(left**2-right**2))
            kernel[lag, j, :, i] = values/(2*np.pi)
    return np.fft.fft(kernel, axis=0)


def _line(parts, kernel):
    """Блочная свёртка в независимых комплексных координатах."""
    n, q, r, _ = parts[0].shape
    out = np.empty((n, kernel.shape[1], r*r), complex)
    for i in range(0, r*r, 16):
        ix = slice(i, i+16)
        arr = np.stack([x.reshape(n, q, -1)[:, :, ix] for x in parts], axis=1)
        data = np.fft.fft(arr, n=2*n, axis=0)
        tmp = np.einsum("ntds,ndsk->ntk", kernel, data)
        out[:, :, ix] = np.fft.ifft(tmp, axis=0)[:n]
    return out.reshape(n, -1, r, r)


def _width(parts, target):
    """Переход с центров на квадратуру без извлечения скачка из Σ."""
    w, d, f = parts
    if w.shape[1] > 1:
        return w
    n, _, r, _ = w.shape
    out = np.zeros((n, len(target), r, r), complex)
    for j, v in enumerate(target):
        b, c = _basis(np.array([abs(v), 1-abs(v)]))
        sign = int(np.sign(v))
        for i, a in enumerate((w, d, f)):
            out[:, j] += b[i]*sign**i*a[:, 0]
            x = slice(None, -1) if sign == 1 else slice(1, None)
            y = slice(1, None) if sign == 1 else slice(None, -1)
            out[x, j] += c[i]*(-sign)**i*a[y, 0]
    return out


def area_lines(t, earlier, used, *, observe=None):
    """Кольцо за кольцом, не загружая в память полную совокупность матриц."""
    n, height = t["rule"]["length"], t["rule"]["y"]
    target = np.array([a["phase"] for a in area_nodes(t)])
    repeated = earlier["n"].ndim == 5
    source = target if repeated else np.array([0.])
    # Из центров в позиции дисперсия всегда строится по пяти узлам.
    stencil = t["causal"].get("area_stencil", 5) if repeated else 5
    # При удвоении используем шаг прежних узлов. Оба смещения
    # симметричны относительно прежнего центра. Высоту переводим в
    # те же единицы. В подынтегральном выражении PV вычисляет _half.
    refine = t["causal"].get("area_refine", False)
    uniform = repeated and t["causal"].get("area_rule") == "midpoint"
    if uniform and not refine:
        # Вся равномерная сетка образует одну цепочку с шагом ΔE/q.
        # Индекс исходной энергии и позиции объединяем только внутри кольца.
        q = len(target)
        n, height = n*q, height*q
        source, target = np.array([0.]), np.array([0.])
    if refine:
        _require(repeated and earlier["n"].shape[-1]*2 == len(target), "BDD previous area dimension")
        q = earlier["n"].shape[-1]
        n, height = n*q, height*q
        source, target = np.array([0.]), np.array([-.25, .25])
    lower = _kernel(n, source, target, 0.)
    upper = _kernel(n, source, target, height)
    errors, limited = [], []
    for k in range(used["n"].shape[3]):
        def read(state, key):
            a = state[key][:, :, :, k]
            if a.ndim == 3:
                a = a[..., None]
            return a.transpose(2, 3, 0, 1)

        if "prepare_steps" in t["causal"]:
            old = unpack_width(earlier["prepared_width"], t["rule"]["length"], len(t["nodes"]), used["n"].shape[0], k)
        else:
            old = np.ascontiguousarray(read(earlier, "n")+read(earlier, "p"))
        if "width_mix" in t["causal"]:
            _require(repeated and "previous" in earlier, "BDD missing previous width")
            alpha = t["causal"]["width_mix"]
            old *= alpha
            for key in ("n", "p"):
                old += (1-alpha)*read(earlier["previous"], key)
        if uniform or refine:
            old = old.reshape(n, 1, *old.shape[-2:])
        parts, scales = _derivatives(old, source, stencil, t["causal"].get("limiter", "dyadic"))
        if observe is not None:
            _require(uniform and not refine, "BDD contour requires a uniform repeated line")
            observe(k, parts)
        limited.append(int(np.count_nonzero(scales < 1)))
        row = {}
        def compare(a, b):
            if uniform or refine:
                b = b.reshape(a.shape)
            diff = _relative(a.transpose(2, 3, 0, 1), b.transpose(2, 3, 0, 1))
            return float(diff.max())

        row["width"] = compare(read(used, "n")+read(used, "p"), _width(parts, target))
        row["lower"] = compare(read(used, "r"), _line(parts, lower))
        row["upper"] = compare(read(used, "h"), _line(parts, upper))
        _require(max(row.values()) <= _MATRIX, "BDD quadrature width or Cauchy transform")
        errors.append(row)
    return dict(causal_lines=errors, limited_by_ring=limited)
