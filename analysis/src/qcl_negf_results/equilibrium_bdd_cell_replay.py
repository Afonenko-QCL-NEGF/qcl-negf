"""Шаг по постоянным ячейкам Γ. Независимое продолжение и проверка рестарта."""
from __future__ import annotations

import hashlib
import math
import re
import struct

import numpy as np

from .equilibrium import _require
from .equilibrium_bdd_charge import _document
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_free import _block_error
from .equilibrium_bdd_replay import _MATRIX, _gap

_SEALED = ("schema", "input_sha256", "restart_sha256", "versions", "mode_endian", "shift",
           "rule", "mu", "replay", "cell", "mode_files", "changed", "errors", "check", "transfer",
           "profile", "complement", "gauss", "jump_error", "boundary", "charge", "currents")
_PARENT = ("schema", "input_sha256", "identities", "configuration", "source_identity", "versions",
           "restart_sha256", "mode_endian", "bdd_layout", "bdd_applied", "rule", "passport",
           "dimensions", "channels", "execution_options", "mu", "shift", "source_role", "diagnostic_source",
           "axis_convention", "measure")
_CELL = {"cell_continuation", "drive_boundary", "radial_order", "depth", "index", "input_sha256",
         "state_sha256", "h_maximum", "h_relative"}


def _state_digest(key, fresh, endian):
    """Типизированная опись массива Solver. Знаки нулей и порядок байтов существенны."""
    h = hashlib.sha256()
    order = {"little": "<", "big": ">"}[endian]

    def integers(*args):
        h.update(struct.pack(order+"q"*len(args), *args))

    h.update(b"Tuple\0")
    integers(4)
    h.update(b"String\0")
    integers(len(key))
    h.update(key.encode("ascii"))
    for name in ("n", "p", "U"):
        a = fresh[name]
        h.update(b"Array\0")
        integers(a.ndim, *a.shape)
        if name != "U":
            h.update(b"Complex\0")
            integers(16, 2)
        for _ in range(1 if name == "U" else 2):
            h.update(b"Float64\0")
            integers(8, 0)
        h.update(memoryview(a.ravel(order="F")).cast("B"))
    return h.hexdigest()


def _axes(t):
    cfg, rule, d = t["configuration"], t["rule"], t["cell"]["depth"]
    rank, nk, n = cfg["rank"], cfg["rings"], rule["length"]

    def line(m):
        return "ComplexF64", [rank, rank, m, nk]

    table = {"bdd_"+k: line(n) for k in ("G", "L", "P", "Y", "S", "cell_h")}
    for state in ("used", "fresh"):
        prefix = "bdd_"+state+"_"
        table.update({prefix+k: line(n) for k in "rnph"})
        table[prefix+"U"] = "Float64", [sum(cfg["cells"])]
    table["bdd_cell_upper"] = line(n+2*d)
    table["bdd_cell_green"] = line(n+2*rule["pad"])
    return table


