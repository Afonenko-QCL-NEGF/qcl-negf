"""Порядок усреднения столкновений и мощности на подцентрах общей БДД."""
from __future__ import annotations

from dataclasses import replace
import math

import numpy as np

from .equilibrium import _EPS, _require, _same
from .equilibrium_bdd_replay import _CURRENT, _MATRIX, _POWER
from .modular_kernels import _groups
from .modular_models import DIAGONAL_BDD_IDS
from .modular_offgrid import offgrid_factor
from .modular_scatter import _matrix_error, _transfer

_TOTAL = ("collision_used", "collision_fresh", "used", "fresh", "field_plus_used", "field_plus_fresh")
_TERMS = ("delta", "coordinate", "covariance_n", "covariance_p", "remainder")
_PRODUCT = ("gain", "loss", "collision", "power")
_EVENT = ("elastic", "absorption", "emission", "absorption_power", "emission_power", "pair_power")
_NORM = ("n", "p", "width")
_PARTS = ("resolved", "mean")
_ROOT = {"factor", "ne", "shift", "left_current", "field", *_PARTS, "used", "fresh", "commute", "channels"}
_AMPS = {"collision_used", "collision_fresh", "left_current", "collision", "gain", "loss",
         "elastic", "absorption", "emission"}
_ELEMENTS = 2**15


def _compare(value, expected, key, label, *, scale=0.):
    """Поразмерная абсолютная проверка и учёт вычитания больших потоков."""
    limit = _MATRIX if key in _NORM else _CURRENT if key in _AMPS else _POWER
    gap = abs(value-expected)
    _require(math.isfinite(gap) and math.isfinite(scale)
             and gap <= limit+_MATRIX*max(abs(value), abs(expected), abs(scale)),
             "modular phase power "+label+" "+key)
    return float(gap)


def _numbers(row, names, label, *, exact=True):
    _require(type(row) is dict and (not exact or row.keys() == set(names))
             and all(type(row.get(k)) is float and math.isfinite(row[k]) for k in names),
             "modular phase power "+label)


def _terms(row, delta, label, *, channel=False):
    _numbers(row, _TERMS, label, exact=not channel)
    _compare(row["delta"], delta, "delta", label)
    value = row["delta"]-row["coordinate"]-row["covariance_n"]-row["covariance_p"]
    _compare(row["remainder"], value, "remainder", label)


def _commute(row):
    _numbers(row, _NORM, "commute")
    _require(all(0. <= x <= _MATRIX for x in row.values()), "modular phase power commutation")


def _channel(row, saved, name, energy, quanta):
    _require(type(row) is dict and row.keys() == {*_PARTS, *_TERMS, "commute"}, "modular phase power "+name)
    for mode in _PARTS:
        p = row[mode]
        _numbers(p, _PRODUCT+_EVENT, name+" "+mode)
        total = p["elastic"]+p["absorption"]+p["emission"]
        scale = max(p["gain"], p["loss"])
        _compare(p["gain"], total, "gain", name, scale=scale)
        _compare(p["loss"], total, "loss", name, scale=scale)
        _compare(p["collision"], p["gain"]-p["loss"], "collision", name, scale=scale)
        _compare(p["collision"], 0., "collision", name, scale=scale)
        _compare(p["pair_power"], p["absorption_power"]-p["emission_power"], "pair_power", name,
                 scale=abs(p["absorption_power"])+abs(p["emission_power"]))
        _compare(p["power"], p["pair_power"], "power", name, scale=energy*scale)
        if 0. not in quanta:
            _compare(p["elastic"], 0., "elastic", name)
        for direction in ("absorption", "emission"):
            if quanta == [0.]:
                _compare(p[direction], 0., direction, name)
            if len(quanta) == 1:
                # Для LO энергия события фиксирована, а у чисто
                # упругого канала обе направленные мощности нулевые.
                key = direction+"_power"
                _compare(p[key], p[direction]*quanta[0], key, name)
    for key in _PRODUCT+_EVENT:
        source = saved if key in _PRODUCT else saved["pairs"]
        reference = source["power" if key == "pair_power" else key]
        _compare(row["resolved"][key], reference, key, name)
    _terms(row, row["resolved"]["power"]-row["mean"]["power"], name, channel=True)
    _commute(row["commute"])


