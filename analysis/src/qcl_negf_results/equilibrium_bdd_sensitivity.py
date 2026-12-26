"""Два результата полевой БДД. Сравнение не выдаёт физического допуска."""
from __future__ import annotations

import json
import math
from fractions import Fraction
from pathlib import Path

import numpy as np

from .equilibrium import _require
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_record import _digest, _hash
from .equilibrium_bdd_start import compare_starts

# Ключи, способные изменить численную ось в штатном варианте.
_K = {"rings", "kmax_nm_inv", "gauss_edges", "gauss_orders"}
_E = {"field_stride", "lo_steps", "energy_lo_min", "energy_lo_max", "bdd_contour_span"}
_AXES = {"cells": "z", "rank": "rank", "modes": "modes", "periods": "basis_periods",
         "bdd_periods": "periods", "angles": "angles", "la_nangle": "la_angles",
         "qz_nodes": "q_z", "qmax_nm_inv": "q_z_cutoff", "lo_longitudinal": "q_z_rule",
         "matsubara_grid": "matsubara_quadrature", "impurity_radial": "impurity_quadrature",
         "la_order": "la_quadrature", "la_phase_limit": "la_phase", "seed_meV": "zero_seed"}


def _validate(record):
    _require(isinstance(record, dict) and record.get("schema") == "bdd-comparison/v1"
             and record.get("physical_validation") == "pending", "BDD comparison schema")
    body = {k: v for k, v in record.items() if k != "record_sha256"}
    _require(_digest(record.get("record_sha256")) == _hash(body), "BDD comparison changed record")
    for key in ("input_sha256", "summary_sha256", "checkpoint_sha256", "state_sha256"):
        _digest(record[key])
    if record["restart_sha256"] is not None:
        _require(_digest(record["restart_sha256"]) != record["summary_sha256"],
                 "BDD comparison self restart")


def _different(a, b):
    return {k for k in a.keys() | b.keys() if k not in a or k not in b or not identical(a[k], b[k])}


def _near(a, b):
    return math.isclose(a, b, rel_tol=128*math.ulp(1.), abs_tol=128*math.ulp(1.))


def _energy(a):
    s = a["rule"]
    # Единица энергии — один квант LO. pad и shift относятся к фактической сетке.
    return (Fraction(s["first"], s["pad"]), Fraction(s["first"]+s["length"], s["pad"]))


def _cutoff(a, b, axes, issues):
    """В bdd-comparison/v1 одна мера для k и k′. Вход с bdd_layout
    проходит verify_layout с проверкой обеих осей. Отдельная сетка k′
    из аудита внешних панелей в эту запись не входит.
    """
    inner, outer = sorted((a, b), key=lambda r: r["cfg"]["kmax_nm_inv"])
    x, y = inner["axes"], outer["axes"]
    lo, hi = inner["cfg"]["kmax_nm_inv"], outer["cfg"]["kmax_nm_inv"]
    n, m = len(x["k"]), len(y["k"])
    tol = 128*math.ulp(1.)
    for r, end in ((inner, lo), (outer, hi)):
        k, wk = r["axes"]["k"], r["axes"]["wk"]
        if not (len(k) == len(wk) == r["cfg"]["rings"] > 0 and 0 < end < math.inf
                and 0 <= k[0] <= k[-1] <= end*(1+tol) and all(t < u for t, u in zip(k, k[1:]))
                and all(0 < w < math.inf for w in wk)):
            issues.append("radial_axis_mismatch")
            return
    # Границы панелей Гаусса заданы в (k/kmax)². При внешнем расширении
    # они меняются и при полностью сохранённой внутренней квадратуре.
    if (n >= m or y["k"][n] <= lo*(1+tol)
            or any(abs(t-u) > tol*lo for t, u in zip(x["k"], y["k"][:n], strict=True))):
        axes.add("k")
    elif any(not math.isclose(t, u, rel_tol=tol)
             for t, u in zip(x["wk"], y["wk"][:n], strict=True)):
        axes.add("k_quadrature")
    # _measure сверяет абсолютные веса. В отношении масс масштаб L₀²
    # сокращается, допуски чтения двух наборов весов складываются.
    elif not math.isclose(math.fsum(x["wk"])/math.fsum(y["wk"]), (lo/hi)**2,
                          rel_tol=max(tol, 32*(n+m)*math.ulp(1.))):
        issues.append("radial_axis_mismatch")


