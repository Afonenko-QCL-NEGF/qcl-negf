"""Двоичная выдача адаптивного нуля. Порядок индексов Julia, тип и число осей заданы контрактом."""
from __future__ import annotations

import hashlib
import math
import re
import struct
import tomllib
from pathlib import Path

import numpy as np

from .equilibrium import _require
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_zero_measure import nested

SCHEMA = "qcl-bdd-adaptive-zero/v1"
ROLES = ("coarse", "fine", "check")
_META = ("format", "key", "round", "step", "turn", "edges", "nodes", "retained", "history_bytes",
         "carried", "prefix", "proof", "support_sha", "operators")


def digest(s):
    _require(isinstance(s, str) and re.fullmatch("[0-9a-f]{64}", s), "BDD SHA-256")
    return s


def record(path: Path, expected=None):
    _require(not path.is_symlink() and path.is_file() and 0 < path.stat().st_size <= 64*2**20,
             f"BDD metadata {path.name}")
    raw = path.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    if expected is not None:
        _require(sha == digest(expected), f"BDD changed {path.name}")
    return tomllib.loads(raw.decode("utf-8")), sha


def _name(key):
    return key.encode() + b"\0"


def _ints(*values):
    return struct.pack("<"+"q"*len(values), *values)


def _array(shape):
    return _name("Array") + _ints(len(shape), *shape)


def _layout(kind):
    return _name(kind) + _ints(8, 0)


def _seal(meta):
    # _bdd_replay_hash у Solver учитывает типы, размерность и порядок полей.
    h = hashlib.sha256(_name("NamedTuple") + _ints(len(_META)))
    for key in _META:
        h.update(_name(key))
        v = meta[key]
        if key in ("edges", "nodes"):
            _require(isinstance(v, list) and all(type(x) is float for x in v), "adaptive zero axis type")
            h.update(_array((len(v),)) + _layout("Float64") + np.asarray(v, dtype="<f8").tobytes())
        elif key in ("round", "step", "retained", "history_bytes", "carried"):
            _require(type(v) is int and 0 <= v < 2**63, "adaptive zero boundary count")
            h.update(_name("Int64") + _layout("Int64") + _ints(v))
        else:
            _require(isinstance(v, str) and v.isascii(), "adaptive zero boundary field")
            h.update(_name("String") + _ints(len(v)) + v.encode())
    return h.hexdigest()


def matrix(root, files, key, shape, *, h=None):
    desc = files[key]
    real = len(shape) == 1
    element, dtype = ("Float64", "<f8") if real else ("ComplexF64", "<c16")
    size = math.prod(shape)*np.dtype(dtype).itemsize
    path = root/(key+".bin")
    _require(identical(desc, dict(element=element, shape=list(shape), sha256=digest(desc["sha256"])))
             and not path.is_symlink() and path.is_file() and path.stat().st_size == size,
             f"adaptive zero dimensions {key}")
    if h is not None:
        h.update(_array(shape) + _name("Complex") + _ints(16, 2) + 2*_layout("Float64"))
    # Для расчёта следов используется один файл. Независимо от размера
    # матрицы при сверке хеша не создаём вторую полную копию.
    a = np.memmap(path, dtype=dtype, mode="r", shape=(math.prod(shape),))
    check = hashlib.sha256()
    for start in range(0, len(a), 65536):
        block = a[start:start+65536]
        _require(np.isfinite(block).all(), f"adaptive zero nonfinite {key}")
        check.update(block)
        if h is not None:
            h.update(block)
    _require(check.hexdigest() == desc["sha256"], f"adaptive zero changed matrix {key}")
    return a.reshape(shape, order="F")


