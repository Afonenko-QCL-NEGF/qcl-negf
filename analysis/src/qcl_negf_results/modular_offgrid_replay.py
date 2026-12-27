"""Опоры подцентров, нормы локальных разностей и прямой повтор наблюдаемых."""
from __future__ import annotations

from dataclasses import replace
import math

import numpy as np

from .equilibrium import _require
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_replay import _CURRENT, _MATRIX, _NUMBER, _POWER, _gap
from .modular_observables import metric_header, replay
from .modular_offgrid import offgrid_factor, verify_offgrid
from .modular_resolved_la import paired_la, read_inherited, resolved_la
from .modular_scatter import scatter


def _differences(axes, left, right, factor, power):
    """На общей оси сравнить две подстановки до свёртки по E, k и z."""
    s = factor
    z = axes["nz"]
    keys = ("G", "L", "P", "used_n", "used_p", "fresh_n", "fresh_p")
    sums = np.zeros((len(keys), 3))
    charge = 0.
    # Независимые суммы по подцентрам исключают большие копии на длинной оси.
    chunk = max(1, (4*2**20)//(16*z*z))
    for k, weight in enumerate(axes["wk"]):
        for j in range(s):
            for start in range(0, axes["ne"]//s, chunk):
                stop = min(axes["ne"]//s, start+chunk)
                for i, key in enumerate(keys):
                    a = left[key][:, :, start:stop, k]
                    b = right[key][:, :, start*s+j:stop*s:s, k]
                    diff = a-b
                    sums[i] += weight*np.array([np.sum(abs(x)**2) for x in (a, b, diff)])
                    if key == "L":
                        charge += weight*np.sum(abs(np.diagonal(diff.real, axis1=0, axis2=1)))
    scale = axes["step"]*axes["spin"]/(2*np.pi*axes["target_dimless"])
    norms = {key: math.sqrt(d/max(a, b, np.finfo(float).tiny)) for key, (a, b, d) in zip(keys, sums, strict=True)}
    return dict(number=float(right["profile"].sum()-left["profile"].sum()), profile=float(scale*charge),
                current=float(np.max(abs(right["current"]-left["current"]))),
                potential=float(np.max(abs(right["fresh_U"]-left["fresh_U"]))),
                power=float(abs(power)), **norms)


def _check(info, key, values):
    _require(info[key].keys() == values.keys(), "modular offgrid comparison "+key)
    for name, value in values.items():
        limit = dict(number=_NUMBER, profile=_NUMBER, current=_CURRENT, power=_POWER).get(name, _MATRIX)
        saved = info[key][name]
        _require(type(saved) is float and (name == "number" or saved >= 0.), "modular offgrid norm "+name)
        _gap(saved, value, "modular offgrid "+key+" "+name, limit)
    return values


def _point(t, name, s):
    item = t["offgrid_controls"][name]
    _require(item.keys() == {"metrics", "channels", "window"} and item["metrics"].keys() == t["metrics"].keys()
             and item["channels"].keys() == t["channels"].keys(), "modular offgrid control "+name)
    metric_header(item["metrics"])
    point = dict(t, **item, mode_files=t["offgrid_files"][name])
    if t.get("operator", {}).get("quadrature") == "adaptive":
        from .modular_cells import centre_operator

        # Обе опоры получены прямым обращением при ψ=0. Средние по ψ
        # существуют только на полном результате, не в offgrid/transfer.
        point["operator"] = centre_operator(t)
    if name == "centres":
        base = t["plan"]["offgrid"]
        step, shift = base["step"], base["shift"]
        point.update(axes=dict(t["axes"], ne=base["ne"], step=step, en=t["axes"]["en"][s//2::s]),
                     shift=shift, voltage=step*shift, plan=dict(t["plan"], pad=base["pad"]))
    return point


def _read_point(point, data, kernels, factor, green):
    if factor != 1:
        kernels = {name: replace(k, shifts=[v//factor for v in k.shifts]) for name, k in kernels.items()}
    result = replay(point, data)
    other = scatter(point, data, kernels)
    record = dict(I=result["metrics"]["I"], current=result["mean_current_A_cm2"],
                  failures=result["diagnostic_failures"]+other["pair_failures"],
                  fresh_relative=other["fresh_relative"], power=result["metrics"]["fresh"])
    if resolved_la(point):
        la = other["channels"]["acoustic"]
        record.update(la_power_W_cm2=la["power"], la_pair_power_W_cm2=la["pairs"]["power"])
    if green:
        from .modular_green import verify_green
        record["samples"] = verify_green(point, data)
    return record


def _actual(report, measured):
    """Два пути из унаследованного Y к уточнённому X. Мощности со знаком."""
    la = report["la_sampling"]
    before_y, after_y, before_x = (report[key+"_replay"] for key in ("transfer", "rebuilt", "retained"))
    after_x = measured["channels"]["acoustic"]
    for source, key, prefix in (("la_power_W_cm2", after_x, ""), ("la_pair_power_W_cm2", after_x["pairs"], "pair_")):
        old_y, new_y, old_x, new_x = before_y[source], after_y[source], before_x[source], key["power"]
        shifts = dict(exchange=new_y-old_y, sources=new_x-new_y, sources_inherited=old_x-old_y,
                      exchange_actual=new_x-old_x)
        _require(all(math.isfinite(v) for v in shifts.values()), "modular LA power differences")
        for name, value in shifts.items():
            la[prefix+name+"_W_cm2"] = value
        # Насколько эффект одной замены LA отличается на X и Y. Замыкание
        # двух путей — тождество, оно само не подтверждает точность LA.
        la[prefix+"interaction_W_cm2"] = math.fsum((shifts["exchange_actual"], -shifts["exchange"]))
        la[prefix+"path_error_W_cm2"] = math.fsum((shifts["exchange"], shifts["sources"],
                                                   -shifts["sources_inherited"], -shifts["exchange_actual"]))


def _subcell_replay(report, t, files, points, saved, kernels, green, cells, measured_power):
    """Разделить смену меры, передачу инжекций и интегрирование внутри подъячеек."""
    _require(kernels is not None, "modular offgrid subcell kernels")
    s = report["factor"]
    powers = {}
    for key in ("centres", "transfer", "direct"):
        if key == "direct" and cells is not None:
            # verify_cells уже выполнил replay и scatter на этих же центрах.
            _require(identical(cells["step"], t["iteration"]["free"]) and cells["status"] == "checked",
                     "modular offgrid subcell step")
            anchor = points["direct"]["metrics"]
            _gap(cells["centre_power_W_cm2"], anchor["fresh"], "modular subcell direct power", _POWER)
            _gap(cells["centre_I"], anchor["I"], "modular subcell direct number", _NUMBER)
            powers[key] = cells["centre_power_W_cm2"]
            report["direct_replay"] = dict(source="cell_replay", step=cells["step"],
                                           power=powers[key], I=cells["centre_I"])
        else:
            item = _read_point(points[key], saved[key], kernels, s if key == "centres" else 1, green)
            report[key+"_replay"] = item
            powers[key] = item["power"]
    if measured_power is None:
        # При чтении предка нет отчёта основной точки. Проверить его на
        # собственных осях, даже если у продолжения другой знак поля.
        report["result_replay"] = _read_point(t, files, kernels, 1, False)
        measured_power = report["result_replay"]["power"]
    _gap(measured_power, t["metrics"]["fresh"], "modular subcell result power", _POWER)
    powers["result"] = measured_power
    states = dict(saved, result=files)
    records = dict(points, result=t)
    changes = {}
    for key, left, right, factor in (("integral", "centres", "transfer", s),
                                     ("sources", "transfer", "direct", 1),
                                     ("within", "direct", "result", 1)):
        a, b = records[left]["metrics"], records[right]["metrics"]
        row = t["offgrid"][key]
        # Число имеет знак. Сами вычитания двух сохранённых Float64
        # воспроизводятся точно, включая малые отличия от нуля.
        _require(identical(row["number"], b["I"]-a["I"])
                 and identical(row["power"], abs(b["fresh"]-a["fresh"])),
                 "modular offgrid subcell endpoints "+key)
        changes[key] = float(powers[right]-powers[left])
        values = _differences(t["axes"], states[left], states[right], factor, changes[key])
        report[key] = _check(t["offgrid"], key, values)
    # Это мощность по средним L,P и пересобранной свежей паре.
    # Среднее пофазной мощности проверяется отдельно в журнале ячеек.
    report["power_of_means_change_W_cm2"] = changes
    report["within_reference"] = "cell/centres"
    return report


def offgrid_replay(root, t, files, read_arrays, *, kernels=None, green=False, parent=False, final_scatter=None,
                   cells=None, measured_power=None):
    """Проверить опоры последнего шага и раздельные погрешности."""
    area = root/"offgrid"
    s = offgrid_factor(t)
    resolved = resolved_la(t)
    paired = paired_la(t)
    raw = root/"la_pairs"
    _require(paired or (not raw.exists() and not raw.is_symlink()), "unexpected modular LA pairs directory")
    inherited = root/"inherited"
    _require(resolved or (not inherited.exists() and not inherited.is_symlink()),
             "unexpected modular LA inherited directory")
    if s == 1:
        _require(not area.exists() and not area.is_symlink() and
                 not {"offgrid", "offgrid_controls", "offgrid_resources"}.intersection(t),
                 "unexpected modular offgrid directory or evidence")
        return None
    names = {"centres", "transfer", "rebuilt"} if resolved else {"centres", "transfer"}
    if paired:
        names.add("retained")
    _require(area.is_dir() and not area.is_symlink() and {p.name for p in area.iterdir()} == names
             and t["offgrid_files"].keys() == t["offgrid_controls"].keys() == names,
             "modular offgrid directory")
    fields = {"sources", "integral", "dispersion"}
    adaptive = t["operator"]["quadrature"] == "adaptive"
    if adaptive:
        _require(not resolved and s in (3, 5), "modular offgrid subcell configuration")
        fields.add("within")
    if resolved:
        fields.add("exchange")
    if paired:
        fields.update(("exchange_actual", "sources_inherited"))
    _require(t["offgrid"].keys() == fields, "modular offgrid report")
    resources = t["offgrid_resources"]
    _require(resources.keys() == {"seconds", "bytes", "compile_seconds", "gc_seconds"}
             and type(resources["bytes"]) is int and all(type(v) in (float, int)
             and math.isfinite(v) and v >= 0 for v in resources.values()), "modular offgrid resources")
    points, saved = {}, {}
    for name in sorted(names):
        directory = area/name
        _require(directory.is_dir() and not directory.is_symlink(), "modular offgrid "+name)
        point = _point(t, name, s)
        points[name] = point
        saved[name] = read_arrays(directory, point)
        _require({p.name for p in directory.iterdir()} == {k+".bin" for k in saved[name]},
                 "modular offgrid binary files")
    if adaptive:
        from .modular_cells import cell_centre

        points["direct"], saved["direct"] = cell_centre(root, t, t["iteration"]["free"], read_arrays)
    report = verify_offgrid(t, files, **saved)
    report["checked_arrays"] = 12*len(saved)
    if adaptive:
        return _subcell_replay(report, t, files, points, saved, kernels, green, cells, measured_power)
    comparisons = [("integral", "centres", "transfer", s)]
    if resolved:
        comparisons.append(("exchange", "transfer", "rebuilt", 1))
    if paired:
        comparisons.extend((("exchange_actual", "retained", "result", 1),
                            ("sources_inherited", "transfer", "retained", 1)))
    comparisons.append(("sources", "rebuilt" if resolved else "transfer", "result", 1))
    for name, left, right, f in comparisons:
        a = saved[left]
        b, target = (files, t) if right == "result" else (saved[right], points[right])
        power = target["metrics"]["fresh"]-points[left]["metrics"]["fresh"]
        report[name] = _check(t["offgrid"], name, _differences(t["axes"], a, b, f, power))
    if parent and not resolved:
        return report
    _require(kernels is not None, "modular offgrid needs paired kernels")
    old = kernels
    if resolved:
        old, report["la_sampling"] = read_inherited(root, t, kernels)
    for name, point in points.items():
        f = s if name == "centres" else 1
        operator = kernels if name == "rebuilt" else old
        report[name+"_replay"] = _read_point(point, saved[name], operator, f, green)
    if resolved:
        # Знак изменения при замене одной LA, в дополнение к модулю
        # разности суммарных мощностей всех каналов в exchange.
        before, after = report["transfer_replay"], report["rebuilt_replay"]
        report["la_sampling"]["exchange_W_cm2"] = after["la_power_W_cm2"]-before["la_power_W_cm2"]
    if paired:
        _actual(report, final_scatter if final_scatter is not None else scatter(t, files, kernels))
    if green:
        # Обязательно проверяем энергию между прежними узлами.
        from .modular_green import verify_green
        centre = s*int(np.argmin(abs(np.asarray(t["axes"]["en"][s//2::s])-t["mu"])))+s//2
        report["inner_samples"] = verify_green(t, files, [(centre-1, 0), (centre+1, 0)])
    return report