def _radial(a, b, changed, axes, issues):
    x, y = a["axes"], b["axes"]
    moved = not (identical(x["k"], y["k"]) and identical(x["wk"], y["wk"]))
    if moved != bool(changed & _K):
        issues.append("radial_axis_mismatch")
        return
    if x["radial"] != y["radial"]:
        axes.add("k_quadrature")
    if "kmax_nm_inv" in changed:
        axes.add("kmax")
        _cutoff(a, b, axes, issues)
    else:
        if "gauss_edges" in changed or ("gauss_orders" in changed and "rings" not in changed):
            axes.add("k_quadrature")
        if "rings" in changed:
            axes.add("k")


def _longitudinal(a, b, changed, axes, issues):
    x, y = a["axes"], b["axes"]
    if (x["qz"] != y["qz"]) != bool(changed & {"qz_nodes", "qmax_nm_inv", "lo_longitudinal"}):
        issues.append("q_z_axis_mismatch")
    if (x["aperture"] != y["aperture"]) != ("lo_longitudinal" in changed):
        issues.append("lo_rule_mismatch")
    if "qmax_nm_inv" in changed and x["aperture"] == y["aperture"] == "axis":
        # На [-Q,Q] совпадение шага недостаточно. Смена чётности
        # числа узлов сдвигает общую область на полшага.
        n, m = a["cfg"]["qz_nodes"], b["cfg"]["qz_nodes"]
        h, g = (2*r["cfg"]["qmax_nm_inv"]/(r["cfg"]["qz_nodes"]-1) for r in (a, b))
        if n != m and (m-n) % 2 == 0 and _near(h, g):
            axes.discard("q_z")
        else:
            axes.add("q_z")


def _changes(a, b, changed):
    x, y = a["axes"], b["axes"]
    axes = {_AXES[k] for k in changed if k in _AXES}
    issues = ["uncontrolled:"+k for k in sorted(changed-_K-_E-_AXES.keys())]
    _radial(a, b, changed, axes, issues)
    u, v = x["rule"], y["rule"]
    if (Fraction(a["cfg"]["field_stride"], a["cfg"]["lo_steps"])
            != Fraction(b["cfg"]["field_stride"], b["cfg"]["lo_steps"])
            or not _near(a["voltage_mV"], b["voltage_mV"])):
        issues.append("voltage")
    if u["pad"] != v["pad"]:
        axes.add("energy_step")
    if (u["pad"] != v["pad"]) != ("lo_steps" in changed):
        issues.append("energy_step_mismatch")
    for record, rule in ((a, u), (b, v)):
        if "bdd_contour_span" in record["cfg"]:
            span = record["cfg"]["bdd_contour_span"]
            if type(span) is not int or span < 7 or rule["length"] != (2*span+1)*rule["pad"]:
                issues.append("contour_span_mismatch")
    if _energy(x) != _energy(y):
        axes.add("energy_window")
    elif changed & {"energy_lo_min", "energy_lo_max"} or ("bdd_contour_span" in changed and u["pad"] == v["pad"]):
        issues.append("inactive_energy_window")
    if (not _near(u["phase"], v["phase"]) or not _near(u["y"], v["y"])
            or not _near(u["tau"]/u["step"], v["tau"]/v["step"])
            or not _near(u["cut"]/u["step"]-u["first"], v["cut"]/v["step"]-v["first"])):
        axes.add("contour_quadrature")
    if x["closure"] != y["closure"]:
        axes.add("boundary")
    _longitudinal(a, b, changed, axes, issues)
    if (x["impurity"] != y["impurity"]) != ("impurity_radial" in changed):
        issues.append("impurity_rule_mismatch")
    for key, default in (("la_nangle", 32), ("la_order", 16), ("la_phase_limit", 8.)):
        if key in changed and a["cfg"].get(key, default) == b["cfg"].get(key, default):
            issues.append("inactive_"+key)
    if (x["matsubara"] != y["matsubara"]) != ("matsubara_grid" in changed):
        issues.append("matsubara_axis_mismatch")
    if (x["faces_nm"] != y["faces_nm"]) != ("cells" in changed):
        issues.append("spatial_axis_mismatch")
    if "cells" not in changed and not identical(x["dose"], y["dose"]):
        issues.append("donor_profile")
    if axes and not changed:
        issues.append("unrequested_axis_change")
    if changed and not axes and not issues:
        issues.append("inactive_change")
    return sorted(axes), issues