def _header(root, t, src):
    meta, op, field = t["cell"], t["replay"], src["matsubara"]["continuation"]
    _require(t["changed"] == "cell_continuation" and op["mode"] == "step"
             and t["process"] == "completed" and t["physical_validation"] == "pending"
             and not op.get("controls") and not {"replacement", "cache", "resonances"} & t.keys()
             and t["versions"]["tree_verified"] is True and t["transfer"]["amount"] == 0.
             and t["axis_convention"] == "rank,rank,energy,ring in column-major order, U on spatial cells"
             and t["measure"] == ("constant Gamma=n+p per energy cell, E/E0, upper y in steps, "
                                  "g_s deltaE/(2pi) times k dk/(2pi)"), "BDD cell mode")
    seal, sha = _document(root, "cell_seal.toml")
    _require(t["cell_seal_sha256"] == sha and identical(seal, {k: t[k] for k in _SEALED}), "BDD cell seal")
    method, boundary = op["cell_continuation"], op["drive_boundary"]
    _require(method in ("cut", "pad", "full") and boundary in ("window_paired", "shared_paired")
             and meta["cell_continuation"] == method and meta["drive_boundary"] == boundary, "BDD cell selection")
    pad, shift = field["rule"]["pad"], field["shift"]
    depth = {"cut": 0, "pad": pad, "full": pad+abs(shift)*(src["matsubara"]["periods"]//2)}[method]
    _require(type(shift) is int and shift != 0 and identical(t["shift"], shift)
             and identical(meta["depth"], depth) and identical(meta["radial_order"], field.get("radial_order", 0))
             and identical(meta["radial_order"], t["configuration"].get("bdd_radial_order", 0)), "BDD cell grid")
    index = meta["index"]
    _require(type(index) is int and index >= 1
             and set(meta) == (_CELL if index == 1 else _CELL | {"previous_sha256"}), "BDD cell index")
    for k in ("input_sha256", "state_sha256", "previous_sha256"):
        if k in meta:
            _require(re.fullmatch("[0-9a-f]{64}", meta[k]) is not None, "BDD cell hash")
    table = _axes(t)
    files = t["mode_files"]
    _require(set(files) == set(table) == {p.stem for p in root.glob("*.bin")}, "BDD cell files")
    for key, (kind, shape) in table.items():
        _require(files[key]["element"] == kind and identical(files[key]["shape"], shape), "BDD cell axes "+key)


def cell_input(root, t, src, state, previous, read):
    """Проверить происхождение n, p, U до восстановления обеих линий."""
    _header(root, t, src)
    meta = t["cell"]
    _require((previous is None) == (meta["index"] == 1), "BDD cell restart required")
    if previous is None:
        return {key: state[key] for key in ("n", "p", "U")}
    old, sha = _document(previous, "summary.toml")
    _require(sha == meta["previous_sha256"], "BDD cell previous SHA-256")
    for k in _PARENT:
        _require(identical(old[k], t[k]), "BDD cell restart "+k)
    _header(previous, old, src)
    for k in ("mode", "state", "step", "cell_continuation", "drive_boundary"):
        _require(identical(old["replay"].get(k), t["replay"].get(k)), "BDD cell restart "+k)
    _require(old["cell"]["input_sha256"] == meta["input_sha256"]
             and old["cell"]["index"]+1 == meta["index"], "BDD cell restart identity")
    fresh = {}
    for key, record in old["mode_files"].items():
        a = read(previous, key, record, old["mode_endian"])
        if key in ("bdd_fresh_n", "bdd_fresh_p", "bdd_fresh_U"):
            fresh[key[-1]] = a
    check_state(old, fresh)
    _require(_document(previous, "summary.toml")[1] == sha, "BDD cell restart changed")
    return fresh


def check_state(t, fresh):
    c = t["cell"]
    _require(_state_digest(c["input_sha256"], fresh, t["mode_endian"]) == c["state_sha256"],
             "BDD cell state SHA-256")


def _line(width, height, depth):
    """Интеграл Коши от постоянной Γ. Свёртка по лагам с дополнением нулями."""
    r, _, n = width.shape
    lag = np.arange(1-n-depth, n+depth, dtype=float)
    if height == 0:
        kernel = np.log(np.abs((lag+.5)/(lag-.5)))
    else:
        kernel = np.log1p(1/(lag-.5+1j*height))
    # В результате берём только лаги, при которых ни один вход не оборачивается.
    size = 1 << (len(kernel)-1).bit_length()
    symbol = np.fft.fft(kernel/(2*np.pi), n=size)
    out = np.empty((r, r, n+2*depth), complex)
    for i, row in enumerate(width):
        transformed = np.fft.fft(row, n=size, axis=-1)
        out[i] = np.fft.ifft(transformed*symbol, axis=-1)[:, n-1:2*n+2*depth-1]
    return out


def check_lines(t, used, fresh, upper, returned, weights):
    """Различать сырой выход H и интеграл Γ′, который задаст следующий вход."""
    meta, rule = t["cell"], t["rule"]
    n, y, d = rule["length"], rule["y"], meta["depth"]
    actual = np.empty_like(upper)
    errors = dict(r=0., upper=0., returned=0.)
    norms = np.zeros(3)
    peak = 0.
    _require(np.array_equal(upper[:, :, d:d+n, :], used["h"]), "BDD upper centres")
    for k, weight in enumerate(weights):
        width = used["n"][..., k]+used["p"][..., k]
        real = _line(width, 0., 0)
        actual[..., k] = _line(width, y, d)
        predicted = _line(fresh["n"][..., k]+fresh["p"][..., k], y, 0)
        for name, saved, calculated in (("r", used["r"], real), ("upper", upper, actual[..., k]),
                                        ("returned", returned, predicted)):
            value = _block_error(saved[..., k:k+1], calculated[..., None], "cell "+name)
            errors[name] = max(errors[name], value["error"])
        h = fresh["h"][..., k]
        difference = predicted-h
        peak = max(peak, float(abs(difference).max()))
        for i, a in enumerate((difference, predicted, h)):
            norms[i] += weight*np.vdot(a, a).real
    relative = math.sqrt(norms[0]/max(norms[1], norms[2], np.finfo(float).tiny))
    _gap(meta["h_relative"], relative, "cell h_relative", _MATRIX)
    _gap(meta["h_maximum"], peak, "cell h_maximum", _MATRIX)
    return actual, dict(errors=errors, h_relative=relative, h_maximum=peak)
