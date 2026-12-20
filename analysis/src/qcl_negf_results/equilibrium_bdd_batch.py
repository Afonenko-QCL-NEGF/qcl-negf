"""Сводка измерений БДД. Архивные свидетельства не заменяют чтение матриц."""
from __future__ import annotations

from collections import Counter
import hashlib
import json
from pathlib import Path
import tomllib

from .equilibrium import _measure, _require
from .equilibrium_bdd_acceptance import discrete_verdict
from .equilibrium_bdd_assess import assess_bdd
from .equilibrium_bdd_bounds import arithmetic_audit, zero_array_bounds
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_decision import MISSING_BY_CONTRACT, _REFINEMENTS, classify_metrics, zero_charge_metrics
from .equilibrium_bdd_evidence import audit_attempts, validate_metrics
from .equilibrium_bdd_field import _reference
from .equilibrium_bdd_free_zero import verify_free_zero, verify_repeated_zero
from .equilibrium_bdd_record import _digest
from .equilibrium_contour import _grid
from .resolution import read_observations


def review_zero_pair(primary, replay):
    """Повторить интегрирование сохранённых профилей. Матрицы и опора здесь не проверяются."""
    data = [path.read_bytes() for path in (primary, replay)]
    hashes = [hashlib.sha256(raw).hexdigest() for raw in data]
    source, target = (tomllib.loads(raw.decode("utf-8")) for raw in data)
    pair = _zero_pair(source, target, hashes[0])
    if pair is None:
        return None
    measured, _ = pair
    first = measured["checked_integrals"][0]
    return dict(summaries=hashes, rows=len(measured["checked_integrals"]), initial=first,
                difference_N0=abs(first["number"]-first["direct_number"]),
                thermal_window=measured["thermal_window"],
                first_charge_failure=measured["first_charge_failure"], diagnostic_only=True)


def _zero_pair(source, target, primary_sha256):
    _require(target["restart_sha256"] == primary_sha256, "BDD zero restart source")
    cfg = source["configuration"]
    _require(cfg == target["configuration"] and source["passport"] == target["passport"]
             and source["input_sha256"] == target["input_sha256"], "BDD zero pair input")
    for key in ("bdd_layout", "bdd_applied", "identities"):
        _require(identical(source.get(key), target.get(key)), "BDD zero pair "+key)
    fields = [t["matsubara"]["continuation"] for t in (source, target)]
    available = ["free_zero" in f.get("bridge", {}) for f in fields]
    if not any(available):
        return None
    _require(all(available) and not fields[0]["resume"] and fields[1]["resume"], "BDD zero pair roles")
    # Граница тепловой суммы зависит от самой сетки. Сравнения строк
    # недостаточно, если одновременно заменены параметры обоих контуров.
    measure = _measure(cfg, source["passport"])
    for t, f in zip((source, target), fields, strict=True):
        _, stride, mu, _ = _grid(t, measure)
        _reference(t, f, stride*cfg["field_stride"], mu, len(measure[1]))
    _require(source["source_identity"] == target["source_identity"] and
             fields[0]["rule"] == fields[1]["rule"] and fields[0]["mu"] == fields[1]["mu"] and
             source["matsubara"]["kT"] == target["matsubara"]["kT"], "BDD zero pair reference")
    replay = verify_free_zero(target, cfg)
    primary, check = verify_repeated_zero(source, fields[1], cfg)
    _require(replay["integral_agrees"] and check["repeated_zero_agrees"], "BDD zero pair disagrees")
    return primary, replay


def _zero_history(item, summaries, assessments):
    """Уточнить время отказа без переноса вердикта из одних только профилей."""
    key, restart = item["primary_sha256"], item["restart_sha256"]
    if key not in summaries or restart not in summaries:
        return
    pair = _zero_pair(summaries[key], summaries[restart], key)
    if pair is None:
        return
    primary, replay = pair
    item["arithmetic_zero"] = {role: zero_array_bounds(summaries[digest])
                               for role, digest in (("primary", key), ("restart", restart))}
    rows = primary["checked_integrals"]
    item["zero_history"] = dict(rows=len(rows), first_charge_failure=primary["first_charge_failure"])
    peaks, first = zero_charge_metrics(rows)
    if key in assessments:
        metrics = assessments[key][0]["physical_decision"].get("metrics", {})
        saved = {k: v for k, v in metrics.items() if k.startswith("zero_")}
        if not saved:
            return
        _require(identical(peaks, saved), "BDD zero metrics disagree")
        # Нельзя заменять более раннюю причину на самой опоре.
        if not first or first["criterion"] not in item["confirmed"] or item["restart_conflicts"]:
            return
        if item["first_peak"]["criterion"].startswith("anchor_"):
            return
    elif (item.get("first_violation") or {}).get("criterion") != "zero_charge":
        return
    _, second = zero_charge_metrics(replay["checked_integrals"])
    if first and second and all(first[k] == second[k] for k in ("step", "criterion")):
        item["first_violation"] = first


