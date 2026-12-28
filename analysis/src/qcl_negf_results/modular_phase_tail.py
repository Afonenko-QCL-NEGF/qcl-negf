"""Верхняя оценка внешней спектральной массы БДД без вычитания из I."""
from __future__ import annotations

import numpy as np

from .modular_green import _geometry
from .modular_phase_continuous import coefficients, degree_of


def _intervals(rate, step, lo, rule, degree):
    n, count, nz = rate.shape
    if not np.isfinite(rate).all() or rate.min() < 0:
        raise ValueError("tail requires nonnegative Gamma")
    if not degree:
        edges = np.r_[0., (np.arange(n)[:, None]+rule[2][1:]+.5).ravel()]
        m = rate.reshape(-1, nz)*np.tile(rule[1], n)[:, None]*step
        return lo+step*edges, m/(2*np.pi)
    # На каждом отрезке интеграл полинома равен среднему коэффициентов.
    dy = step/count
    y = rate.reshape(n*count, nz)
    c = coefficients(y, degree)
    m = np.vstack((.5*y[0], c.mean(axis=1), .5*y[-1]))
    edges = lo+dy*np.r_[0., np.arange(len(y))+.5, len(y)]
    return edges, m*(dy/(2*np.pi))


def _bound(edges, weight, diag, links, ends, h, voltage, sign):
    # Блок наблюдения и h ближайших периодов с обеих сторон.
    # При наличии следующих периодов по каждому краю учитывается
    # норма их граничного элемента. На физическом торце меняется диагональ.
    nz = len(diag)
    hop, wall_l, wall_r = ends
    c = edges[-1] if sign == 1 else edges[0]
    m = np.arange(-h, h+1)
    diag_grid = sign*(c-diag[None, :]+m[:, None]*voltage)
    where = np.s_[h*nz:(h+1)*nz]
    bonds = np.tile(np.r_[links, hop], len(m))[:-1]
    near = np.zeros_like(diag_grid)
    far = np.zeros_like(diag_grid)
    # Избегаем деления на почти нулевое расстояние у границы полосы.
    buffer = 2*np.max(np.diff(edges))
    for j, offset in enumerate(m):
        distance = sign*(c+offset*voltage-(edges[1:] if sign == 1 else edges[:-1]))
        mask = distance > buffer
        far[j] = (weight[mask]/distance[mask, None]).sum(0)
        near[j] = weight[~mask].sum(0)
    # Запас на суммирование неотрицательных вкладов и округление осей.
    margin = 64*np.spacing(1.)*(len(weight)+len(bonds)+1)
    if margin >= 1.e-4:
        raise ValueError("tail summation guard")
    matrix = np.diag((diag_grid-far*(1+margin)).ravel())
    v = np.arange(len(bonds))
    matrix[v, v+1] = matrix[v+1, v] = -np.abs(bonds)
    rhs = np.sqrt(near.ravel()*(1+margin))
    ids = [0, -1]
    wall = sign*np.array([wall_l, wall_r])
    if voltage:
        wall = np.maximum(0., wall)
        rhs[ids] += abs(hop)
    matrix[ids, ids] -= wall
    scale = np.linalg.norm(matrix, ord=np.inf)
    matrix -= np.eye(len(matrix))*(256*np.spacing(1.)*max(scale, 1.))
    gap = float(np.linalg.eigvalsh(matrix)[0])
    if not gap > 0:
        return {"available": False, "gap": gap}
    # Подтверждаем неравенство покомпонентно, включая слабые строки.
    x = np.linalg.solve(matrix, rhs)
    for _ in range(3):
        residue = matrix@x-rhs
        eps = 8*len(matrix)*np.spacing(1.)*(np.abs(matrix)@abs(x)+rhs)
        if np.all(x >= 0) and np.all(residue >= eps):
            break
        x += np.linalg.solve(matrix, np.maximum(-residue, 0.)+4*eps)
    else:
        return {"available": False, "gap": gap}
    return {"available": True, "gap": gap, "trace": float(x[where]@x[where])*(1+margin),
            "bath_near": float(near.sum()), "shift_far": float(far.max())}


def phase_tail_bound(t, values, rule):
    """Ограничить обе части A и заполнение снаружи на том же входе n,p,U.

    Для ненулевого поля учитываются все длины класса и положения центра
    с не менее чем h наружными периодами. Метод требует положительности
    двух сравнительных матриц. При отказе нет оценки хвоста.
    """
    a = t["axes"]
    op = t["operator"]
    degree = degree_of(op["rule"], rule[0], rule[1], a["ne"])
    h = op["periods"]//2
    if not (h >= 1 and op["periods"] == 2*h+1 and op["dispersion"] == "causal" and op["tails"] == 0
            and op["backend"] == "band" and t["model"]["covariance"] == "D" and a["nz"] >= 2
            and t["voltage"] == a["step"]*t["shift"] and not t["configuration"]["eta_meV"]):
        raise ValueError("tail requires the physical causal BDD chain")
    d, links, ends = _geometry(t, values)
    ne, step = a["ne"], a["step"]
    shift = abs(t["shift"])
    lengths = sorted({ne//shift, (ne+shift-1)//shift}) if shift else [1]
    if min(lengths) < 1:
        raise ValueError("empty field class")
    lo = a["en"][0]-step/2
    hi = lo+ne*step
    rows = []
    number = 0.
    for k, wk in enumerate(a["wk"]):
        n = values["used_n"][:, :, k]
        p = values["used_p"][:, :, k]
        if n.min() < 0 or p.min() < 0:
            raise ValueError("negative tail injection")
        edges, mass = _intervals((n+p).transpose(1, 2, 0), step, lo, rule, degree)
        left, right = [_bound(edges, mass, d[:, k], links, ends, h, t["voltage"], sign)
                       for sign in (-1, 1)]
        row = dict(k=k+1, left=left, right=right)
        if left["available"] and right["available"]:
            # Любая подполоса одной конечной цепи ограничена её интегралом
            # за тем же краем. Суммируем по разным цепям и позициям, без
            # многократного счёта подполос одной позиции. Для L в поле
            # используется только 0 ≤ L ≤ A, без тепловой аппроксимации.
            tail = left["trace"]+right["trace"]
            f = 1. if shift else np.exp(min(0., (t["mu"]-hi)/a["kT"]))
            occupied = left["trace"]+f*right["trace"]
            row["matrix_limit"] = float(sum(lengths)*tail/np.sqrt(a["nz"]))
            row["number_limit"] = float(wk*a["spin"]*sum(lengths)*occupied/a["target_dimless"])
            number += row["number_limit"]
        rows.append(row)
    ok = all("number_limit" in r for r in rows)
    return dict(available=ok, rings=rows, lengths=lengths, lo=lo, hi=hi, number_limit=number if ok else None)
