"""Сравнение двух интегралов спектра и двух измерений массы в каждой ячейке."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _require
from .modular_observables import projector

_ELEMENTS = 2**16


def _norm(block):
    """Норма Фробениуса каждой матрицы с защитой от переполнения и потери малых хвостов."""
    magnitude = np.abs(block)
    scale = magnitude.max(axis=(1, 2))
    magnitude /= np.where(scale == 0., 1., scale)[:, None, None]
    np.square(magnitude, out=magnitude)
    return scale*np.sqrt(magnitude.sum(axis=(1, 2)))


def _inputs(t, arrays):
    a = t["axes"]
    nz, ne, nk, step = a["nz"], a["ne"], a["nk"], a["step"]
    _require(all(type(i) is int and i > 0 for i in (nz, ne, nk)) and type(step) in (float, np.float64)
             and math.isfinite(step) and step/(2*math.pi) > 0, "modular cell mass axes")
    for key, x in arrays.items():
        _require(isinstance(x, np.ndarray) and x.dtype == np.dtype(np.complex128)
                 and x.shape == (nz, nz, ne, nk), "modular cell mass shape or type "+key)
    _require("projector_re" in t and "projector_im" in t, "modular cell mass projector missing")
    pi = projector(t)
    scale = float(_norm(pi[None])[0])
    _require(math.isfinite(scale) and scale > 0., "modular cell mass projector norm")
    return scale, float(step)


def _read(arrays, part, name):
    x = arrays[name][part].transpose(2, 0, 1)
    _require(np.isfinite(x).all(), "modular cell mass nonfinite "+name)
    return x


def count_weak_cells(t, files, high):
    """Посчитать ячейки с малой нормой Γ и заметной массой верхнего порядка.

    Этот признак может пропустить узкое собственное направление на фоне широкого.
    """
    arrays = dict(high=high, used_n=files.get("used_n"), used_p=files.get("used_p"))
    scale, step = _inputs(t, arrays)
    nz, _, ne, nk = high.shape
    block = max(1, _ELEMENTS//(nz*nz))
    threshold = math.sqrt(np.finfo(float).eps)*step
    weak = 0
    for k in range(nk):
        for start in range(0, ne, block):
            part = np.s_[:, :, start:min(ne, start+block), k]
            width = _norm(_read(arrays, part, "used_n")+_read(arrays, part, "used_p"))
            mass = _norm(_read(arrays, part, "high"))
            _require(np.isfinite(width).all() and np.isfinite(mass).all(), "modular cell mass weak width")
            weak += int(np.count_nonzero((width <= threshold) & (mass > 1.e-10*scale)))
    return weak


def _slice(arrays, part, weight):
    reference = _read(arrays, part, "high")
    guard = _norm(_read(arrays, part, "low")-reference)
    mass = _norm((_read(arrays, part, "L")+_read(arrays, part, "P"))*weight-reference)
    g = _read(arrays, part, "G")
    green = _norm((g-g.conj().swapaxes(1, 2))*(1j*weight)-reference)
    skew = _norm(reference-reference.conj().swapaxes(1, 2))
    # Как в Hermitian(A) в Julia, спектр по верхней половине. Дефект
    # эрмитовости вычисляем по исходным обеим половинам независимо.
    lowest = np.linalg.eigvalsh(reference, UPLO="U")[:, 0]
    _require(all(np.isfinite(v).all() for v in (guard, mass, green, skew, lowest)),
             "modular cell mass nonfinite measurement")
    return guard, mass, green, skew, lowest


def verify_cell_mass(t, files, low, high):
    """Измерить расхождения по кольцам на массе dE/(2π) без спина и радиальных весов.

    Число узлов не влияет на объём временных массивов. В peak индексы с
    единицы, при равенстве сохраняется первая пара в порядке колец и энергий.
    Согласие показателей само по себе не доказывает полноту покрытия.
    """
    arrays = dict(low=low, high=high, G=files.get("G"), L=files.get("L"), P=files.get("P"))
    scale, step = _inputs(t, arrays)
    weight = step/(2*math.pi)
    nz, _, ne, nk = high.shape
    block = max(1, _ELEMENTS//(nz*nz))
    worst = np.zeros(3)
    minimum, hermitian = math.inf, 0.
    peak = dict(e=1, k=1, value=0.)
    for k in range(nk):
        total, correction = np.zeros(3), np.zeros(3)
        for start in range(0, ne, block):
            part = np.s_[:, :, start:min(ne, start+block), k]
            guard, mass, green, skew, lowest = _slice(arrays, part, weight)
            # Внутри кольца складываем нормы до возможной компенсации
            # соседних энергий. Не держим ни кольцо, ни класс целиком.
            delta = np.array([math.fsum(v) for v in (guard, mass, green)])-correction
            updated = total+delta
            correction = (updated-total)-delta
            total = updated
            minimum = min(minimum, float(lowest.min()))
            hermitian = max(hermitian, float(skew.max())/scale)
            j = int(mass.argmax())
            value = float(mass[j])/scale
            if value > peak["value"]:
                peak = dict(e=start+j+1, k=k+1, value=value)
        worst = np.maximum(worst, total/scale)
    _require(np.isfinite(worst).all() and math.isfinite(hermitian), "modular cell mass aggregate")
    return dict(guard_error=float(worst[0]), mass_error=float(worst[1]), green_error=float(worst[2]),
                minimum_psd=minimum, hermitian_error=hermitian, peak=peak)