def _cases(path, batch):
    def resolve(name):
        _require(isinstance(name, str) and name.strip(), "BDD batch path")
        return path.parent / name

    _require(set(batch) == {"schema", "cases"} and isinstance(batch["cases"], list)
             and batch["cases"], "BDD batch cases")
    for case in batch["cases"]:
        _require(not case.keys() - {"card", "original", "restart", "controls", "free", "restart_free"},
                 "BDD batch keys")
        controls = case.get("controls", [])
        _require(isinstance(controls, list) and all(isinstance(c, list) and len(c) == 2 for c in controls),
                 "BDD batch controls")
        yield assess_bdd(resolve(case["card"]), resolve(case["original"]),
                         restart=resolve(case["restart"]) if "restart" in case else None,
                         free=resolve(case["free"]) if "free" in case else None,
                         restart_free=resolve(case["restart_free"]) if "restart_free" in case else None,
                         controls=[(resolve(card), resolve(root)) for card, root in controls])


def _steps(data):
    if not data or "free_target" not in data:  # Ранние assess-bdd без счётчиков.
        return None
    target, numerical, balanced = (data[k] for k in ("free_target", "numerical_free_count", "free_count"))
    _require(all(type(v) is int for v in (target, numerical, balanced))
             and 0 <= balanced <= numerical <= target and target > 0, "BDD free step counts")
    return dict(target=target, numerical=numerical, balanced=balanced,
                first_imbalance=data.get("first_imbalance"))


def _receipt(row, metadata):
    status = row["status"]
    _require(status in ("verified", "receipt_only", "unanchored", "metadata_only", "incomplete", "invalid"),
             "BDD pass1 status")
    job = row["scheduler"]
    if status == "verified":
        checks = row["checks"]
        _require(metadata is False and not row["errors"] and job["exit_confirmed"] is True
                 and job["exit_code"] == 0 and job["exit_by_signal"] is False
                 and checks["sha_scope"] == "full" and checks["receipt_in_job_out"] is True
                 and checks["history_exit"] is True, "BDD partial receipt")
        for key in ("inputs", "outputs", "additional_inputs"):
            if key == "additional_inputs" and key not in checks:
                continue
            _require(checks[key]["sha_verified"] > 0 and checks[key]["skipped_sha"] == 0,
                     "BDD partial checksums")
        _digest(row["receipt_sha256"])
    cluster = int(job["id"].split(".")[0]) if job.get("id") else None
    item = dict(attempt=row["attempt"], cluster=cluster, files=status, process=job.get("state"),
                errors=row["errors"], warnings=row["warnings"], primary_sha256=None, restart_sha256=None,
                receipt_sha256=row.get("receipt_sha256"), steps=dict(primary=None, restart=None))
    if status in ("invalid", "incomplete"):
        return item
    primary, restart = row.get("primary", {}), row.get("replay", {})
    link = row["comparison"]["link"]
    _require(primary or restart, "BDD pass1 no readings")
    if primary:
        item["primary_sha256"] = _digest(primary["summary_sha256"])
        _require(primary["restart_sha256"] is None, "BDD pass1 primary")
    if restart:
        item["restart_sha256"] = _digest(restart["summary_sha256"])
    if primary and restart:
        _require(link == "verified" and restart["restart_sha256"] == item["primary_sha256"]
                 and _digest(primary["checkpoint_sha256"]) == restart["checkpoint_sha256"]
                 and item["primary_sha256"] != item["restart_sha256"], "BDD pass1 restart link")
        _require(primary["free_target"] == restart["free_target"], "BDD different restart target")
    else:
        _require(link == ("no_checkpoint" if primary else "external_primary"), "BDD pass1 missing link")
    info = row["input"]
    item.update(input_sha256=_digest(info["card_sha256"]), runner_tree=info["runner_tree"],
                core_tree=info["core_tree"], core_revision=info["core_revision"], stride=info["stride"],
                steps=dict(primary=_steps(primary), restart=_steps(restart)), link=link,
                solver_status=primary.get("solver_status"), restart_status=restart.get("solver_status"),
                solver_failures=primary.get("solver_screen", {}).get("failed", []),
                current_A_cm2=primary.get("current_A_cm2"), restart_delta_A_cm2=row["comparison"].get(
                    "max_current_delta_A_cm2"))
    if primary.get("zero", {}).get("charge_passed") is False:
        item["first_violation"] = dict(source="pass1", criterion="zero_charge", step=None)
    elif primary.get("first_imbalance"):
        item["first_violation"] = dict(source="pass1", criterion="balance", **primary["first_imbalance"])
    return item


