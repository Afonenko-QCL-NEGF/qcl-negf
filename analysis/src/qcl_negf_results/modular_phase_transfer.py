"""Перенос двух инжекций по подцентрам одной и той же полевой сетки БДД."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _EPS, _require
from .equilibrium_bdd_checkpoint import _digest, identical
from .equilibrium_bdd_measurement import _array
from .modular_fill_start import first_saved_input
from .modular_group_start import _base_plan
from .modular_models import DIAGONAL_BDD_IDS
from .modular_offgrid import _bits, _controls, _partners, _plan, _point_disk, offgrid_factor

_PHASE = {"phase_power", "phase_start"}
_CONFLICT = {"group_start", "start_fraction", "save_history", "mass_near", "radial_rule",
             "radial_order", "radial_rank", "radial_nodes", "radial_inertia",
             "cell_level", "guard_order", "cell_rule", "cell_moments", "cell_candidate_limit"}
_AVERAGE = {"resolved": (), "mean": ("n", "p"), "mean_n": ("n",), "mean_p": ("p",)}
_FIELDS = ("n", "p", "width")
_TINY = np.finfo(float).tiny


def verify_phase_plan(t):
    """Проверить явность опций и бюджет над штатным планом подцентров."""
    req, p = t.get("request", {}), t.get("plan", {})
    _require(not any(_PHASE.intersection(t.get(key, {})) for key in ("operator", "iteration", "storage"))
             and "phase_start" not in p and ("phase_start" in req) == ("phase_start" in t)
             and ("phase_power" in req) == ("phase_power" in t) == ("phase_power" in p),
             "modular phase option placement")
    if "phase_power" not in req:
        _require("phase_start" not in req, "modular phase_start without phase_power")
        return None
    s = offgrid_factor(t)
    _require(req["phase_power"] is True and s > 1 and type(t["phase_power"]) is dict and t["phase_power"]
             and not _CONFLICT.intersection(req) and not {"history_window", "mass_near", "group_start",
                                                         "radial", "cell"}.intersection(p)
             and not {"group_start", "fill_start", "history_window"}.intersection(t),
             "modular phase_power options")
    a, op, it, model = t["axes"], t["operator"], t["iteration"], t["model"]
    _require(model["id"] == req["model"] in DIAGONAL_BDD_IDS
             and model["covariance"] == "D" and model["representation"] == "bdd_coordinates"
             and op["backend"] == req.get("backend", "band") == "band"
             and identical(op["tails"], 0) and identical(req.get("tails", 0), 0)
             and type(t["shift"]) is int and 0 < abs(t["shift"]) < a["ne"]
             and it.get("accelerator", "none") == req.get("accelerator", "none") in ("none", "diagonal")
             and it["prepare"] == req.get("prepare", "none") == "none"
             and identical(it["steps"], 0) and identical(req.get("steps", 0), 0) and t["preparation"] == [],
             "modular phase_power operator")
    free, save = req.get("free", 1), req.get("save_free", False)
    _require(type(free) is int and 1 <= free <= 1050 and identical(it["free"], free) and identical(t["steps"], free)
             and type(t["checks"]) is list and len(t["checks"]) == free and all(
                 identical(row["step"], i) and row["mode"] == "free" for i, row in enumerate(t["checks"], 1))
             and type(save) is bool and (save or free == 1) and ("free_files" in t) == save
             and (not save or (type(t["free_files"]) is list and len(t["free_files"]) == free-1)),
             "modular phase_power requires every free step")
    _controls(t, s)
    coarse = _plan(t, s)
    _partners(t, s, coarse["ne"])
    z, e, k = (a[x] for x in ("nz", "ne", "nk"))
    expected = dict(extra_bytes=32*z*z*e*k+8*z+256*z*e*k+1024*e+4096, disk_bytes=0)
    env, storage = t["environment"], t["storage"]
    memory = p["required_bytes"]+expected["extra_bytes"]
    disk = _point_disk(t, coarse)+2*p.get("anderson", {}).get("log_bytes", 0)
    _require(identical(p["phase_power"], expected)
             and all(type(x) is int and 0 < x < 2**63 for x in (
                 p["required_bytes"], p["kernel_bytes"], storage["required_bytes"], memory, disk))
             and p["required_bytes"] >= storage["required_bytes"]+p.get("anderson", {}).get("extra_bytes", 0)
             and identical(env["required_memory_bytes"], memory) and identical(env["required_disk_bytes"], disk)
             and type(env.get("additional_safe_bytes")) is int and memory <= env["additional_safe_bytes"]
             and type(env.get("available_disk_bytes")) is int and disk <= env["available_disk_bytes"],
             "modular phase_power budget")
    return expected


def _records(t, entries, prefix):
    a = t["axes"]
    z = a["nz"]
    _require(type(entries) is dict and entries.keys() == {prefix+name for name in ("n", "p", "U")},
             "modular phase_start records "+prefix)
    for name, rec in entries.items():
        potential = name == prefix+"U"
        dims = [z] if potential else [z, z, a["ne"], a["nk"]]
        _require(type(rec) is dict and rec.keys() == {"shape", "element", "sha256"}
                 and rec["element"] == ("Float64" if potential else "ComplexF64")
                 and identical(rec["shape"], dims), "modular phase_start file "+name)
        _digest(rec["sha256"])


def _witness(t):
    req, info = t["request"], t["phase_start"]
    mode = req["phase_start"]
    _require(type(mode) is str and mode in _AVERAGE and t.get("restart_mode") == "fresh"
             and "previous_sha256" in t, "modular phase_start mode or restart")
    _digest(t["previous_sha256"])
    _require(type(info) is dict and info.keys() == {"mode", "factor", "ne", "shift", "source", "files", "changes"}
             and info["mode"] == mode and identical(info["factor"], req["offgrid"])
             and identical(info["ne"], t["axes"]["ne"]) and identical(info["shift"], t["shift"]),
             "modular phase_start witness")
    before, after, changes = info["source"], info["files"], info["changes"]
    _records(t, before, "fresh_")
    _records(t, after, "used_")
    first, direct = first_saved_input(t)
    _require(direct and all(identical(first[name], rec) for name, rec in after.items())
             and identical(t["checks"][0]["mu"], t["mu"]), "modular phase_start first input")
    _require(type(changes) is dict and changes.keys() == set(_FIELDS)
             and all(type(x) is float and 0. <= x <= 2. for x in changes.values()),
             "modular phase_start norms")
    for key in ("n", "p", "U"):
        same = identical(before["fresh_"+key], after["used_"+key])
        _require(same or key in _AVERAGE[mode], "modular phase_start copy "+key)
        if key != "U" and same:
            _require(changes[key] == 0., "modular phase_start unchanged "+key)
    if all(identical(before["fresh_"+key], after["used_"+key]) for key in ("n", "p")):
        _require(changes["width"] == 0., "modular phase_start unchanged width")
    return info


def _state(a, data, prefix):
    nz, ne, nk = a["nz"], a["ne"], a["nk"]
    u = data[prefix+"U"]
    _require(isinstance(u, np.ndarray) and u.dtype == np.float64 and u.shape == (nz,)
             and np.isfinite(u).all(), "modular phase_start U")
    pair = [data[prefix+key] for key in ("n", "p")]
    _require(all(isinstance(x, np.ndarray) and x.dtype == np.complex128 and x.shape == (nz, nz, ne, nk)
                 for x in pair), "modular phase_start pair")
    return u, pair


def _diagonal(array, cells, k, s, *, averaged):
    x = array[:, :, cells, k]
    diag = x.diagonal(axis1=0, axis2=1)
    _require(np.count_nonzero(x) == np.count_nonzero(diag) and not diag.imag.any()
             and np.isfinite(diag).all() and (diag.real >= 0.).all(), "modular phase_start diagonal")
    d = diag.real.reshape(-1, s, diag.shape[-1])
    if averaged:
        # При усреднении сумма начинается с +0, включая мнимые и
        # внедиагональные части. При копировании сохраняется и знак нуля.
        _require(not (np.signbit(x.real).any() or np.signbit(x.imag).any()), "modular phase_start signed zero")
        _bits(d, d[:, :1], "phase_start constant")
    return d


def _sum(d):
    # Длина s <= 15. Повторяем порядок сложения внутри одной ячейки.
    total = np.zeros_like(d[:, 0])
    for j in range(d.shape[1]):
        total += d[:, j]
    return total


def _norm(sums, weight, before, after):
    # В порядке k, E, z, c пропуском строго нулевых внедиагональных
    # элементов. Размер буфера ограничен одним фрагментом кольца.
    for i, x in enumerate((before, after, before-after)):
        terms = np.ravel(weight*np.square(x), order="C")
        terms[0] += sums[i]
        np.cumsum(terms, out=terms)
        sums[i] = terms[-1]


def _replay(t, info, first, source):
    a, s = t["axes"], info["factor"]
    selected = _AVERAGE[info["mode"]]
    u, new = _state(a, first, "used_")
    prior = None
    if source is not None:
        old, fresh = source
        _require(offgrid_factor(old) == s and all(identical(old[name], t[name]) for name in (
                 "model", "axes", "operator", "shift", "voltage", "mu", "kernel_witness"))
                 and all(identical(old["mode_files"][name], rec) for name, rec in info["source"].items()),
                 "modular phase_start parent")
        u0, prior = _state(a, fresh, "fresh_")
        _bits(u, u0, "phase_start U")
    z, count = a["nz"], a["ne"]//s
    block = max(1, 2**16//(z*z*s))
    sums = np.zeros((3, 3))
    errors = dict.fromkeys(_FIELDS, 0.)
    _require(len(a["wk"]) == a["nk"] and all(type(w) is float and 0. < w < math.inf for w in a["wk"]),
             "modular phase_start weights")
    for k, weight in enumerate(a["wk"]):
        for start in range(0, count, block):
            sl = slice(start*s, min(start+block, count)*s)
            current = [_diagonal(x, sl, k, s, averaged=key in selected)
                       for key, x in zip(("n", "p"), new, strict=True)]
            current.append(current[0]+current[1])
            _require(np.isfinite(current[2]).all(), "modular phase_start width")
            if prior is None:
                continue
            original = [_diagonal(x, sl, k, s, averaged=False) for x in prior]
            original.append(original[0]+original[1])
            for i, key in enumerate(_FIELDS):
                before, after = original[i], current[i]
                x, y = _sum(before), _sum(after)
                if key in selected:
                    _bits(after, (x/s)[:, None], "phase_start mean "+key)
                elif key != "width":
                    _bits(new[i][:, :, sl, k], prior[i][:, :, sl, k], "phase_start copy "+key)
                scale = np.maximum(np.maximum(x, y), _TINY)
                gap = abs(x-y)/scale
                _require(np.all(abs(x-y) <= 8*s*_EPS*scale), "modular phase_start integral "+key)
                errors[key] = max(errors[key], float(gap.max()))
                _norm(sums[i], weight, before, after)
    if prior is None:
        return None, None
    norms = {}
    for key, (x, y, d) in zip(_FIELDS, sums, strict=True):
        value = math.sqrt(d/max(x, y, _TINY))
        _require(math.isclose(info["changes"][key], value, rel_tol=32*_EPS, abs_tol=0.),
                 "modular phase_start change "+key)
        norms[key] = value
    return norms, errors


def verify_phase_transfer(root, t, *, saved=None, source=None, kernels=None):
    """Проверить первую свободную пару. Без предка среднее восстановить нельзя."""
    try:
        for name in _PHASE:
            path = root/name
            _require(not path.exists() and not path.is_symlink(), "unexpected modular phase directory")
        if verify_phase_plan(t) is None:
            return None
        _require(kernels and kernels.keys() == t["kernel_witness"].keys() and all(
            x.probes is None and x.covariance.shape[:2] == (t["axes"]["nz"], 1)
            and (x.covariance >= 0.).all() for x in kernels.values()), "modular phase_power kernels")
        _base_plan(t, kernels)
        if "phase_start" not in t:
            return None
        info = _witness(t)
        single = len(t["checks"]) == 1
        area = root if single else root/"free_1"
        _require(area.is_dir() and not area.is_symlink(), "modular phase_start directory")
        first = saved if single and saved is not None else {
            name: _array(area, name, rec, "little") for name, rec in info["files"].items()}
        with np.errstate(over="raise", divide="raise", invalid="raise", under="ignore"):
            norms, errors = _replay(t, info, first, source)
        return dict(**info, previous_sha256=t["previous_sha256"], source_verified=source is not None,
                    first_free_verified=True, checked_arrays=3, measured_changes=norms,
                    integral_relative=errors, coverage_verified=False)
    except (ArithmeticError, KeyError, TypeError, AttributeError, IndexError) as exc:
        raise ValueError(f"invalid modular phase transfer {exc}") from exc
