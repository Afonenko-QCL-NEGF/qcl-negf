"""Знаковые моменты двух полевых ответов по формулам (6), (7), (13) drift28."""
from __future__ import annotations

import math
from pathlib import Path
import tomllib

import numpy as np

from .equilibrium import _require
from .equilibrium_bdd_checkpoint import identical
from .modular_phase_run import _arrays, _digest, _overlap_count, _phase_card, _rule


_COMMON = ("versions", "model", "configuration", "base_sha256", "operator", "axes", "mu", "shift",
           "passport", "kernel_witness", "source_identity", "units", "measure", "mode_endian", "voltage")
_REAL = np.longdouble


def _read(ref):
    directory, digest, i = ref
    directory = Path(directory)
    source = directory/"summary.toml"
    _require(not directory.is_symlink() and _digest(source) == digest, "phase drift signature")
    t = tomllib.loads(source.read_text())
    _require(t["schema"] == "qcl-modular-phases/v1" and t["process"] == "completed"
             and t["diagnostic_only"] is True and t["versions"]["tree_verified"] is True
             and t["mode_endian"] == "little" and t["shift"] != 0
             and t["operator"]["quadrature"] == "fixed_phases"
             and t["operator"]["rule"]["transfer"] == "resolved"
             and "replay" not in t and "exchange" not in t, "expected resolved field step")
    _phase_card(t)
    _overlap_count(t)
    _require(type(i) is int and 1 <= i <= len(t["checks"]) == t["iteration"]["free"]
             == t["request"].get("free", 1), "phase drift step")
    row = t["checks"][i-1]
    _require(type(row["i"]) is int and row["i"] == i and math.isfinite(row["metrics"]["I"]),
             "phase drift index or number")
    return t, row


def _read_pair(first, second, *, consecutive):
    t, left = _read(first)
    u, right = _read(second)
    _require(all(identical(t[k], u[k]) for k in _COMMON), "different phase problems")
    nodes, weights, _ = _rule(t)
    _rule(u)
    for row in (left, right):
        _require(len(row["rows"]) == len(nodes) and all(
            r["phase"] == x and r["weight"] == w for r, x, w in zip(row["rows"], nodes, weights)),
            "phase drift measure")
    if consecutive:
        if first[1] == second[1]:
            _require(second[2] == first[2]+1, "expected adjacent steps")
        else:
            _require(first[2] == len(t["checks"]) and second[2] == 1
                     and u.get("previous_sha256") == first[1] and u.get("restart_mode") == "fresh"
                     and not u.get("preparation") and u["iteration"]["prepare"] == "none"
                     and not u["iteration"]["steps"], "expected adjacent fresh restart")
        for key in ("n", "p", "U"):
            _require(left["files"]["fresh_"+key] == right["files"]["used_"+key],
                     "discontinuous phase drift "+key)
    else:
        _require("phase_la" not in t["operator"]["rule"], "phase projection needs isolated phases")
        _require(first[1] != second[1] and first[2] == second[2]
                 and identical(t["iteration"], u["iteration"]), "expected paired phase starts")
    axes = t["axes"]
    shape = axes["nz"], axes["ne"], axes["nk"], len(nodes)
    # _arrays читает все хеши (включая fresh и used) и возвращает read-only memmap.
    def arrays(ref, row):
        step = Path(ref[0])/f"step_{ref[2]}"
        _require(not step.is_symlink(), "linked phase drift step")
        return _arrays(step, row, shape)

    report = dict(diagnostic_only=True, sources=[dict(sha256=d, step=i) for _, d, i in (first, second)],
                  shift=t["shift"], mu=t["mu"], nodes=nodes.tolist(), weights=weights.tolist(),
                  solver_numbers=[left["metrics"]["I"], right["metrics"]["I"]],
                  mantissa_bits=int(np.finfo(_REAL).nmant)+1)
    return report, axes, arrays(first, left), arrays(second, right)


def _finish(report, first, second):
    for root, digest, _ in (first, second):
        _require(_digest(Path(root)/"summary.toml") == digest, "changed phase drift source")
    return report


def _drift(x, y, gamma):
    L, P, L1, P1 = x["L"], x["P"], y["L"], y["P"]
    n, p = y["used_n"], y["used_p"]
    A, A1 = L+P, L1+P1
    _require(min(L.min(), P.min(), L1.min(), P1.min(), n.min(), p.min()) >= 0,
             "phase drift sign")
    # На пустом узле f=0. Вклад таких узлов отделён, поскольку разбиение
    # между изменениями f и A на них зависит от выбранного соглашения.
    f = np.divide(L, A, out=np.zeros_like(A), where=A > 0)
    f1 = np.divide(L1, A1, out=np.zeros_like(A1), where=A1 > 0)
    dL = L1-L
    dA = dL+(P1-P)
    cf = x["fresh_n"]*P-x["fresh_p"]*L
    cu = n*P1-p*L1
    source = n*dA/gamma
    width = (gamma-(n+p))*dL/gamma
    collision = (cf-cu)/gamma
    filling = (A1+A)*(f1-f)/2
    spectrum = (f1+f)*dA/2
    empty = (A == 0) | (A1 == 0)
    boundary = np.diff(y["face_current"], axis=0)
    return dict(before=L, after=L1, delta=dL, cf=cf, cu=cu,
                cf_products=abs(x["fresh_n"]*P)+abs(x["fresh_p"]*L),
                cu_products=abs(n*P1)+abs(p*L1),
                face_difference=boundary, continuity=boundary-cu,
                source=source, width=width, collision=collision,
                closure6=dL-(source+width+collision), filling=filling, spectrum=spectrum,
                closure7=dL-(filling+spectrum), zero_filling=np.where(empty, filling, 0),
                zero_spectrum=np.where(empty, spectrum, 0))


