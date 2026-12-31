"""Согласие независимых чтений при смене одного параметра расчёта."""
from __future__ import annotations

import math

from .equilibrium_bdd_decision import classify_metrics, last_step_metrics
from .equilibrium_bdd_record import comparison_ready
from .equilibrium_bdd_replay import _CURRENT, _NUMBER, _POWER
from .equilibrium_bdd_sensitivity import analyze_bdd_pair


def _ready(report):
    f, a = report["continuation"], report["comparison_record"]
    r = f.get("replay", {})
    errors = r.get("errors", {})
    return (comparison_ready(f) and f["status"] == a["status"]
            and f["numerical_free_count"] >= a["cfg"]["free_steps"] >= 8
            and r.get("checked_blocks") == a["cfg"]["rings"]*a["axes"]["rule"]["length"]
            and all(0 <= errors.get(key, -1) <= tol for key, tol in
                    (("charge", _NUMBER), ("current_A_cm2", _CURRENT), ("power_W_cm2", _POWER)))
            and all(k not in a["observation"]["current"] or f.get(name, {}).get("independent_replay")
                    for k, name in (("vertex", "vertex"), ("energy", "vertex_power"))))


def _lower(x):
    return max(0., math.nextafter(x, -math.inf))


def _upper(x):
    return math.nextafter(x, math.inf)


def _distance(delta, guard):
    # Неравенство треугольника для двух дискретных измерений одной величины.
    # Отступ каждой стороны покрывает только сверку с независимым чтением.
    d = abs(delta)
    low = _lower(_lower(d)-2*guard)
    return dict(observed=d, replay_interval=[low, _upper(_upper(d)+2*guard)],
                min_max_error_to_common_value=low/2)


def _signal(x, y, guard):
    d = _distance(y-x, guard)
    weak = min(abs(x), abs(y))
    relative = None
    sign = "unresolved"
    if weak > guard:
        lo, hi = d["replay_interval"]
        relative = [_lower(lo/_upper(weak+guard)), _upper(hi/_lower(weak-guard))]
        sign = "same" if (x > 0) == (y > 0) else "opposite"
    return dict(d, values=[x, y], sign=sign, relative_to_weaker=relative)


def _weak_signal(row, nominal, guard):
    # qcl-next, п. 5. При сигнале слабее 1 А/см² или 1 мВт/см²
    # пересмотреть разрешение. Это не допуск на разность между сетками.
    weak = min(map(abs, row["values"]))
    row["nominal_signal"] = nominal
    row["weak_signal"] = ("review_resolution" if _upper(weak+guard) < nominal else
                          "unresolved" if _lower(weak-guard) < nominal else "at_or_above_nominal")


def _distances(a, b, differences):
    left, right = a["observation"], b["observation"]
    # Суммы по кольцам уже взяты с собственными весами. Для z используем
    # только общие физические грани и массы целых блоков между ними.
    d = dict(profile_L1_N0=_distance(differences["profile"]["common_cells_L1_N0"], _NUMBER))
    for k in ("current", "vertex"):
        if k not in left["current"]:
            continue
        name = "bdd" if k == "current" else "vertex"
        peak = differences["current_A_cm2"][k]["max_abs_common"]
        d[name+"_faces_A_cm2"] = _distance(peak, _CURRENT)
        x, y = left["current"][k], right["current"][k]
        d[name+"_left_A_cm2"] = _signal(x[0], y[0], _CURRENT)
        if k == "vertex":
            row = d["vertex_left_A_cm2"]
            row["all_faces_signs"] = ["positive" if min(t) > _CURRENT else
                                      "negative" if max(t) < -_CURRENT else "unresolved" for t in (x, y)]
            _weak_signal(row, 1., _CURRENT)
    for k, row in differences["energy_flux_W_cm2"].items():
        d[k+"_flux_faces_W_cm2"] = _distance(row["max_abs_common"], _POWER)
    for k in ("field", "used", "fresh"):
        d[k+"_W_cm2"] = _signal(left["power"][k], right["power"][k], _POWER)
    _weak_signal(d["field_W_cm2"], .001, _POWER)
    return d


def _resolution(x, y):
    # По приёмке сравниваем изменение самого неотрицательного критерия
    # с расстоянием до его порога. Смена знака исходного тока — в _signal.
    def bounds(m):
        return _lower(m["value"]-m["replay_guard"]), _upper(m["value"]+m["replay_guard"])

    def margin(lo, hi):
        t = x["limit"]
        m = [_lower(max(lo-t, t-hi)), _upper(max(abs(lo-t), abs(hi-t)))]
        status = "exceeds" if change[0] > m[1] else "fits" if change[1] < m[0] else "unresolved"
        return dict(interval=m, observed_change=status)

    a, b = bounds(x), bounds(y)
    change = [_lower(max(a[0]-b[1], b[0]-a[1])), _upper(max(a[1]-b[0], b[1]-a[0]))]
    return dict(unit=x["unit"], limit=x["limit"], change=change, criterion_intervals=[list(a), list(b)],
                reference=margin(*a), trial=margin(*b))


