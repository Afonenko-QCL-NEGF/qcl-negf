"""Перенос заполнения с собственного нуля до первой подстановки в поле."""
from __future__ import annotations

import numpy as np

from .equilibrium import _require
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_measurement import _array

_KEYS = ("n", "p", "U")
_LIMITS = {"n": 1, "p": 1, "gamma": 4}


def first_saved_input(t):
    """Вернуть самый ранний сохранённый used и признак прямого старта с него."""
    first = t["free_files"][0] if t.get("free_files") else t["mode_files"]
    direct = t.get("restart_mode") is not None and not t["preparation"] and (
        len(t["checks"]) == 1 or "free_files" in t)
    return first, direct


def _read_start(folder, t, records, *, label="fill_start"):
    a = t["axes"]
    nz = a["nz"]
    _require(isinstance(records, dict) and records.keys() == set(_KEYS)
             and not folder.is_symlink() and folder.is_dir()
             and {p.name for p in folder.iterdir()} == {k+".bin" for k in _KEYS},
             "modular "+label+" file set")
    files = {}
    for key in _KEYS:
        entry = records[key]
        shape = [nz] if key == "U" else [nz, nz, a["ne"], a["nk"]]
        element = "Float64" if key == "U" else "ComplexF64"
        path = folder/(key+".bin")
        _require(isinstance(entry, dict) and entry.keys() == {"shape", "element", "sha256"}
                 and identical(entry["shape"], shape) and entry["element"] == element
                 and not path.is_symlink() and path.is_file(), "modular "+label+" array "+key)
        files[key] = _array(folder, key, entry, "little")
    return files


def _components(x):
    # Без копирования. Проверяем Im отдельно даже в хвосте с большой Re.
    return x.reshape(-1, order="F").view("<f8")


def _check(errors, key, actual, expected, scale):
    # При компенсации слагаемых берём разрядность операндов той же
    # компоненты. Не вводим абсолютный порог ни для хвостов, ни для нулей.
    unit = np.spacing(np.minimum(scale, 2.**1023))
    diff = np.abs(actual-expected)
    _require(np.all(diff <= _LIMITS[key]*unit) and np.all((scale != 0.) | (diff == 0.)),
             "modular fill_start "+key)
    errors[key] = max(errors[key], float(np.max(diff/unit)))


def _replay(fraction, records, files, parent, fresh):
    for key in _KEYS:
        if key == "U" or fraction == 1.:
            _require(identical(records[key], parent["mode_files"]["fresh_"+key]),
                     "modular fill_start copy "+key)
    errors = dict.fromkeys(_LIMITS, 0.)
    if fraction == 1.:
        return errors
    n, p = (_components(files[k]) for k in ("n", "p"))
    n0, p0 = (_components(fresh["fresh_"+k]) for k in ("n", "p"))
    chunk = 2**16
    with np.errstate(under="ignore"):
        for start in range(0, n.size, chunk):
            part = slice(start, start+chunk)
            a, b = n0[part], p0[part]
            remaining, moved = fraction*a, (1.-fraction)*a
            hole, gamma = b+moved, a+b
            _check(errors, "n", n[part], remaining, np.abs(remaining))
            _check(errors, "p", p[part], hole, np.maximum(np.abs(hole), np.maximum(np.abs(moved), np.abs(b))))
            _check(errors, "gamma", n[part]+p[part], gamma,
                   np.maximum(np.abs(gamma), np.maximum(np.abs(a), np.abs(b))))
    return errors


def verify_fill_start(root, t, *, source=None):
    """Проверить начальную пару. Для предка без исходного нуля доступны только его собственные файлы."""
    request, folder = t.get("request", {}), root/"fill_start"
    if "start_fraction" not in request:
        _require("fill_start" not in t and not folder.is_symlink() and not folder.exists(),
                 "unexpected modular fill_start")
        return None
    fraction, witness = request["start_fraction"], t.get("fill_start")
    _require(type(fraction) in (float, int) and 0 < fraction <= 1
             and t["shift"] != 0 and t.get("restart_mode") == "fresh" and "previous_sha256" in t
             and isinstance(witness, dict) and witness.keys() == {"fraction", "files"}
             and identical(witness["fraction"], float(fraction)), "modular fill_start fraction or restart")
    if source is not None:
        parent, fresh = source
        _require(parent["shift"] == 0 and identical(parent["mu"], t["mu"]), "modular fill_start source or mu")
    records = witness["files"]
    files = _read_start(folder, t, records)
    errors = None if source is None else _replay(float(fraction), records, files, parent, fresh)
    first, direct = first_saved_input(t)
    if direct:
        for key in _KEYS:
            _require(identical(first["used_"+key], records[key]), "modular fill_start first free "+key)
    return dict(fraction=float(fraction), previous_sha256=t["previous_sha256"], checked_arrays=len(files),
                source_verified=source is not None, first_free_verified=direct,
                first_free_after_preparation=bool(t["preparation"]),
                max_error_ulp=errors, limits_ulp=_LIMITS.copy())
