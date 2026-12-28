"""Поиск пропущенной положительной массы на каждой внутренней панели БДД."""
from __future__ import annotations

import numpy as np
from numpy.polynomial.legendre import leggauss

from .modular_green import _geometry
from .modular_phase_continuous import Cauchy, degree_of
from .modular_phase_response import _lanes


def _path(order):
    """Положительный порядок — верхняя дуга слева направо, отрицательный — ось."""
    u, w = leggauss(abs(order))
    if order < 0:
        return np.r_[u-1, u+1]/4, np.tile(w/4, 2)
    theta = (.5*np.pi)*u
    scale = np.pi/4
    return .5*(np.sin(theta)+1j*np.cos(theta)), scale*w*(np.cos(theta)-1j*np.sin(theta))


def _difference(x, y, scale):
    change = x-y
    j, z = np.unravel_index(abs(change).argmax(), change.shape)
    return dict(local_L1=float(abs(change).sum()), net_L1=float(abs(change.sum(axis=0)).sum()),
                sheet_L1=float(scale*abs(change).sum()), sheet_positive=float(scale*np.maximum(change, 0.).sum()),
                extremum=float(change[j, z]), panel=int(j+1), site=int(z+1))


def _integrate(transform, grid, dy, pad, shift, h, geometry, order, thermal):
    size, nz = transform.width.shape
    # Для retarded-обращения нужны только размеры источников.
    ref = transform.width[:, None, :]
    total = np.zeros((size, nz))
    occupied = None if thermal is None else np.zeros_like(total)
    for s, w in zip(*_path(order), strict=True):
        sigma = transform.evaluate(s)
        energy = grid+dy*s
        g = _lanes(energy, sigma[:, None, :], ref, ref, shift, h, geometry, green_only=True)[:, 0]
        total -= (dy/np.pi)*(g*w).imag
        if thermal is not None:
            mu, kt = thermal
            x = (energy[pad:pad+size]-mu)/kt
            u = np.exp(np.where(x.real >= 0, -x, x))
            f = np.where(x.real >= 0, u, 1.)/(1+u)
            occupied -= (dy/np.pi)*(g*(w*f)[:, None]).imag
    return total, occupied


def phase_contour(t, v, rule, *, rings=None, arcs=(8, 12), real=(2, 4), observe=None):
    """Сравнить диагонали интегралов A над каждой панелью ширины Δ/a.

    Γ задаётся тем же непрерывным положительным полиномом, что и в Solver.
    В поле полюса ищутся на всех цепях при исходной длине каждого класса.
    Для нуля также интегрируется fG на дугах ниже первого полюса Ферми.
    Разности проверяют разрешение пиков. Это диагностика, без утверждения
    о строгой оценке остатка квадратуры или о полном заполнении в поле.
    """
    a, op = t["axes"], t["operator"]
    na, nz, ne, nk = len(rule[0]), a["nz"], a["ne"], a["nk"]
    degree = degree_of(op["rule"], rule[0], rule[1], ne)
    if (not degree or op["dispersion"] != "causal" or op["tails"] or op["backend"] != "band"
            or t["model"]["covariance"] != "D" or t["configuration"]["eta_meV"] or
            op["periods"] % 2 != 1 or t["voltage"] != t["shift"]*a["step"]):
        raise ValueError("contour requires continuous causal BDD")
    if len(arcs) != 2 or len(real) != 2 or not (4 <= arcs[0] < arcs[1] and 1 <= real[0] < real[1]):
        raise ValueError("expected two increasing orders")
    rings = tuple(range(1, nk+1) if rings is None else rings)
    if not rings or len(rings) != len(set(rings)) or not all(1 <= i <= nk for i in rings):
        raise ValueError("invalid ring set")
    diag, links, ends = _geometry(t, v)
    shift, h = na*t["shift"], op["periods"]//2
    pad, size = h*abs(shift), ne*na
    dy = a["step"]/na
    thermal = None
    if not shift:
        if .5*dy >= np.pi*a["kT"]:
            raise ValueError("contour reaches a Fermi pole")
        thermal = t["mu"], a["kT"]
    grid = a["en"][0]-.5*a["step"]+dy*(np.arange(-pad, size+pad)+.5)
    results = []
    for k in rings:
        def line(name):
            return v[name][:, :, k-1].transpose(1, 2, 0).reshape(size, nz)
        geometry = (diag[:, k-1:k], links, ends)
        scale = a["spin"]*a["wk"][k-1]/a["target_dimless"]
        transform = Cauchy(line("used_n")+line("used_p"), degree, pad)
        node = (line("L")+line("P"))*(dy/(2*np.pi))
        row = dict(k=int(k), panels=size)
        previous = first = previous_l = None
        for order in (*arcs, -real[0], -real[1]):
            if observe is not None:
                observe(k, order)
            spectrum, occupation = _integrate(transform, grid, dy, pad, shift, h, geometry, order, thermal)
            if order == arcs[1]:
                row["arc_change"] = _difference(spectrum, previous, scale)
                row["arc_vs_nodes"] = _difference(spectrum, node, scale)
                row["sum_error"] = float(abs(spectrum.sum(axis=0)-1).max())
                row["negative_mass"] = float(np.maximum(-spectrum, 0.).sum())
                if thermal is not None:
                    row["fermi_change"] = _difference(occupation, previous_l, scale)
                    row["fermi_vs_nodes"] = _difference(occupation, line("L")*(dy/(2*np.pi)), scale)
                first = spectrum
            elif order == -real[0]:
                row["arc_vs_coarse"] = _difference(first, spectrum, scale)
            elif order == -real[1]:
                row["real_change"] = _difference(spectrum, previous, scale)
                row["arc_vs_fine"] = _difference(first, spectrum, scale)
            previous, previous_l = spectrum, occupation
        results.append(row)
        del transform
    return dict(arcs=list(arcs), real=list(real), rings=results, diagnostic_only=True)