def boundary(root, result, measure, versions):
    point = root/"zero-restart"
    _require(not point.is_symlink(), "adaptive zero restart link")
    if result["checkpoint_sha256"] == "":
        _require(not point.exists(), "unexpected adaptive zero restart")
        return None
    _require(point.is_dir(), "missing adaptive zero restart")
    receipt, _ = record(point/"receipt.toml", result["checkpoint_sha256"])
    _require(identical(receipt, dict(schema=SCHEMA, versions=versions,
                                     parent_sha256=result["parent_sha256"], index_sha256=receipt["index_sha256"])),
             "adaptive zero receipt versions or origin")
    index, _ = record(point/"index.toml", receipt["index_sha256"])
    _require(index.keys() == {"schema", "endian", "meta", "files", "seal"}
             and index["schema"] == SCHEMA and index["endian"] == 0x04030201, "adaptive zero index")
    meta, files = index["meta"], index["files"]
    _require(set(meta) == set(_META) and meta["format"] == "bdd-adaptive-zero-1" and _seal(meta) == index["seal"],
             "adaptive zero boundary seal")
    for key in ("key", "prefix", "proof", "support_sha", "operators"):
        digest(meta[key])
    n, m = len(meta["nodes"]), len(meta["edges"])-1
    q = result["limits"]
    _require(8 <= n <= q["max_phases"] and 2*n <= q["max_shifts"] and 1 <= m <= q["max_rings"]//4
             and meta["history_bytes"] <= meta["retained"] <= q["max_bytes"]
             and 1 <= meta["round"] <= q["max_rounds"] and meta["step"] <= 5
             and meta["turn"] in ("energy", "radial")
             and meta["round"]-1 <= meta["carried"] <= 6*(meta["round"]-1), "adaptive zero boundary limits")
    if meta["round"] == 1:
        _require(meta["key"] == meta["prefix"] and meta["history_bytes"] == meta["retained"] == 0,
                 "adaptive zero first round")
    names = {f"{role}_{i+1}" for role in ROLES for i in range(n)}
    _require(names == files.keys() and {f.name for f in point.iterdir()} ==
             {"index.toml", "receipt.toml"} | {key+".bin" for key in names}, "adaptive zero boundary inventory")
    r, e = measure["rank"], measure["length"]
    _require(16*r*r*e*9*m*n <= q["max_bytes"], "adaptive zero support memory")
    h = hashlib.sha256(_name("NamedTuple") + _ints(3))
    for role, k in zip(ROLES, (2, 4, 3)):
        h.update(_name(role) + _array((n,)))
        for i in range(n):
            matrix(point, files, f"{role}_{i+1}", (r, r, e, k*m), h=h)
    _require(h.hexdigest() == meta["support_sha"], "adaptive zero support SHA-256")
    return meta, files


def _inventory(last):
    n = len(last["energy"]["nodes"])
    names = set()
    for stage in ("input", "proposal"):
        previous = stage == "proposal" or last["step"] > 0
        for role in ROLES:
            prefix = f"zero_{role}_{stage}_"
            names.update(prefix+s for s in ("U", "h"))
            if previous:
                names.add(prefix+"Y")
            for j in range(1, n+1):
                names.update(prefix+f"{j}_{s}" for s in ("r", "n", "p"))
                if previous:
                    names.update(prefix+f"previous_{j}_{s}" for s in ("G", "L", "P"))
    return names


def _initial(bank, seed, role, phase, edges, step, shape, r, n, p):
    if step or seed is None:
        return None
    meta, supports = seed
    if edges != meta["edges"] or phase not in meta["nodes"]:
        return None
    j = meta["nodes"].index(phase)+1
    key = f"{role}_{j}"
    s = matrix(bank, supports, key, shape)
    error = 0.
    for k in range(shape[-1]):
        for i in range(0, shape[2], 128):
            t = np.s_[:, :, i:i+128, k]
            sigma = r[t]-.5j*(n[t]+p[t])
            _require(np.allclose(s[t], sigma, rtol=2e-13, atol=2e-15), f"adaptive zero initial source {key}")
            error = max(error, float(abs(s[t]-sigma).max()))
    return dict(phase=phase, support_round=meta["round"], support_index=j, support_sha256=supports[key]["sha256"],
                reconstruction_max=error)


def _identity(g, l, p, k):
    worst = 0.
    for j in range(0, g.shape[2], 128):
        t = np.s_[:, :, j:j+128, k]
        jump = 1j*(g[t]-g[t].conj().swapaxes(0, 1))
        a = l[t]+p[t]
        scale = np.maximum(1., np.maximum(np.linalg.norm(jump, axis=(0, 1)), np.linalg.norm(a, axis=(0, 1))))
        worst = max(worst, float(np.max(np.linalg.norm(a-jump, axis=(0, 1))/scale)))
    return worst