def _common_faces(a, b):
    x, y = (np.array(r["axes"]["faces_nm"], dtype=float) for r in (a, b))
    tol = sum(r["axes"]["tolerance_nm"] for r in (a, b))
    _require(tol >= 0 and min(np.min(np.diff(x)), np.min(np.diff(y))) > 2*tol,
             "BDD comparison ambiguous faces")
    i = j = 0
    pairs = []
    while i < len(x) and j < len(y):
        if abs(x[i]-y[j]) <= tol:
            pairs.append((i, j))
            i, j = i+1, j+1
        elif x[i] < y[j]:
            i += 1
        else:
            j += 1
    _require(pairs and pairs[0] == (0, 0) and pairs[-1] == (len(x)-1, len(y)-1),
             "BDD comparison period ends")
    p, q = np.array(pairs).T
    # Общие грани совмещаем только в пределах допуска на округление.
    x[p] = y[q] = (x[p]+y[q])/2
    return x, y, p, q


def _means(faces, current):
    return float(np.dot(np.diff(faces), (current[:-1]+current[1:])*.5)/(faces[-1]-faces[0]))


def _intersections(x, y):
    edges = np.union1d(x, y)
    widths = np.diff(edges)
    i = np.searchsorted(x, edges[:-1], side="right")-1
    j = np.searchsorted(y, edges[:-1], side="right")-1
    return widths, i, j


def _projection(x, y, left, right):
    """Столбцы Q уже содержат √Δz. Сравнение в L² одного периода без выбора знаков."""
    widths, i, j = _intersections(x, y)
    a = np.asarray(left)[i]*np.sqrt(widths/np.diff(x)[i])[:, None]
    b = np.asarray(right)[j]*np.sqrt(widths/np.diff(y)[j])[:, None]
    ab = b.T@a
    loss_a = float(np.linalg.norm(a-b@ab))
    loss_b = float(np.linalg.norm(b-a@ab.T))
    orth = np.linalg.norm(a.T@a-np.eye(a.shape[1])) + np.linalg.norm(b.T@b-np.eye(b.shape[1]))
    # Рабочая граница округления двух умножений. Это проверка факта изменения
    # подпространства, она не оценивает допустимую погрешность рассеяния.
    rounding = float(2*orth + 64*math.ulp(1.)*(len(widths)+a.shape[1]+b.shape[1]))
    return dict(base_outside=loss_a, variant_outside=loss_b, frobenius=math.hypot(loss_a, loss_b),
                rounding=rounding, changed=math.hypot(loss_a, loss_b) > rounding)


def _profile(x, y, p, q, left, right):
    # N — массы ячеек в долях N₀, U — среднее в мэВ. Прямое сравнение
    # по пересечениям сохраняет разницу внутри укрупнённой ячейки.
    widths, i, j = _intersections(x, y)
    a, b = np.array(left["profile"]), np.array(right["profile"])
    u, v = np.array(left["potential_meV"]), np.array(right["potential_meV"])
    dm = widths*((b/np.diff(y))[j]-(a/np.diff(x))[i])
    du = v[j]-u[i]
    coarse = np.add.reduceat(b, q[:-1])-np.add.reduceat(a, p[:-1])
    return dict(sheet_N0=math.fsum(b)-math.fsum(a),
                common_cells_L1_N0=math.fsum(abs(coarse)), piecewise_L1_N0=math.fsum(abs(dm)),
                maximum_U_meV=float(np.max(abs(du))), mean_abs_U_meV=float(widths@abs(du)/widths.sum()))


def _faces(x, y, p, q, left, right):
    a, b = np.array(left), np.array(right)
    delta = b[q]-a[p]
    peak = int(np.argmax(abs(delta)))
    ma, mb = _means(x, a), _means(y, b)
    return dict(left=float(delta[0]), right=float(delta[-1]), mean=mb-ma,
                base_mean=ma, variant_mean=mb, peak_common_nm=float(x[p[peak]]),
                max_abs_common=float(np.max(abs(delta))), common_delta=delta.tolist(),
                base_spread=float(np.ptp(a)), variant_spread=float(np.ptp(b)))


def _observables(a, b):
    x, y, p, q = _common_faces(a, b)
    left, right = a["observation"], b["observation"]
    _require(left["current"].keys() == right["current"].keys(), "BDD comparison current definitions")
    def delta(group, key):
        return right[group][key]-left[group][key]
    currents = {k: _faces(x, y, p, q, v, right["current"][k]) for k, v in left["current"].items()}
    flux = {name: currents.pop(k) for k, name in (("bdd_energy", "bdd"), ("energy", "vertex"))
            if k in currents}
    power = {k: delta("power", k) for k in ("field", "used", "fresh", "field_plus_used",
                                                   "field_plus_fresh", "energy_continuity", "seam_power")}
    channels = {c: {k: right["channels"][c][k]-left["channels"][c][k]
                    for k in ("power_W_cm2", "collision_A_cm2")} for c in left["channels"]}
    return dict(common_faces_nm=x[p].tolist(), all_faces_common=len(x) == len(y) == len(p),
                base_faces=len(x), variant_faces=len(y), current_A_cm2=currents,
                energy_flux_W_cm2=flux, power_W_cm2=power,
                channels=channels, mu_meV=right["mu_meV"]-left["mu_meV"],
                seam_L1_A_cm2=[left["power"]["seam_L1"], right["power"]["seam_L1"]],
                removed_current_A_cm2=[left["boundary"]["removed_current"], right["boundary"]["removed_current"]],
                direct_number_N0=delta("charge", "direct_number"),
                profile=_profile(x, y, p, q, left, right))


