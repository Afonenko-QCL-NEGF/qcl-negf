"""Независимое чтение диагоналей нуля БДД. Энергия в E₀, профиль в N₀."""
from __future__ import annotations

import math

import numpy as np
from numpy.polynomial.hermite_e import hermevander

from .equilibrium import _require, _values
from .equilibrium_bdd_chain import _fermi

RULES = {"first": (2.5, 8, 0.), "second": (3., 9, .5)}


def _kernels(height, sigma, order, phase):
    """Формы <p,q> и <p,u q> из верхней линии, u в единицах ширины пробы."""
    pad = math.ceil(14*sigma)+1
    u = (np.arange(-pad, pad+1)-phase+1j*height)/sigma
    gaussian = -np.exp(-.5*u*u)/(sigma*np.pi*math.sqrt(2*np.pi))
    basis = hermevander(u, order-1)/np.sqrt([math.factorial(j) for j in range(order)])
    left, right = np.triu_indices(order)
    values = gaussian[:, None]*basis[:, left]*basis[:, right]
    return np.hstack((values, u[:, None]*values)), pad, left, right


def _quadrature(mass, moment):
    """Приводим положительную форму к единичной через собственные векторы.

    При снижении порядка сохраняем исходный минимум и потерянную массу.
    Формы обрабатываем блоками, чтобы не хранить все матрицы периода.
    """
    size, order, _ = mass.shape
    x = np.zeros((size, order))
    weights = np.zeros_like(x)
    active = np.arange(size)
    least = 0.
    for rank in range(order, 0, -1):
        if not len(active):
            break
        values, vectors = np.linalg.eigh(mass[active, :rank, :rank])
        least = min(least, float(values[:, 0].min()))
        positive = values[:, 0] > 0
        which = active[positive]
        if not len(which):
            continue
        scale = np.sqrt(values[positive])
        basis = vectors[positive]/scale[:, None, :]
        operator = basis.swapaxes(1, 2) @ moment[which, :rank, :rank] @ basis
        nodes, modes = np.linalg.eigh((operator+operator.swapaxes(1, 2))/2)
        constant = vectors[positive, 0, :]*scale
        w = np.einsum("ij,ijk->ik", constant, modes)**2
        total = mass[which, 0, 0]
        ok = (abs(nodes).max(1) <= 14) & (abs(w.sum(1)-total) <= total*1e-10)
        keep = which[ok]
        x[keep, :rank], weights[keep, :rank] = nodes[ok], w[ok]
        accepted = np.zeros(len(active), dtype=bool)
        accepted[np.flatnonzero(positive)[ok]] = True
        # Неположительная масса константы исключает любой меньший порядок.
        active = active[~accepted & (mass[active, 0, 0] > 0)]
    return x, weights, least


