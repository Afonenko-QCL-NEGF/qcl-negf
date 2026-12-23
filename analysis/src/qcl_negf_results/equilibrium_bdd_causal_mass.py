"""Дефекты матричной массы по первичным матрицам двух порядков контура."""
import math

import numpy as np

from .commits import safe_path
from .equilibrium import _require
from .equilibrium_bdd_charge import _document
from .equilibrium_bdd_measurement import _array

_NAMES = ("node", "inner", "left", "right", "coarse_inner", "coarse_left", "coarse_right")


def _ring(m, row, rank):
    def norm(a):
        return float(np.linalg.norm(a) / math.sqrt(rank))

    for a in m.values():
        _require(norm(a-a.conj().T) <= 1.e-12, "BDD non-Hermitian mass")
    eye = np.eye(rank)
    outside = m["left"]+m["right"]
    changes = [norm(m[key]-m["coarse_"+key]) for key in ("inner", "left", "right")]
    closure = norm(m["inner"]+outside-eye)
    spectral = norm(m["node"]+outside-eye)
    minimum = float(min(np.linalg.eigvalsh(a)[0] for a in m.values()))
    uncertainty = sum(changes[1:])
    for name, value in dict(window=norm(m["node"]-eye), spectral=spectral, closure=closure,
                            quadrature=max(changes), uncertainty=uncertainty, minimum_psd=minimum).items():
        _require(type(row[name]) is float and math.isclose(value, row[name], rel_tol=1.e-11, abs_tol=1.e-13),
                 "BDD mass "+name)
    if row["mismatch"] > 1.e-10:
        return "operator"
    if minimum < -1.e-10:
        return "psd"
    if closure+sum(changes) > 1.e-3:
        return "contour"
    return "spectral" if spectral+uncertainty > 1.e-3 else "ok"


def verify_mass_step(folder, plan, *, step_sha256, mass_sha256):
    """Проверить семь матриц одного шага по двум внешним контрольным суммам."""
    _require(folder.is_dir() and not folder.is_symlink(), "BDD mass path")
    r, rings = (plan["configuration"][key] for key in ("rank", "rings"))
    step, step_digest = _document(folder, "summary.toml")
    directory = safe_path(folder, "mass")
    doc, digest = _document(directory, "summary.toml")
    _require(step_digest == step_sha256 and digest == mass_sha256
             and doc["causal_sha256"] == step["causal_sha256"]
             and doc["mode_endian"] == step["mode_endian"] and doc["physical_validation"] == "pending",
             "BDD mass source")
    rep, files, rule = doc["report"], doc["matrices"], step["rule"]
    _require(rep["kind"] == "causal-midpoint-mass-v1" and rep["positions"] == rep["source_positions"] == 48
             and rep["origin"] == rule["step"]*rule["first"] and rep["step"] == rule["step"]/48
             and type(rep["bound"]) is float and math.isfinite(rep["bound"])
             and len(rep["rows"]) == rings and set(files) == set(_NAMES)
             and {p.stem for p in directory.glob("*.bin")} == set(files), "BDD mass axes")
    arrays = {}
    for name, record in files.items():
        _require(record["element"] == "ComplexF64" and record["shape"] == [r, r, rings],
                 "BDD mass matrix "+name)
        arrays[name] = _array(directory, name, record, doc["mode_endian"])
    failure = "ok"
    for k, row in enumerate(rep["rows"]):
        _require(type(row["k"]) is int and row["k"] == k+1 and type(row["limited"]) is int
                 and 0 <= row["limited"] <= rule["length"]*48 and 0 < row["radius"] < rep["bound"]
                 and type(row["mismatch"]) is float and math.isfinite(row["mismatch"])
                 and row["mismatch"] >= 0, "BDD mass ring")
        reason = _ring({key: a[..., k] for key, a in arrays.items()}, row, r)
        _require(reason == row["reason"], "BDD mass verdict")
        if failure == "ok":
            failure = reason
    _require(rep["reason"] == failure and rep["status"] == ("conditional" if failure == "ok" else "unresolved"),
             "BDD mass first failure")
    _require(_document(folder, "summary.toml")[1] == step_digest
             and _document(directory, "summary.toml")[1] == digest, "BDD mass changed source")
    return dict(status=rep["status"], reason=failure, matrices_per_run=len(_NAMES), rings=rings,
                maximum_defect=max(row["spectral"]+row["uncertainty"] for row in rep["rows"]),
                tail_occupation="pending")


def verify_mass(root, plan, index):
    """Проверить исходный расчёт и его повтор по отдельным наборам матриц."""
    expected = index["mass_sha256"]
    first = verify_mass_step(safe_path(root, "free"), plan, step_sha256=index["summaries"]["free"],
                             mass_sha256=expected)
    second = verify_mass_step(safe_path(root, "replay"), plan, step_sha256=index["summaries"]["replay"],
                              mass_sha256=expected)
    _require(first == second, "BDD mass replay")
    return first
