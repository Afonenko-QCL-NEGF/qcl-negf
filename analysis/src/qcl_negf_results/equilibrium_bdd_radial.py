"""Проверка фактического входа Дайсона после переноса по площади колец."""

from __future__ import annotations

import hashlib
import math

import numpy as np

from .equilibrium import _require, _values


def _partition(parent, children, weights):
    for edges in (parent, children):
        _require(edges.ndim == 1 and edges.size >= 2 and edges.dtype.kind == "f"
                 and edges[0] == 0 and np.all(np.diff(edges) > 0),
                 "BDD radial edges")
    cuts = np.searchsorted(children, parent)
    _require(parent[-1] == children[-1] and np.array_equal(children[cuts], parent),
             "BDD nested radial partition")
    _require(np.array_equal(weights, np.diff(children)/(4*math.pi))
             and np.all(weights > 0), "BDD radial measure")
    return cuts


def _source_hashes(array, cuts, weights, parent):
    """Проверить копирование среднего без второго полного массива."""
    separate = hashlib.sha256()
    averaged = hashlib.sha256()
    for j, (lo, hi) in enumerate(zip(cuts, cuts[1:])):
        total = (parent[j+1]-parent[j])/(4*math.pi)
        mean = np.zeros(array.shape[1:], dtype="<c16")
        for i in range(lo, hi):
            ring = np.ascontiguousarray(_values(array[i]))
            separate.update(ring)
            mean += ring*(weights[i]/total)
        _require(np.isfinite(mean).all(), "BDD radial average")
        for _ in range(lo, hi):
            averaged.update(mean)
    return separate.hexdigest(), averaged.hexdigest()


def verify_radial_sources(parent, children, weights, fresh, separate, folded):
    """Сверить отпечатки входов двух свободных подстановок на одних листьях.

    Границы заданы в (k L₀)². Значения fresh['r','n','p','h'] передаются
    как ComplexF64 в порядке (кольцо, энергия, столбец, строка), U как
    Float64 по координатам. Для каждого входа separate и folded нужны
    SHA-256 по этим же пяти ключам в байтовом порядке little-endian.

    Проверяется именно порядок операций переноса Solver на одной мере.
    Результат содержит имена изменённых источников и ничего не утверждает
    о сходимости Дайсона или об ошибке интегрирования по радиусу.
    """
    parent, children, weights = map(_values, (parent, children, weights))
    cuts = _partition(parent, children, weights)
    for record in (fresh, separate, folded):
        _require(set(record) == set("rnphU"), "BDD radial fields")
    u = _values(fresh["U"])
    _require(u.dtype == "<f8" and u.ndim == 1 and u.size > 0, "BDD radial potential")
    _require(separate["U"] == folded["U"] == hashlib.sha256(u.tobytes()).hexdigest(),
             "BDD radial potential digest")
    shape = np.shape(fresh["r"])
    _require(len(shape) == 4 and shape[0] == len(weights)
             and shape[1] > 0 and shape[2] == shape[3] > 0, "BDD radial shape")
    changed = []
    for key in "rnph":
        array = np.asarray(fresh[key])
        _require(array.shape == shape and array.dtype == "<c16",
                 f"BDD radial array {key}")
        raw, mean = _source_hashes(array, cuts, weights, parent)
        _require(raw == separate[key] and mean == folded[key], f"BDD radial digest {key}")
        if raw != mean:
            changed.append(key)
    return tuple(changed)


def verify_radial_products(rule, stride, energy_scale_eV, products, collision, power, *,
                           current_atol=1.e-7, power_atol=1.e-9, uniform=False):
    """Проверить продукты одного источника по энергии до суммирования.

    products[kind][quantity] имеет оси (энергия, родитель). Для сводки
    по радиусу передайте одну колонку. collision — независимый вектор
    тока столкновений в А/см², power — его первый момент в Вт/см².
    uniform означает постоянство источников внутри каждого родителя.
    """
    count = rule["length"]
    _require(type(count) is int and count > 0 and type(rule["first"]) is int
             and type(stride) is int and abs(stride) < count and type(uniform) is bool,
             "BDD radial energy axis")
    for x in (energy_scale_eV, rule["step"], current_atol, power_atol):
        _require(type(x) in (float, int) and math.isfinite(x) and x > 0, "BDD radial scale")
    phase = rule["phase"]
    _require(type(phase) in (float, int) and 0 <= phase < 1, "BDD radial phase")
    energy = (np.arange(count) + rule["first"] + phase - stride/2)*rule["step"]*energy_scale_eV
    kinds = ("joint", "separate", "covariance")
    _require(set(products) == set(kinds) and all(set(products[k]) == {"collision", "power"}
                                                  for k in kinds), "BDD radial products")
    shape = np.shape(products["joint"]["collision"])
    _require(len(shape) == 2 and shape[0] == count and shape[1] > 0, "BDD radial products shape")

    def real_array(value, dims):
        a = _values(value, dims)
        _require(a.dtype.kind == "f", "BDD radial real products")
        return a

    def check(delta, atol, label):
        _require(np.max(np.abs(delta)) <= atol, "BDD radial " + label)

    c = real_array(collision, (count,))
    w = real_array(power, ())
    j, s, d = (real_array(products[k]["collision"], shape) for k in kinds)
    check(j-s-d, current_atol, "covariance")
    if uniform:
        check(d, current_atol, "uniform source")
    check(j.sum(axis=1)-c, current_atol, "collision")
    moments = {}
    for key, values in zip(kinds, (j, s, d), strict=True):
        m = real_array(products[key]["power"], shape)
        check(m-energy[:, None]*values, power_atol, "first moment " + key)
        moments[key] = m
    check(moments["joint"]-moments["separate"]-moments["covariance"], power_atol, "power covariance")
    check(moments["joint"].sum()-w, power_atol, "integrated power")
    check(energy @ c-w, power_atol, "collision power")
    return dict(covariance_A_cm2=float(d.sum()), covariance_W_cm2=float(moments["covariance"].sum()),
                covariance_L1_A_cm2=float(np.abs(d).sum()),
                covariance_L1_W_cm2=float(np.abs(moments["covariance"]).sum()))