def _integrate(g, occupied, empty, rule, wk, mu, kt, sigma, order, phase):
    """Заполнение на узлах восстанавливается из обеих кинетик без f(E)."""
    kernels, pad, left, right = _kernels(rule["y"], sigma, order, phase)
    nk, nz, n = g.shape
    width = n-2*pad
    _require(width > 0, "BDD charge short spectral axis")
    # Одна строка на (кольцо, ячейка). Ограничиваем число одновременных проб.
    traces = np.ascontiguousarray(g.reshape(-1, n))*rule["step"]
    ratio = (np.log(empty)-np.log(occupied)).reshape(-1, n)
    windows = np.lib.stride_tricks.sliding_window_view(traces, 2*pad+1, axis=1)
    result = np.empty(nk*nz)
    controls = np.empty((3, nk*nz))
    centres = np.arange(width)+pad+phase
    least = lost = negative = sum_error = 0.
    block = max(1, 8192//width)
    for start in range(0, len(traces), block):
        stop = min(start+block, len(traces))
        view = windows[start:stop].reshape(-1, len(kernels))
        packed = (np.ascontiguousarray(view) @ kernels).imag
        matrices = np.empty((len(view), 2, order, order))
        matrices[:, :, left, right] = matrices[:, :, right, left] = packed.reshape(len(view), 2, -1)
        x, weights, minimum = _quadrature(matrices[:, 0], matrices[:, 1])
        least = min(least, minimum)
        mass = matrices[:, 0, 0, 0]
        scale = np.repeat(wk[np.arange(start, stop)//nz], width)
        negative += scale @ np.maximum(-mass, 0)
        sum_error += scale @ abs(weights.sum(1)-mass)
        lost += scale @ np.where(weights.sum(1) == 0, abs(mass), 0.)
        points = np.tile(centres, stop-start)[:, None]+sigma*x
        outside = (points < 0) | (points > n-1)
        lost += scale @ np.where(outside, weights, 0.).sum(1)
        points = np.clip(points, 0, n-1)
        j = np.minimum(points.astype(int), n-2)
        t = points-j
        row = np.repeat(np.arange(start, stop), width)[:, None]
        fill = _fermi((1-t)*ratio[row, j]+t*ratio[row, j+1])
        weights[outside] = 0.
        result[start:stop] = (weights*fill).reshape(stop-start, -1).sum(1)
        # Тепловые пробы применяются только после измерения заполнения.
        energy = (points+rule["first"]+rule["phase"])*rule["step"]
        window = weights*_fermi((rule["cut"]-energy)/rule["tau"])
        for values, offset in zip(controls, (0, -1, 1), strict=True):
            probe = _fermi((energy-mu)/kt-offset)
            values[start:stop] = (window*probe).reshape(stop-start, -1).sum(1)
    metrics = dict(least=least, lost=float(lost), negative=float(negative), sum_error=float(sum_error))
    return result.reshape(nk, nz)*wk[:, None], controls.reshape(3, nk, nz)*wk[:, None], metrics


def check_spectrum(t, spectra, profiles):
    """Оси k,z,E. Первые две плотности в profiles получены разными правилами."""
    p, b = t["passport"], t["matsubara"]
    f = b["continuation"]
    rule, mu, kt = f["rule"], f["mu"], b["kT"]
    h = rule["step"]
    x = (np.arange(rule["length"])+rule["first"]+rule["phase"])*h
    y = x+1j*rule["y"]*h
    _require(p["voltage_per_period_V"] == 0, "BDD charge zero required")
    g, occupied, empty, jump = spectra
    _require(min(occupied.min(), empty.min()) > 0, "BDD charge positive kinetics")
    dose = p["sheet_cm2"]*1e4*p["L0_m"]**2
    wk = p["spin"]*np.asarray(p["radial_weights"])/dose
    measure = wk[:, None]*h/(2*np.pi)
    fe, fh = _fermi((x-mu)/kt), _fermi((mu-x)/kt)
    window = fe*_fermi((rule["cut"]-x)/rule["tau"])
    other = fh+fe*_fermi((x-rule["cut"])/rule["tau"])
    probes = [_fermi((y-mu)/kt-offset)*_fermi((rule["cut"]-y)/rule["tau"]) for offset in (0, -1, 1)]
    thermal = np.array([-2*(g @ upper).imag for upper in probes])
    raw = {"T": thermal[0], "D": occupied @ other-empty @ window,
           "I": occupied.sum(2), "FA": jump @ window}
    gaps = {key: float(abs(measure*v-profiles[key]).sum()) for key, v in raw.items()}
    # T относится к исходному контуру, переданная G — к его продолжению.
    # На вещественной оси нужна та же подстановка, а не только близкая сумма.
    _require(max(gaps[k] for k in ("D", "I", "FA")) <= 1e-12, "BDD charge kinetic profiles")
    norm = np.maximum(1., abs(jump))
    closure = float(np.max(abs(occupied+empty-jump)/norm))
    fill = occupied/(occupied+empty)
    kms = float(np.max(abs(fill-fe)))
    positivity = float(min(np.min(jump), np.min(-2*g.imag)))
    controls = {}
    for key, args in RULES.items():
        by_ring, values, report = _integrate(g, occupied, empty, rule, wk, mu, kt, *args)
        gap = float(abs(by_ring-profiles[key]).sum())
        smooth = abs(values-thermal*measure).sum((1, 2))
        _values([*report.values(), gap, *smooth])
        controls[key] = dict(report, profile_L1=gap, number=math.fsum(by_ring.ravel()), smooth=smooth.tolist())
    _values([*gaps.values(), closure, kms, positivity])
    errors = [name for name, bad in (("spectral_positivity", positivity < -1e-10),
                                    ("spectral_identity", closure > 1e-10),
                                    ("occupation", kms > 1e-10),
                                    ("upper_extension", gaps["T"] > 1e-10)) if bad]
    for key, r in controls.items():
        if max(-r["least"], r["lost"], r["negative"], r["sum_error"]) > 1e-10:
            errors.append(key+"_moments")
        if r["profile_L1"] > 1e-10:
            errors.append(key+"_reconstruction")
        if max(r["smooth"]) > 1e-10:
            errors.append(key+"_thermal")
    return dict(integral_L1=gaps, identity=closure, occupation=kms, minimum=positivity,
                moments=controls, failures=errors)
