"""Доступные проверки окна. В файлах нет матриц всех промежуточных шагов."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _EPS, _require, _same, _values
from .equilibrium_bdd_history import AMPS, POWER, _numerical
from .equilibrium_bdd_replay import _CURRENT, _POWER

_BASE = {"status", "reason", "passed", "count", "direct_count", "guard_J", "guard_E"}
_PEAK = {"L1_J", "L1_E", "work", "hartree", "J_change", "flux_change", "worst_J", "worst_E"}


def window_rule(field):
    """Метка сохраняется и при ранней остановке. Старые отчёты обходятся без окна."""
    new = "window_rule" in field
    terminal = "radial_order" not in field and field["status"] in ("stationary", "unbalanced")
    _require(("vertex_window" in field) == (new and terminal), "BDD vertex window availability")
    if new:
        _require(field["window_rule"] == "vertex-window-v1"
                 and ("bridge" not in field or isinstance(field["bridge"], dict) and "zero_audit" in field["bridge"])
                 and ("currents" not in field or field.get("flux_rule") == "complex-energy-v1")
                 and (not terminal or {"vertex", "vertex_power", "currents"} <= field.keys()),
                 "BDD vertex window rule")
    return new


def _report(v, n):
    _require(isinstance(v, dict) and _BASE <= v.keys() and type(v["count"]) is int
             and v["count"] == n >= 8 and type(v["direct_count"]) is int
             and 1 <= v["direct_count"] <= n and type(v["passed"]) is bool
             and v["guard_J"] == _CURRENT and v["guard_E"] == _POWER, "BDD window metadata")
    s, r, k, ok = (v[key] for key in ("status", "reason", "direct_count", "passed"))
    if s == "unknown" and r != "guard":
        _require(set(v) == _BASE and not ok and (r == "mismatch" or r == "incomplete" and k == 1
                 or r == "nonfinite" and k == n), "BDD window incomplete")
        return False
    _require(set(v) == _BASE | _PEAK and all(type(v[a]) in (float, int) and math.isfinite(v[a])
             and v[a] >= 0 for a in _PEAK), "BDD window maxima")
    j, e = v["worst_J"], v["worst_E"]
    within = j <= .05 and e <= 5e-5
    safe = j+_CURRENT <= .05 and e+_POWER <= 5e-5
    if s == "bounded":
        valid = r == "enclosed" and k == 1 and ok and within
    elif s == "direct":
        valid = r in ("wide", "frame", "pole", "bdd") and k == n and ok == safe and (safe or not within)
    else:
        valid = s == "unknown" and r == "guard" and k == n and not ok and within and not safe
    _require(valid, "BDD window verdict")
    return True


def _bounded(v, rows, vertex, voltage, scale, raw_j, raw_e, tv, span, tol):
    j, e = v["L1_J"], v["L1_E"]
    # C = move_J + local_J + guard_J, D = move_J + 2 local_J + guard_J.
    current = [a["current"]+a["collision_fresh"] for a in rows]
    half = .5*math.fsum(abs(a-b) for a, b in zip(vertex["first_end"], vertex["second_end"], strict=True))
    c = j-half
    d = v["J_change"]-max(abs(x-current[-1]) for x in current)
    flux = v["flux_change"]-max(abs(a["flux"]-rows[-1]["flux"]) for a in rows)
    bdd = vertex["bdd"]
    local = math.fsum(abs(b-a-x) for a, b, x in zip(bdd[:-1], bdd[1:], vertex["first_end"], strict=True))
    _require(c+tol >= _CURRENT and c-tol <= d <= 2*c-_CURRENT+tol and d-c+_CURRENT+tol >= local
             and e >= _POWER and flux+tol >= 2*e-_POWER, "BDD window movement")
    work = max(max(abs(a["field_plus_used"]), abs(a["field_plus_fresh"])) + abs(voltage)*(
        abs(a["collision_fresh"])+.5*(j+abs(a["collision_used"]-a["collision_fresh"])))
               + _POWER for a in rows)
    expected = [work, max(j, max(raw_j, tv)+_CURRENT), max(e, raw_e+_POWER, work)]
    _same([v["work"], v["worst_J"], v["worst_E"]], expected, "BDD window bound", atol=tol)
    _require(v["hartree"]+tol >= scale*span*j, "BDD window Hartree bound")


def verify_window(field, n, scale, potential):
    """Проверяем состав, геометрию границ, решение по порогам и сохранённый конец."""
    _require(window_rule(field) and "vertex_window" in field, "BDD vertex window")
    rows = [r for r in field["history"] if r["mode"] == "free"]
    _require(len(rows) == n and all(_numerical(r) for r in rows), "BDD window numerical tail")
    v, j, e = (field[key] for key in ("vertex_window", "vertex", "vertex_power"))
    complete = _report(v, n)
    result = dict(v, verification="history_and_final_state", independent_replay=False)
    current, flux = j["current"], e["flux"]
    _require(rows[-1]["current"] == j["bdd"][0] and rows[-1]["flux"] == e["bdd"][0],
             "BDD window last seam")
    if not complete:
        return result
    tv = math.fsum(abs(b-a) for a, b in zip(current, current[1:]))
    raw_j = max(j["spread"], abs(j["correction"][0]),
                *(abs(a[k]) for a in rows for k in AMPS if k != "spread"))
    raw_e = max(e["continuity_L1"], abs(e["correction"][0]),
                *(abs(a[k]) for a in rows for k in POWER))
    work = max(abs(e["work_total"]+rows[-1][k]) for k in ("used", "fresh"))
    tol = 256*_EPS*max(1., abs(e["work_total"]), abs(flux[0]), abs(flux[-1]))
    amps = 256*_EPS*max(1., *map(abs, current))
    _require(v["L1_J"]+amps >= tv and v["L1_E"]+tol >= e["continuity_L1"]
             and v["work"]+tol >= work and v["hartree"]+tol >= abs(e["hartree_total"])
             and v["worst_J"]+amps >= raw_j and v["worst_E"]+tol >= max(raw_e, v["L1_E"], v["work"]),
             "BDD window last state or history")
    # Поправка равна Cfresh слева и нулю справа. Неопределённость правой
    # грани J ограничена L¹ остатка БДД по энергиям. Для Φ есть оба торца.
    for a in rows:
        jl = a["current"]+a["collision_fresh"]
        jr = a["current"]+a["collision_used"]
        el = a["flux"]
        er = el+a["used"]+a["energy_continuity"]
        _require(v["J_change"]+amps >= max(abs(jl-current[0])-_CURRENT,
                 abs(jr-current[-1])-a["continuity_L1"])
                 and v["L1_J"]+_CURRENT+amps >= abs(jr-jl)-a["continuity_L1"]
                 and v["flux_change"]+tol >= max(abs(el-flux[0])-_POWER, abs(er-flux[-1]))
                 and v["L1_E"]+_POWER+tol >= abs(a["used"]+a["energy_continuity"]-a["fresh"])
                 and 2*v["work"]+tol >= abs(a["used"]-a["fresh"]), "BDD window end faces")
    voltage = scale*field["voltage"]
    seam = .5*(potential[0]+potential[-1])
    span = max(abs(x-seam) for x in potential)
    # По свободной траектории U следующего шага равен свежему U предыдущего.
    radius = span+2*math.fsum(a["delta_U"] for a in rows[:-1])
    _require(v["hartree"] <= scale*radius*v["L1_J"]+tol, "BDD window Hartree range")
    if v["status"] == "bounded":
        _bounded(v, rows, j, voltage, scale, raw_j, raw_e, tv, span, tol)
    else:
        # Каждый полный профиль имеет размах не больше TV. Работу
        # ограничивает сдвиг профиля от опоры с весами суммы один.
        spread = v["worst_J"]
        upper = max(abs(e["work_total"]+a[k]) for a in rows for k in ("used", "fresh"))
        step = abs(voltage)*v["J_change"]
        span_j = max(abs(a["current"]+a["collision_fresh"]-current[0]) for a in rows)
        _require(spread <= max(raw_j, v["L1_J"], _CURRENT+max(abs(a["collision_fresh"]) for a in rows))+amps
                 and v["L1_J"] <= (len(current)-1)*spread+amps
                 and v["J_change"] <= span_j+spread+j["spread"]+_CURRENT+amps
                 and v["worst_E"] <= max(raw_e, v["L1_E"], v["work"], _POWER)+tol
                 and abs(v["work"]-upper) <= step+tol, "BDD window direct range")
    return result


def window_support(field, faces, files, potential):
    """Проверяем применимость оценки по фактической раме и спектру дополнения."""
    v = field["vertex_window"]
    if v["status"] == "unknown":
        return
    q = _values(files["bdd_frame"])
    nz, r = q.shape
    # Воспроизводим построение рамы с обоими торцами. Верхняя оценка требует
    # ровно одной дополнительной координаты, восстановимой по правой строке.
    b = q
    for site in (0, nz-1):
        a = -b @ b[site]
        a[site] += 1
        a -= b @ (b.T @ a)
        u = np.linalg.norm(a)
        if u > 64*_EPS*nz:
            b = np.column_stack((b, a/u))
    usable = b.shape[1] == r+1 and abs(b[-1, -1]) > math.sqrt(_EPS)
    if usable:
        right = -q @ q[-1]
        right[-1] += 1
        usable = np.linalg.norm(b[:, -1]-right/b[-1, -1]) <= 1e-10
    _require(bool(usable) == (v["reason"] != "frame"), "BDD window contact frame")
    if not usable:
        return
    if b.shape[1] == nz:
        _require(v["reason"] == "pole", "BDD window empty complement")
        return
    # Независимый базис ортогонального дополнения. В верхнюю границу
    # входят обе защитные полосы, без дополнительного сдвига соседей.
    z = np.linalg.qr(b, mode="complete")[0][:, r+1:]
    rule = field["rule"]
    top = (rule["first"]+rule["length"]+rule["pad"]-1+rule["phase"])*rule["step"]
    x = _values(faces)
    u = potential+field["voltage"]*(.5-(x[1:]+x[:-1])/(2*x[-1]))
    d = _values(files["bdd_diagonal"])
    links = _values(files["bdd_links"])
    h = np.diag(links, 1)+np.diag(links, -1)
    gap = min(np.linalg.eigvalsh(z.T @ (np.diag(row+u)+h) @ z)[0] for row in d.T)-top
    steps = [a["delta_U"] for a in field["history"] if a["mode"] == "free"][:-1]
    eps = math.sqrt(_EPS)*max(1., abs(top))
    tol = 256*nz*_EPS*max(1., abs(top), np.max(abs(d)), np.max(abs(u)), np.max(abs(links)))
    # Путь ограничивает max ||U−Uкон|| сверху, предпоследний шаг снизу.
    if v["reason"] == "pole":
        _require(gap <= max(eps, math.fsum(steps))+tol, "BDD window spurious pole")
    else:
        _require(gap+tol > max(eps, steps[-1], .5*max(steps)), "BDD window unresolved pole")