def _thresholds(x, y):
    # Оба множества метрик должны относиться к одному и тому же участку.
    def state(classification, key):
        failed, uncertain = classification
        if key in failed:
            return "above"
        if key in uncertain:
            return "unresolved"
        return "below"

    groups = {("below", "below"): "within_on_both", ("above", "above"): "above_on_both",
              ("below", "above"): "lost", ("above", "below"): "gained"}
    rows = {name: [] for name in (*groups.values(), "unresolved")}
    resolution = {}
    a, b = classify_metrics(x), classify_metrics(y)
    for key in sorted(x.keys() | y.keys()):
        group = "unresolved"
        if key in x and key in y and all(x[key][k] == y[key][k] for k in ("limit", "unit")):
            group = groups.get((state(a, key), state(b, key)), "unresolved")
            resolution[key] = _resolution(x[key], y[key])
        rows[group].append(key)
    return dict(rows, resolution=resolution,
                exceeds_reference_margin=[k for k, v in resolution.items()
                                          if v["reference"]["observed_change"] == "exceeds"],
                exceeds_trial_margin=[k for k, v in resolution.items()
                                      if v["trial"]["observed_change"] == "exceeds"])


def chain_thresholds(left, right, x, y):
    """Сравнить худшие значения только при двух полных рядах одинаковой длины."""
    missing = [name for name, chain in (("reference", left), ("trial", right))
               if not chain or len(chain["rows"]) != chain["target"]]
    if missing:
        return dict(status="incomplete", missing=missing)
    if left["target"] != right["target"]:
        return dict(status="incomplete", reason="different_free_targets")
    # Вершины J и мощности восстановлены только для конечных состояний.
    def peaks(metrics):
        return {k: m for k, m in metrics.items() if not k.startswith(("vertex_", "zero_", "anchor_"))}

    return dict(status="compared", target=left["target"], thresholds=_thresholds(peaks(x), peaks(y)))


def _category(axis, projection):
    if axis in ("rank", "modes", "basis_periods"):
        return "projection"
    if axis in ("periods", "kmax", "energy_window", "q_z_cutoff"):
        return "domain"
    if axis == "z" and projection["changed"]:
        return "mesh_and_projection"
    if axis in ("k", "z", "energy_step", "angles", "q_z", "la_angles"):
        return "mesh"
    return "rule"


def _trends(levels):
    """Только последовательные разности на равномерных k при неизменной отсечке."""
    if len(levels) < 3:
        return []
    ordered = sorted(levels, key=lambda a: a["cfg"]["rings"])
    if len({a["cfg"]["rings"] for a in levels}) != len(levels):
        return []
    trends = []
    for i in range(len(ordered)-2):
        a, b, c = ordered[i:i+3]
        # Контроли исходно привязаны к общей базе. Ещё раз проверяем все
        # пары тройки, включая идентичность источника и независимость X.
        ab, bc, ac = (analyze_bdd_pair(x, y) for x, y in ((a, b), (b, c), (a, c)))
        if any(p["kind"] != "single" or p["axes"] != ["k"] for p in (ab, bc, ac)):
            continue
        u = _distances(a, b, ab["differences"])
        v = _distances(b, c, bc["differences"])
        rows = {}
        for k in u:
            r, s = u[k]["replay_interval"], v[k]["replay_interval"]
            change = "decreasing" if s[1] < r[0] else "increasing" if s[0] > r[1] else "unresolved"
            rows[k] = dict(successive_intervals=[r, s], change=change)
        trends.append(dict(scope="successive_absolute_differences",
                           summaries=[p["summary_sha256"] for p in (a, b, c)],
                           rings=[p["cfg"]["rings"] for p in (a, b, c)],
                           step_nm_inv=[p["cfg"]["kmax_nm_inv"]/(p["cfg"]["rings"]-1)
                                        for p in (a, b, c)], distances=rows))
    return trends


def refinement_consistency(reference, trials, pairs, checked, entries):
    """Вызов после проверок контрольных сумм и привязки решений в decide_controls."""
    base = reference["comparison_record"]
    rows, levels, changes, exhausted = [], [base], [], []
    if _ready(reference):
        for trial, pair, other, entry in zip(trials, pairs, checked, entries, strict=True):
            if (other is None or not (entry["measured"] or entry.get("reverse")) or pair["kind"] != "single"
                    or pair["axes"] == ["zero_seed"] or not _ready(trial)):
                continue
            axis, = pair["axes"]
            b = trial["comparison_record"]
            category = _category(axis, pair["projection"])
            left, right = reference["continuation"], trial["continuation"]
            tests = _thresholds(last_step_metrics(left), last_step_metrics(right))
            chain = chain_thresholds(left.get("free_chain"), right.get("free_chain"),
                                     reference["physical_decision"]["metrics"], other["metrics"])
            if tests["lost"] or tests["gained"]:
                changes.append(b["summary_sha256"])
            if tests["exceeds_reference_margin"] or tests["exceeds_trial_margin"]:
                exhausted.append(b["summary_sha256"])
            distances = _distances(base, b, pair["differences"])
            rows.append(dict(axis=axis, category=category, summaries=pair["summaries"],
                             thresholds=tests, free_chain=chain, distances=distances,
                             disjoint_replay=sorted(k for k, d in distances.items()
                                                    if d["replay_interval"][0] > 0)))
            if entry["measured"] and axis == "k" and base["axes"]["radial"] == b["axes"]["radial"] == "annular":
                levels.append(b)
    # Отвергается лишь утверждение о сохранении классификации всех измеренных
    # условий. Нельзя перенести отказ другого расчёта на исходный.
    return dict(scope="invariance_of_last_step_thresholds",
                verdict="rejected" if changes else "unknown", confirmed_changes=changes,
                observed_change_budget=dict(scope="absolute_criterion_change_within_both_margins",
                                            verdict="rejected" if exhausted else "unknown",
                                            exceeded=exhausted),
                distance_scope="two_discrete_readings_with_replay_guards",
                continuum_error_bounds=None, pairs=rows, annular_k_trends=_trends(levels))