def _projection(x, y):
    # Строка ell(x) фиксирована для обеих проекций.
    L, P = x["L"], x["P"]
    dL, dP = L-y["L"], P-y["P"]
    rn, rp = y["fresh_n"]-y["used_n"], y["fresh_p"]-y["used_p"]
    def project(tag):
        return P*(y[tag+"_n"]-x[tag+"_n"])-L*(y[tag+"_p"]-x[tag+"_p"])
    old, new = project("used"), project("fresh")
    rhs = dP*rn-dL*rp
    return dict(before=old, after=new, change=new-old, rhs=rhs, closure13=new-old-rhs,
                residual_first=P*(x["fresh_n"]-x["used_n"])-L*(x["fresh_p"]-x["used_p"]),
                residual_second=y["P"]*rn-y["L"]*rp,
                row_change_sq=dL*dL+dP*dP, residual_sq=rn*rn+rp*rp)


def _moments(x, y, axes, weights, operation, *, profiles=()):
    """Моменты с весом кольца. Вес фазы входит только в общий интеграл."""
    nz, ne, nk, na = x["L"].shape
    scale = _REAL(axes["spin"])*axes["step"]/(2*np.pi*axes["target_dimless"])
    w = np.asarray(weights, dtype=_REAL)
    wk = np.asarray(axes["wk"], dtype=_REAL)
    _require(wk.shape == (nk,) and w.shape == (na,) and np.all(wk > 0) and np.all(w > 0)
             and np.isfinite(scale) and scale > 0, "phase drift weights")
    fields = {}
    # Читаем блоки вдоль E при фиксированных k,a. Массивы Julia хранятся
    # в порядке F. Разрядность longdouble зависит от платформы.
    for a in range(na):
        for k in range(nk):
            for j in range(0, ne, 4096):
                def block(v):
                    return {name: np.asarray(v[name][:, j:j+4096, k, a], dtype=_REAL, order="C")
                            for name in ("L", "P", "used_n", "used_p", "fresh_n", "fresh_p", "face_current")}
                for key, value in operation(block(x), block(y)).items():
                    if key not in fields:
                        fields[key] = np.zeros((2, nz, nk, na), dtype=_REAL)
                    fields[key][0, :, k, a] += value.sum(axis=1)
                    fields[key][1, :, k, a] += abs(value).sum(axis=1)
    totals, phases = {}, [{} for _ in w]
    absolute, absolute_phases = {}, [{} for _ in w]
    resolved = {}
    for key, v in fields.items():
        v *= scale*wk[None, None, :, None]
        if key in profiles:
            resolved[key] = dict(signed=v[0].astype(float).tolist(), absolute=v[1].astype(float).tolist())
        for values, total, per_phase in ((v[0], totals, phases), (v[1], absolute, absolute_phases)):
            moments = values.sum(axis=(0, 1))
            total[key] = float(w @ moments)
            _require(math.isfinite(total[key]), "nonfinite phase moment")
            for row, value in zip(per_phase, moments, strict=True):
                row[key] = float(value)
                _require(math.isfinite(row[key]), "nonfinite drift component")
    return dict(total=totals, phases=phases, absolute=absolute,
                absolute_phases=absolute_phases, profiles=resolved)


def phase_drift(first, second, *, gamma=0.01):
    """Прочитать два соседних свободных шага после независимой проверки.

    Ссылки (каталог, SHA-256 summary.toml, номер от 1) одного этапа или
    перехода через fresh. Формулы (6),(7) в единицах N₀, γ в E₀.
    profiles — массивы по (z, кольцо, фаза), с весом кольца без веса фазы.
    absolute суммирует модули до интегрирования. cf и cu записаны без /γ.
    Замыкание тождеств само по себе не подтверждает физическую приёмку.
    """
    _require(type(gamma) in (float, int) and math.isfinite(gamma) and gamma > 0, "phase drift gamma")
    report, axes, x, y = _read_pair(first, second, consecutive=True)
    report.update(gamma=gamma, **_moments(x, y, axes, report["weights"],
                  lambda a, b: _drift(a, b, gamma), profiles=("delta", "filling", "spectrum")))
    total = report["total"]
    before, after = report["solver_numbers"]
    report["reader_minus_solver"] = dict(before=total["before"]-before, after=total["after"]-after,
                                        delta=total["delta"]-(after-before))
    return _finish(report, first, second)


def phase_projection(first, second):
    """(13) в двух направлениях для соответствующих шагов H и C.

    Общая опора и однократный обмен должны быть проверены phase_start_report.
    Для LA с межфазным обменом тождество по отдельным фазам неприменимо.
    """
    report, axes, x, y = _read_pair(first, second, consecutive=False)
    for name, a, b in (("forward", x, y), ("reverse", y, x)):
        moments = _moments(a, b, axes, report["weights"], _projection)
        for row in [moments["total"], *moments["phases"]]:
            row["bound"] = math.sqrt(row["row_change_sq"])*math.sqrt(row["residual_sq"])
        moments["phi"] = {key: math.fsum(t*w*r[key] for t, w, r in zip(
            report["nodes"], report["weights"], moments["phases"], strict=True))
            for key in ("before", "after", "change", "rhs", "closure13")}
        moments["phi"]["bound"] = math.fsum(abs(t)*w*r["bound"] for t, w, r in zip(
            report["nodes"], report["weights"], moments["phases"], strict=True))
        report[name] = moments
    return _finish(report, first, second)
