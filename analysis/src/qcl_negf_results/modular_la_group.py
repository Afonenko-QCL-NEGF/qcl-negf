"""Потоки LA через разрезы исходного графа на заданных L,P."""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from .equilibrium import _EPS, _require, _same
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_replay import _CURRENT, _MATRIX, _POWER, _gap
from .modular_groups import _rate, _support
from .modular_kernels import Kernel, _file, _thermal, read_kernels
from .modular_offgrid import offgrid_factor
from .modular_scatter import _MOMENTS, _POWERS, _diagonal, _pairs, _transfer

_CONTROLS = ("original", "original_rings", "fine", "fine_rings", "elastic")
_WATTS = _POWERS | {"pair_power", "cross_power"}
_EXACT = {"groups", "energy_groups", "active_shifts", "shifts", "observed_edges", "a", "b",
          "resolved", "sign_resolved"}


def _input(meta, l, p):
    t, r = meta["plan"], meta["result"]
    a, model, s = t["axes"], t["model"], offgrid_factor(t)
    z, ne, nk = (a[k] for k in ("nz", "ne", "nk"))
    _require(meta["schema"] == "m27/la-group/v1" and meta["process"] == "completed"
             and meta["physical_validation"] == "pending" and t["mode_endian"] == "little"
             and t["diagnostic_only"] is True and t["operator"]["dispersion"] == "causal"
             and r["model"] == model["id"] in ("M5", "M8") and model["covariance"] == "D"
             and model["representation"] == "bdd_coordinates" and model["la"] == "inelastic_paired"
             and model["groups"] == "two_lo_one_elsewhere" and set(meta["terms"]) == set(_CONTROLS)
             and identical(meta["terms"]["original"], meta["kernel_witness"]["acoustic"]),
             "LA group source or terms")
    coarse = t["plan"]["offgrid"]
    _require(all(type(x) is int and x > 0 for x in (ne, z, nk)) and s in (3, 5)
             and identical(s, r["factor"]) and identical(s, coarse["factor"]) and identical(s, t["operator"]["offgrid"])
             and ne == coarse["ne"]*s and type(t["shift"]) is int and 0 < abs(t["shift"]) < ne
             and t["shift"] == s*coarse["shift"] == s*t["request"]["shift"] == r["shift"]
             and t["voltage"] == t["shift"]*a["step"] and a["step"] == r["step"] == coarse["step"]/s
             and r["parent_step"] == coarse["step"] and a["energy_scale_eV"] == r["energy_scale_eV"]
             and all(0. < x < math.inf for x in (a["current_scale"], a["energy_scale_eV"], a["spin"],
                                                a["step"], a["kT"], *a["wk"]))
             and len(a["wk"]) == nk and len(a["en"]) == ne, "LA group axes")
    _same(np.diff(a["en"]), np.full(ne-1, a["step"]), "LA group spacing", atol=128*_EPS*max(map(abs, a["en"])))
    ac, plan = t["passport"]["acoustic"], meta["diagnostic_plan"]
    _require(ac["step"] == coarse["step"] and ac["kT"] == a["kT"] and ac["vertex"] == "cell"
             and 0. < ac["cutoff"] < math.inf and ac["shifts"] == math.ceil(ac["cutoff"]/coarse["step"])
             and plan["coarse_shifts"] == ac["shifts"] and plan["fine_shifts"] == math.ceil(ac["cutoff"]/a["step"])
             and ac["shifts"]*s < ne and plan["fine_shifts"] < ne, "LA group shell counts")
    _same(r["cutoff_eV"], ac["cutoff"]*a["energy_scale_eV"], "LA group cutoff")
    for key, x in (("L", l), ("P", p)):
        _require(isinstance(x, np.ndarray) and x.shape == (z, z, ne, nk) and x.dtype == np.complex128
                 and meta["source"][key]["element"] == "ComplexF64"
                 and identical(meta["source"][key]["shape"], list(x.shape)), "LA group shape "+key)
        d = x.diagonal(axis1=0, axis2=1)
        _require(not d.imag.any() and np.isfinite(d).all() and d.real.min() >= 0., "LA group diagonal "+key)
        block = max(1, 2**16//(z*z))
        for k in range(nk):
            for start in range(0, ne, block):
                part = x[:, :, start:start+block, k]
                scale = abs(part).max(axis=(0, 1))
                defect = abs(part-part.swapaxes(0, 1).conj()).max(axis=(0, 1))
                _require(np.isfinite(scale).all() and (defect <= _MATRIX*scale).all(), "LA group Hermitian "+key)
    return t, s


def _term(root, meta, name, s):
    t, row = meta["plan"], meta["terms"][name]
    a, plan = t["axes"], meta["diagnostic_plan"]
    nk = a["nk"]
    separate = name.endswith("_rings")
    group = list(range(1, nk+1)) if separate else [1]*nk
    pairs = nk*(nk+1)//2 if separate else 1
    coarse = name.startswith("original")
    n = 0 if name == "elastic" else plan["coarse_shifts" if coarse else "fine_shifts"]
    # Штатная формула тепловой пары. У исходной меры шаг равен s
    # электронным шагам, у уточнённой один, у упругой только m=0.
    thermal = dict(axes=a, model=t["model"], passport=dict(acoustic=dict(shifts=n)),
                   request=dict(offgrid=s) if coarse else {})
    shifts, em, ab = _thermal(thermal, "acoustic")
    _require(row.keys() == {"shifts", "group", "covariance", "emission", "absorption"}
             and identical(row["shifts"], shifts) and identical(row["group"], group), "LA group indices "+name)
    for key, expected in (("emission", em), ("absorption", ab)):
        _require(type(row[key]) is list and all(type(x) is float and x >= 0. for x in row[key]),
                 "LA group thermal factors "+name)
        _same(row[key], expected, "LA group "+key+" "+name)
    directory = root/name/"kernels"
    _require(not (root/name).is_symlink() and directory.is_dir() and not directory.is_symlink()
             and {x.name for x in directory.iterdir()} == {"acoustic_covariance.bin"}, "LA group files "+name)
    c = _file(directory, "acoustic_covariance", row["covariance"], [a["nz"], 1, n+1, pairs])
    _require(c.min() >= 0., "LA group negative covariance "+name)
    return Kernel(group, shifts, row["emission"], row["absorption"], c, None)


def _kernel_checks(terms, result, weights, s):
    wk = np.asarray(weights)/math.fsum(weights)
    # Идём по обеим ориентациям, хотя в файле записан только треугольник.
    for name in ("original", "fine"):
        raw, grouped = terms[name+"_rings"], terms[name]
        rows = result[name+"_support"]["rows"]
        _require(len(rows) == len(raw.shifts), "LA group masks "+name)
        avg = np.zeros_like(grouped.covariance)
        for i, wi in enumerate(wk):
            for j, wj in enumerate(wk):
                avg[..., 0] += wi*wj*raw.covariance[..., raw.pair(i, j)]
        _same(avg, grouped.covariance, "LA group ring average "+name, rtol=128*_EPS*len(wk))
        for r, row in enumerate(rows):
            zeros = (1+np.flatnonzero(~raw.covariance[:, 0, r].any(axis=0))).tolist()
            opened = zeros if grouped.covariance[:, 0, r].any() else []
            _require(identical(zeros, sorted(row["kinematic"]+row["other_zeros"]))
                     and identical(opened, row["opened_ids"]) and row["opened_count"] == len(opened)
                     and row["shift"] == raw.shifts[r] and row["native_shift"] == r, "LA group zero mask "+name)
    fine = terms["fine"].covariance
    _same(fine.sum(axis=2, keepdims=True), terms["elastic"].covariance, "LA group elastic sum",
          rtol=64*_EPS*fine.shape[2])
    # Отклонение двух независимых квадратур до факторов Бозе. У крайних
    # оболочек используем только узлы, существующие на тонкой оси.
    projection = {}
    for label, suffix in (("grouped", ""), ("rings", "_rings")):
        coarse = terms["original"+suffix].covariance[:, 0]
        fine = terms["fine"+suffix].covariance[:, 0]
        projected = np.zeros_like(coarse)
        for r in range(fine.shape[1]):
            m, f = divmod(r, s)
            projected[:, m] += (1.-f/s)*fine[:, r]
            if f:
                projected[:, m+1] += (f/s)*fine[:, r]
        diff = abs(projected-coarse)
        norm = np.linalg.norm
        scale = max(norm(coarse), norm(projected), np.finfo(float).tiny)
        projection[label] = dict(max_abs=float(diff.max()), relative=float(norm(diff)/scale))
    return projection


def _sources(a, files, kernel, labels, energy, scale):
    """Независимо собрать n′ и p′ на каждом кольце и измерить приход минус уход."""
    wk, ne = a["wk"], a["ne"]
    events = np.zeros((len(kernel.shifts), 3))
    collision = np.zeros(ne)
    moments = np.zeros(len(_MOMENTS))
    block = max(1, 2**16//a["nz"]**2)
    for k, weight in enumerate(wk):
        for start in range(0, ne, block):
            stop = min(start+block, ne)
            n, p = _transfer(files, kernel, wk, k, start, stop, scale, events)
            sl = slice(start, stop)
            l, b = (_diagonal(files[key][:, :, sl, k]).real for key in ("L", "P"))
            gain = np.einsum("ze,ze->e", _diagonal(n).real, b)
            loss = np.einsum("ze,ze->e", _diagonal(p).real, l)
            current = (scale*weight)*(gain-loss)
            power = current*energy[sl]
            collision[sl] += current
            moments += (current.sum(), power.sum(), scale*weight*gain.sum(), scale*weight*loss.sum(),
                        abs(current).sum(), abs(power).sum())
    return dict(zip(_MOMENTS, moments.tolist(), strict=True)), np.bincount(labels, collision), collision, events


def _cuts(flow, signed, watts):
    # Приращение в a от пары (a,b) равно балансу b→a минус a→b.
    # Мощность, напротив, определяется направлением изменения энергии.
    net, heat = signed.T-signed, watts+watts.T
    cuts = []
    for i in range(len(flow)):
        for j in range(i+1, len(flow)):
            cuts.append(dict(a=i+1, b=j+1, a_to_b=float(flow[i, j]), b_to_a=float(flow[j, i]),
                             activity=float(flow[i, j]+flow[j, i]), net_to_a=float(net[i, j]),
                             power=float(heat[i, j])))
    return cuts, flow.sum(0), flow.sum(1), net.sum(1)


def _split(flow, signed, watts, events, quanta):
    cuts, incoming, outgoing, net = _cuts(flow, signed, watts)
    elastic, absorption, emission = events.sum(0).tolist()
    return dict(elastic=elastic, absorption=absorption, emission=emission,
                absorption_power=float(quanta @ events[:, 1]), emission_power=float(quanta @ events[:, 2]),
                power=float(quanta @ (events[:, 1]-events[:, 2])), cross_power=math.fsum(x["power"] for x in cuts),
                incoming=incoming.tolist(), outgoing=outgoing.tolist(), net=net.tolist(),
                activity=(incoming+outgoing).tolist(), cuts=cuts)


def _exchange(a, files, support, labels, energy, scale, raw, quanta):
    """События с нижней и верхней энергией, до суммирования по разрезам.

    flow[i,j] переносит из i в j. signed[i,j] накапливает поглощение
    минус испускание для нижней группы i и верхней j. Так вычитание
    близких потоков выполнено до суммирования по энергии и по оболочкам.
    """
    wk, ne = a["wk"], a["ne"]
    l, p = files["L"], files["P"]
    ng = int(labels.max())+1
    # Для усреднённого ядра различаем пару, где до усреднения C=0,
    # и пару с исходным ненулевым C. В обоих случаях множитель в самом
    # событии — один и тот же усреднённый коэффициент. Обе части считаем
    # прямо, без разности результатов двух моделей.
    count = 1 if raw is None else 2
    flow = np.zeros((count, ng, ng))
    signed, watts = np.zeros_like(flow), np.zeros_like(flow)
    events, collision = np.zeros((count, len(support), 3)), np.zeros(ne)
    observed = 0
    for row, kernel, r, pairs in support:
        m = row["shift"]
        n = ne-m
        rates = np.zeros((count, 2, n))
        for i, j in pairs:
            part = int(raw is not None and raw.covariance[:, 0, r, raw.pair(i, j)].any())
            up, down = rates[part]
            c = kernel.covariance[:, :, r, kernel.pair(i, j)]
            factor = scale*wk[i]*wk[j]
            rate = _rate(l[:, :, :n, i], p[:, :, m:, j], c, None)
            up += factor*(kernel.absorption[r] if m else 1.)*rate
            if m:
                reverse = _rate(l[:, :, m:, j], p[:, :, :n, i], c, None)
                down += factor*kernel.emission[r]*reverse
        if not m:
            events[:, r, 0] = rates[:, 0].sum(1)
            continue
        up, down = rates.sum(0)
        observed += int(np.count_nonzero((up != 0.) | (down != 0.)))
        events[:, r, 1:] = rates.sum(2)
        delta = up-down
        collision[:n] -= delta
        collision[m:] += delta
        # При m, кратном исходному периоду, обмен между группами
        # отсутствует даже при ненулевой передаче энергии внутри группы.
        source, target = labels[:n], labels[m:]
        cross = source != target
        indices = ng*source[cross]+target[cross]

        def bins(x):
            return np.bincount(indices, x[cross], minlength=ng*ng).reshape(ng, ng)

        for part, (up, down) in enumerate(rates):
            delta = up-down
            flow[part] += bins(up)+bins(down).T
            signed[part] += bins(delta)
            watts[part] += bins((energy[m:]-energy[:n])*delta)
    separate = {}
    if raw is not None:
        for part, name in enumerate(("opened", "retained")):
            separate[name] = _split(flow[part], signed[part], watts[part], events[part], quanta)
    totals = _cuts(flow.sum(0), signed.sum(0), watts.sum(0))
    return events.sum(0), collision, observed, totals, separate


def _threshold(row):
    return float(max(64*_EPS*max(row["gain"], row["loss"]), row["trace_error"], row["sum_error"],
                     abs(row["collision"]), abs(row["gain_error"]), abs(row["loss_error"]), abs(sum(row["net"]))))


def _ratios(net, activity, threshold):
    return dict(relative=net/activity if activity > threshold else 0., resolved=activity > threshold,
                sign_resolved=abs(net) > threshold)


def _measure(t, files, kernel, labels, graph, support, raw):
    """Измерять все варианты на исходных разрезах, включая слитый пробный граф."""
    a = t["axes"]
    energy = (np.asarray(a["en"])-.5*t["voltage"])*a["energy_scale_eV"]
    scale = a["current_scale"]*a["spin"]*a["step"]/(2*math.pi)
    direct, trace, by_source, expected = _sources(a, files, kernel, labels, energy, scale)
    quanta = np.array(kernel.shifts)*(a["step"]*a["energy_scale_eV"])
    events, by_pair, observed, totals, separate = _exchange(a, files, support, labels, energy, scale, raw, quanta)
    cuts, incoming, outgoing, net = totals
    rates = _pairs(events, quanta, direct)
    rates["pair_power"] = rates.pop("power")
    activity = incoming+outgoing
    row = dict(groups=graph["rings"]["groups"], energy_groups=graph["groups"], shifts=kernel.shifts,
               active_shifts=[v["shift"] for v, *_ in support if v["active"]],
               covariance_weight=float(math.fsum(v["covariance_weight"] for v, *_ in support)),
               thermal_error=float(max(v["thermal_error"] for v, *_ in support)), observed_edges=observed,
               incoming=incoming.tolist(), outgoing=outgoing.tolist(), net=net.tolist(), activity=activity.tolist(),
               trace=trace.tolist(), trace_error=float(abs(trace-net).max()),
               sum_error=float(abs(net-(incoming-outgoing)).max()), cuts=cuts,
               cross_power=math.fsum(item["power"] for item in cuts), **direct, **rates)
    threshold = row["threshold"] = _threshold(row)
    for item in cuts:
        item.update(_ratios(item["net_to_a"], item["activity"], threshold))
    ratios = [_ratios(x, y, threshold) for x, y in zip(row["net"], row["activity"], strict=True)]
    row.update({key: [v[key] for v in ratios] for key in ratios[0]})
    errors = dict(events_A_cm2=_gap(expected, events, "LA group directed events", _CURRENT),
                  by_energy_A_cm2=_gap(by_source, by_pair, "LA group injection trace", _CURRENT, summed=True),
                  power_W_cm2=_gap(direct["power"], float(by_pair @ energy), "LA group pair heat", _POWER))
    _require(max(abs(row[k]) for k in ("gain_error", "loss_error", "collision", "trace_error", "sum_error"))
             <= _CURRENT and abs(sum(row["net"])) <= _CURRENT and abs(row["power_error"]) <= _POWER,
             "LA group conservation")
    return row, errors, separate


def _compare(saved, measured, label, worst):
    _require(type(saved) is dict and saved.keys() == measured.keys(), "LA group fields "+label)
    for key, value in measured.items():
        other = saved[key]
        where = label+" "+key
        if key in _EXACT:
            _require(identical(other, value), "LA group "+where)
        elif key == "cuts":
            _require(type(other) is list and len(other) == len(value), "LA group "+where)
            for cut, item in zip(other, value, strict=True):
                _compare(cut, item, where, worst)
        elif key == "pairs":
            _compare(other, value, where, worst)
        else:
            _require((type(other) is float if type(value) is float else type(other) is list
                      and all(type(x) is float for x in other)), "LA group type "+where)
            if key in _WATTS:
                unit, limit = "W_cm2", _POWER
            elif key in ("relative", "thermal_error", "covariance_weight"):
                unit, limit = "dimensionless", _MATRIX
            else:
                unit, limit = "A_cm2", _CURRENT
            error = _gap(other, value, "LA group "+where, limit)
            worst[unit] = max(error, worst.get(unit, 0.))
            if key in ("net", "net_to_a"):
                resolved = np.asarray(measured["sign_resolved"])
                _require(np.all(~resolved | (np.sign(value) == np.sign(other))), "LA group sign "+where)


def _witness(row):
    """Масштаб разрешимости исходных сумм отличается от масштаба повтора."""
    limit = row["threshold"]
    _same(limit, _threshold(row), "LA group threshold")
    net, trace = np.asarray(row["net"]), np.asarray(row["trace"])
    diff = np.asarray(row["incoming"])-np.asarray(row["outgoing"])
    _same(row["trace_error"], max(abs(trace-net)), "LA group trace residual")
    _same(row["sum_error"], max(abs(net-diff)), "LA group sum residual")
    for i, current in enumerate(row["net"]):
        state = _ratios(current, row["activity"][i], limit)
        _require(identical(state, {key: row[key][i] for key in state}), "LA group saved resolution")
    for cut in row["cuts"]:
        state = _ratios(cut["net_to_a"], cut["activity"], limit)
        _require(identical(state, {key: cut[key] for key in state}), "LA group saved cut resolution")


def _verify(root, meta, l, p):
    t, s = _input(meta, l, p)
    result = meta["result"]
    units = dict(energy="эВ", flux="А/см²", power="Вт/см²", net="приток − отток",
                 net_to_a="b_to_a − a_to_b", positive_power="нагрев электронов")
    _require(all(result["units"][k] == v for k, v in units.items()), "LA group sign conventions")
    _require(root.is_dir() and not root.is_symlink() and not (root/"measured").is_symlink(), "LA group directory")
    witness = meta["kernel_witness"]
    base = read_kernels(root/"measured", dict(t, kernel_witness=witness, channels=dict.fromkeys(witness)))
    terms = {name: _term(root, meta, name, s) for name in _CONTROLS}
    projection = _kernel_checks(terms, result, t["axes"]["wk"], s)
    files = {"L": l, "P": p}
    controls, worst = {}, {}
    for name in _CONTROLS:
        kernel = terms[name]
        graph, plan, index, rings, support = _support(t, dict(base, acoustic=kernel))
        _require(graph["plan_matches"] and all(not row["active"] or row["mutual"] for row, *_ in support),
                 "LA group reciprocity "+name)
        if name == "original":
            _require(identical(plan, t["groups"]) and rings is None and graph["groups"] == s
                     and all(identical(result[key], graph[key]) for key in ("period", "labels", "groups")),
                     "LA group original graph")
            labels = index
        acoustic = [entry for entry in support if entry[0]["channel"] == "acoustic"]
        row, errors, separate = _measure(t, files, kernel, labels, graph, acoustic, terms.get(name+"_rings"))
        saved = result[name]
        _compare(saved, row, name, errors)
        _witness(saved)
        if name == "original":
            pairs = {key: row[key] for key in ("elastic", "absorption", "emission", "absorption_power",
                                               "emission_power", "gain_error", "loss_error", "power_error")}
            pairs["power"] = row["pair_power"]
            original = {key: row[key] for key in _MOMENTS}
            _compare(meta["old"], dict(original, pairs=pairs), "parent", errors)
        for key, value in errors.items():
            worst[key] = max(worst.get(key, 0.), value)
        # Сдвиги уже проверены поэлементно. В JSON сохраняем размеры
        # и действительные встречные потоки, а не только их разность.
        row["shells"] = len(row.pop("shifts"))
        row["active_shells"] = len(row.pop("active_shifts"))
        controls[name] = dict(row, max_error=errors, sha256=meta["terms"][name]["covariance"]["sha256"],
                              **separate)
    return dict(status="checked", model=result["model"], factor=s, groups=s, labels=result["labels"],
                period=result["period"], shift=t["shift"], units=units, controls=controls, max_error=worst,
                measured_kernels=len(base), hat_projection=projection, coverage_verified=False)


def verify_la_group(root: Path, meta: dict, L: np.ndarray, P: np.ndarray) -> dict:
    """Повторить измерение LA без обновления откликов и самоэнергий.

    Вызывающая сторона удостоверяет происхождение L,P и исходной описи.
    Здесь сверяются SHA-256 исходных и дополнительных ядер, связность,
    токи и мощность. Оценка точности квадратуры в эту проверку не входит.
    """
    try:
        with np.errstate(divide="raise", over="raise", invalid="raise", under="ignore"):
            return _verify(root, meta, L, P)
    except (OSError, KeyError, AttributeError, IndexError, TypeError, ArithmeticError) as exc:
        raise ValueError(f"invalid LA group data {exc}") from exc