def _decision(report):
    decision = report["physical_decision"]
    _require(report["diagnostic_only"] is True and report["physical_validation"] == "pending"
             and decision["scope"] == "submitted_discretization", "BDD diagnostic scope")
    # Сравнение без привязанного чтения может сообщать только unknown.
    metrics = decision.get("metrics", {})
    validate_metrics(metrics)
    confirmed, near = classify_metrics(metrics)
    _require(decision["verdict"] == discrete_verdict(confirmed)
             and confirmed == decision.get("confirmed", []) and near == decision.get("near_limit", []),
             "BDD diagnostic verdict")
    first = None
    if confirmed:
        # В архиве сохранён худший шаг каждой метрики. Берём самый ранний из них.
        key = min(confirmed, key=lambda k: (not k.startswith(("anchor_", "zero_")), metrics[k]["step"], k))
        first = dict(metrics[key], criterion=key, source="physical_decision.metrics")
    required = decision.get("required_refinements")
    observed = decision.get("observed_refinements", [])
    missing = decision.get("missing_refinements", required)
    if required is not None:
        _require(required == list(_REFINEMENTS) and set(observed) <= set(required)
                 and set(required) - set(observed) == set(missing),
                 "BDD missing refinements")
    consistency = decision.get("refinement_consistency")
    uncertainty = dict(missing=decision["missing"], near_limit=decision.get("near_limit"),
                       missing_refinements=missing, refinement_consistency=consistency,
                       continuum_error_bounds=(consistency or {}).get("continuum_error_bounds"),
                       mass=decision.get("mass"))
    return dict(physical=decision["verdict"], confirmed=confirmed, first_violation=first, first_peak=first,
                restart_conflicts=decision.get("restart_conflicts", []),
                observed_refinements=observed, uncertainty=uncertainty)


def _comparison(report):
    result = _decision(report)
    pairs = report["pairs"] if report["kind"] == "controls" else [report]
    base = _digest(pairs[0]["summaries"][0])
    trials = []
    for pair in pairs:
        primary, trial = pair["summaries"]
        _require(primary == base, "BDD different control references")
        trials.append(dict(summary_sha256=_digest(trial), kind=pair["kind"], axes=pair["axes"],
                           reasons=pair["reasons"], statuses=pair["statuses"]))
    if "controls" not in report["physical_decision"]:
        _require("bound_reading" in result["uncertainty"]["missing"], "BDD unbound comparison")
        return dict(result, primary_sha256=base, trials=trials)
    for trial, check in zip(trials, report["physical_decision"]["controls"], strict=True):
        _require(trial["summary_sha256"] == check["summary_sha256"] and trial["kind"] == check["kind"],
                 "BDD inconsistent control")
        trial.update(measured=check["measured"], verdict=check.get("verdict"))
    return dict(result, primary_sha256=base, trials=trials)


