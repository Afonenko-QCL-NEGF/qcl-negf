"""Опоры подцентров, нормы локальных разностей и прямой повтор наблюдаемых."""
from __future__ import annotations

from dataclasses import replace
import math

import numpy as np

from .equilibrium import _require
from .equilibrium_bdd_replay import _CURRENT, _MATRIX, _NUMBER, _POWER, _gap
from .modular_observables import metric_header, replay
from .modular_offgrid import offgrid_factor, verify_offgrid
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
    if green:
        from .modular_green import verify_green
        record["samples"] = verify_green(point, data)
    return record


def offgrid_replay(root, t, files, read_arrays, *, kernels=None, green=False, parent=False):
    """Проверить два комплекта опор последнего шага и раздельные погрешности."""
    area = root/"offgrid"
    s = offgrid_factor(t)
    if s == 1:
        _require(not area.exists() and not area.is_symlink() and
                 not {"offgrid", "offgrid_controls", "offgrid_resources"}.intersection(t),
                 "unexpected modular offgrid directory or evidence")
        return None
    names = {"centres", "transfer"}
    _require(area.is_dir() and not area.is_symlink() and {p.name for p in area.iterdir()} == names
             and t["offgrid_files"].keys() == t["offgrid_controls"].keys() == names,
             "modular offgrid directory")
    _require(t["offgrid"].keys() == {"sources", "integral", "dispersion"}, "modular offgrid report")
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
    report = verify_offgrid(t, files, **saved)
    report["checked_arrays"] = 24
    for name, a, b, f, power in (
        ("integral", saved["centres"], saved["transfer"], s,
         points["transfer"]["metrics"]["fresh"]-points["centres"]["metrics"]["fresh"]),
        ("sources", saved["transfer"], files, 1, t["metrics"]["fresh"]-points["transfer"]["metrics"]["fresh"]),
    ):
        report[name] = _check(t["offgrid"], name, _differences(t["axes"], a, b, f, power))
    if parent:
        return report
    _require(kernels is not None, "modular offgrid needs paired kernels")
    for name, point in points.items():
        f = s if name == "centres" else 1
        report[name+"_replay"] = _read_point(point, saved[name], kernels, f, green)
    if green:
        # Обязательно проверяем энергию между прежними узлами.
        from .modular_green import verify_green
        centre = s*int(np.argmin(abs(np.asarray(t["axes"]["en"][s//2::s])-t["mu"])))+s//2
        report["inner_samples"] = verify_green(t, files, [(centre-1, 0), (centre+1, 0)])
    return report