def _read_role(root, files, last, role, measure, seed, frame, prior):
    r, e = measure["rank"], measure["length"]
    wk = last["axes"][role]["wk"]
    shape = (r, r, e, len(wk))
    energy = last["energy"]
    density = np.zeros((r, r), dtype=np.complex128)
    spectrum = np.zeros((r, r, len(wk)), dtype=np.complex128)
    scale = measure["step"]/(2*math.pi)
    initial, identity = [], 0.
    arrays = {}
    old_weights = {}
    if prior is not None:
        earlier_d, earlier_s = np.zeros_like(density), np.zeros_like(spectrum)
        old_weights = dict(zip(prior["energy"]["nodes"], prior["energy"]["weights"], strict=True))
    diagnostic = last["diagnostics"][role]
    for stage in ("input", "proposal"):
        prefix = f"zero_{role}_{stage}_"
        u = matrix(root, files, prefix+"U", (measure["cells"],))
        if stage == "proposal":
            _require(np.array_equal(u, diagnostic["next_U"]), "adaptive zero proposed potential")
        matrix(root, files, prefix+"h", shape)
        previous = stage == "proposal" or last["step"] > 0
        if previous:
            matrix(root, files, prefix+"Y", shape)
        for j, (phase, weight) in enumerate(zip(energy["nodes"], energy["weights"], strict=True), 1):
            lower = [matrix(root, files, prefix+f"{j}_{key}", shape) for key in ("r", "n", "p")]
            if stage == "input":
                item = _initial(root/"zero-restart", seed, role, phase, last["edges"],
                                last["step"], shape, *lower)
                if item is not None:
                    links = {key: files[prefix+f"{j}_{key}"]["sha256"] for key in ("r", "n", "p")}
                    initial.append(dict(item, input_round=last["round"], input_index=j, input_sha256=links))
            if not previous:
                continue
            g, l, p = [matrix(root, files, prefix+f"previous_{j}_{key}", shape) for key in ("G", "L", "P")]
            if stage == "proposal":
                arrays[phase] = (g, l)
                # proposal.previous содержит G,L,P, измеренные именно на входе.
                for k, radial in enumerate(wk):
                    identity = max(identity, _identity(g, l, p, k))
                    value = radial*np.sum(l[:, :, :, k], axis=2)
                    density += weight*value
                    a = np.sum(g[:, :, :, k], axis=2)
                    spectral = 1j*scale*(a-a.conj().T)
                    spectrum[:, :, k] += weight*spectral
                    if phase in old_weights:
                        earlier_d += old_weights[phase]*value
                        earlier_s[:, :, k] += old_weights[phase]*spectral
    report = _integrals(density, spectrum, diagnostic, measure, frame)
    report.update(supports_reconstructed=len(initial), support_map=initial, sampled_kinetic_identity=identity,
                  nested=nested(measure, frame, arrays, last, role))
    if prior is not None:
        _require(len(initial) == len(old_weights), "adaptive zero incomplete common phase support")
        report["earlier_measure_on_last_arrays"] = dict(
            round=prior["round"], nested=nested(measure, frame, arrays, prior, role),
            **_integrals(earlier_d, earlier_s, prior["diagnostics"][role], measure, frame))
    return report


def _integrals(density, spectrum, diagnostic, measure, frame):
    r, nz = measure["rank"], measure["cells"]
    spectral = np.linalg.norm(spectrum-np.eye(r)[:, :, None], axis=(0, 1))/math.sqrt(r)
    _require(np.allclose(spectral, diagnostic["error"], atol=2e-12, rtol=2e-11), "adaptive zero spectral defect")
    density *= measure["step"]/(2*math.pi)*measure["spin"]/measure["sheet_L0"]
    report = dict(spectral_defect=spectral.tolist(),
                  projected_trace_N0=float(np.trace(density).real))
    if r == nz:
        number = report["direct_number_N0"] = report["projected_trace_N0"]
        delta = report["number_reconstruction_error_N0"] = abs(number-diagnostic["number"])
        _require(delta <= 2e-12, "adaptive zero direct number from L")
        if frame is not None:
            profile = np.diag(frame @ density @ frame.T).real
            err = float(np.linalg.norm(profile-diagnostic["profile"], 1))
            _require(err <= 2e-12, "adaptive zero profile from L")
            report.update(profile_N0=profile.tolist(), profile_reconstruction_L1_N0=err)
    return report


def states(root, result, measure, seed, frame):
    last, files = result["history"][-1], result["state_files"]
    names = _inventory(last)
    _require(names == files.keys() and {f.name for f in root.iterdir() if f.name.startswith("zero_")}
             == {key+".bin" for key in names}, "adaptive zero state inventory")
    # Если опоры общих фаз известны, пересобираем первую меру из
    # подстановок последней сетки. Эти массивы относятся к последнему
    # раунду и не заменяют отсутствовавший снимок первого раунда.
    prior = None
    if seed is not None and last["step"] == 0:
        meta, _ = seed
        if (meta["round"] < last["round"] and meta["step"] == 0 and meta["edges"] == last["edges"]
                and set(meta["nodes"]) <= set(last["energy"]["nodes"])):
            prior = next(row for row in result["history"] if row["round"] == meta["round"] and row["step"] == 0)
    return {role: _read_role(root, files, last, role, measure, seed, frame, prior) for role in ROLES}