def _attach(item, report, source):
    original, *others = report["readings"]
    decision = _decision(report)
    _require(original["role"] == "original" and original["verdict"] == decision["physical"],
             "BDD original reading")
    restart = others.pop(0) if others and others[0]["role"] == "restart" else None
    _require(all(row["role"] == "control" for row in others), "BDD reading roles")
    comparison = report["comparison"]
    trials = []
    if comparison is not None:
        _require(comparison["physical_decision"] == report["physical_decision"], "BDD changed decision")
        comparison = _comparison(comparison)
        _require(comparison["primary_sha256"] == original["summary_sha256"], "BDD different primary")
        trials = comparison["trials"]
    rows = [r for r in report["readings"] if "pair_index" in r]
    for index, (row, trial) in enumerate(zip(rows, trials, strict=True)):
        _require(row["pair_index"] == index and row["summary_sha256"] == trial["summary_sha256"]
                 and trial["statuses"] == [original["status"], row["status"]], "BDD changed pair")
    item.setdefault("attempt", original["results"])
    item.setdefault("files", "not_reported")
    item.setdefault("cluster", None)
    item.setdefault("steps", dict(primary=None, restart=None))
    item.setdefault("restart_sha256", None)
    for role, row, status in (("primary", original, "solver_status"), ("restart", restart, "restart_status")):
        if row is None:
            continue
        key = role + "_sha256"
        digest = row["summary_sha256"]
        if digest is not None:
            _require(item.get(key) in (None, _digest(digest)), "BDD different "+role)
            item[key] = digest
        _require(item.setdefault("input_sha256", row["input_sha256"]) == row["input_sha256"]
                 and item.setdefault(status, row["status"]) == row["status"], "BDD card or solver mismatch")
        if steps := _steps(row):
            _require(item["steps"][role] in (None, steps), "BDD different step counts")
            item["steps"][role] = steps
    if any("face_trace" in step for r in report["readings"] for step in r.get("free_chain", {}).get("rows", ())):
        _require("arithmetic" in report, "BDD missing arithmetic audit")
    if "arithmetic" in report:
        item["arithmetic"] = arithmetic_audit(report)
        _require(identical(item["arithmetic"], report["arithmetic"]), "BDD altered arithmetic audit")
    item.update(decision, assessment=source, controls=trials,
                unavailable=[r["results"] for r in report["readings"] if "unavailable" in r])


def _sensitivity(data, by_hash):
    _require(data["physical_acceptance"] == "not_assessed" and data["absolute_error_bound"] is None,
             "BDD diagnostic sensitivity scope")
    records, linked = {}, {}
    for entry in data["records"]:
        key, digest = entry["id"], _digest(entry["primary"])
        _require(key not in records, "BDD duplicate sensitivity id")
        records[key] = entry
        if digest not in by_hash or by_hash[digest]["files"] != "verified":
            continue
        item = by_hash[digest]
        _require(item["receipt_sha256"] == entry["receipt"]
                 and item["cluster"] == entry["cluster"] and item["runner_tree"] == entry["reader_tree"]
                 and item["core_tree"] == entry["source_tree"] and item["stride"] == entry["stride"]
                 and item["current_A_cm2"]["left"] == entry["J"] and "id" not in item,
                 "BDD inconsistent sensitivity record")
        item["id"] = key
        linked[key] = item
    for pair in data["pairs"]:
        a, b = records[pair["reference"]], records[pair["trial"]]
        _require(pair["dJ"] == b["J"] - a["J"], "BDD sensitivity current mismatch")
    fields = {}
    for gate in data["prospective"]:
        field, ref = gate["field"], gate["reference"]
        seen, missing = set(gate["ids"]), set(gate["missing"])
        _require(field not in fields and seen <= records.keys() and not missing & records.keys()
                 and ref in seen | missing, "BDD sensitivity coverage")
        item = linked.get(ref, {})
        fields[field] = dict(reference=ref, linked=ref in linked, physical=item.get("physical", "unknown"),
                             sensitivity=gate["verdict"], missing=gate["missing"], unlinked=sorted(seen-linked.keys()))
    _require(fields, "BDD empty sensitivity plan")
    return fields, dict(data, unlinked=sorted(records.keys() - linked.keys()))


