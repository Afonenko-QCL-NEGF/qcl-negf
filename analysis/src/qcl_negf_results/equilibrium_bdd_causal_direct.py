"""Прямое обращение на обеих линиях, в том числе при полевой подготовке числа."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _require
from .equilibrium_bdd_area import area_lines, area_nodes
from .equilibrium_bdd_causal_flow import add_ring, finish_flow, fold_flow, verify_flow, zero_flow
from .equilibrium_bdd_chain import _adj, _fermi, _geometry, _live_pair, _minimum, _ring
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_constrained import constraint_check, constraint_pair, constraint_trace
from .equilibrium_bdd_contour_charge import side_observer, verify_sides
from .equilibrium_bdd_direct import _scatter, _split
from .equilibrium_bdd_energy_groups import check_vertices
from .equilibrium_bdd_floor import CONTOUR_METRICS
from .equilibrium_bdd_kinetic import kinetic_check, kinetic_pair, kinetic_trace
from .equilibrium_bdd_replay import _MATRIX, _NUMBER, _RATE, _checked_peak, _gap, _kinetic_relative
from .equilibrium_bdd_smooth import smooth_line_errors
from .equilibrium_contour import _grid, _vertices
from .equilibrium_matsubara import _poisson, _relative
from .equilibrium_matsubara_sources import operator_source


def _hat(x, y):
    """Интеграл линейной шапки на [-1, 1]. На оси особая часть берётся явно."""
    if y == 0:
        def term(a):
            return a*np.log(np.where(a == 0, 1., abs(a)))

        pv = term(x+1)+term(x-1)-2*term(x)
        # Вдалеке разность трёх x log x теряет значащие цифры.
        far = abs(x) > 1
        z = x[far]
        pv[far] = z*np.log1p(-1./(z*z))+2*np.arctanh(1./z)
        return pv/(2*np.pi)-.5j*np.maximum(0., 1-abs(x))
    z = x+1j*y
    return ((z+1)*np.log1p(1/z)+(z-1)*np.log1p(-1/z))/(2*np.pi)


def _line_errors(width, state, count, y):
    """Входная Γ расположена на исходной оси или оси предыдущей подстановки."""
    n, r, _ = width.shape
    flat = width.reshape(n, r*r)
    errors = dict(width=0., lower=0., upper=0.)
    # За раз строим не более 64 строк обоих ядер. Центры делят исходную ячейку.
    for start in range(0, n*count, 64):
        stop = min(start+64, n*count)
        sl = slice(start, stop)
        dx = (np.arange(start, stop)[:, None]+.5)/count-(np.arange(n)+.5)
        actual = state["n"][sl]+state["p"][sl]
        expected = np.maximum(0., 1-abs(dx)) @ flat
        lower = _hat(dx, 0).real @ flat
        upper = _hat(dx, y) @ flat
        for key, a, b in (("width", actual, expected), ("lower", state["r"][sl], lower),
                          ("upper", state["h"][sl], upper)):
            d = _relative(np.moveaxis(a, 0, -1), np.moveaxis(b.reshape(a.shape), 0, -1))
            errors[key] = max(errors[key], float(d.max()))
    _require(max(errors.values()) <= _MATRIX, "BDD causal Cauchy transform or width")
    return errors


def _defect(n, p, f, fb, jump=None):
    ref = n+p if jump is None else jump
    norm = lambda x: np.linalg.norm(x, axis=(1, 2))
    den = np.maximum(1., norm(ref))
    vals = (norm(n-f[:, None, None]*ref), norm(p-fb[:, None, None]*ref))
    return float((np.maximum(*vals)/den).max()), float((norm(n+p-ref)/den).max())


def _change(used, fresh, wk):
    norms = np.zeros((3, 3))
    for k, weight in enumerate(wk):
        def parts(a):
            n, p = a["n"][..., k], a["p"][..., k]
            return n, p, n+p

        for i, (x, y) in enumerate(zip(parts(used), parts(fresh), strict=True)):
            norms[i] += weight*np.array([np.vdot(a, a).real for a in (x-y, x, y)])
    return {key: math.sqrt(d/max(x, y, np.finfo(float).tiny))
            for key, (d, x, y) in zip(("wn", "wp", "width"), norms, strict=True)}


def _paired(t):
    return t["causal"].get("drive_boundary") in ("window_paired", "shared_paired")


def _sources(src, measure, q, stride, pad, kt, green, *, paired=False, groups=None):
    """Обе подстановки с исходными вершинами, включая обе внешние полосы."""
    vertices = _vertices(src["passport"], src["configuration"], measure, q, kt, stride, source=operator_source(src))
    if groups is not None:
        check_vertices(groups, vertices)
    inputs = {"n": (green["L"], None, 1), "p": (green["P"], None, -1)}
    direct, _, _ = _scatter(q, vertices, pad, inputs, paired=paired)
    return direct


def _check_injection(direct, fresh):
    peak, tails = {}, {}
    for key in ("n", "p"):
        peak[key] = tails[key] = 0.
        for k, rate in enumerate(direct[key]):
            x, y = fresh[key][..., k], rate.transpose(1, 2, 0)
            peak[key] = max(peak[key], _checked_peak(_relative(x, y), _MATRIX, "causal injection", key, k))
            tails[key] = max(tails[key], _checked_peak(_kinetic_relative(x, y), _RATE, "causal tails", key, k))
    return dict(matrix_error=peak, kinetic_tail_error=tails)


def _ring_width(files, earlier, k, rule, m):
    if earlier is None:
        lower = files["bdd_lower"][..., k].transpose(2, 0, 1)
        return 1j*(lower-_adj(lower)), m, rule["y"]/m
    width = earlier["n"][..., k]+earlier["p"][..., k]
    return width.transpose(2, 0, 1), 1, rule["y"]


def _inspect(t, src, files, measure, earlier, used, fresh):
    cfg, p = src["configuration"], src["passport"]
    rule, mu, m = t["rule"], t["used_mu"], t["causal"]["subdivisions"]
    base, _, _, kt = _grid(src, measure)
    step, pad, n = rule["step"], rule["pad"], rule["length"]
    _require(base*m == n, "BDD causal length")
    # Только явный переход в поле включает напряжение. На каждой
    # позиции сдвигаем оба контакта на одно и то же целое число узлов.
    shift = t["causal"].get("drive_shift", 0)
    voltage = shift*step
    b = dict(src["matsubara"], continuation=dict(rule=rule, shift=shift, voltage=voltage, potential=used["U"]))
    q, ends, radius, z, y, _, live = _geometry(b, cfg, measure, files, used)
    (_, left, window), (_, _, thermal), fb, _ = _split(rule, mu, kt)
    centre = slice(pad, -pad)
    f = _fermi((z.real[centre]-mu)/kt)
    dose = p["sheet_cm2"]*1e4*p["L0_m"]**2
    wk = measure[3]
    nz, nk, r = len(q), len(wk), q.shape[1]
    matrix = (r, r, n, nk)
    terms = np.zeros((4, nz, nk))
    metrics = dict(kms=0., jump=0., window=0., psd=np.inf)
    green = {key: np.empty((nk, len(z), r, r), complex) for key in ("G", "L", "P", "Y")}
    err = 0.
    lines, limits = [], []
    flow = zero_flow(rule, mu, kt, p, files["bdd_links"], shift=shift) if "currents" in t else None
    for k, h in enumerate(live):
        a = _ring(used, k, matrix)
        c = {name: fresh[name][..., k].transpose(2, 0, 1) for name in ("n", "p")}
        if "nodes" not in t:
            width, count, height = _ring_width(files, earlier, k, rule, m)
            if earlier is not None and t["causal"]["interpolation"] == "hermite5":
                limiter = t["causal"].get("limiter", "dyadic")
                errors, counts = smooth_line_errors(width, a, height, limiter)
                limits.append(counts)
                lines.append(errors)
            else:
                lines.append(_line_errors(width, a, count, height))
        g = {key: val[k] for key, val in green.items()}
        spectral = np.empty((len(z), nz))
        moments = None if flow is None else flow["moments"]
        upper, anti, diag, bonds, seam, _, gap = _live_pair(
            t, k, z, y, h, q, ends, radius, shift, step, a, c, g, spectral=spectral, source=moments)
        if flow is not None:
            add_ring(flow, wk[k], anti, bonds, seam, g, a, c)
        err = max(err, gap)
        l, v = diag[:, centre]
        terms[:, :, k] = (-2*(thermal[centre] @ upper[centre]).imag,
                          (fb+left)[centre] @ l-window[centre] @ v,
                          l.sum(0), window[centre] @ spectral[centre])
        terms[:, :, k] *= p["spin"]*wk[k]*step/(2*np.pi*dose)
        gg, ll, pp = (g[key][centre] for key in ("G", "L", "P"))
        jump = 1j*(gg-_adj(gg))
        defects = [_defect(u["n"], u["p"], f, fb[centre])[0] for u in (a, c)]
        kin, identity = _defect(ll, pp, f, fb[centre], jump)
        integral = np.linalg.norm(step/(2*np.pi)*jump.sum(0)-np.eye(r))/math.sqrt(r)
        minimum = min(map(_minimum, (a["n"], a["p"], ll, pp, 1j*(a["h"]-_adj(a["h"])), c["n"], c["p"])))
        metrics.update(kms=max(metrics["kms"], kin, *defects), jump=max(metrics["jump"], identity),
                       window=max(metrics["window"], float(integral)), psd=min(metrics["psd"], minimum))
    report = dict(inverse=err, causal_lines=lines)
    if flow is not None:
        report["currents"] = finish_flow(flow)
    if limits:
        report["hermite_factors_by_ring"] = limits
    return terms, metrics, report, green


def _one(src, t, measure, files, earlier, used, fresh, *, constrained=None):
    terms, metrics, report, green = _inspect(t, src, files, measure, earlier, used, fresh)
    metrics.update(_change(used, fresh, measure[3]))
    _, stride, _, kt = _grid(src, measure)
    rates = _sources(src, measure, files["bdd_frame"], stride*t["causal"]["subdivisions"],
                     t["rule"]["pad"], kt, green, paired=_paired(t), groups=t.get("energy_groups"))
    inj = _check_injection(rates, fresh)
    if constrained is not None:
        raw, column, sample = constrained
        direct = {k: v.transpose(2, 3, 1, 0) for k, v in rates.items()}
        delta = _change(raw, direct, measure[3])
        trace = constraint_trace(src["passport"], t["rule"], measure[3], raw, used, column, rates, green)
        report["constrained"] = dict(sample, number=float(terms[2].sum()), input_n=delta["wn"],
                                     input_p=delta["wp"], **trace)
    return terms, metrics, report, inj


def _prepared_pair(raw, actual, f, q, wk):
    """Воспроизвести оба обновления от предыдущего фактического выхода."""
    fp = f[None, None, :, None]*raw["p"]
    direction = raw["n"] if q["channel"] == "occupied" else fp
    step = q["amount"]*direction
    for name, value in (("n", raw["n"]+step), ("p", raw["p"]-step)):
        error = _relative(actual[name], value)
        _require(float(error.max()) <= 1e-13, "BDD charge corrected "+name)
    return fp, _change(raw, actual, wk)


def _raw_sample(src, t, measure, files, raw):
    """Обращение до изменения пары. Исходная ширина и обе линии остаются прежними."""
    rule = t["rule"]
    _, stride, _, kt = _grid(src, measure)
    header = {k: v for k, v in t.items() if k != "currents"}
    terms, _, _, g = _inspect(header, src, files, measure, None, raw, raw)
    rates = _sources(src, measure, files["bdd_frame"], stride*t["causal"]["subdivisions"],
                     rule["pad"], kt, g, paired=_paired(t))
    norms = _change(raw, {k: v.transpose(2, 3, 1, 0) for k, v in rates.items()}, measure[3])
    trace = kinetic_trace(src["passport"], rule, measure[3], raw, rates, g) if t["causal"].get("prepare_kinetic") else {}
    return terms, norms, trace


def _charge_sample(src, t, measure, files, earlier, used, j):
    """Два полных обращения. В пробе fp сохраняем прежнюю Γ в сумме двух источников."""
    rule, q = t["rule"], t["transfer"]["charge"]
    _, _, _, kt = _grid(src, measure)
    energy = (np.arange(rule["length"])+rule["first"]+rule["phase"])*rule["step"]
    f = _fermi((energy-t["used_mu"])/kt)
    raw = dict(used, n=earlier["n"][..., j], p=earlier["p"][..., j])
    fp, delta = _prepared_pair(raw, used, f, q, measure[3])
    terms, norms, _ = _raw_sample(src, t, measure, files, raw)
    header = {k: v for k, v in t.items() if k != "currents"}
    trial = dict(raw, n=fp, p=raw["n"]+(raw["p"]-fp))
    response = _inspect(header, src, files, measure, None, trial, trial)[0]
    return dict(direct=float(terms[2].sum()), thermal=float(response[2].sum()),
                raw_n=norms["wn"], raw_p=norms["wp"], delta_n=delta["wn"], delta_p=delta["wp"])


def _constraint_sample(src, t, measure, files, earlier, used, j):
    """Число Y и отклики на обе колонки до подстановки ограниченной пары."""
    q = t["transfer"]["constrained"]
    kt = _grid(src, measure)[3]
    raw = dict(used, n=earlier["n"][..., j], p=earlier["p"][..., j])
    columns = constraint_pair(t["rule"], t["used_mu"], kt, raw, used, q)
    terms, norms, _ = _raw_sample(src, t, measure, files, raw)
    sample = dict(direct=float(terms[2].sum()), raw_n=norms["wn"], raw_p=norms["wp"],
                  raw_width=norms["width"], width_change=_change(raw, used, measure[3])["width"])
    header = {k: v for k, v in t.items() if k != "currents"}
    for k, column in columns.items():
        # Вычитаем из той матрицы, которую взвешивали, до сложения с другой.
        pair = raw["p"]+(raw["n"]-column) if k == "vacancy" else raw["n"]+(raw["p"]-column)
        trial = dict(raw, n=column, p=pair)
        values = _inspect(header, src, files, measure, None, trial, trial)[0]
        sample[k] = float(values[2].sum())
    return raw, columns[q["key"]], sample


def _kinetic_sample(src, t, measure, files, earlier, used, j, number):
    raw = dict(used, n=earlier["n"][..., j], p=earlier["p"][..., j])
    kinetic_pair(t["transfer"]["kinetic"]["positions"][j], raw, used)
    delta = _change(raw, used, measure[3])
    terms, norms, trace = _raw_sample(src, t, measure, files, raw)
    before = float(terms[2].sum())
    return dict(before=before, direct=number-before, profile=terms[2].sum(1),
                H=float((terms[0]+terms[1]).sum()), raw_n=norms["wn"], raw_p=norms["wp"],
                raw_width=norms["width"], delta_n=delta["wn"], delta_p=delta["wp"],
                delta_width=delta["width"], **trace)


def _charge_check(q, samples, number):
    def integral(key):
        return math.fsum(w*row[key] for w, row in samples)

    direct, thermal = integral("direct"), integral("thermal")
    changes = {key: max(row[key] for w, row in samples)
               for key in ("raw_n", "raw_p", "delta_n", "delta_p")}
    for key, value in changes.items():
        _gap(q[key], value, "charge "+key, _MATRIX)
    _gap(1.+q["before"], direct, "charge input", _NUMBER)
    _gap(q["thermal"], thermal, "charge thermal", _NUMBER)
    response = {"none": 0., "occupied": direct, "thermal": thermal}[q["channel"]]
    _gap(q["response"], response, "charge response", _NUMBER)
    _require(abs(number-1.) <= _NUMBER and abs(direct+q["amount"]*response-1.) <= _NUMBER,
             "BDD prepared direct number")
    return dict(direct=direct, thermal=thermal, response=response, amount=q["amount"], **changes)


def _quadrature(src, t, measure, files, earlier, used, fresh):
    if "contour" in t:
        observe, finish = side_observer(src, t, measure, files, used)
        report = area_lines(t, earlier, used, observe=observe)
        report["sides"] = finish()
    else:
        report = area_lines(t, earlier, used)
    report["inverse"] = 0.
    total, limits, injection = None, {}, {}
    samples = []
    for j, u in enumerate(area_nodes(t)):
        def part(state):
            return {k: a if k == "U" else a[..., j] for k, a in state.items()}

        rule = dict(t["rule"], phase=t["rule"]["phase"]+u["phase"])
        row, state = dict(t, rule=rule), part(used)
        if t["causal"].get("prepare_charge"):
            samples.append((u["weight"], _charge_sample(src, row, measure, files, earlier, state, j)))
        constraint = None
        if t["causal"].get("prepare_constrained"):
            constraint = _constraint_sample(src, row, measure, files, earlier, state, j)
        terms, metrics, current, inj = _one(src, row, measure, files, None, state, part(fresh),
                                             constrained=constraint)
        if constraint is not None:
            samples.append((u["weight"], current["constrained"]))
        if t["causal"].get("prepare_kinetic"):
            obs = _kinetic_sample(src, row, measure, files, earlier, state, j, float(terms[2].sum()))
            samples.append((u["weight"], obs))
        if total is None:
            total = np.zeros_like(terms)
        total += u["weight"]*terms
        if "currents" in current:
            report["currents"] = fold_flow(report.get("currents"), current["currents"], u["weight"])
        report["inverse"] = max(report["inverse"], current["inverse"])
        for name, value in metrics.items():
            reduce = min if name == "psd" else max
            limits[name] = reduce(limits.get(name, value), value)
        for group, values in inj.items():
            row = injection.setdefault(group, {})
            for key, value in values.items():
                row[key] = max(row.get(key, 0.), value)
    if t["causal"].get("prepare_kinetic"):
        report["kinetic"] = kinetic_check(t["transfer"]["kinetic"], samples, float(total[2].sum()),
                                          src["passport"], used["U"])
    elif t["causal"].get("prepare_constrained"):
        report["constrained"] = constraint_check(t["transfer"]["constrained"], samples, float(total[2].sum()))
    elif samples:
        report["charge"] = _charge_check(t["transfer"]["charge"], samples, float(total[2].sum()))
    return total, limits, report, injection


def root_iterations(t):
    """Счётчик итогового шага. Пробы при подготовке источников считаются отдельно."""
    mode, count = t["causal"]["mode"], t["metrics"]["roots"]
    prepared = mode == "neutral" and t["causal"].get("prepare_metric") in CONTOUR_METRICS
    _require(type(count) is int and (1 <= count <= 20 if mode == "neutral" and not prepared
                                     else (mode in ("free", "driven") or prepared) and count == 0),
             "BDD causal root count")
    return count


def _root_search(t, earlier):
    count = root_iterations(t)
    if count:
        return dict(status="reported", iterations=count)
    mu = t["used_mu"]
    if t["causal"].get("prepare_metric") in CONTOUR_METRICS:
        _require(t["causal"].get("contour_charge") is True and earlier is not None
                 and type(mu) is float and identical(t["fresh_mu"], mu)
                 and identical(t["preparation"]["log"][-1]["mu"], mu), "BDD prepared contour mu")
        return dict(status="fixed_after_preparation", iterations=0)
    _require(earlier is not None and type(mu) is float
             and identical(earlier["mu"], mu) and identical(t["fresh_mu"], mu), "BDD causal free mu")
    return dict(status="fixed_mu", iterations=0)


def causal_direct(src, t, measure, files, earlier, used, fresh, data, *, observer=None):
    """Из обеих резольвент и двух кинетик заново получить число и подстановку."""
    search = _root_search(t, earlier)
    evaluate = _quadrature if area_nodes(t) else _one
    terms, metrics, report, inj = evaluate(src, t, measure, files, earlier, used, fresh)
    flow = report.get("currents")
    if "currents" in t:
        report["currents"] = verify_flow(t["currents"], flow)
    names = ("T", "D", "I", "FA")
    errors = {key: _gap(data[key], value, key, _NUMBER, summed=True)
              for key, value in zip(names, terms, strict=True)}
    th, corr, direct, fa = terms
    profile = direct.sum(1)
    delta, gauss = _poisson(src["passport"], used["U"], profile)
    direct_u = fresh["U"]
    if "contour" in t:
        direct_u, report["contour"] = verify_sides(t, report.pop("sides"), th, corr, used, fresh)
    potential = _gap(direct_u, used["U"]+delta, "causal potential", _MATRIX)
    metrics.update(I=float(direct.sum()), H=float((th+corr).sum()), L1=float(abs(th+corr-direct).sum()),
                   rP=gauss["r_P"], mean=gauss["mean"], dU=gauss["delta_U"])
    for key, value in metrics.items():
        margin = gauss["r_P_roundoff_bound"] if key == "rP" else 0.
        _gap(t["metrics"][key], value, "causal "+key, _MATRIX+margin)
    unverified = ["external_spectral_mass"]
    if "contour" in t:
        unverified.append("contour_horizontal_quadrature_error")
        if search["status"] == "fixed_after_preparation":
            unverified.append("intermediate_contour_integrals")
    if search["status"] == "reported":
        unverified.insert(0, "root_iteration_count")
        _require(abs(metrics["I"]-1.) <= _NUMBER and abs(metrics["mean"]) <= _MATRIX
                 and metrics["rP"] <= _MATRIX+gauss["r_P_roundoff_bound"] and metrics["dU"] <= _MATRIX,
                 "BDD causal neutral root")
    if observer is not None:
        observer(terms, flow, used, fresh)
    return dict(report, metrics=metrics, direct_profile=profile.tolist(), potential_error_E0=potential,
                measure_errors=errors, T_minus_FA=float((th-fa).sum()), T_minus_FA_L1=float(abs(th-fa).sum()),
                D_plus_FA_minus_I_L1=float(abs(corr+fa-direct).sum()), injection=inj,
                root_search=search, unverified=unverified)
