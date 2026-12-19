"""Опора БДД и пять свободных шагов при V=0, фиксированном μ и исходной мере."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _gauss_flux, _require, _same
from .equilibrium_bdd_history import (
    AMPS, BALANCE, GAUSS, POWER, _RESIDUALS, _SCALARS, _audit, _check_zero_audit, _counts, _numbers,
    _values, _vector,
)
from .equilibrium_bdd_kms import _minimum, _relative
from .equilibrium_bdd_optical import check_optical, compare_optical, optical_failures
from .equilibrium_bdd_replay import _CURRENT, _MATRIX, _POWER, _gap
from .equilibrium_bdd_thermal import thermal_window
from .equilibrium_matsubara import _poisson

_ARRAYS = ("T", "D", "I", "FA")
_UPPER = ("r_Y", "r_h", "reciprocity", "minimum_psd")
_L1 = ("upper_L1", "profile_L1")
_METRICS = ("correction_L1", "contour_difference", "closure_L1", "direct_r_P", "direct_neutrality")
_PASS = ("numerical_passed", "charge_passed", "spectral_window_passed", "passed")
_ROW = {"step", "mode", "free_count", *_SCALARS, "boundary", "check", "flux", "mu", "kms",
        "zero_audit", "maximum_current", "upper", "integrals", "causes", *_PASS}


def zero_rule(field):
    """Метка нужна до первой подстановки и сохраняется при рестарте."""
    new = "zero_rule" in field
    if new:
        _require(field["zero_rule"] == "free-zero-v1" and "window_rule" in field, "BDD zero rule")
    if "bridge" in field:
        _require(("free_zero" in field["bridge"]) == new, "BDD free zero availability")
    return new


def _decision(row):
    """Причины упорядочены так же, как при выборе первого отказа в ядре."""
    z, a, u, q = (row[k] for k in ("zero_audit", "check", "upper", "integrals"))
    number = abs(row["number"]-1)
    direct = row["direct_number"]
    tests = [
        ("kms", row["kms"] > 1e-10), ("reciprocity", z["reciprocity"] > 1e-10),
        ("split_error", z["split_error"] > 1e-10), ("channel_kms", max(z["channel_kms"]) > 1e-10),
        ("fA", z["fA"] > 1e-8), ("fbA", z["fbA"] > 1e-8),
        *((k, max(z[k]) > 1e-8) for k in ("channel_fA", "channel_fbA", "channel_identity")),
        ("spectral_psd", z["minimum_psd"] < -1e-10), ("channel_psd", min(z["channel_minimum_psd"]) < -1e-10),
        *((k, True) for k in (optical_failures(row["optical"]) if "optical" in row else ())),
        ("minimum_psd", min(a["minimum_psd"]) < -1e-10), ("upper_psd", u["minimum_psd"] < -1e-10),
        ("upper_reciprocity", u["reciprocity"] > 1e-10), ("upper_drift", max(u["r_Y"], u["r_h"]) > 1e-8),
        *((k, row[k] > 1e-8) for k in (_RESIDUALS if row["step"] else _RESIDUALS[:-3])),
        *((k, a[k] > 1e-8) for k in ("r_K_n", "r_K_p", "r_identity")),
        ("number", number > 1e-10), ("upper_profile", max(q["upper_L1"]) > 1e-10),
        ("profile", max(q["profile_L1"]) > 1e-10), ("r_P", row["r_P"] > 1e-9),
        ("mean", abs(row["mean"]) > 1e-10), ("delta_U", row["delta_U"] > 1e-7),
        ("current", row["maximum_current"] > .05), *((k, abs(row[k]) > .05) for k in AMPS),
        *((k, abs(row[k]) > 5e-5) for k in POWER),
    ]
    integrals = [
        ("number", number > 1e-10), ("direct_number", abs(direct-1) > 1e-10),
        ("number_difference", abs(direct-row["number"]) > 1e-10),
        ("profile_difference", row["direct_difference"] > 1e-10),
        ("direct_r_P", q["direct_r_P"] > 1e-9), ("direct_neutrality", q["direct_neutrality"] > 1e-10),
        ("closure", q["closure_L1"] > 1e-10),
    ]
    bad = [k for k, fail in tests if fail]
    charge = [k for k, fail in integrals if fail]
    spectral = bool(max(a["spectral_error_by_ring"]) <= 1e-3)
    return dict(causes=dict(numerical=bad, integrals=charge), numerical_passed=not bad,
                charge_passed=not charge, spectral_window_passed=spectral, passed=not bad and not charge and spectral)


def _summary(rows):
    failures = {"numerical": [], "integrals": [], "spectral": []}
    for r in rows:
        for name in ("numerical", "integrals"):
            if r["causes"][name]:
                failures[name].append((r["step"], r["causes"][name][0]))
        if not r["spectral_window_passed"]:
            failures["spectral"].append((r["step"], "spectral_window"))
    first = min((v[0] for v in failures.values() if v), key=lambda x: x[0], default=(-1, "none"))
    complete = len(rows) == 6
    numerical, charge, spectral = (complete and not v for v in failures.values())
    passed = numerical and charge and spectral
    status = ("incomplete" if not complete else "zero_drift" if not numerical else
              "charge_disagreement" if not charge else "spectral_incomplete" if not spectral else "window_passed")

    def failure(key):
        step, reason = failures[key][0] if failures[key] else (-1, "none")
        return dict(step=step, reason=reason)

    return dict(status=status, measured_count=len(rows)-1, free_count=rows[-1]["free_count"],
                passed_count=sum(r["numerical_passed"] for r in rows[1:]), passed=passed,
                numerical_passed=numerical, charge_passed=charge, spectral_window_passed=spectral,
                physical_validation="pending", diagnostic_only=not passed, field_start="fresh" if passed else "anchor",
                first_failed_step=first[0], first_failure=first[1], first_numerical_failure=failure("numerical"),
                first_charge_failure=failure("integrals"))


def _measure(t, u, q):
    """Одна мера до суммы по кольцам. На следующий шаг идёт только потенциал от H."""
    p = t["passport"]
    refs = [np.asarray(c["by_ring"]) for c in t["matsubara"]["contour"]["rules"]]
    upper, correction, direct, fa = (np.asarray(q[k]) for k in _ARRAYS)
    h = upper+correction
    profile = h.reshape(-1, len(u)).sum(0)
    change, a = _poisson(p, u, profile)
    new = u+change
    dose = p["sheet_cm2"]*1e4*p["L0_m"]**2
    scale = p["E0_eV"]*1e3
    b = _gauss_flux(p, new*scale, profile*dose)
    c = _gauss_flux(p, u*scale, direct.reshape(-1, len(u)).sum(0)*dose)

    def norm(x):
        return math.fsum(abs(x))

    metrics = dict(upper_L1=[norm(upper-v) for v in refs], profile_L1=[norm(h-v) for v in refs],
                   correction_L1=norm(correction), contour_difference=norm(upper-fa),
                   closure_L1=norm((h-direct)-(upper-fa)), direct_r_P=c["r_P"], direct_neutrality=c["neutrality"])
    values = {k: a[k] for k in GAUSS if k != "linear"}
    values.update(number=math.fsum(h), direct_number=math.fsum(direct), direct_difference=norm(h-direct),
                  linear=b["r_P"], integrals=dict(q, **metrics))
    bounds = {k: d["r_P_roundoff_bound"] for k, d in (("r_P", a), ("linear", b), ("direct_r_P", c))}
    return values, new, bounds, c["r_P_charge_floor"]


def _check_row(r, i, count, field, nk, nz):
    schema = _ROW | {"optical"} if "optical_rule" in field else _ROW
    _require(isinstance(r, dict) and set(r) == schema, "BDD free zero row")
    if "optical" in r:
        check_optical(r["optical"])
        if not i:
            _require(r["optical"] == field["bridge"]["optical"], "BDD anchor optical report")
    _counts(r, "step", "free_count")
    _numbers(r, ("mu", "flux", "maximum_current", "kms"))
    _require(r["step"] == i and r["mode"] == ("free" if i else "anchor")
             and r["mu"] == field["mu"], "BDD free zero input")
    _values(r, r["mode"], 0., initial_step=0)
    _audit(r["check"], nk)
    _check_zero_audit(r["zero_audit"])
    _require(not any(r["boundary"].values()) and r["field"] == 0 and 0 <= r["kms"] <= 1
             and r["maximum_current"] >= abs(r["current"]) and r["spread"] <= 2*r["maximum_current"],
             "BDD free zero boundary or current")
    upper, q = r["upper"], r["integrals"]
    _require(set(upper) == set(_UPPER) and set(q) == {*_ARRAYS, *_L1, *_METRICS}, "BDD zero measurements")
    _numbers(upper, _UPPER)
    _numbers(q, _METRICS)
    for k in _L1:
        _vector(q[k], 2, k)
    for k in _ARRAYS:
        _vector(q[k], nk*nz, k)
    _require(0 <= min(upper[k] for k in _UPPER[:-1]) and abs(upper["minimum_psd"]) <= 1
             and min(*q["upper_L1"], *q["profile_L1"], *(q[k] for k in _METRICS)) >= 0,
             "BDD free zero residuals")
    d = _decision(r)
    count = count+1 if i and d["numerical_passed"] else 0
    _require(r["causes"] == d["causes"] and all(r[k] is d[k] for k in _PASS)
             and r["free_count"] == count, "BDD free zero decisions")
    if not i:
        b, a = field["bridge"], r["check"]
        residual = max(r["kms"], a["r_K_n"], a["r_K_p"], a["r_identity"], *(r[k] for k in _RESIDUALS[:-3]))
        _require(all(r[k] == b[k] for k in ("number", "maximum_current", "r_P", "mean", "delta_U",
                                               "kms", "zero_audit")) and residual == b["residual"]
                 and min(a["minimum_psd"]) == b["minimum_psd"] and q["profile_L1"][0] == b["profile_L1"],
                 "BDD free zero bridge")
    return count


def verify_free_zero(t, cfg):
    """Проверяем все переданные отчёты. Матрицы пяти последующих шагов не восстанавливаем."""
    from .equilibrium_bdd_checkpoint import identical

    f = t["matsubara"]["continuation"]
    b = f["bridge"]
    v = b["free_zero"]
    _require(isinstance(v["history"], list) and len(v["history"]) == (5 if b["passed"] else 0),
             "BDD free zero length")
    rows = [v["initial"], *v["history"]]
    count, u, agrees, floors = 0, np.asarray(f["potential"]), True, []
    integrals = []
    for i, row in enumerate(rows):
        count = _check_row(row, i, count, f, cfg["rings"], sum(cfg["cells"]))
        values, u, bounds, floor = _measure(t, u, row["integrals"])
        integrals.append({k: values[k] for k in ("number", "direct_number", "direct_difference")})
        floors.append(floor)
        for k in (*GAUSS, "number", "direct_number", "direct_difference", *_L1, *_METRICS):
            a, c = (r["integrals"][k] if k in (*_L1, *_METRICS) else r[k] for r in (row, values))
            _same(a, c, "BDD free zero "+k, atol=bounds.get(k, 0.)+1e-13)
        agrees &= _decision(dict(row, **values)) == _decision(row)
    summary = _summary(rows)
    _require(identical(summary, {k: v[k] for k in v.keys()-{"initial", "history"}}), "BDD free zero summary")
    return dict(summary, reported_status=summary["status"], integral_agrees=agrees,
                thermal_window=thermal_window(t, cfg),
                direct_r_P_charge_floor=floors, checked_integrals=integrals, replayed_steps=0)


def upper_anchor(files, green, actual, pad):
    """На опоре used.h совпадает с H₀ по построению. Взаимность и PSD проверяем по блокам."""
    h = files["contour_1_used"].transpose(3, 2, 0, 1)
    y, y0 = (green[k][:, pad:-pad] for k in ("Y", "Y0"))
    reciprocity, minimum, drift = 0., math.inf, 0.
    for k in range(len(h)):
        norm = lambda x: np.linalg.norm(x, axis=(-1, -2))
        scale = np.maximum(1., np.maximum(norm(y[k]), norm(y0[k])))
        drift = max(drift, float(np.max(norm(y[k]-y0[k])/scale)))
        for block in (h[k], actual["h"][k], y[k]):
            transposed = block.swapaxes(-1, -2)
            reciprocity = max(reciprocity, _relative(block, transposed))
            minimum = min(minimum, _minimum(1j*(block-transposed.conj())))
    return dict(r_Y=drift, r_h=0., reciprocity=reciprocity, minimum_psd=minimum)


def anchor_row(t, actual, report, bridge, upper, residuals, minima, rn, rp):
    """Достраиваем наблюдаемые опоры при тех же G. Для свежего момента суммируем каналы."""
    f = t["matsubara"]["continuation"]
    check = dict(report["check"], r_K_n=float(rn), r_K_p=float(rp))
    check["minimum_psd"][2:4] = minima.tolist()
    currents = report["currents"]
    channels = actual["channels"].values()
    balance = dict(currents["balance"])
    balance["collision_fresh"] = math.fsum(c["collision_A_cm2"] for c in channels)
    balance["fresh"] = balance["field_plus_fresh"] = math.fsum(c["power_W_cm2"] for c in channels)
    values, _, _, _ = _measure(t, np.asarray(f["potential"]), report["zero_measure"])
    values["number"] = bridge["number"]
    return dict(step=0, mode="anchor", free_count=0, mu=f["mu"], amount=0., before=values["number"]-1,
                r_green=1., r_l=1., r_u=1., flux=currents["flux"][0], current=currents["current"][0],
                maximum_current=bridge["maximum_current"], boundary=actual["boundary"], jump_error=actual["jump_error"],
                kms=bridge["kms"], zero_audit=bridge["zero_audit"], upper=upper, check=check,
                **residuals, **values, **balance,
                **({"optical": bridge["optical"]} if "optical" in bridge else {}))


def compare_zero(saved, measured):
    """Изменение решения в пределах ошибки повтора оставляет проверку открытой."""
    for k in (*_SCALARS, "maximum_current", "flux", "kms"):
        limit = (_CURRENT if k in (*AMPS, "current", "maximum_current") else
                 _POWER if k in (*BALANCE, "flux") else _MATRIX)
        _gap(saved[k], measured[k], "zero "+k, limit)
    for group in ("zero_audit", "upper", "check", "integrals"):
        for k, v in measured[group].items():
            if k != "passed":
                _gap(saved[group][k], v, "zero "+k, _MATRIX, summed=k in _ARRAYS)
    return _decision(saved) == _decision(measured)


def verify_repeated_zero(source, target, cfg):
    """Вернуть повторно измеренные исходные интегралы и сверку двух полных отчётов."""
    original = source["matsubara"]["continuation"]["bridge"]["free_zero"]
    current = target["bridge"]["free_zero"]
    measured = verify_free_zero(source, cfg)
    ok = measured["integral_agrees"]
    raw = []
    for a, b in zip([original["initial"], *original["history"]],
                    [current["initial"], *current["history"]], strict=True):
        if "optical" in a:
            same = compare_optical(a["optical"], b["optical"])
            for k, agrees in same.items():
                if not agrees:
                    raw.append(dict(step=a["step"], kind=k, primary=a["optical"][k], restart=b["optical"][k]))
        ok &= compare_zero(a, b)
    out = dict(repeated_zero_agrees=ok)
    if "optical" in current["initial"]:
        out["repeated_optical_relative_disagreements"] = raw
    return measured, out


def repeated_zero(source, target, cfg):
    """Если исходный процесс оборван до измерений, отчёты сравнить нельзя."""
    return verify_repeated_zero(source, target, cfg)[1]