def review_bdd(paths, *, allow_matrices=True):
    """Объединить отчёты по SHA первичной сводки. Только явные cases запускают чтение матриц."""
    rows, assessments, comparisons = {}, {}, []
    summaries, evidence = {}, {}
    sensitivity = None
    for path in map(Path, paths):
        try:
            if path.suffix == ".toml":
                raw = path.read_bytes()
                digest = hashlib.sha256(raw).hexdigest()
                _require(digest not in summaries, "BDD duplicate summary")
                summaries[digest] = tomllib.loads(raw.decode())
                continue
            data = read_observations(path)
            json.dumps(data, allow_nan=False)
            schema = data.get("schema")
            if schema == "qcl-bdd-evidence/v1":
                key = _digest(data["summary_sha256"])
                _require(key not in evidence, "BDD duplicate evidence")
                evidence[key] = data
            elif schema == "qcl-weekend-pass1/v1":
                _require(data["physical_assessment"] == "not_performed"
                         and data["attempts"] == len(data["results"])
                         and data["statuses"] == Counter(r["status"] for r in data["results"]), "BDD pass1 totals")
                for row in data["results"]:
                    item = _receipt(row, data["metadata_only"])
                    _require(rows.setdefault(item["attempt"], item) == item, "BDD conflicting attempt")
            elif schema == "v843-weekend-comparisons/v1":
                _require(sensitivity is None, "BDD expected one sensitivity plan")
                sensitivity = data
            elif schema == "qcl-bdd-batch/v1" or data.get("kind") == "bdd_assessment":
                direct = schema == "qcl-bdd-batch/v1"
                if direct and not allow_matrices:
                    raise ValueError("Для пакета матриц нужен review --read-matrices")
                for report in _cases(path, data) if direct else [data]:
                    original = report["readings"][0]
                    key = original["summary_sha256"] or ("unbound", original["results"])
                    _require(key not in assessments, "BDD duplicate assessment")
                    assessments[key] = (report, "matrices" if direct else "archive")
            elif "physical_decision" in data and ("pairs" in data or "summaries" in data):
                comparisons.append(_comparison(data))
            else:
                raise ValueError("unknown BDD evidence format")
        except (ValueError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError) as error:
            raise ValueError(f"{path}: {error}") from error
    attempts = list(rows.values())
    by_hash = {}
    try:
        for item in attempts:
            if key := item["primary_sha256"]:
                _require(key not in by_hash, "BDD duplicate primary")
                by_hash[key] = item
        for key, (report, source) in assessments.items():
            if key not in by_hash:
                item = dict(primary_sha256=report["readings"][0]["summary_sha256"])
                attempts.append(item)
                by_hash[key] = item
            _attach(by_hash[key], report, source)
        fields, result = _sensitivity(sensitivity, by_hash) if sensitivity else ({}, None)
        for item in attempts:
            item.setdefault("uncertainty", dict(missing=["independent_read"], continuum_error_bounds=None))
        audit_attempts(attempts, assessments, summaries, evidence)
        for item in attempts:
            _zero_history(item, summaries, assessments)
    except (KeyError, TypeError, IndexError, AttributeError, ArithmeticError) as error:
        raise ValueError(f"invalid BDD evidence: {error}") from error
    _require(attempts or comparisons or fields, "no BDD evidence")
    counts = dict(attempts=len(attempts), assessed=len(assessments), verified_files=0, numerical_pairs=0,
                  balanced_pairs=0, rejected=0, unknown=0, restart_conflicts=0,
                  missing_references=sum(not f["linked"] for f in fields.values()) if fields else None,
                  incomplete_controls=sum(bool(f["missing"] or f["unlinked"]) for f in fields.values())
                  if fields else None)
    for item in attempts:
        item.setdefault("physical", "unknown")
        item.setdefault("first_violation", None)
        item.setdefault("first_peak", None)
        counts[item["physical"]] += 1
        counts["verified_files"] += item["files"] == "verified"
        counts["restart_conflicts"] += bool(item.get("restart_conflicts"))
        if item["files"] in ("verified", "not_reported"):
            for key in ("numerical", "balanced"):
                counts[key+"_pairs"] += all(s is not None and s[key] == s["target"] for s in item["steps"].values())
    missing = [k for k in MISSING_BY_CONTRACT if not attempts or any(
        a["evidence"]["checks"][k]["status"] != "replayed" for a in attempts)]
    # Архивные числа позволяют пересмотреть отказ, но не выдать свидетельство пересчёта.
    acceptance = dict(supported=False, scope="submitted_discretization", missing_by_contract=missing,
                      mean_current_grid_error="not_assessed")
    return dict(schema="qcl-bdd-review/v1", diagnostic_only=True, physical_validation="pending",
                acceptance=acceptance, accepted=sum(a["physical"] == "accepted" for a in attempts),
                total=len(fields) or None, fields=fields, counts=counts, attempts=attempts,
                sensitivity=result, comparisons=comparisons)
