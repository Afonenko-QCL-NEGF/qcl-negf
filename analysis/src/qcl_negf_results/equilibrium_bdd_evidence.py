"""Дополнительные измерения БДД. История, подстановка и границы ошибок имеют разную силу."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _measure, _require, _values
from .equilibrium_bdd_checkpoint import _repeated, identical
from .equilibrium_bdd_decision import MISSING_BY_CONTRACT, _REFINEMENTS, free_metrics, spectral_metrics
from .equilibrium_bdd_field import field_options
from .equilibrium_bdd_free import CHAIN_RESIDUALS, verify_free_pair
from .equilibrium_bdd_history import AMPS, POWER, field_history
from .equilibrium_bdd_record import _digest, _hash
from .equilibrium_bdd_refinement import chain_thresholds
from .equilibrium_bdd_replay import _CURRENT, _MATRIX, _NUMBER, _POWER
from .resolution import LIMITS, _number

# Сохранённое решение проверяем в тех же единицах и с теми же пределами,
# что и при прямом чтении. У rP отдельно добавляется ошибка округления.
_RULES = {
    "relative": {
        1e-8: "anchor_residual anchor_fA r_sigma r_upper r_n r_p r_width r_excess kinetic r_green r_l r_u",
        1e-10: "anchor_KMS psd",
        1e-9: "poisson",
    },
    "E0": {1e-10: "anchor_mean mean", 1e-7: "anchor_delta_U delta_U"},
    "N0": {1e-10: "anchor_profile_L1 anchor_number zero_number zero_direct_number zero_number_difference "
                  "zero_profile_L1 number direct_number number_difference profile_L1"},
    "A/cm2": {.05: " ".join((*AMPS[1:], "anchor_maximum_current", "vertex_spread"))},
    "W/cm2": {5e-5: " ".join((*POWER, "vertex_continuity", "vertex_work_used", "vertex_work_fresh"))},
}
_CRITERIA = {key: (unit, limit) for unit, groups in _RULES.items()
             for limit, keys in groups.items() for key in keys.split()}


def validate_metrics(metrics):
    for name, row in metrics.items():
        unit, limit = _CRITERIA[name]
        _number(row["value"], True)
        guard = _number(row["replay_guard"], True)
        expected = {"N0": _NUMBER, "E0": _MATRIX, "relative": _MATRIX,
                    "A/cm2": _CURRENT, "W/cm2": _POWER}[unit]
        if name.endswith("number_difference") or name.startswith("vertex_work_"):
            expected *= 2
        _require(type(row["step"]) is int and row["step"] >= 0
                 and row["unit"] == unit and row["limit"] == limit
                 and (guard == expected or name == "poisson" and guard >= expected),
                 "BDD metric unit, limit or guard "+name)


def _summary(t, item, role):
    cfg, f, p = t["configuration"], t["matsubara"]["continuation"], t["passport"]
    _require(item.get("input_sha256") == t["input_sha256"] and f["resume"] is (role == "restart")
             and t.get("restart_sha256") == (item["primary_sha256"] if f["resume"] else None),
             "BDD evidence input")
    field_options(t, cfg)
    _measure(cfg, p)
    if not f.get("history") and f["status"] in ("blocked_zero", "zero_budget", "inconsistent_zero"):
        return dict(scope="solver_history", summary_sha256=item[role+"_sha256"],
                    steps=[], target=cfg["free_steps"], status=f["status"], maximum=None)
    history = field_history(f, cfg, p["E0_eV"])
    rows = [r for r in f["history"] if r["mode"] == "free"]
    count = item["steps"][role]
    if count is not None:
        _require((count["target"], count["numerical"], count["balanced"]) ==
                 (cfg["free_steps"], history["numerical_free_count"], f["free_count"]), "BDD evidence counts")
    errors = [r["check"]["spectral_error_by_ring"] for r in rows]
    minima = [min(r["check"]["minimum_psd"]) for r in rows]
    state = _hash({k: _digest(t["mode_files"]["bdd_used_"+k]["sha256"]) for k in "rnphU"})
    rule = f["rule"]
    charge = f["history"][-1]
    defects = [abs(charge[k]-1) for k in ("number", "direct_number")]
    return dict(scope="solver_history", summary_sha256=item[role+"_sha256"], state_sha256=state,
                measure=f["measure"], sheet_cm2=p["sheet_cm2"], E0_eV=p["E0_eV"], spin=p["spin"],
                window_E0=[i*rule["step"] for i in (rule["first"], rule["first"]+rule["length"])],
                charge_margin_N0=min(abs(d-LIMITS["charge_fraction"]) for d in defects),
                steps=[r["step"] for r in rows], target=cfg["free_steps"], rings=cfg["rings"],
                faces=len(p["faces_nm"]), maximum=max(map(max, errors), default=None),
                defect_by_step_ring=errors, minimum_psd=minima, unit="relative",
                limit=LIMITS["spectral_defect"], psd_limit=1e-10)


def _replayed(row, decision):
    chain = row["free_chain"]
    _require(_digest(row["free_chain_sha256"]) == _hash(chain)
             and chain["summary_sha256"] == row["summary_sha256"]
             and chain["input_sha256"] == row["input_sha256"]
             and chain["target"] == row["free_target"], "BDD changed free chain")
    metrics = free_metrics(chain)
    if row["role"] == "original":
        _require(all(identical(decision["metrics"][k], m) for k, m in metrics.items()),
                 "BDD free metrics disagree")
    out = dict(index_sha256=_digest(chain["index_sha256"]), steps=[r["step"] for r in chain["rows"]],
               target=chain["target"], spectral=spectral_metrics(chain))
    if "schema" in chain:
        out.update(schema=chain["schema"], first_failure=chain["first_failure"],
                   checked_links=chain["checked_links"])
    return out, metrics


def _read_chains(report):
    """При архивном чтении связываем пики обоих рядов с исходной парой."""
    decision = report["physical_decision"]
    primary = report["readings"][0].get("free_chain")
    by_summary, replayed = {}, {}
    for row in report["readings"]:
        _require(("free_chain" in row) == ("free_chain_sha256" in row),
                 "BDD free chain or digest missing")
        if "free_chain" not in row:
            continue
        out, peaks = _replayed(row, decision)
        if row["role"] == "control":
            key = row["summary_sha256"]
            replayed.setdefault("controls", []).append(dict(out, summary_sha256=key))
            previous, _ = by_summary.setdefault(key, (row["free_chain"], peaks))
            _require(identical(previous, row["free_chain"]), "BDD conflicting free control")
        else:
            replayed["primary" if row["role"] == "original" else "restart"] = out
    for pair in decision.get("refinement_consistency", {}).get("pairs", []):
        trial, peaks = by_summary.get(pair["summaries"][1], (None, {}))
        if "free_chain" in pair or trial:
            expected = chain_thresholds(primary, trial, decision["metrics"], peaks)
            _require(identical(pair.get("free_chain"), expected), "BDD free control thresholds")
    return replayed


def _bounds(data, count):
    _require(set(data) == {"mass_relative", "occupation_N0"}, "BDD tail units")
    for v in data.values():
        _require(isinstance(v, list) and len(v) == count, "BDD tail ring count")
        for value in v:
            _number(value, True)
    return dict(status="reported_bounds", maximum_mass_relative=max(data["mass_relative"]),
                total_occupation_N0=math.fsum(data["occupation_N0"]))


def _observables(values, n, rings):
    shapes = {"current_A_cm2": (n,), "profile_N0": (rings, n-1), "direct_profile_N0": (rings, n-1),
              "spectral_defect": (rings,), **{key+"_W_cm2": () for key in POWER}}
    _require(values.keys() == shapes.keys(), "BDD quadrature observables or units")
    result = {k: _values(values[k], shape).astype(float, copy=False) for k, shape in shapes.items()}
    for k in shapes:
        for value in np.asarray(values[k], dtype=object).flat:
            _number(value, False)
    _require(np.min(result["spectral_defect"]) >= 0., "BDD negative spectrum defect")
    return result


def _quadratures(records, summary, checks):
    """Три квадратуры одной линейной формы. Признак согласия не оценивает пропущенный полюс."""
    _require(isinstance(records, list) and len(records) == 3, "BDD expected three quadratures")
    values, errors = [], []
    for row in records:
        _require({"order", "edges_E0", "values"} <= row.keys() <=
                 {"order", "edges_E0", "values", "absolute_errors"}
                 and type(row["order"]) is int and row["order"] > 0, "BDD quadrature keys")
        edges = _values([_number(x, False) for x in row["edges_E0"]])
        _require(edges.ndim == 1 and len(edges) >= 3 and np.all(np.diff(edges) > 0),
                 "BDD partition")
        values.append(_observables(row["values"], summary["faces"], summary["rings"]))
        if "absolute_errors" in row:
            err = _observables(row["absolute_errors"], summary["faces"], summary["rings"])
            _require(all(np.min(x) >= 0 for x in err.values()), "BDD negative error budget")
            errors.append(err)
    a, b, c = records
    x, y = a["edges_E0"], c["edges_E0"]
    _require(a["order"] != b["order"] and x == b["edges_E0"] and c["order"] == b["order"]
             and set(x)-set(y) and set(y)-set(x)
             and [x[0], x[-1]] == [y[0], y[-1]] == summary["window_E0"], "BDD order or shift")
    checks["independent_shifted_orders"] = dict(
        status="observed", orders=[r["order"] for r in records],
        maximum_changes={k: max(float(np.max(abs(z[k]-values[0][k]))) for z in values[1:])
                         for k in values[0]})
    if len(errors) != len(records):
        if errors:
            checks["integral_error_bounds"] = dict(status="incomplete", rules_with_errors=len(errors))
        return
    # Для нормы L¹ суммы по каждой ячейке берутся до вычитания.
    # Размах тока меняется не более чем на сумму ошибок двух крайних значений.
    def criteria(v, *, error):
        p, q = v["profile_N0"], v["direct_profile_N0"]
        j = v["current_A_cm2"]
        result = dict(number=p.sum() if error else abs(p.sum()-1),
                      direct_number=q.sum() if error else abs(q.sum()-1),
                      number_difference=(p+q).sum() if error else abs(p.sum()-q.sum()),
                      profile_L1=(p+q).sum() if error else abs(p-q).sum(),
                      vertex_spread=2*j.max() if error else np.ptp(j),
                      spectral_defect=v["spectral_defect"].max())
        return result | {k: abs(v[k+"_W_cm2"].item()) for k in POWER}

    probes = [criteria(v, error=False) for v in values]
    budgets = [criteria(v, error=True) for v in errors]
    details = {}
    for key in probes[0]:
        unit, limit = ("relative", LIMITS[key]) if key == "spectral_defect" else _CRITERIA[key]
        measured = [float(p[key]) for p in probes]
        budget = math.fsum(e[key] for e in budgets)
        margin = min(abs(val-limit) for val in measured)
        # Сдвиг всех токов на одну величину оставляет размах прежним.
        # Оцениваем также сдвиг каждого сечения и норму изменения профилей.
        change = max(measured)-min(measured)
        if key in POWER:
            signed = [float(v[key+"_W_cm2"]) for v in values]
            change = max(signed)-min(signed)
        elif key == "vertex_spread":
            change = max(change, 2*float(np.max(np.ptp([v["current_A_cm2"] for v in values], axis=0))))
        elif key == "spectral_defect":
            change = float(np.max(np.ptp([v[key] for v in values], axis=0)))
        else:
            keys = {"number": ["profile_N0"], "direct_number": ["direct_profile_N0"]}
            components = keys.get(key, ["profile_N0", "direct_profile_N0"])
            change = max(change, math.fsum(np.ptp([v[k] for v in values], axis=0).sum() for k in components))
        details[key] = dict(unit=unit, limit=limit, measured=measured, margin=margin,
                            sum_absolute_errors=budget, observed_change=change,
                            resolved=budget+change < margin)
    checks["integral_error_bounds"] = dict(status="conditional" if all(v["resolved"] for v in details.values())
                                           else "unresolved", criteria=details)


def _refinements(data, item, metrics):
    pairs = (item["uncertainty"].get("refinement_consistency") or {}).get("pairs", [])
    known = {_digest(p["summaries"][1]): p for p in pairs}
    seen, axes, unresolved, totals = set(), set(), [], {}
    _require(isinstance(data, list) and data, "BDD refinement bounds")
    for bound in data:
        key = _digest(bound["summary_sha256"])
        _require(key in known and key not in seen and set(bound) == {"summary_sha256", "axis", "bounds"},
                 "BDD refinement source")
        pair = known[key]
        axis = pair["axis"]
        _require(bound["axis"] == axis and pair["summaries"][0] == item["primary_sha256"]
                 and any(c["summary_sha256"] == key and c["kind"] == "single" and c["axes"] == [axis]
                         and c.get("measured") is True for c in item.get("controls", [])),
                 "BDD refinement axis")
        seen.add(key)
        axes.add("quadrature" if axis.endswith("_quadrature") else axis)
        last = pair["thresholds"]["resolution"]
        expected = {k for k in metrics if not k.startswith(("anchor_", "zero_"))}
        resolution = last
        residuals = set(CHAIN_RESIDUALS)
        if residuals & expected:
            # Эти три невязки требуют соседних шагов. Для общей оценки
            # худшие по цепочке дополняются только конечными вершинами.
            chain = pair.get("free_chain", {})
            vertices = {k for k in expected if k.startswith("vertex_")}
            peaks = chain.get("thresholds", {}).get("resolution", {})
            _require(chain.get("status") == "compared" and residuals <= expected
                     and last.keys() == expected-residuals and peaks.keys() == expected-vertices,
                     "BDD refinement free chain coverage")
            resolution = peaks | {k: last[k] for k in vertices}
        _require(resolution and bound["bounds"].keys() == resolution.keys() == expected,
                 "BDD refinement coverage")
        for name, m in resolution.items():
            value = bound["bounds"][name]
            _require(set(value) == {"unit", "absolute"} and value["unit"] == m["unit"]
                     and (m["unit"], m["limit"]) == _CRITERIA[name], "BDD refinement units")
            error = _number(value["absolute"], True)
            # Восстанавливаем интервал опоры независимо от признаков measured/within.
            ref = metrics[name]
            lo = max(0., math.nextafter(ref["value"]-ref["replay_guard"], -math.inf))
            hi = math.nextafter(ref["value"]+ref["replay_guard"], math.inf)
            a, b = m["criterion_intervals"]
            _require(tuple(a) == (lo, hi) and 0 <= _number(b[0], True) <= _number(b[1], True)
                     and len(b) == 2, "BDD refinement intervals")
            observed = max(0., math.nextafter(max(lo-b[1], b[0]-hi), -math.inf))
            if error < observed:
                unresolved.append(dict(summary_sha256=key, criterion=name))
            by_axis = totals.setdefault(name, {})
            by_axis[axis] = max(error, by_axis.get(axis, 0.))
    for name, budgets in totals.items():
        ref = metrics[name]
        margin = max(0., abs(ref["value"]-ref["limit"])-ref["replay_guard"])
        if math.fsum(budgets.values()) >= margin:
            unresolved.append(dict(criterion=name, sum_absolute_errors=math.fsum(budgets.values()), margin=margin))
    missing = sorted(set(_REFINEMENTS)-axes)
    return dict(status="unresolved" if unresolved or missing else "conditional",
                missing_axes=missing, unresolved=unresolved)


def _additional(data, summary, checks, item, metrics):
    identity = {"schema", "summary_sha256", "input_sha256", "measure", "state_sha256"}
    blocks = {"external_poles", "tail_mass_and_occupation", "quadratures", "refinement_error_bounds"}
    _require(identity < data.keys() <= identity | blocks and summary and summary["steps"]
             and _digest(data["input_sha256"]) == item["input_sha256"]
             and all(data[k] == summary[k] for k in ("summary_sha256", "measure", "state_sha256")),
             "BDD evidence state, measure or keys")
    tails = ("external_poles", "tail_mass_and_occupation")
    for key in tails:
        if key in data:
            checks[key] = _bounds(data[key], summary["rings"])
    if "quadratures" in data:
        _quadratures(data["quadratures"], summary, checks)
    if "refinement_error_bounds" in data:
        checks["refinement_error_bounds"] = _refinements(data["refinement_error_bounds"], item, metrics)
    if all(k in data for k in tails) and summary["steps"]:
        extra = np.sum([data[k]["mass_relative"] for k in tails], axis=0)
        charge = math.fsum(checks[k]["total_occupation_N0"] for k in tails)
        worst = float(np.max(extra+summary["defect_by_step_ring"][-1]))
        checks["tail_mass_and_occupation"].update(
            including_poles_N0=charge, charge_margin_N0=summary["charge_margin_N0"],
            within_charge_margin=charge < summary["charge_margin_N0"],
            sampled_plus_bounds_relative=worst, mass_limit_relative=LIMITS["spectral_defect"],
            within_mass_limit=worst <= LIMITS["spectral_defect"])


def audit_attempts(attempts, assessments, summaries, evidence):
    """Привязываем только явно переданные данные. Внешние границы имеют условную силу."""
    used, linked = set(), set()
    for item in attempts:
        key = item["primary_sha256"]
        checks = {name: dict(status="missing") for name in MISSING_BY_CONTRACT}
        history, replayed, metrics = {}, {}, {}
        if key in assessments:
            report = assessments[key][0]
            metrics = report["physical_decision"].get("metrics", {})
            replayed = _read_chains(report)
            verify_free_pair(report, summaries)
        for role in ("primary", "restart"):
            digest = item[role+"_sha256"]
            if digest in summaries:
                history[role] = _summary(summaries[digest], item, role)
                used.add(digest)
        if len(history) == 2 and all(r["steps"] for r in history.values()):
            a, b = summaries[key], summaries[item["restart_sha256"]]
            _repeated(a, b["matsubara"]["continuation"], a["configuration"], a["passport"]["E0_eV"])
        if "primary" in replayed:
            main = replayed["primary"]
            first = main.get("first_failure")
            if (first and first["criterion"] in item["confirmed"] and not item["restart_conflicts"]
                    and not item["first_peak"]["criterion"].startswith(("anchor_", "zero_"))):
                item["first_violation"] = first
            status = "replayed" if len(main["steps"]) == main["target"] else "incomplete"
            checks["field_intermediate_matrices"] = dict(status=status, steps=main["steps"])
            checks["spectral_matrix_per_ring"] = dict(status="node_only", **main["spectral"])
        elif history.get("primary", {}).get("steps"):
            checks["spectral_matrix_per_ring"] = dict(status="summary_only")
        if key in evidence:
            _additional(evidence[key], history.get("primary"), checks, item, metrics)
            linked.add(key)
        item["evidence"] = dict(checks=checks, summaries=history, matrix_replay=replayed)
        uncertainty = item["uncertainty"]
        missing = {name for name, check in checks.items() if check["status"] != "replayed"}
        uncertainty["missing"] = sorted(set(uncertainty["missing"]) | missing)
    _require(used == summaries.keys() and linked == evidence.keys(), "BDD unlinked evidence or summary")
