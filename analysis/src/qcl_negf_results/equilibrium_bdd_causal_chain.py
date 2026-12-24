"""Связь дополнительного теплового блока, повтора и пяти свободных шагов."""

from __future__ import annotations

from .equilibrium import _require
from .equilibrium_bdd_area import area_nodes
from .equilibrium_bdd_blocks import verify_transfer
from .equilibrium_bdd_causal_mass import verify_mass_step
from .equilibrium_bdd_causal_zero import _controls, _failure, _options
from .equilibrium_bdd_charge import _document
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_replay import _gap, _MATRIX


def _link(prior, digest, step):
    _require(step["previous_sha256"] == digest, "BDD chain predecessor")
    _require(identical(step.get("radial"), prior.get("radial")), "BDD chain radial measure")
    for key in ("restart_sha256", "input_sha256", "source_identity", "versions", "toolchain",
                "configuration", "rule", "nodes", "mode_endian", "discrete_residual_limit"):
        _require(identical(step[key], prior[key]), "BDD chain "+key)
    _require(step["process"] == "completed" and step["physical_validation"] == "pending",
             "BDD chain status")


def _free(prior, step, mu):
    _require(identical(step["causal"], _controls(_options("free", 48, 0)))
             and identical(step["metrics"]["roots"], 0) and "preparation" not in step
             and identical(step["used_mu"], mu) and identical(step["fresh_mu"], mu), "BDD chain free step")
    for key in ("U", "n", "p"):
        _require(identical(step["mode_files"]["bdd_used_"+key], prior["mode_files"]["bdd_fresh_"+key]),
                 "BDD chain used "+key)
    verify_transfer(step, area_nodes(step), plan=False)


def _report(row, digest, report):
    _require(report["kind"] == "bdd_causal_step" and report["diagnostic_only"] is True
             and report["physical_validation"] == "pending" and report["summary_sha256"] == digest
             and report["source_sha256"] == row["restart_sha256"]
             and identical(report["used_mu_E0"], row["used_mu"])
             and identical(report["controls"], row["causal"]) and identical(report["rule"], row["rule"])
             and identical(report.get("transfer"), row.get("transfer"))
             and identical(report.get("radial"), row.get("radial"))
             and identical(report.get("preparation"), row.get("preparation")), "BDD chain report")
    metrics = report["result"]["metrics"]
    _require(metrics.keys() == row["metrics"].keys()-{"roots"}, "BDD chain metrics")
    for key, value in metrics.items():
        _gap(row["metrics"][key], value, "chain "+key, _MATRIX)
    return metrics


def _read(zero, origin, prepared, replay, steps):
    _require(len(steps) == 5, "BDD chain length")
    plan, plan_sha = _document(zero, "check.toml")
    index, index_sha = _document(zero, "summary.toml")
    prior, digest = _document(zero/"fine", "summary.toml")
    _require(origin["kind"] == "bdd_causal_zero" and origin["diagnostic_only"] is True
             and origin["replayed"] is True and origin["failure_agrees"] is True
             and origin["first_failure"] == origin["independent_first_failure"] == index["first_failure"]
             and origin["physical_validation"] == index["physical_validation"] == "pending"
             and index["process"] == "completed" and index["replayed"] is True
             and origin["summary_sha256"] == index_sha and origin["plan_sha256"] == plan_sha
             and origin["summaries"] == index["summaries"] and digest == index["summaries"]["fine"]
             and prior["restart_sha256"] == index["summaries"]["seed"]
             and prior["input_sha256"] == plan["input_sha256"] == origin["input_sha256"]
             and identical(prior["versions"], plan["versions"]) and plan["versions"]["tree_verified"] is True
             and identical(prior["versions"], origin["versions"])
             and identical(prior["causal"], _controls(_options("fine", 48, 0))), "BDD chain origin")
    folder, report = prepared
    warm, warm_sha = _document(folder, "summary.toml")
    _link(prior, digest, warm)
    _require(identical(warm["causal"], _controls(_options("prepared", 48, 0)))
             and warm["metrics"]["roots"] > 0 and len(warm["preparation"]["log"]) == 6
             and identical(warm["preparation"]["initial_mu"], prior["fresh_mu"])
             and identical(warm["used_mu"], warm["fresh_mu"]), "BDD chain thermal block")
    for j, entry in enumerate(warm["preparation"]["log"], 1):
        _require(identical(entry["j"], j) and identical(entry["c"], [1.])
                 and entry["accepted"] is False and entry["extra"] is False, "BDD chain mixing")
    _report(warm, warm_sha, report)
    prior, digest = warm, warm_sha
    rows = []
    for j, (folder, report, mass_sha) in enumerate(steps, 1):
        row, signature = _document(folder, "summary.toml")
        _link(prior, digest, row)
        _free(prior, row, warm["fresh_mu"])
        metrics = _report(row, signature, report)
        failure = _failure(row["metrics"], row["transfer"])
        independent = _failure(metrics, report["transfer"])
        _require(failure == independent and (j == len(steps) or failure == "pending"),
                 "BDD chain first failure")
        mass = verify_mass_step(folder, plan, step_sha256=signature, mass_sha256=mass_sha)
        if j == 1:
            repeat, repeat_sha = _document(replay, "summary.toml")
            _link(prior, digest, repeat)
            _free(prior, repeat, warm["fresh_mu"])
            for key in ("causal_sha256", "metrics", "currents", "transfer", "mode_files"):
                _require(identical(repeat[key], row[key]), "BDD chain replay "+key)
            other = verify_mass_step(replay, plan, step_sha256=repeat_sha, mass_sha256=mass_sha)
            _require(identical(other, mass), "BDD chain replay mass")
        rows.append(dict(step=j, summary_sha256=signature, mass_sha256=mass_sha, mass=mass,
                         independent_metrics=metrics, failure=failure, stationary=row["discrete_stationary"]))
        prior, digest = row, signature
    return dict(kind="bdd_causal_chain", diagnostic_only=True, physical_validation="pending",
                origin_sha256=index_sha, prepared_sha256=warm_sha, replay_sha256=repeat_sha,
                steps=rows, free_steps=len(rows), initial_failure=index["first_failure"])


def audit_causal_chain(zero, origin, prepared, replay, steps):
    """Связать готовые отчёты Analysis. Повтор первого шага в пятёрку не входит.

    Передаются каталог нуля и результат verify_causal_zero, пара (каталог,
    отчёт verify_causal_step) для подготовки, каталог повтора и пять троек
    (каталог, отчёт verify_causal_step, внешний SHA-256 сводки массы).
    Нужны сводки и семь матриц массы каждого шага. Полные исходные массивы
    повторно не читаются. Доверенными входами служат уже полученные отчёты.
    """
    try:
        return _read(zero, origin, prepared, replay, steps)
    except (KeyError, IndexError, TypeError, AttributeError, ArithmeticError) as exc:
        raise ValueError(f"invalid BDD causal chain {exc}") from exc
