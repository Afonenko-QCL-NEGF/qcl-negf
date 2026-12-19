"""Независимая диагностика продолженной верхней линии на конечном used.

Вход проверяется после чтения паспорта, размеров и SHA массивов.
Интеграл даёт условную оценку массы, без решения о физической приёмке.
"""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _require, _same, _values
from .equilibrium_bdd_chain import _central, _geometry, _occupied, _project, _ring
from .equilibrium_bdd_mass_contour import (
    _ORDER,
    _adj,
    _density,
    _size,
    _sym,
    integrate_mass,
)
from .equilibrium_contour import _vertices
from .equilibrium_matsubara_sources import _sites, operator_source

_THRESHOLD = 1e-3
_INPUT_ERROR = 1e-9
_PICK = 1e-10
_KEYS = {"kind", "source", "status", "first", "length", "phase", "step", "y", "guard"}
_STEPS = {"thermal_steps", "thermal_free", "steps", "free_count"}
_NUMBERS = {"r_sigma", "r_green", "r_inner", "r_inner_weighted", "number", "profile_L1",
            "minimum_psd", "jump_error"}


def _real(x):
    return type(x) in (float, int) and math.isfinite(x)


def _mass_shapes(t, cfg):
    """Дополнение таблицы complex_shapes. Для старого архива новых массивов нет."""
    b = t["matsubara"]
    f = b["continuation"]
    if "mass" not in f:
        return {}
    m, rule = f["mass"], f["rule"]
    _require(f["status"] in ("stationary", "unbalanced") and isinstance(m, dict)
             and m["kind"] == "extended-line-v1" and m["source"] == "used", "BDD mass metadata")
    pad, guard = rule["pad"], m["guard"]
    reach = (b["periods"]//2)*abs(f["shift"])
    _require(type(pad) is int and pad > 0 and type(guard) is int and guard % pad == 0
             and guard >= reach+max(2*pad, _ORDER), "BDD mass guard")
    _require(type(m["first"]) is int and m["first"] == rule["first"]-guard
             and type(m["length"]) is int and m["length"] == rule["length"]+2*guard,
             "BDD mass extended grid")
    for key in ("phase", "step", "y"):
        _require(_real(m[key]), "BDD mass axis")
        _same(m[key], rule[key], "BDD mass "+key)
    _require(m["step"] > 0 and m["y"] > 0 and rule["length"] > 2*_ORDER, "BDD mass interval")
    if m["status"] == "unresolved":
        _require(set(m) == _KEYS | {"reason"} and isinstance(m["reason"], str)
                 and m["reason"].strip(), "BDD mass unresolved reason")
        return {}
    _require(m["status"] == "conditional" and set(m) == _KEYS | _STEPS | _NUMBERS,
             "BDD mass diagnostics")
    _require(all(type(m[k]) is int for k in _STEPS)
             and 8 <= m["thermal_free"] <= m["thermal_steps"]
             and 8 <= m["free_count"] <= m["steps"], "BDD mass free history")
    _require(all(_real(m[k]) and (k == "minimum_psd" or m[k] >= 0.) for k in _NUMBERS)
             and max(m["r_sigma"], m["r_green"], m["r_inner"], m["r_inner_weighted"]) <= 1e-8
             and max(m["jump_error"], m["profile_L1"], abs(m["number"]-1)) <= 1e-10
             and m["minimum_psd"] >= -1e-10, "BDD mass final measurements")
    r, nk = cfg["rank"], cfg["rings"]
    return {"bdd_mass_h": (r, r, m["length"], nk), "bdd_mass_Y0": (r, r, nk)}


def mass_shapes(t, cfg):
    """Массивы комплексных чисел для общей процедуры чтения."""
    try:
        return _mass_shapes(t, cfg)
    except (AttributeError, ArithmeticError, IndexError, KeyError, TypeError) as e:
        raise ValueError(f"malformed BDD mass metadata: {e}") from e


def _bound(p, cfg, measure, q, kt, rule, *, source=None):
    """W=K₀[I]+∑(e+a)Kd[I]. В _vertices термическая сумма уже включена."""
    stride, rem = divmod(rule["pad"], p["lo_steps"])
    _require(stride >= 1 and not rem, "BDD mass LO stride")
    shifts, rough, alloy = _vertices(p, cfg, measure, q, kt, stride, source=source)
    eye = np.broadcast_to(np.eye(q.shape[1]), (cfg["rings"], 1, q.shape[1], q.shape[1]))
    width = (_sites(eye, *rough)+_sites(eye, *alloy))[:, 0]
    spatial = q @ q.T
    for _, _, kernel in shifts:
        width += q.T @ np.einsum("ijab,ab->iab", kernel, spatial) @ q
    _require(np.all(np.linalg.eigvalsh(_sym(width)) >= -1e-12), "BDD mass scattering moment")
    return _sym(width)


def _ratio(blocks):
    e = np.linalg.eigvalsh(_sym(blocks))
    return e[..., 0]/np.maximum(np.max(abs(e), axis=-1), np.finfo(float).tiny)


def _pick(series, axis, first, normalized):
    """Соседние аргументы одной линии. Для Y проверяем также ограничение M≤I."""
    n, r, _ = series.shape
    ratios = np.empty(n-1)
    diag = .5*_density(series)/axis.imag[:, None, None]
    if normalized:
        diag -= series @ _adj(series)
    for start in range(0, n-1, 48):
        stop = min(start+48, n-1)
        a, b = slice(start, stop), slice(start+1, stop+1)
        pair = np.empty((stop-start, 2*r, 2*r), complex)
        cross = (series[a]-_adj(series[b]))/(axis[b].conj()-axis[a])[:, None, None]
        if normalized:
            cross -= series[a] @ _adj(series[b])
        pair[:, :r, :r], pair[:, r:, r:] = diag[a], diag[b]
        pair[:, :r, r:], pair[:, r:, :r] = cross, _adj(cross)
        ratios[a] = _ratio(pair)
    _require(np.isfinite(ratios).all(), "BDD mass Pick spectrum")
    worst = int(np.argmin(ratios))
    return dict(relative=float(ratios[worst]), first_j=int(first+worst),
                violations=int(np.sum(ratios < -_PICK))), ratios


def _active_pick(report, ratios, lo, hi, first):
    """Используемый отрезок h отделён от искусственного внешнего обрыва."""
    support = ratios[lo:hi-1]
    worst = int(np.argmin(support))
    count = int(np.sum(support < -_PICK))
    return dict(relative=float(support[worst]), first_j=int(first+lo+worst), violations=count,
                outside_violations=report["violations"]-count)


def _groups(series, z, shift, normalize):
    # Несколько более крупных необходимых условий, в том числе у старых обрывов.
    n, r, _ = series.shape
    size = 7
    starts = {max(0, min(i-size//2, n-size)) for i in
              (0, abs(shift), n//2, n-abs(shift)-1, n-1)}
    worst = math.inf
    for start in starts:
        f, axis = series[start:start+size], z[start:start+size]
        block = (f[:, None]-_adj(f)[None, :])/(axis.conj()[None, :]-axis[:, None])[:, :, None, None]
        if normalize:
            block -= f[:, None] @ _adj(f)[None, :]
        worst = min(worst, float(_ratio(block.transpose(0, 2, 1, 3).reshape(size*r, size*r))))
    return worst


def _positive_test(upper, mass, height, step, first):
    """Необходимое условие для весов нижней квадратуры. Оно отдельно от верхнего интеграла."""
    n = len(upper)
    ids = np.arange(n)
    out = {}
    for key, half in (("point", 0.), ("cell", .5)):
        peak, where = 0., None
        for start in range(0, n, 96):
            sl = slice(start, start+96)
            d = (abs(ids[sl, None]-ids)+half)*step
            kernel = height**2/(d*d+height**2)
            predicted = (kernel @ mass.reshape(n, -1)).reshape(upper[sl].shape)
            e = np.linalg.eigvalsh(_sym(predicted-.5*height*_density(upper[sl])))
            excess = np.sqrt(np.mean(np.maximum(e, 0.)**2, axis=1))
            i = int(np.argmax(excess))
            if excess[i] > peak:
                peak, where = float(excess[i]), int(first+start+i)
        out[key] = dict(excess=peak, j=where)
    return out


def _observed(axis, h, q, sources, ends, radius, shift, step, upper, first):
    """Высокоэнергетические хвосты через положительную инжекцию обоих контактов."""
    width = sources["n"]+sources["p"]
    sigma = sources["r"]-.5j*width
    a = np.empty_like(width)
    for sl, g, rates, err in _central(axis.real.astype(complex), h, q, sigma, ends,
                                      radius, shift, step, (width,)):
        projected = q.T @ g @ q
        wall = q.T @ g[:, :, [0, -1]]
        a[sl] = _occupied(projected, wall, width[sl], rates[0])
    _require(err < 1e-9, "BDD mass real-axis inverse")
    scale = step/(2*np.pi)
    total = _size(a.sum(axis=0)*scale-np.eye(q.shape[1]))
    return dict(raw_error=total, gamma_minimum=float(np.linalg.eigvalsh(_sym(width)).min()),
                spectral=_positive_test(upper, a*scale, axis[0].imag, step, first),
                gamma=_positive_test(sources["extended"], width*scale, axis[0].imag, step, first))


def _one_ring(rule, q, ends, radius, shift, h, source, full, saved, width):
    """Сборка Y с нуля на абсолютной физической цепи данного кольца."""
    step, n = rule["step"], rule["length"]
    guard = (len(full)-n)//2
    first = rule["first"]-guard
    axis = (np.arange(first, first+len(full))+rule["phase"]+1j*rule["y"])*step
    reach = radius*abs(shift)
    start, stop = guard-reach-_ORDER, guard+n+reach+_ORDER
    central = slice(guard, guard+n)
    middle = slice(guard-_ORDER, guard+n+_ORDER)
    # Каждый аргумент h, участвующий в Y с обеими половинами краевых ячеек,
    # покрыт измерениями. Дополнительные дальние ячейки здесь не используются.
    y = np.empty_like(full[start:stop])
    _, _, inverse = _project(axis[start:stop], h, q, full[start:stop], ends, radius, shift, step, y)
    _require(inverse < 1e-9, "BDD mass extended inverse")
    extended = y[reach:reach+n+2*_ORDER]
    y0 = extended[_ORDER:-_ORDER]
    total = (step/(2*np.pi))*_density(y0.sum(axis=0))
    gap = _size(total-saved)
    _require(gap <= 1e-9, "BDD mass saved Y0")
    h_all, ratios = _pick(full, axis, first, False)
    active = _active_pick(h_all, ratios, start, stop, first)
    y_pair, y_ratios = _pick(extended, axis[middle], rule["first"]-_ORDER, True)
    y_core = _active_pick(y_pair, y_ratios, _ORDER, n+_ORDER, rule["first"]-_ORDER)
    h_groups = min(_groups(full[central], axis[central], shift, False),
                   _groups(full[start:stop], axis[start:stop], shift, False))
    y_groups = _groups(y0, axis[central], shift, True)
    h_psd = float(np.linalg.eigvalsh(.5*_density(full)).min())
    y_psd = float(np.linalg.eigvalsh(.5*_density(extended)).min())
    lower = _observed(axis[central], h, q, dict(source, extended=full[central]), ends, radius,
                      shift, step, y0, rule["first"])
    failed = []
    for label, minimum in (("h_psd", h_psd), ("Y_psd", y_psd), ("h_pick", active["relative"]),
                           ("Y_pick", y_pair["relative"]), ("h_group", h_groups), ("Y_group", y_groups),
                           ("gamma_psd", lower["gamma_minimum"])):
        if minimum < -_PICK:
            failed.append(label)
    ring = dict(h_psd=h_psd, Y_psd=y_psd, h_pairs=h_all, h_active=active, Y_pairs=y_pair, Y_core=y_core,
                h_group=h_groups, Y_group=y_groups, Y0_error=gap, inverse=inverse,
                lower=lower, reasons=failed)
    if not failed:
        try:
            bound = integrate_mass(axis, extended, full, width, h=h, frame=q, ends=ends, radius=radius,
                                   shift=shift, step=step, delta=_INPUT_ERROR)
        except np.linalg.LinAlgError:
            failed.append("moment_or_disc")
        else:
            ring["upper"] = bound
            if bound["worst"] > _THRESHOLD:
                failed.append("mass_budget")
    ring["status"] = "conditional" if not failed else "unresolved"
    return ring


def _replay_mass(t, cfg, measure, files):
    shapes = mass_shapes(t, cfg)
    b = t["matsubara"]
    f = b["continuation"]
    m = f["mass"]
    if not shapes:
        _require("bdd_mass_h" not in files and "bdd_mass_Y0" not in files, "BDD unresolved matrices")
        return dict(status="unresolved", reason=m["reason"])
    for key, shape in shapes.items():
        v = files[key]
        _require(v.shape == shape and v.dtype.kind == "c" and v.dtype.itemsize == 16,
                 "BDD mass file "+key)
    used = {key: files["bdd_used_"+key] for key in "rnphU"}
    q, ends, radius, _, _, _, live = _geometry(b, cfg, measure, files, used)
    rule = f["rule"]
    width = _bound(t["passport"], cfg, measure, q, b["kT"], rule, source=operator_source(t))
    shape = (cfg["rank"], cfg["rank"], rule["length"], cfg["rings"])
    rings = []
    for k in range(cfg["rings"]):
        source = _ring(used, k, shape)
        full = _values(files["bdd_mass_h"][:, :, :, k]).transpose(2, 0, 1)
        mid = _values(files["bdd_mass_Y0"][:, :, k])
        rings.append(_one_ring(rule, q, ends, radius, f["shift"], live[k], source, full, mid, width[k]))
    minimum = min(item["h_psd"] for item in rings)
    _same(minimum, m["minimum_psd"], "BDD mass minimum_psd", atol=1e-10, rtol=0.)
    if "history" in f and "check" in f["history"][-1]:
        _same([item["lower"]["raw_error"] for item in rings],
              f["history"][-1]["check"]["spectral_error_by_ring"],
              "BDD mass real-axis spectrum", atol=1e-9, rtol=0.)
    status = "conditional" if all(item["status"] == "conditional" for item in rings) else "unresolved"
    return dict(status=status, source="used", rings=rings, scope="upper_line_only",
                lower_scope="point_and_cell_necessary_conditions",
                premise="common_positive_measure_on_used_arguments", input_error=_INPUT_ERROR,
                mass_limit=_THRESHOLD, minimum_psd=minimum,
                outer_violations=sum(item["h_active"]["outside_violations"] for item in rings))


def replay_mass(t, cfg, measure, files):
    """Только после проверки паспорта и двоичных массивов. Вызов при наличии поля mass.

    Повторяем верхнюю резольвенту и считываем исходные нижние r,n,p.
    Локальная диагностика не заменяет свободные шаги и не разрешает
    физическую приёмку. Оптимизаторы, внешние пакеты и SciPy не нужны.
    """
    try:
        return _replay_mass(t, cfg, measure, files)
    except (AttributeError, ArithmeticError, IndexError, KeyError, TypeError, np.linalg.LinAlgError) as e:
        raise ValueError(f"malformed BDD mass witness: {e}") from e