def _schema(t):
    a, q, op = t["axes"], t["phase_power"], t["operator"]
    s = offgrid_factor(t)
    ne, shift = a["ne"], t["shift"]
    model = t["model"]
    _require(t["request"].get("phase_power") is True and s > 1 and op["offgrid"] == s
             and model["id"] in DIAGONAL_BDD_IDS
             and model["covariance"] == "D" and model["representation"] == "bdd_coordinates"
             and t["request"].get("check_pairs", True) is True and t["iteration"]["check_pairs"] is True
             and op["quadrature"] == "centres" and op["dispersion"] == "causal" and op["backend"] == "band"
             and type(ne) is int and ne % s == 0 and type(shift) is int and 0 < abs(shift) < ne
             and shift == s*t["request"]["shift"] and t["voltage"] == shift*a["step"],
             "modular phase power operator")
    _require(type(q) is dict and q.keys() == _ROOT and all(type(q[k]) is int for k in ("factor", "ne", "shift"))
             and (q["factor"], q["ne"], q["shift"]) == (s, ne, shift)
             and type(q["channels"]) is dict and q["channels"] and t["channels"].keys() == q["channels"].keys(),
             "modular phase power header")
    _numbers(q, ("field", "left_current"), "field", exact=False)
    voltage = t["voltage"]*a["energy_scale_eV"]
    _compare(q["field"], voltage*q["left_current"], "field", "left")
    _compare(q["field"], t["metrics"]["field"], "field", "metrics")
    for mode in _PARTS:
        _numbers(q[mode], _TOTAL, mode)
        for side in ("used", "fresh"):
            _compare(q[mode]["field_plus_"+side], q["field"]+q[mode][side], "field_plus_"+side, mode)
    for key in _TOTAL:
        _compare(q["resolved"][key], t["metrics"][key], key, "metrics")
    for side in ("used", "fresh"):
        _terms(q[side], q["resolved"][side]-q["mean"][side], side)
    _commute(q["commute"])
    energy = (max(map(abs, a["en"]))+.5*abs(t["voltage"]))*a["energy_scale_eV"]
    for name, row in q["channels"].items():
        shifts = t["kernel_witness"][name]["shifts"]
        _require(type(shifts) is list and shifts and all(type(m) is int and 0 <= m < ne and not m % s
                                                       for m in shifts), "modular phase power partners "+name)
        quanta = [m*a["step"]*a["energy_scale_eV"] for m in shifts]
        _channel(row, t["channels"][name], name, energy, quanta)
    for mode in _PARTS:
        parts = [row[mode] for row in q["channels"].values()]
        for key, direct in (("fresh", "power"), ("collision_fresh", "collision")):
            _compare(q[mode][key], math.fsum(p[direct] for p in parts), key, "channels")


def verify_phase_power_schema(t):
    """Проверить структуру отчёта, размерности и тождества без чтения массивов предка."""
    try:
        _schema(t)
    except (KeyError, AttributeError, IndexError, TypeError, ArithmeticError) as exc:
        raise ValueError(f"invalid modular phase power summary {exc}") from exc


