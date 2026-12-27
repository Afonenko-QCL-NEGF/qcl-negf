"""Отклик числа на перенос между двумя компонентами полевой цепи БДД."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _E, _EPS, _KB, _require, _same
from .equilibrium_bdd_chain import _fermi
from .equilibrium_bdd_replay import _NUMBER, _gap
from .modular_green import _geometry
from .modular_models import DIAGONAL_BDD_IDS
from .modular_offgrid import offgrid_axis
from .modular_offset_chain import _blocks, _dispersion, _ends

_ULP = 16


def _grid(t, info):
    a, p, op = t["axes"], t["passport"], t["operator"]
    nz, ne, nk, shift = a["nz"], a["ne"], a["nk"], t["shift"]
    periods = op["periods"]
    _require(t["model"]["id"] in DIAGONAL_BDD_IDS
             and t["model"]["representation"] == "bdd_coordinates" and t["model"]["covariance"] == "D"
             and op["backend"] == "band" and op["dispersion"] == "causal" and op["quadrature"] == "centres"
             and op["tails"] == 0 and type(periods) is int and periods >= 3 and periods % 2 == 1
             and t["configuration"]["bdd_periods"] == periods, "modular group response operator")
    _require(all(type(x) is int for x in (nz, ne, nk, shift)) and nz >= 3 and nk >= 1 and 0 < abs(shift) < ne
             and all(0. < a[key] < math.inf for key in ("step", "kT", "spin", "target_dimless"))
             and t["voltage"] == shift*a["step"] and math.isfinite(t["mu"]), "modular group response axes")
    centres = np.asarray(p["energy_meV"])/(1.e3*p["E0_eV"])
    en, step = offgrid_axis(t, centres, p["width_meV"]/(1.e3*p["E0_eV"]))
    _require(len(en) == ne and len(a["wk"]) == nk and len(a["faces_nm"]) == nz+1
             and min(a["wk"]) > 0., "modular group response grid")
    _same(a["en"], en, "modular group response nodes", atol=64*_EPS*max(abs(en)))
    _same(a["step"], step, "modular group response step")
    _same(a["wk"], p["radial_weights"], "modular group response weights", rtol=32*nk*_EPS)
    _same(a["faces_nm"], p["faces_nm"], "modular group response faces", rtol=0., atol=16*_EPS*p["faces_nm"][-1])
    _same(a["spin"], p["spin"], "modular group response spin")
    _same(a["kT"], _KB*p["lattice_K"]/(_E*p["E0_eV"]), "modular group response kT")
    _same(a["target_dimless"], p["sheet_cm2"]*1.e4*p["L0_m"]**2, "modular group response target")
    # Полная проверка графа рассеяния выполняется по ядрам. Здесь
    # требуется инвариантность номера компоненты на каждом шве поля.
    n = info["groups"]
    labels = np.asarray(info["labels"])
    _require(type(n) is int and 2 <= n <= ne and labels.dtype.kind in "iu" and labels.shape == (ne,)
             and np.array_equal(np.unique(labels), np.arange(1, n+1))
             and np.array_equal(labels[:-abs(shift)], labels[abs(shift):]), "modular group response seams")
    return labels.astype(np.intp)-1


def _layout(t, max_bytes):
    a, periods = t["axes"], t["operator"]["periods"]
    z, e, k = a["nz"], a["ne"], a["nk"]
    pad = (periods//2)*abs(t["shift"])
    _require("plan" not in t or t["plan"]["pad"] == pad, "modular group response pad")
    size = 1 << (2*(e+pad)-2).bit_length()
    # Диагонали и суммы, затем пакет колец с БПФ и поверхностями.
    # Разрешаем только центральный блок z×z. Файлы входа отображены.
    fixed = 8*e*k*(16*z+32)+1024*e+16*z*k+2**16
    ring = 384*z*e+48*size*z+512*e
    unit = 16*(18*z*z+32*z+64)
    full = fixed+k*ring+min(512, e*k)*unit
    available = t.get("environment", {}).get("required_memory_bytes", full)
    # 256 МиБ — ориентир для пакета. Если одно кольцо больше,
    # сокращаем пакет до него, сохраняя явные пределы задачи.
    budget = min(available, max(256*2**20, fixed+ring+min(e, 512)*unit))
    if max_bytes is not None:
        _require(type(max_bytes) is int and max_bytes > 0, "modular group response memory limit")
        budget = min(available, max_bytes)
    _require(type(budget) is int and budget >= fixed+ring+unit, "modular group response memory")
    rings = min(k, (budget-fixed-unit)//ring)
    batch = min(512, e*rings, (budget-fixed-rings*ring)//unit)
    return dict(pad=pad, fft=size, rings=rings, batch=batch, estimated_bytes=fixed+ring*rings+unit*batch)


def _state(a, files, prefix=""):
    nz, ne, nk = a["nz"], a["ne"], a["nk"]
    u = files[prefix+"U"]
    _require(isinstance(u, np.ndarray) and u.dtype == np.float64 and u.shape == (nz,)
             and np.isfinite(u).all(), "modular group response U")
    pair = []
    for key in ("n", "p"):
        x = files[prefix+key]
        _require(isinstance(x, np.ndarray) and x.dtype == np.complex128
                 and x.shape == (nz, nz, ne, nk), "modular group response shape "+key)
        d = x.diagonal(axis1=0, axis2=1)
        _require(np.count_nonzero(x) == np.count_nonzero(d) and not d.imag.any()
                 and np.isfinite(d).all() and (d.real >= 0.).all(), "modular group response diagonal "+key)
        pair.append(d.real)
    return u, pair


def _solve(t, geometry, pair, layout, *, adjoint):
    """Два источника при одной Γ. В сопряжённом проходе второй равен I окна."""
    diagonal, links, ends = geometry
    n, p = pair
    ne, nk, nz = n.shape
    en = np.asarray(t["axes"]["en"])
    first = np.empty((ne, nk))
    second = np.empty((ne, nk, nz) if adjoint else (ne, nk))
    for k in range(0, nk, layout["rings"]):
        bands = slice(k, min(k+layout["rings"], nk))
        width = n[:, bands]+p[:, bands]
        sigma = _dispersion(width, layout["pad"], layout["fft"])
        source = np.empty((2, *width.shape))
        source[0] = n[:, bands]
        source[1] = 1. if adjoint else p[:, bands]
        chain = diagonal[:, bands], links, ends
        centre, contact = _ends(t, en, source, chain, sigma, layout["pad"])
        count = ne*width.shape[1]
        centre = centre.reshape(count, nz)
        contact = contact.reshape(2, count, 4)
        source = source.reshape(2, count, nz)
        for i in range(0, count, layout["batch"]):
            batch = slice(i, min(i+layout["batch"], count))
            _, l, b, _ = _blocks(centre[batch], contact[:, batch], source[:, batch], links, ends[0])
            row, col = np.divmod(np.arange(batch.start, batch.stop), width.shape[1])
            first[row, k+col] = l.trace(axis1=1, axis2=2).real
            d = b.diagonal(axis1=1, axis2=2).real
            second[row, k+col] = d if adjoint else d.sum(axis=1)
    _require(all(np.isfinite(x).all() and (x >= 0.).all() for x in (first, second)),
             "modular group response nonnegative Green")
    return first, second


def _bins(a, labels, trace):
    # Базис с евклидовой нормой. Толщина ячейки уже учтена в БДД,
    # множители спина, кольца и ΔE/(2π) входят в отклик ровно раз.
    w = np.asarray(a["wk"])*(a["spin"]*a["step"]/(2*math.pi*a["target_dimless"]))
    bins = np.bincount(labels, weights=trace @ w)
    _require(np.isfinite(bins).all() and (bins >= 0.).all(), "modular group response charge")
    return bins


def _check(info, errors, key, value):
    errors[key] = _gap(info[key], value, "modular group response "+key, _NUMBER)


def _gamma(n, p, width):
    rel = abs((n+p)-width)/np.maximum(width, np.finfo(float).tiny)
    err = float(rel.max())
    _require(err <= 8*_EPS and not ((width == 0.) & ((n != 0.) | (p != 0.))).any(),
             "modular group response changed width")
    return err


def _replay_pair(actual, before, change, key):
    # При компенсации используем шаг представления операндов той же
    # диагонали. Хвост одной кинетики не масштабируем другой.
    expected = before+change
    scale = np.maximum(abs(before), abs(change))
    unit = np.spacing(np.minimum(scale, 2.**1023))
    diff = abs(actual-expected)
    _require((expected >= 0.).all() and (diff <= _ULP*unit).all()
             and not ((scale == 0.) & (diff != 0.)).any(), "modular group response transfer "+key)
    return float((diff/unit).max())


def _base(t, info, inputs, apply, measured, errors):
    """Величину коррекции проверяем по числу, сами файлы по записанной доле."""
    n, p = inputs
    before = info["I_before"]
    capacity = amount = predicted = 0.
    if abs(before-1.) > 1.e-14:
        if before > 1.:
            amount = (before-1.)/before
            predicted = (measured-1.)/measured
            n, p = n/before, p+info["amount"]*n
        else:
            a = t["axes"]
            x = (np.asarray(a["en"])-t["mu"])/a["kT"]
            filled = _fermi(x)[:, None, None]*p
            empty = _fermi(-x)[:, None, None]*p
            # Здесь Σ остаётся от исходной ширины n+p. Сумма двух
            # вспомогательных источников f p и (1−f)p равна только p.
            capacity = math.fsum(apply(filled))
            _require(capacity > 0. and info["capacity"] > 0.
                     and 1.-before <= info["capacity"]*(1.+1.e-12), "modular group response capacity")
            amount = -min(1., (1.-before)/info["capacity"])
            predicted = -min(1., (1.-measured)/capacity)
            add = -info["amount"]
            n, p = n+add*filled, (1.-add)*p+add*empty
    _check(info, errors, "capacity", capacity)
    _same(info["amount"], amount, "modular group response amount", rtol=8*_EPS)
    # Около нейтральности деление на малую ёмкость плохо обусловлено.
    # Сравниваем эффект двух долей в единицах донорного листа.
    size = capacity if amount < 0. else measured
    errors["amount_charge"] = _gap(size*info["amount"], size*predicted, "modular group response dose", _NUMBER)
    _require((n >= 0.).all() and (p >= 0.).all(), "modular group response negative base")
    return n, p, capacity, predicted


def _compare(t, fresh, files, info, max_bytes):
    labels = _grid(t, info)
    layout = _layout(t, max_bytes)
    a = t["axes"]
    u, start_pair = _state(a, files)
    geometry = _geometry(t, {"used_U": u})
    errors = {}
    # Действительно поступившие n и p задают две правые части. Γ и
    # дисперсия здесь заново собраны из файлов первого полевого входа.
    l, holes = _solve(t, geometry, start_pair, layout, adjoint=False)
    start, start_p = _bins(a, labels, l), _bins(a, labels, holes)
    direct = math.fsum(start)
    _check(info, errors, "I_start", direct)
    _check(info, errors, "start", start)
    _require(abs(direct-1.) <= _NUMBER, "modular group response start number")
    result = dict(source_verified=fresh is not None, layout=layout, errors=errors,
                  I_start=direct, start=start.tolist(), start_p=start_p.tolist())
    if fresh is None:
        return result
    initial_u, initial = _state(a, fresh, "fresh_")
    _require(np.array_equal(initial_u, u), "modular group response changed U")
    width = initial[0]+initial[1]
    final_gamma = _gamma(*start_pair, width)
    original, sensitivity = _solve(t, geometry, initial, layout, adjoint=True)

    def apply(source):
        return _bins(a, labels, np.einsum("ekz,ekz->ek", sensitivity, source))

    before = _bins(a, labels, original)
    _check(info, errors, "before", before)
    _check(info, errors, "I_before", math.fsum(before))
    for key, actual, source in (("before", before, initial[0]), ("n", start, start_pair[0]),
                                ("p", start_p, start_pair[1])):
        # У дырок нет единичной нормировки. Для большого числа
        # пустых состояний дополнительно учитываем масштаб их суммы.
        limit = _NUMBER*max(1., math.fsum(actual)) if key == "p" else _NUMBER
        errors["adjoint_"+key] = _gap(actual, apply(source), "modular group response reciprocal "+key, limit)

    n, p, capacity, amount = _base(t, info, initial, apply, math.fsum(before), errors)
    total = n+p
    gamma = max(final_gamma, _gamma(n, p, width))
    # exp в двух библиотеках может отличаться в последнем разряде
    # при f p → n. У реального старта обе диагонали доступны точно.
    slack = 4*_EPS if info["amount"] < 0. else 0.
    _require(final_gamma <= info["gamma_error"] <= 8*_EPS
             and abs(gamma-info["gamma_error"]) <= slack, "modular group response gamma error")
    base = apply(n)
    _check(info, errors, "base", base)
    _check(info, errors, "I_base", math.fsum(base))
    _require(abs(math.fsum(base)-1.) <= _NUMBER, "modular group response base number")

    r = np.minimum(n, p)*np.divide(np.maximum(n, p), total, out=np.zeros_like(n), where=total > 0.)
    h = apply(r)
    _check(info, errors, "H", h)
    left, right, sign, fraction = info["a"]-1, info["b"]-1, info["sign"], info["fraction"]
    _require(all(type(info[key]) is int for key in ("a", "b", "sign"))
             and 0 <= left < len(h) and 0 <= right < len(h) and left != right
             and sign in (-1, 0, 1) and type(fraction) in (float, int) and 0. < fraction <= 1.,
             "modular group response choice")
    transfer = float(fraction*min(h[left], h[right]))
    _check(info, errors, "t", transfer)
    _require(transfer > 0. and info["t"] > 0. and min(info["H"][left], info["H"][right]) > 0.,
             "modular group response direction")
    _same(info["t"], fraction*min(info["H"][left], info["H"][right]),
          "modular group response signed mass", rtol=8*_EPS)
    # Восстановление файлов использует уже проверенные коэффициенты
    # Solver, чтобы отличить ошибку переноса от округления интеграла.
    gain = np.zeros_like(h)
    gain[left], gain[right] = sign*info["t"]/info["H"][left], -sign*info["t"]/info["H"][right]
    delta = gain[labels, None, None]*r
    ulps = dict(n=_replay_pair(start_pair[0], n, delta, "n"), p=_replay_pair(start_pair[1], p, -delta, "p"))
    measured = start-base
    expected = np.zeros_like(h)
    expected[left], expected[right] = sign*transfer, -sign*transfer
    group_err = _gap(measured, expected, "modular group response signed transfer", _NUMBER)
    _check(info, errors, "group_error", group_err)
    if sign:
        _require(sign*measured[left] > 0. and sign*measured[right] < 0.,
                 "modular group response unresolved sign")
    result.update(I_before=math.fsum(before), before=before.tolist(), I_base=math.fsum(base),
                  base=base.tolist(), H=h.tolist(), t=transfer, capacity=capacity, amount=amount, gamma_error=gamma,
                  group_error=group_err, max_error_ulp=ulps, limit_ulp=_ULP)
    return result


def verify_group_response(t, fresh, files, info, *, max_bytes=None):
    """Сверить первый отклик по группам БДД в долях донорного листа.

    На фиксированных U,Γ матрица E−H−Σ комплексно-симметрична, Gᵀ=G.
    Одна полевая цепь целиком принадлежит одной компоненте и кольцу.
    Для диагональной инжекции X с опорой в физическом окне имеем
    tr(D G X G†) = tr(X G D G†), где D равна единице в окне и нулю
    во внешних периодах. Вычисляем diag(G D G†) один раз. Вспомогательные
    направления, включая f p, используют ту же дисперсию. Прямой
    пересчёт из двух поступивших кинетик служит отдельным контролем.

    amount вычисляется из повторного измерения числа вдоль проверенного
    направления общей поправки. Сравнение amount_charge ведётся в долях
    донорного листа. Для покомпонентной проверки файлов используются
    записанные коэффициенты после сверки их физических откликов.

    При fresh=None доступны только стартовые отклики. Без предка Z
    нельзя подтвердить начальную нормировку, H и происхождение пары.
    Проверка не утверждает стационарность или полноту спектра.
    """
    try:
        with np.errstate(divide="raise", over="raise", invalid="raise", under="ignore"):
            return _compare(t, fresh, files, info, max_bytes)
    except (KeyError, AttributeError, IndexError, TypeError, ArithmeticError, np.linalg.LinAlgError) as exc:
        raise ValueError(f"invalid modular group response {exc}") from exc
