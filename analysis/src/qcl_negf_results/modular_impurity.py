"""II на БДД. Восстановление диагональной вершины и обмена между кольцами."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _E, _EPS, _EPS0, _require, _same
from .equilibrium_annular import _overlap, annular_faces, annular_transfer
from .equilibrium_matsubara_sources import _impurity_angles
from .modular_models import PAIR_IDS


def _pair_rule(faces, i, j, gauss):
    """Узлы заявленного порядка. Площадь — по вертикальным хордам, независимо от Solver."""
    a, b, c, d = faces[[i, i+1, j, j+1]]
    lo, hi = max(0., c-b), b+d
    marks = {lo, hi}
    for r in (a, b):
        for s in (c, d):
            marks.update(t for t in (abs(r-s), r+s) if lo < t < hi)
    step = min(b-a, d-c)
    while step < (hi-lo)/2:
        marks.update((lo+step, hi-step))
        step *= 2
    cuts = np.array(sorted(marks))
    spans = np.diff(cuts)/2
    keep = spans > 8*np.spacing(hi)
    nodes, weights = gauss
    angle = nodes*(np.pi/2)
    q = (cuts[:-1][keep, None]+spans[keep, None]*(1+np.sin(angle))).ravel()
    w = (spans[keep, None]*weights*np.cos(angle)*np.pi/2).ravel()
    area = _overlap(a, b, c, d, q.astype(np.longdouble))
    w *= 2*q*area/(np.pi*(b-a)*(b+a)*(d-c)*(d+c))
    _require(np.all(q > 0) and np.all(w > 0) and abs(w.sum()-1.) <= 2.e-10, "II positive measure")
    return q, w


def _diagonal(p):
    """Единицы Solver. Донорный лист участвует в ковариации один раз."""
    length = p["L0_m"]
    epsilon = p["resolved_physics"]["physical"]["static_relative_permittivity"]
    coupling = _E/(2*_EPS0*epsilon*p["E0_eV"]*length)
    screening = p["q_s_nm_inv"]*1.e9*length
    dose = np.asarray(p["donor_cells_cm2"])*1.e4*length**2
    faces = np.asarray(p["faces_nm"])/(1.e9*length)
    x = (faces[1:]+faces[:-1])/2
    _require(dose.shape == x.shape and np.all(dose >= 0.) and np.any(dose > 0.)
             and 0 < screening < math.inf and 0 < coupling < math.inf, "II material")

    def evaluate(q, weights):
        strength = weights*(coupling/(q+screening))**2
        value = np.zeros_like(x)
        for site in np.flatnonzero(dose):
            value += dose[site]*(np.exp(-2*np.outer(abs(x-x[site]), q)) @ strength)
        return value

    return evaluate


def _coefficients(p, model):
    """Массив размера (z,пара) и контрольный коэффициент по двум полным дискам."""
    k = np.asarray(p["k_nm_inv"])*(1.e9*p["L0_m"])
    wk = np.asarray(p["radial_weights"])
    faces = annular_faces(k, wk)
    evaluate = _diagonal(p)
    area = model["impurity_radial"] == "cell_pair"
    if area:
        gauss = np.polynomial.legendre.leggauss(model["impurity_pair_order"])
    else:
        sine, angular = _impurity_angles(model["impurity_angular_order"])
    pairs, fractions = [], []
    for j, b in enumerate(k):
        for i, a in enumerate(k[:j+1]):
            if area:
                q, weights = _pair_rule(faces, i, j, gauss)
            else:
                q = np.hypot(b-a, 2*math.sqrt(a*b)*sine)
                weights = angular
            pairs.append(evaluate(q, weights))
            fractions.append(wk[i]*wk[j]*(1 if i == j else 2))
    values = np.column_stack(pairs)
    fractions = np.asarray(fractions)/wk.sum()**2
    _same(fractions.sum(), 1., "II normalized grouping", rtol=32*len(k)*_EPS)
    # Независимая замена переменной и порядок 48. Разность двух правил
    # диагностическая и не служит доказанной верхней границей ошибки.
    reference = evaluate(*annular_transfer(faces[[0, -1]], 0, 0)) if area else None
    return values, fractions, reference


def _exchange(t, files, kernel):
    """Два встречных потока для каждой различной пары, положительный знак из i в j."""
    a = t["axes"]
    w = a["wk"]
    scale = a["spin"]*a["step"]*a["current_scale"]/(2*np.pi)
    L, P = (np.diagonal(files[k], axis1=0, axis2=1).real for k in ("L", "P"))
    net = np.zeros(len(w))
    rows = []
    for j in range(len(w)):
        for i in range(j):
            c = kernel.covariance[:, 0, 0, kernel.pair(i, j)]
            factor = scale*w[i]*w[j]
            forward = factor*np.einsum("z,ez,ez->", c, L[:, i], P[:, j])
            reverse = factor*np.einsum("z,ez,ez->", c, L[:, j], P[:, i])
            net[i] -= forward-reverse
            net[j] += forward-reverse
            rows.append(dict(i=i+1, j=j+1, forward_A_cm2=float(forward), reverse_A_cm2=float(reverse)))
    _require(np.all(np.isfinite(net)), "II finite exchange")
    return dict(pairs=rows, net_out_A_cm2=(-net).tolist(), sum_A_cm2=math.fsum(net))


def impurity_coefficients(t, kernel):
    """Сверить каждую вершину или свёртку пар также на фазовом маршруте."""
    model = t["model"]
    c, weights, disk = _coefficients(t["passport"], model)
    paired = model["id"] in PAIR_IDS
    expected = c if paired else (c @ weights)[:, None]
    actual = kernel.covariance[:, 0, 0, :]
    # Знак и форма проверяются при чтении файлов. Допуск здесь относится
    # к двум вычислениям коэффициента с разными способами интегрирования хорд.
    _same(actual, expected, "modular II covariance", rtol=2.e-9)
    grouped = actual @ weights if paired else actual[:, 0]
    tiny = np.finfo(float).tiny
    result = dict(status="checked", grouped=grouped.tolist(),
                  coefficient_relative=float(np.max(abs(actual-expected)/np.maximum(expected, tiny))))
    if disk is not None:
        result.update(disk=disk.tolist(), disk_relative=float(np.max(abs(grouped-disk)/np.maximum(disk, tiny))))
    return result


def impurity_report(t, files, kernel):
    """На полной координатной записи дополнительно восстановить обмен по L и P."""
    return dict(impurity_coefficients(t, kernel), **_exchange(t, files, kernel))
