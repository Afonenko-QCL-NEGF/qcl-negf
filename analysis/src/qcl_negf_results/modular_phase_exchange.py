"""Встречные потоки LA по фактическим парам энергий и фаз."""
from __future__ import annotations

import numpy as np

from .equilibrium import _require, _same
from .modular_phase_run import OverlapKernel


def acoustic_exchange(kernel, left, right, axes, rule, *, cuts_meV=()):
    """Возвращает потоки из строки в столбец в А/см² и мощность в Вт/см².

    Внутренние суммы по кольцам допустимы только для общей меры LA.
    Пара с ненулевой разностью энергий учитывается один раз в каждом
    направлении. Внутри одного узла встречный переход отдельно не вводится.
    """
    nz, ne, nk, na = left.shape
    x, w = rule[:2]
    wk = np.asarray(axes["wk"])
    _require(right.shape == left.shape and nk == len(wk) and na == len(w) == len(x)
             and ne == len(axes["en"]) and len(kernel.group) == nk and set(kernel.group) == {1}
             and kernel.covariance.shape == (nz, 1, len(kernel.shifts), 1), "acoustic exchange axes")
    overlap = isinstance(kernel, OverlapKernel)
    if overlap:
        _require(na == kernel.phases, "acoustic exchange phases")
        _same(x, (np.arange(na)+.5)/na-.5, "acoustic midpoint rule")
        _same(w, np.full(na, 1./na), "acoustic equal weights")
    step = axes["step"]
    scale = axes["spin"]*step*axes["current_scale"]/(2*np.pi)
    delta = step*axes["energy_scale_eV"]/(na if overlap else 1)
    cuts = np.asarray(cuts_meV, dtype=float)
    _require(cuts.ndim == 1 and np.isfinite(cuts).all(), "acoustic cuts")
    split = [np.searchsorted((np.asarray(axes["en"])+s*step)*axes["energy_scale_eV"]*1.e3,
                             cuts) for s in x]
    upwards, downwards = np.zeros((2, na, na))
    gross = np.zeros((len(cuts), 2))
    onsite = np.zeros(na)
    power = np.zeros(2)
    l, p = (np.einsum("zeka,k->aze", v, wk, order="C") for v in (left, right))
    for k, shift in enumerate(kernel.shifts):
        c = kernel.covariance[:, 0, k, 0]
        if not np.any(c):
            continue
        _require(shift >= 0, "negative acoustic shift")
        for a in range(na):
            m, b = divmod(a+shift, na) if overlap else (shift, a)
            if m >= ne:
                continue
            weight = c*(w[a]*scale)
            if shift == 0:
                onsite[a] += weight @ np.einsum("ze,ze->z", l[a], p[a])
                continue
            # Из нижнего состояния при поглощении и из верхнего при испускании.
            def rates(i, j):
                u = weight @ np.einsum("ze,ze->z", l[a, :, i:j], p[b, :, i+m:j+m])
                d = weight @ np.einsum("ze,ze->z", p[a, :, i:j], l[b, :, i+m:j+m])
                return u*kernel.absorption[k], d*kernel.emission[k]

            up, down = rates(0, ne-m)
            upwards[a, b] += up
            downwards[b, a] += down
            power[0] += up*(delta*shift)
            power[1] += down*(delta*shift)
            for q, (i, j) in enumerate(zip(split[b], split[a])):
                lo, hi = max(0, i-m), min(ne-m, j)
                if lo < hi:
                    gross[q] += rates(lo, hi)
    both = upwards+downwards
    return dict(up=upwards, down=downwards, onsite=onsite, gross=gross, cuts_meV=cuts,
                incoming=both.sum(axis=0)-both.sum(axis=1),
                cross=both[~np.eye(na, dtype=bool)].sum(),
                power_up=power[0], power_down=power[1], power=power[0]-power[1])
