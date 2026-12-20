"""Независимая сверка последнего полевого состояния БДД на одной сетке."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _gauss_flux, _require, _same, _values
from .equilibrium_bdd_chain import _fermi, _minimum, field_chain
from .equilibrium_bdd_direct import field_fresh
from .equilibrium_matsubara import _poisson, _relative

# Точность воспроизведения одного результата. Условия физической
# приёмки поля применяются отдельно, в том числе к незавершённым решениям.
_NUMBER = 1e-10
_CURRENT = 1e-6  # А/см²
_POWER = 1e-9  # Вт/см²
_MATRIX = 1e-10
_RATE = 1e-8  # По норме самого блока кинетики, включая пустой хвост.
_CHARGE = ("number", "thermal", "correction", "direct_number", "direct_difference")
_AMPS = ("spread", "seam_L1", "continuity_L1", "collision_used", "collision_fresh")


def _gap(saved, actual, label, limit, *, summed=False):
    a = _values(actual)
    b = _values(saved, a.shape)
    _require(b.dtype.kind in "fiu", "BDD real "+label)
    delta = abs(a-b)
    error = float(delta.sum() if summed else delta.max())
    _require(error <= limit, "BDD replay "+label)
    return error


def _comparison(saved, actual, limit, *, summed=()):
    return max(_gap(saved[key], value, key, limit, summed=key in summed)
               for key, value in actual.items())


def _poisson_step(p, used, fresh, profile, field, row):
    """Проверяем сам шаг U и оба остатка для одного и того же заряда."""
    step, before = _poisson(p, used, profile)
    if fresh is None:
        fresh, error = used+step, 0.
    else:
        error = _gap(fresh, used+step, "fresh U", _MATRIX)
    sheet = np.asarray(profile)*(p["sheet_cm2"]*1e4*p["L0_m"]**2)
    after = _gauss_flux(p, fresh*(1e3*p["E0_eV"]), sheet)
    result = {key: before[key] for key in ("r_P", "mean", "delta_U", "neutrality")}
    result["linear"] = after["r_P"]
    bounds = {"r_P": before["r_P_roundoff_bound"], "linear": after["r_P_roundoff_bound"]}
    observations = (field["gauss"], row) if field is not None else (row,)
    for saved in observations:
        for key, value in result.items():
            _gap(saved[key], value, key, _MATRIX+bounds.get(key, 0.))
    result["r_P_roundoff_bound"] = bounds["r_P"]
    return result, error


def replay_prepared(t, cfg, measure, files):
    """Сверяем сохранённый вход со строкой передачи, включая ток до первого свободного шага."""
    f = t["matsubara"]["continuation"]
    row = f["history"][0] if f["resume"] else next(
        r for r in reversed(f["history"]) if r["mode"] == "prepare")
    state = {k: files["bdd_prepared_"+k] for k in "rnphU"}
    # Подготовленная точка содержит только used. Сравнимы только
    # величины, которым не нужна свежая подстановка рассеяния.
    green, report = field_chain(t, cfg, measure, files, lower=files["bdd_lower"],
                                used=state, fresh=state, references=False)
    del green
    charge = report["charge"]
    measured = {k: charge[k] for k in ("number", "direct_number", "direct_difference")}
    err_n = _comparison(row, measured, _NUMBER)
    seen = report["currents"]
    current = seen["current"][0]
    amps = {k: seen["balance"][k] for k in _AMPS if k != "collision_fresh"}
    watts = {k: seen["balance"][k] for k in ("energy_continuity", "seam_power", "field",
                                             "used", "field_plus_used")}
    if "window_rule" in f:
        watts["flux"] = seen["flux"][0]
    err_j = _comparison(row, dict(amps, current=current), _CURRENT)
    err_w = _comparison(row, watts, _POWER)
    gauss, _ = _poisson_step(t["passport"], state["U"], None, charge["profile"], None, row)
    return dict(step=row["step"], mode=row["mode"], charge=measured, gauss=gauss,
                current_A_cm2=current, inverse=report["inverse"],
                errors=dict(charge=err_n, current_A_cm2=err_j, power_W_cm2=err_w))


def _observables(field, row, report, channels):
    """Профиль до суммы по кольцам, токи, шов, обе коллизии и их моменты."""
    charge = report["charge"]
    short = {key: charge[key] for key in _CHARGE}
    err_n = (_comparison(field["charge"], charge, _NUMBER, summed=("profile", "by_ring"))
             if field is not None else 0.)
    measured = {key: charge[key] for key in ("number", "direct_number", "direct_difference")}
    err_n = max(err_n, _comparison(row, measured, _NUMBER))
    seen = report["currents"]
    # Julia печатает матрицы как список столбцов, в том же порядке, что field_chain.
    amperes = {key: seen[key] for key in ("current", "direct", "seam", "collision")}
    err_j = _gap(row["current"], seen["current"][0], "current", _CURRENT)
    err_w = _gap(row["flux"], seen["flux"][0], "flux", _POWER) if "flux" in row else 0.
    sources = [row]
    if field is not None:
        saved = field["currents"]
        err_j = max(err_j, _comparison(saved, amperes, _CURRENT, summed=("seam", "collision")))
        err_w = max(err_w, _gap(saved["flux"], seen["flux"], "flux", _POWER))
        sources.append(saved["balance"])
    if "flux" in row or (field is not None and "flux_rule" in field):
        audit = report["flux_audit"]
        _require(audit["complex_energy"] and audit["complex_weight_error_W_cm2"] <= _POWER
                 and audit["local_error_W_cm2"] <= _POWER, "BDD complex flux identity")
    balance = seen["balance"]
    for source in sources:
        for key, value in balance.items():
            if key in _AMPS:
                err_j = max(err_j, _gap(source[key], value, key, _CURRENT))
            else:
                err_w = max(err_w, _gap(source[key], value, key, _POWER))
    # Фононные мощности по отдельности не обязаны исчезать.
    number = math.fsum(c["collision_A_cm2"] for c in channels.values())
    power = math.fsum(c["power_W_cm2"] for c in channels.values())
    err_j = max(err_j, _gap(balance["collision_fresh"], number, "channel current", _CURRENT))
    err_w = max(err_w, _gap(balance["fresh"], power, "channel power", _POWER))
    return short, dict(charge=err_n, current_A_cm2=err_j, power_W_cm2=err_w)


def _checked_peak(values, limit, label, name, ring):
    bad = np.flatnonzero(~np.isfinite(values) | (values > limit))
    if len(bad):
        i = bad[0]
        raise ValueError(f"invalid equilibrium BDD replay {label} {name} ring={ring} "
                         f"energy={i} error={values[i]:.6g} limit={limit}")
    return float(np.max(values))


def _kinetic_relative(saved, direct):
    """По энергии делим на максимум обеих норм и минимального нормального Float64."""
    # Если сначала возвести 1e-180 в квадрат, оно уже неотличимо от нуля.
    # Масштабируем оба блока одной степенью двойки. Наибольшая компонента
    # или нижняя граница знаменателя попадает в [1,2), и единица в
    # _relative действует только при исходном масштабе меньше tiny.
    peak = np.full(saved.shape[2], np.finfo(float).tiny)
    for part in (saved.real, saved.imag, direct.real, direct.imag):
        np.maximum(peak, np.max(abs(part), axis=(0, 1)), out=peak)
    scale = np.ldexp(1., 1-np.frexp(peak)[1])
    return _relative(saved*scale, direct*scale)


def _matrices(used, fresh, direct, wk, field, kt):
    """Взвешенные нормы и максимум по блокам. В памяти только одно кольцо."""
    rule = field["rule"]
    x = rule["step"]*(np.arange(rule["length"])+rule["first"]+rule["phase"])
    f, fb = (_fermi(sign*(x-field["mu"])/kt) for sign in (1, -1))
    keys = ("r_sigma", "r_n", "r_p", "r_width", "r_upper")
    sums = np.zeros((len(keys), 3))
    peaks = dict(r_sigma=0., r_upper=0., r_excess=0.)
    error = dict.fromkeys("rnph", 0.)
    rates = dict.fromkeys("np", 0.)
    minima = np.full(2, np.inf)
    for k, weight in enumerate(wk):
        a = {name: used[name][..., k] for name in error}
        b = {name: direct[name][k].transpose(1, 2, 0) for name in error}
        # У теплового моста есть только вход. Невязки и минимумы
        # считаем по пересчитанному выходу и в отсутствие файла fresh.
        for name, value in (() if fresh is None else b.items()):
            stored = fresh[name][..., k]
            peak = _checked_peak(_relative(stored, value), _MATRIX, "fresh matrices", name, k)
            error[name] = max(error[name], peak)
            if name in rates:
                peak = _checked_peak(_kinetic_relative(stored, value), _RATE, "kinetic tails", name, k)
                rates[name] = max(rates[name], peak)
        minima = np.minimum(minima, [_minimum(direct[name][k]) for name in rates])

        def parts(s):
            width = s["n"]+s["p"]
            return s["r"]-.5j*width, s["n"], s["p"], width, s["h"]

        for i, (left, right) in enumerate(zip(parts(a), parts(b), strict=True)):
            for j, value in enumerate((left-right, left, right)):
                sums[i, j] += weight*np.vdot(value, value).real
            if keys[i] in peaks:
                peaks[keys[i]] = max(peaks[keys[i]], float(np.max(_relative(left, right))))
        excess = [fb*s["n"]-f*s["p"] for s in (a, b)]
        peaks["r_excess"] = max(peaks["r_excess"], float(np.max(_relative(*excess))))
    for key, (d, a2, b2) in zip(keys, sums, strict=True):
        weighted = math.sqrt(d/max(a2, b2, np.finfo(float).tiny))
        peaks[key] = max(weighted, peaks.get(key, 0.))
    return error, rates, peaks, minima


def _changes(previous, green, pad, weights):
    """Между двумя соседними подстановками, без смешивания и без крайних дополнений."""
    current = {key: green[key][:, pad:-pad] for key in ("G", "Y", "L", "P")}
    changes = {}
    if previous:
        changes["r_green"] = max(float(_relative(a.transpose(1, 2, 0),
                                                  b.transpose(1, 2, 0)).max())
                                 for name in ("G", "Y")
                                 for a, b in zip(current[name], previous[name], strict=True))
        for key, name in (("r_l", "L"), ("r_u", "P")):
            parts = np.zeros(3)
            for w, a, b in zip(weights, current[name], previous[name], strict=True):
                parts += w*np.array([np.vdot(v, v).real for v in (a-b, a, b)])
            changes[key] = math.sqrt(parts[0]/max(parts[1], parts[2], np.finfo(float).tiny))
    previous.update(current)
    return changes


def _replay(t, cfg, measure, files, *, row=None, previous=None):
    p, b = t["passport"], t["matsubara"]
    field = b["continuation"]
    last = row is None
    row, rule = field["history"][-1] if last else row, field["rule"]
    for key in ("first", "length", "pad", "step", "phase", "y", "cut", "tau"):
        _same(rule[key], b["contour"]["rules"][0][key], "BDD contour "+key)
    scale = p["E0_eV"]*1e3
    voltage = field["shift"]*rule["step"]*scale
    _same(field["voltage_mV"], voltage, "BDD field millivolts")
    _same(t["hartree_meV"], scale*np.asarray(field["potential"]), "BDD zero-field potential")

    def state(name):
        return {key: files[f"bdd_{name}_{key}"] for key in "rnphU"}

    used, fresh = state("used"), state("fresh")
    rings = [] if previous is not None else None
    green, report = field_chain(t, cfg, measure, files, lower=files["bdd_lower"], used=used, fresh=fresh,
                                rings=rings)
    actual = field_fresh(t, cfg, measure, files, **green)
    changes = _changes(previous, green, rule["pad"], measure[3]) if previous is not None else {}
    # В прежних выдачах может не быть второй вершины или полной цепочки.
    trace = (previous is not None and row["mode"] == "free" and "vertex_power" in field
             and field.get("start_rule") == "first-map-v2")
    vertex = trace or (last and "vertex" in field)
    if not vertex:
        del green
    error, rates, residuals, minima = _matrices(used, fresh, actual, measure[3], field, b["kT"])
    residuals.update(changes)
    check = report["check"]
    _gap(check["minimum_psd"][2:4], minima, "fresh minimum_psd", _MATRIX)
    if "check" in row:
        _comparison(row["check"], check, _MATRIX)
    jump, boundary, channels = actual["jump_error"], actual["boundary"], actual["channels"]
    err_r = _comparison(row, dict(**residuals, jump_error=jump), _MATRIX)
    for key, value in boundary.items():
        limit = _CURRENT if key == "removed_current" else _MATRIX
        _gap(row["boundary"][key], value, "boundary "+key, limit)
    full = field if last else None
    charge, errors = _observables(full, row, report, channels)
    gauss, error["U"] = _poisson_step(p, used["U"], fresh["U"], report["charge"]["profile"], full, row)
    currents = report["currents"]
    result = dict(checked_blocks=cfg["rings"]*rule["length"], voltage_mV=voltage,
                  inverse=report["inverse"], **residuals, jump_error=jump, fresh_error=error,
                  rate_error=rates, charge=charge, gauss=gauss, current_A_cm2=currents["current"][0],
                  balance=currents["balance"], flux_audit=report["flux_audit"],
                  check=check, boundary=boundary, channels=channels,
                  errors=dict(**errors, residual=err_r))
    if rings is not None:
        result["spectral_rings"] = rings
    if vertex:
        from .equilibrium_bdd_vertex import replay_vertex

        # Первый конец тоже рассчитывается из собственной новой Σ.
        # Меняем только представление осей, без копирования матриц.
        source = {key: actual[key].transpose(2, 3, 1, 0) for key in "rnph"}
        detail = {} if trace else None
        check_vertex = replay_vertex(t, cfg, measure, files, used, source, green, currents, trace=detail, last=last)
        if trace:
            result["face_trace"] = detail
            result["profile_terms"] = report["profile_terms"]
        if last:
            result["vertex"] = check_vertex
    return result


def replay_field(t, cfg, measure, files):
    """После проверки паспорта и файлов. Один вход, без шага смешивания.

    Все функции Грина, кинетики и моменты относятся к сохранённому used.
    Для rK на той же цепи подставляются обе сохранённые ставки fresh,
    а полная новая Σ сверяется прямым пересчётом всех каналов.
    """
    try:
        return _replay(t, cfg, measure, files)
    except (KeyError, IndexError, TypeError, AttributeError, ArithmeticError, np.linalg.LinAlgError) as error:
        raise ValueError(f"malformed BDD field replay: {error}") from error