def _axes(t, files, kernels):
    s, a = offgrid_factor(t), t["axes"]
    z, ne, nk = a["nz"], a["ne"], a["nk"]
    _require(all(type(i) is int and i > 0 for i in (z, ne, nk))
             and all(0. < a[k] < math.inf for k in ("spin", "step", "kT", "current_scale", "energy_scale_eV"))
             and len(a["wk"]) == nk and all(0. < v < math.inf for v in a["wk"]),
             "modular phase power scales")
    en = np.asarray(a["en"])
    _require(en.shape == (ne,) and np.all(np.diff(en) > 0.), "modular phase power energy")
    _same(np.diff(en), np.full(ne-1, a["step"]), "modular phase power spacing", atol=128*_EPS*max(abs(en)))
    for name in ("L", "P", "used_n", "used_p", "fresh_n", "fresh_p", "face_current"):
        x = files[name]
        face = name == "face_current"
        _require(isinstance(x, np.ndarray) and x.dtype == (np.float64 if face else np.complex128)
                 and x.shape == ((z+1, ne, nk) if face else (z, z, ne, nk)), "modular phase power files "+name)
    _require(kernels.keys() == t["channels"].keys(), "modular phase power kernels")
    for name, k in kernels.items():
        group, pairs = _groups(t["model"], name, nk)
        _require(k.group == group and len(k.shifts) == len(k.emission) == len(k.absorption) > 0
                 and all(type(m) is int and 0 <= m < ne and not m % s for m in k.shifts)
                 and all(0. <= w < math.inf for w in (*k.emission, *k.absorption))
                 and k.shifts == t["kernel_witness"][name]["shifts"]
                 and k.probes is None and k.covariance.shape == (z, 1, len(k.shifts), pairs)
                 and k.covariance.dtype == np.float64 and np.isfinite(k.covariance).all()
                 and np.min(k.covariance) >= 0., "modular phase power partners "+name)
        for m, em, ab in zip(k.shifts, k.emission, k.absorption, strict=True):
            ratio = math.exp(-m*a["step"]/a["kT"])
            _require(abs(ab-em*ratio) <= 256*_EPS*max(em, ab), "modular phase power thermal "+name)
    centre = en[s//2::s].repeat(s)
    offset = (en-centre)*a["energy_scale_eV"]
    return s, (en-.5*t["voltage"])*a["energy_scale_eV"], offset


def _mean(x, s):
    """Энергия — третья ось. Соседние s узлов имеют равные веса."""
    return x.reshape(*x.shape[:2], -1, s, *x.shape[3:]).mean(axis=3)


def _diagonal_sources(files, sl):
    """Штатный допуск на минимум диагонали отдельно для каждого узла."""
    for key in ("used_n", "used_p", "fresh_n", "fresh_p"):
        x = files[key][sl]
        d = x.diagonal(axis1=0, axis2=1)
        scale = np.maximum(abs(d.real).max(axis=1), np.finfo(float).tiny)
        _require(np.count_nonzero(x) == np.count_nonzero(d) and not d.imag.any()
                 and np.isfinite(d).all() and (d.real.min(axis=1)/scale >= -_MATRIX).all(),
                 "modular phase power diagonal "+key)


def _traces(n, p, l, b, energy, weight):
    gain = np.einsum("ijt,ijt->t", n.conj(), b).real
    loss = np.einsum("ijt,ijt->t", p.conj(), l).real
    flow = gain-loss
    return weight*np.array([gain.sum(), loss.sum(), flow.sum(), flow @ energy]), flow


def _covariance(x, y, x_mean, y_mean, s):
    # Вычисляем обе ковариации непосредственно, не как остаток баланса.
    dx = x.reshape(*x.shape[:2], -1, s)-x_mean[:, :, :, None]
    dy = y.reshape(*y.shape[:2], -1, s)-y_mean[:, :, :, None]
    return np.einsum("ijef,ijef->e", dx.conj(), dy).real


def _products(acc, pair, averaged, measured, energy, offset, weight, s):
    n, p = pair
    l, b, lm, bm = measured
    mid = energy[s//2::s]
    nm, pm = _mean(n, s), _mean(p, s)
    fine, flow = _traces(n, p, l, b, energy, weight)
    coarse = (nm, pm) if averaged is None else averaged
    avg, _ = _traces(*coarse, lm, bm, mid, s*weight)
    acc[0] += fine
    acc[1] += avg
    acc[2, 0] += weight*(offset @ flow)
    acc[2, 1] += weight*(mid @ _covariance(n, b, nm, bm, s))
    acc[2, 2] -= weight*(mid @ _covariance(p, l, pm, lm, s))
    return nm, pm


def _norms(acc, means, restored, wk):
    n, p = means
    a, b = restored
    for row, x, y in zip(acc, (n, p, n+p), (a, b, a+b), strict=True):
        diff = x-y
        row += wk*np.array([np.vdot(v, v).real for v in (x, y, diff)])


def _ratios(acc):
    _require(np.isfinite(acc).all() and (acc >= 0.).all(), "modular phase power norms")
    ratios = {key: math.sqrt(d/max(x, y, np.finfo(float).tiny)) for key, (x, y, d) in zip(_NORM, acc, strict=True)}
    _commute(ratios)
    return ratios


def _delta(acc):
    delta = float(acc[0, 3]-acc[1, 3])
    z, n, p = acc[2, :3].tolist()
    return dict(delta=delta, coordinate=z, covariance_n=n, covariance_p=p, remainder=delta-z-n-p)


def _rates(events, quanta):
    elastic, absorption, emission = events.sum(axis=0).tolist()
    up = float(quanta @ events[:, 1])
    down = float(quanta @ events[:, 2])
    return dict(elastic=elastic, absorption=absorption, emission=emission, absorption_power=up,
                emission_power=down, pair_power=up-down)


def _measure(t, files, kernels):
    s, energy, offset = _axes(t, files, kernels)
    a = t["axes"]
    nz, ne, wk = a["nz"], a["ne"], a["wk"]
    scale = a["spin"]*a["step"]*a["current_scale"]/(2*math.pi)
    # Сдвиг происходит на целое число исходных ячеек. На грубой
    # опоре меняем только единицу индекса. Физические ядра, кольца
    # и запрет переходов за край одинаковы в обоих произведениях.
    coarse = {name: replace(k, shifts=[m//s for m in k.shifts]) for name, k in kernels.items()}
    mean = {key: _mean(files[key], s) for key in ("L", "P")}
    events = {name: np.zeros((2, len(k.shifts), 3)) for name, k in kernels.items()}
    acc = {name: np.zeros((3, 4)) for name in (*kernels, "used", "fresh")}
    norms = {name: np.zeros((3, 3)) for name in (*kernels, "fresh")}
    full = np.zeros((3, 3))
    relative = {"n": 0., "p": 0.}
    left = 0.
    # Блок всегда содержит целые ячейки. Помимо двух матриц средних
    # сохраняем только текущие суммы и один канал на обоих разрешениях.
    cells = max(1, _ELEMENTS//(nz*nz*s))
    for ko, weight in enumerate(wk):
        for start in range(0, ne//s, cells):
            stop = min(start+cells, ne//s)
            sl, mid = np.s_[:, :, start*s:stop*s, ko], np.s_[:, :, start:stop, ko]
            _diagonal_sources(files, sl)
            e, de = energy[start*s:stop*s], offset[start*s:stop*s]
            local = (files["L"][sl], files["P"][sl], mean["L"][mid], mean["P"][mid])
            faces = files["face_current"][:, start*s:stop*s, ko]
            _require(np.isfinite(faces).all(), "modular phase power faces")
            left += scale*weight*float(faces[0].sum())
            total = [np.zeros_like(local[0]), np.zeros_like(local[1])]
            average = [np.zeros_like(local[2]), np.zeros_like(local[3])]
            for name, kernel in kernels.items():
                pair = _transfer(files, kernel, wk, ko, start*s, stop*s, scale, events[name][0])
                joint = _transfer(mean, coarse[name], wk, ko, start, stop, s*scale, events[name][1])
                for j in (0, 1):
                    total[j] += pair[j]
                    average[j] += joint[j]
                means = _products(acc[name], pair, joint, local, e, de, scale*weight, s)
                _norms(norms[name], means, joint, weight)
            for key, calculated in zip(("n", "p"), total, strict=True):
                gap = _matrix_error(files["fresh_"+key][sl], calculated, key)
                relative[key] = max(relative[key], gap)
            for side in ("used", "fresh"):
                pair = files[side+"_n"][sl], files[side+"_p"][sl]
                means = _products(acc[side], pair, None, local, e, de, scale*weight, s)
                if side == "fresh":
                    _norms(full, pair, total, weight)
                    _norms(norms[side], means, average, weight)
    if "current" in files:
        _compare(left, files["current"][0], "left_current", "faces")
    field = left*t["voltage"]*a["energy_scale_eV"]
    result = dict(factor=s, ne=ne, shift=t["shift"], left_current=left, field=field,
                  used=_delta(acc["used"]), fresh=_delta(acc["fresh"]), commute=_ratios(norms["fresh"]), channels={})
    for j, mode in enumerate(_PARTS):
        values = {}
        for key in ("used", "fresh"):
            values["collision_"+key] = float(acc[key][j, 2])
            values[key] = float(acc[key][j, 3])
            values["field_plus_"+key] = field+values[key]
        result[mode] = values
    for name, k in kernels.items():
        row = dict(_delta(acc[name]), commute=_ratios(norms[name]))
        quanta = np.asarray(k.shifts)*(a["step"]*a["energy_scale_eV"])
        for j, mode in enumerate(_PARTS):
            direct = dict(zip(_PRODUCT, acc[name][j].tolist(), strict=True))
            row[mode] = dict(direct, **_rates(events[name][j], quanta))
        result["channels"][name] = row
    return result, relative, _ratios(full)


def _differences(saved, actual, worst, path=""):
    for key, x in actual.items():
        y = saved[key]
        label = f"{path}.{key}" if path else key
        if type(x) is dict:
            _differences(y, x, worst, label)
        elif type(x) is int:
            _require(x == y, "modular phase power "+label)
        else:
            unit = "relative" if key in _NORM else "A_cm2" if key in _AMPS else "W_cm2"
            diff = _compare(y, x, key, path)
            worst[unit] = max(worst.get(unit, 0.), diff)


def verify_phase_power(t, files, kernels):
    """Сверить последний шаг с фактическими L,P и исходными ядрами.

    Контроль сравнивает два порядка усреднения на одной опоре. Средние
    отклики служат аргументами билинейных форм, без подстановки в Дайсон.
    Полнота энергетического окна и сходимость здесь не проверяются.
    """
    try:
        verify_phase_power_schema(t)
        with np.errstate(divide="raise", over="raise", invalid="raise", under="ignore"):
            result, relative, full = _measure(t, files, kernels)
        worst = {}
        _differences(t["phase_power"], result, worst)
        return dict(status="checked", coverage_verified=False, fresh_relative=relative, fresh_weighted=full,
                    max_error=worst, **result)
    except (KeyError, AttributeError, IndexError, TypeError, ArithmeticError) as exc:
        raise ValueError(f"invalid modular phase power {exc}") from exc