def analyze_bdd_pair(left, right):
    """Сравнить две подготовленные записи. Все разности означают правое минус левое."""
    a, b = left, right
    _validate(a)
    _validate(b)
    changed = _different(a["cfg"], b["cfg"])
    axes, issues = _changes(a, b, changed)
    issues.extend("identity:"+k for k in sorted(_different(a["identity"], b["identity"])))
    same_card = a["input_sha256"] == b["input_sha256"]
    if bool(changed) == same_card:
        issues.append("card_identity")
    ar, br = a["restart_sha256"], b["restart_sha256"]
    equal = a["summary_sha256"] == b["summary_sha256"]
    if bool(ar) != bool(br):
        trial, source = (a, b) if ar else (b, a)
        if (changed or trial["restart_sha256"] != source["summary_sha256"]
                or trial["checkpoint_sha256"] != source["checkpoint_sha256"]):
            issues.append("restart_origin")
    same_state = a["state_sha256"] == b["state_sha256"]
    # Идентичный конечный X допустим при двух проверенных разных входах.
    if (not issues and not equal and (not changed or axes == ["zero_seed"])
            and (compare_starts(a, b) or {}).get("distinct")):
        same_state = False
    if changed and (same_state or a["checkpoint_sha256"] == b["checkpoint_sha256"]
                    or (ar and ar == br)):
        issues.append("reused_state")
    projection = None
    if not issues:
        x, y, _, _ = _common_faces(a, b)
        projection = _projection(x, y, a["axes"]["frame"], b["axes"]["frame"])
        if "cells" not in changed:
            expected = bool(changed & {"modes", "rank", "periods"})
            if expected != projection["changed"]:
                issues.append("projection_mismatch")
    if issues:
        kind = "incomparable"
    elif equal or (same_state and bool(ar) == bool(br)):
        kind = "duplicate"
    elif not changed and bool(ar) != bool(br):
        kind = "restart"
    elif not changed:
        kind = "same_input"
    elif len(axes) == 1:
        kind = "single"
    else:
        kind = "mixed"
    comparable = kind in ("single", "restart", "same_input")
    return dict(kind=kind, comparable=comparable, physical_validation="pending", diagnostic_only=True,
                changed=sorted(changed), axes=axes, reasons=issues,
                statuses=[a["status"], b["status"]], voltage_mV=[a["voltage_mV"], b["voltage_mV"]],
                controls={k: [a["cfg"].get(k), b["cfg"].get(k)] for k in sorted(changed)},
                summaries=[a["summary_sha256"], b["summary_sha256"]], projection=projection,
                differences=_observables(a, b) if comparable else None)


def compare_reports(reference: Path, trial: Path, *more: Path):
    """Сравниваем с общей базой доверенные отчёты без повторного чтения G."""
    return compare_verified_bdd(json.loads(path.read_text(encoding="utf-8"))
                                for path in (reference, trial, *more))


def compare_verified_bdd(readings):
    """Тот же контроль на результатах verify_equilibrium до сериализации."""
    from .equilibrium_bdd_decision import decide_controls

    reports = []
    for data in readings:
        _require(isinstance(data, dict) and data.get("kind") == "matsubara"
                 and data.get("physical_validation") == "pending" and "comparison_record" in data,
                 "BDD comparison requires verify-equilibrium reports with a checked field")
        reports.append(data)
    _require(len(reports) >= 2, "BDD comparison needs a reference and a trial")
    try:
        first, *tests = reports
        pairs = [analyze_bdd_pair(first["comparison_record"], x["comparison_record"]) for x in tests]
        decision = decide_controls(first, tests, pairs)
        out = pairs[0] if len(pairs) == 1 else dict(kind="controls", physical_validation="pending",
                                              diagnostic_only=True, pairs=pairs)
        return dict(out, physical_decision=decision)
    except (KeyError, IndexError, AttributeError, ArithmeticError, TypeError, np.linalg.LinAlgError) as error:
        raise ValueError(f"invalid BDD comparison input: {error}") from error
