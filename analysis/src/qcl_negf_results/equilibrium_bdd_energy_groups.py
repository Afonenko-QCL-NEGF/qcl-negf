"""Независимый обход переходов по всем рабочим энергиям одной позиции БДД."""
from __future__ import annotations

from collections import deque

import numpy as np

from .equilibrium import _require
from .equilibrium_bdd_checkpoint import identical


def _components(n, offsets):
    """Без сжатия по остаткам и без переноса с правого конца окна на левый."""
    labels = [0]*n
    count = 0
    for i in range(n):
        if labels[i]:
            continue
        count += 1
        labels[i] = count
        queue = deque([i])
        while queue:
            j = queue.popleft()
            for h in offsets:
                for k in (j-h, j+h):
                    if 0 <= k < n and not labels[k]:
                        labels[k] = count
                        queue.append(k)
    return labels, count


def verify_groups(saved, passport, n, stride, shifts):
    """Сдвиги уже приведены к шагу электронной энергии на проверяемой оси."""
    acoustic = passport["acoustic"]
    active = acoustic["active"]
    ng = len(shifts)-1
    _require(type(n) is int and n > 0 and type(stride) is int and abs(stride) < n
             and ng == acoustic["shifts"]+1 == len(acoustic["emission"]) == len(acoustic["absorption"])
             and all(type(j) is int and 0 <= j < ng for j in active) and active == sorted(set(active))
             and all(type(h) is int and h >= 0 for h in shifts), "BDD energy groups input")
    material = passport["resolved_physics"]["physical"]
    # При положительной дозе в нулевой блок входит диагональ II.
    _require(any(v > 0 for v in passport["donor_cells_cm2"]), "BDD energy groups donor")
    polar = 1/material["high_frequency_relative_permittivity"]-1/material["static_relative_permittivity"]
    _require(polar >= 0, "BDD energy groups LO")
    mask = [True] + [j in active and acoustic["emission"][j]+acoustic["absorption"][j] > 0
                     for j in range(1, ng)] + [polar > 0]
    offsets = {h for h, b in zip(shifts, mask, strict=True) if b and 0 < h < n}
    if stride:
        offsets.add(abs(stride))
    offsets = sorted(offsets)
    period = offsets[0] if offsets else n
    labels, count = _components(n, offsets)
    expected = dict(n=n, stride=stride, active=mask, shifts=shifts, offsets=offsets,
                    period=period, groups=count, labels=labels[:period])
    _require(identical(saved, expected) and all(labels[i] == saved["labels"][i % period]
                                               for i in range(n)), "BDD energy groups graph")
    return expected


def check_vertices(saved, vertices):
    """Сопоставить маску со взвешенными вершинами независимой подстановки."""
    blocks, _, _ = vertices
    # В Python порядок II, LO, затем только активные LA. Ненулевой
    # сдвиг LA может совпадать с LO, но остаётся отдельным блоком.
    offsets = saved["shifts"]
    expected = [h for h, b in zip(offsets[1:-1], saved["active"][1:-1], strict=True) if b]
    used = [h for h, _, values in blocks[2:] if h and np.any(values)]
    _require(used == expected and blocks[0][0] == 0 and np.any(blocks[0][2])
             and blocks[1][0] == offsets[-1] and bool(np.any(blocks[1][2])) is saved["active"][-1],
             "BDD energy groups weighted vertices")
