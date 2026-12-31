"""Решение о предъявленном дискретном расчёте. Допуск физических величин требует границ ошибок."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _require, _same, _values
from .equilibrium_bdd_chain import _minimum
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_free import CHAIN_RESIDUALS, verify_free_field, verify_free_metrics, verify_free_record
from .equilibrium_bdd_history import AMPS, POWER
from .equilibrium_bdd_record import _hash
from .equilibrium_bdd_replay import _CURRENT, _MATRIX, _NUMBER, _POWER
from .equilibrium_bdd_start import compare_starts
from .resolution import LIMITS

# Обязательные независимые проверки из research/archive/thursday.md, «Приёмка».
# Сейчас формат BDD задаёт η = 0. При ненулевой η нужен контроль самого регулятора.
_REFINEMENTS = ("energy_step", "k", "kmax", "z", "angles", "q_z", "energy_window",
                "periods", "modes", "rank", "locality", "quadrature")

# Прежние пары и рестарт без дополнительных измерений не закрывают эти проверки.
MISSING_BY_CONTRACT = ("field_intermediate_matrices", "spectral_matrix_per_ring", "external_poles",
                       "tail_mass_and_occupation", "independent_shifted_orders", "integral_error_bounds",
                       "refinement_error_bounds")


def _charge(q):
    n, d = q["number"], q["direct_number"]
    yield "number", abs(n-1), _NUMBER
    yield "direct_number", abs(d-1), _NUMBER
    yield "number_difference", abs(n-d), 2*_NUMBER
    yield "profile_L1", q["direct_difference"], _NUMBER


def _check(evidence, name, value, limit, guard, unit, step):
    """Отступ для сверки двух реализаций одной дискретной операции, не оценка хвостов."""
    _require(math.isfinite(value) and math.isfinite(guard) and min(value, guard) >= 0,
             "BDD nonfinite or negative decision metric")
    old = evidence.get(name)
    if old is None or value-guard > old["value"]-old["replay_guard"]:
        evidence[name] = dict(value=float(value), limit=limit, replay_guard=float(guard),
                              step=step, unit=unit)


def zero_charge_metrics(integrals):
    """Максимумы четырёх метрик и первое превышение с учётом ошибки повтора."""
    peaks, first = {}, None
    for i, row in enumerate(integrals):
        for name, value, guard in _charge(row):
            key = "zero_"+name
            _check(peaks, key, value, 1e-10, guard, "N0", i)
            if first is None and value > peaks[key]["limit"]+guard:
                first = dict(peaks[key], criterion=key, source="free_zero.checked_integrals")
    return peaks, first


def _zero(f, evidence, missing):
    z = f.get("free_zero", {})
    replay = f.get("zero_replay", {})
    b = replay.get("bridge")
    if not replay.get("agrees") or not b:
        missing.add("zero_bridge")
    else:
        for key, limit, guard, unit in (
                ("residual", 1e-8, _MATRIX, "relative"),
                ("profile_L1", 1e-10, _NUMBER, "N0"),
                ("maximum_current", .05, _CURRENT, "A/cm2"),
                ("mean", 1e-10, _MATRIX, "E0"), ("delta_U", 1e-7, _MATRIX, "E0")):
            _check(evidence, "anchor_"+key, abs(b[key]), limit, guard, unit, 0)
        _check(evidence, "anchor_number", abs(b["number"]-1), 1e-10, _NUMBER, "N0", 0)
        if "zero_audit" in b:
            a = b["zero_audit"]
            _check(evidence, "anchor_fA", max(a["fA"], a["fbA"], *a["channel_fA"],
                   *a["channel_fbA"], *a["channel_identity"]), 1e-8, _MATRIX, "relative", 0)
            _check(evidence, "anchor_KMS", max(b["kms"], *a["channel_kms"]),
                   1e-10, _MATRIX, "relative", 0)
        else:
            missing.add("zero_channel_KMS")
    if not z:
        missing.add("zero_free")
        return
    if not z.get("anchor_agrees") or not z.get("integral_agrees") or not f.get("repeated_zero_agrees", True):
        missing.add("zero_anchor_or_integrals")
        return
    integrals = z.get("checked_integrals", [])
    if len(integrals) != 6 or z["measured_count"] != 5:
        missing.add("zero_free")
        return
    if z["replayed_steps"] != 5:
        missing.add("zero_free_matrices")
    if not z["numerical_passed"]:
        missing.add("zero_free_equations")
    # Опора и пять шагов без смешивания. Суммы восстановлены из записанных
    # профилей I и T до суммы по кольцам. Сами G пяти шагов в файле отсутствуют.
    peaks, _ = zero_charge_metrics(integrals)
    evidence.update(peaks)


def _step(r, step, evidence, missing):
    for key in ("r_sigma", "r_upper", "r_n", "r_p", "r_width", "r_excess"):
        _check(evidence, key, r[key], 1e-8, _MATRIX, "relative", step)
    if "check" in r:
        c = r["check"]
        _check(evidence, "kinetic", max(c["r_K_n"], c["r_K_p"], c["r_identity"]), 1e-8,
               _MATRIX, "relative", step)
        _check(evidence, "psd", max(0., -min(c["minimum_psd"])), 1e-10, _MATRIX, "relative", step)
    for name, value, guard in _charge(r["charge"]):
        _check(evidence, name, value, 1e-10, guard, "N0", step)
    g = r["gauss"]
    if "r_P_roundoff_bound" in g:
        _check(evidence, "poisson", g["r_P"], 1e-9, _MATRIX+g["r_P_roundoff_bound"], "relative", step)
    else:
        missing.add("poisson_roundoff")
    for key, limit in (("mean", 1e-10), ("delta_U", 1e-7)):
        _check(evidence, key, abs(g[key]), limit, _MATRIX, "E0", step)
    balance = r["balance"]
    for key in AMPS:
        if key != "spread":
            _check(evidence, key, abs(balance[key]), .05, _CURRENT, "A/cm2", step)
    for key in POWER:
        _check(evidence, key, abs(balance[key]), 5e-5, _POWER, "W/cm2", step)


def _last(f, evidence, missing):
    last, r = f.get("last_free_step", {}), f.get("replay", {})
    if not r or not last.get("agrees"):
        missing.add("independent_field_replay")
        return
    step = f["steps"]
    _step(r, step, evidence, missing)
    balance = r["balance"]
    # Размах тока BDD без обоих концов взаимодействия сюда не входит.
    j, p = f.get("vertex", {}), f.get("vertex_power", {})
    if j.get("independent_replay"):
        _check(evidence, "vertex_spread", j["spread"], .05, _CURRENT, "A/cm2", step)
    else:
        missing.add("current_vertex")
    if p.get("independent_replay"):
        _check(evidence, "vertex_continuity", p["continuity_L1"], 5e-5, _POWER, "W/cm2", step)
        for key in ("used", "fresh"):
            _check(evidence, "vertex_work_"+key, abs(p["work_total"]+balance[key]), 5e-5,
                   2*_POWER, "W/cm2", step)
    else:
        missing.add("power_vertex")


def last_step_metrics(field):
    """Сравнение сеток по последнему шагу не использует максимумы из истории."""
    measurements = {}
    _last(field, measurements, set())
    return measurements


def _mass(field):
    """Граница верхней линии условна. Полюса и занятость нижней линии остаются открыты."""
    m = field.get("mass")
    if m is None:
        return dict(status="unmeasured")
    rings = m.get("rings", [])
    bounds = [r["upper"]["worst"] for r in rings if "upper" in r]
    return dict(status=m["status"], reason=m.get("reason"), scope=m.get("scope"),
                rings=len(rings), bounded=len(bounds), maximum=max(bounds, default=None),
                premise=m.get("premise"), outer_violations=m.get("outer_violations"),
                reasons=sorted({key for r in rings for key in r["reasons"]}))


def classify_metrics(evidence):
    """Решение по сохранённым метрикам с их допусками и погрешностями воспроизведения."""
    failed = sorted(k for k, m in evidence.items() if m["value"] > m["limit"]+m["replay_guard"])
    uncertain = sorted(k for k, m in evidence.items()
                       if m["value"] <= m["limit"]+m["replay_guard"] and m["value"]+m["replay_guard"] > m["limit"])
    return failed, uncertain


def spectral_metrics(chain):
    """Из полной суммы A каждого кольца, включая недиагональные элементы."""
    shape = (chain["rank"],)*2
    errors, minima = [], []
    for row in chain["rows"]:
        rings = row["spectral_rings"]
        _require(len(rings) == chain["rings"] > 0 and shape[0] > 0, "BDD spectral ring count")
        sums, eigenvalues = [], []
        for ring in rings:
            a = _values(ring["real"], shape)+1j*_values(ring["imag"], shape)
            _same(a, a.conj().T, "BDD spectral Hermitian matrix", rtol=0., atol=_MATRIX)
            sums.append(float(np.linalg.norm(a-np.eye(len(a)))/math.sqrt(len(a))))
            eigenvalues.append(_minimum(a[None]))
        _same(sums, row["check"]["spectral_error_by_ring"], "BDD spectral sum", rtol=0., atol=_MATRIX)
        psd = _values([r["minimum_psd"] for r in rings], (len(rings), 7))
        _require(np.max(abs(psd)) <= 1, "BDD spectral PSD")
        _same(np.min(psd, 0), row["check"]["minimum_psd"], "BDD spectral minima")
        minima.append(min(float(psd.min()), min(eigenvalues)))
        errors.append(sums)
    return dict(scope="sampled_energy_window", defect_by_step_ring=errors,
                maximum=max(map(max, errors)), limit=LIMITS["spectral_defect"], minimum_psd=minima,
                psd_limit=1e-10, unit="relative")


def _free_reading(chain):
    """Первое доказанное превышение и худшие значения хранятся отдельно."""
    rows, target = chain["rows"], chain["target"]
    _require(type(target) is int and target >= 8 and 0 < len(rows) <= target, "BDD free length")
    start = rows[0]["step"]
    evidence, missing, first = {}, set(), None
    psd = spectral_metrics(chain)["minimum_psd"]
    for step, r in enumerate(rows, start):
        _require(type(r["step"]) is int and r["step"] == step and step > 1, "BDD free order")
        _step(r, step, evidence, missing)
        _check(evidence, "psd", max(0., -psd[step-start]), 1e-10, _MATRIX, "relative", step)
        for key in CHAIN_RESIDUALS:
            _require(key in r, f"BDD missing free residual {key} at step {step}")
            _check(evidence, key, r[key], 1e-8, _MATRIX, "relative", step)
        if first is None:
            failed, _ = classify_metrics(evidence)
            if failed:
                first = dict(source="free_chain", criterion=failed[0], **evidence[failed[0]])
    _require(not missing, "BDD incomplete free measurements")
    return evidence, first


def first_free_failure(chain):
    return _free_reading(chain)[1]


def free_metrics(chain):
    """Проверяем каждый шаг. Условная сумма на узлах вынесена отдельно от полного спектра."""
    evidence, first = _free_reading(chain)
    verify_free_metrics(chain, first)
    return evidence


def decide_field(field):
    """После field_replay. Превышение подтверждаем только по повторно вычисленной величине."""
    evidence, missing = {}, set()
    screen = field.get("screen", {})
    _zero(field, evidence, missing)
    if (field.get("status") in ("stationary", "unbalanced")
            and field.get("numerical_tail_passed") and field.get("numerical_free_count", 0) >= 8):
        _last(field, evidence, missing)
    else:
        missing.add("eight_free_steps")
        if field.get("status") == "drift":
            _last(field, evidence, missing)
    if field.get("resume") and not field.get("restart_origin_checked"):
        missing.add("restart_origin")
    if not field.get("vertex_window", {}).get("passed"):
        missing.add("current_power_window")
    # Обязательные данные, которых нет в данном контракте. Максимум ошибки
    # суммы A на узлах не ограничивает заполнение за границами окна.
    missing.update(MISSING_BY_CONTRACT, ("second_start", "restart"))
    if chain := field.get("free_chain"):
        _require(chain["rows"][-1]["step"] == field["steps"], "BDD free final step")
        evidence.update(free_metrics(chain))
        verify_free_field(field)
        if len(chain["rows"]) == chain["target"]:
            missing.discard("field_intermediate_matrices")
    failed, uncertain = classify_metrics(evidence)
    # Замечания истории и проверка физического допуска хранятся отдельно.
    # До появления численных свидетельств выше положительный исход недоступен.
    return dict(verdict="rejected" if failed else "unknown", scope="submitted_discretization",
                confirmed=failed, metrics=evidence, near_limit=uncertain,
                screen_failures=screen.get("failed", []), missing=sorted(missing),
                mass=_mass(field), required_refinements=list(_REFINEMENTS))


def _verified(data):
    field, record = data.get("continuation"), data["comparison_record"]
    if "reading_sha256" not in record:
        _require("physical_decision" not in data, "BDD unbound physical decision")
        return None
    _require(isinstance(field, dict) and record["reading_sha256"] == _hash(field), "BDD changed reading")
    _require(identical(record.get("field_input"), field.get("field_input")), "BDD changed first input")
    verify_free_record(field, record)
    decision = decide_field(field)
    _require(identical(decision, data.get("physical_decision")), "BDD changed physical decision")
    return decision


def _reproduction(pair, base, trial):
    # Допуски воспроизведения одной дискретизации, включая обе границы периода.
    d = pair["differences"]
    u = base["axes"]["E0_eV"]*1e3
    errors = {
        "current_A_cm2": max(v["max_abs_common"] for v in d["current_A_cm2"].values()),
        "power_W_cm2": max(map(abs, d["power_W_cm2"].values())),
        "profile_N0": d["profile"]["piecewise_L1_N0"],
        "potential_E0": d["profile"]["maximum_U_meV"]/u,
        "mu_E0": abs(d["mu_meV"])/u,
        "direct_number_N0": abs(d["direct_number_N0"]),
    }
    for ch in d["channels"].values():
        errors["current_A_cm2"] = max(errors["current_A_cm2"], abs(ch["collision_A_cm2"]))
        errors["power_W_cm2"] = max(errors["power_W_cm2"], abs(ch["power_W_cm2"]))
    for v in d["energy_flux_W_cm2"].values():
        errors["power_W_cm2"] = max(errors["power_W_cm2"], v["max_abs_common"])
    limits = dict(current_A_cm2=_CURRENT, power_W_cm2=_POWER, profile_N0=_NUMBER,
                  potential_E0=_MATRIX, mu_E0=_MATRIX, direct_number_N0=_NUMBER)
    bad = [k for k in errors if errors[k] > limits[k]]
    if base["status"] != trial["status"]:
        bad.append("status")
    return dict(errors=errors, replay_limits=limits, disagreement=bad)


def _direction(axis, a, b):
    x, y = a["cfg"], b["cfg"]
    if axis == "z":
        return all(i <= j for i, j in zip(x["cells"], y["cells"], strict=True))
    if axis == "energy_window":
        u, v = a["axes"]["rule"], b["axes"]["rule"]
        return v["first"] <= u["first"] and v["first"]+v["length"] >= u["first"]+u["length"]
    if axis in ("k_quadrature", "matsubara_quadrature", "contour_quadrature", "la_quadrature"):
        return True
    keys = dict(k="rings", kmax="kmax_nm_inv", energy_step="lo_steps", periods="bdd_periods",
                rank="rank", modes="modes", angles="angles", q_z="qz_nodes")
    return axis in keys and x[keys[axis]] < y[keys[axis]]


def _after_zero(data):
    z = data["continuation"].get("free_zero", {})
    return (z.get("passed") is True and z.get("field_start") == "fresh" and z.get("anchor_agrees") is True
            and z.get("integral_agrees") is True and z.get("measured_count") == 5
            and len(z.get("checked_integrals", ())) == 6 and z.get("numerical_passed") is True
            and data["comparison_record"]["field_input"]["source"] == "fresh")


def decide_controls(reference, trials, pairs):
    """Все контроли относятся к одному исходному отчёту. Ошибка другой ветви его не отвергает."""
    result = _verified(reference)
    checked = [_verified(data) for data in trials]
    if result is None:
        return dict(verdict="unknown", scope="submitted_discretization", missing=["bound_reading"])
    base = reference["comparison_record"]
    missing = set(result["missing"])
    seen, refinements, observations, conflicts = {base["summary_sha256"]}, set(), [], []
    used = {base["state_sha256"]}
    for data, pair, other in zip(trials, pairs, checked, strict=True):
        trial = data["comparison_record"]
        summary, kind = trial["summary_sha256"], pair["kind"]
        entry = dict(summary_sha256=summary, kind=kind, measured=False)
        observations.append(entry)
        if other is None or summary in seen or not pair["comparable"]:
            continue
        seen.add(summary)
        entry["verdict"] = other["verdict"]
        if kind == "restart":
            check = _reproduction(pair, base, trial)
            entry["reproduction"] = check
            replay = reference if base["restart_sha256"] else data
            r = replay["continuation"]
            if (check["disagreement"] or not r.get("restart_origin_checked")
                    or not r.get("replay_row_compared") or not r.get("repeated_zero_agrees", True)
                    or r.get("repeated_free_steps", 0) < base["cfg"]["free_steps"]
                    or not identical(other["confirmed"], result["confirmed"])):
                conflicts.append(summary)
            else:
                missing.discard("restart")
                entry["measured"] = True
        elif kind == "same_input" or (kind == "single" and pair["axes"] == ["zero_seed"]):
            entry["start_difference"] = delta = compare_starts(base, trial)
            if delta and delta["distinct"]:
                entry["reproduction"] = _reproduction(pair, base, trial)
                entry["measured"] = not entry["reproduction"]["disagreement"]
                if (entry["measured"] and _after_zero(reference) and _after_zero(data)
                        and not other["confirmed"] and not result["confirmed"]):
                    missing.discard("second_start")
        elif kind == "single":
            if trial["state_sha256"] in used:
                continue
            used.add(trial["state_sha256"])
            axis, = pair["axes"]
            if _direction(axis, base, trial):
                refinements.add("quadrature" if axis.endswith("_quadrature") else axis)
                entry["measured"] = True
            elif _direction(axis, trial, base):
                # Пороги сравнимы в обе стороны. Обратная пара не закрывает ось.
                entry["reverse"] = True
        # same_input без другого проверенного старта остаётся обычным повтором.
    if conflicts:
        missing.add("restart")
    from .equilibrium_bdd_refinement import refinement_consistency

    consistency = refinement_consistency(reference, trials, pairs, checked, observations)
    return dict(result, missing=sorted(missing), controls=observations, restart_conflicts=conflicts,
                refinement_consistency=consistency,
                observed_refinements=sorted(refinements),
                missing_refinements=sorted(set(_REFINEMENTS)-refinements))
