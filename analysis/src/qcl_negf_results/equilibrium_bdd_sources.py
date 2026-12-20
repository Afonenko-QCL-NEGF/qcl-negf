"""Чтение свидетельств по исходным файлам одной расчётной задачи."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from .equilibrium import _require
from .equilibrium_bdd_acceptance import REFINEMENTS, UNAVAILABLE, discrete_verdict
from .equilibrium_bdd_adaptive import audit_bdd_zero
from .equilibrium_bdd_bound_field import preflight, read_steps
from .equilibrium_bdd_current_grid import grid_verdict
from .equilibrium_bdd_zero_arrays import digest, record


def _decision(failures, missing):
    # В этих форматах нет измерений на дополнении к узлам. Не создаём _Bound
    # для отсутствующего источника погрешности и не снимаем физический отказ.
    return dict(stage="B3-B5", verdict=discrete_verdict(failures), confirmed=sorted(set(failures)),
                missing=sorted(set(missing)), required_refinements=list(REFINEMENTS))


def _fixed(card, roots, banks, pins, plan, device, pair_path):
    from .equilibrium_bdd_assess import assess_bdd

    data, pair = preflight(card, plan, device, pair_path, pins, roots, banks)
    # Журнал Runner не подменяет повтор прямой операции Analysis.
    assessment = assess_bdd(card, roots[0], restart=roots[1], free=banks[0], restart_free=banks[1])
    segments = read_steps(assessment, roots, banks, data, pair, pins)
    failures = list(assessment["physical_decision"]["confirmed"])
    missing = [*UNAVAILABLE, "second_fresh_start", "preparation_maps"]
    for segment in segments:
        for sample in segment["zero_rounded_contributions"]:
            if sample["fixed_array_intervals_N0"]["direct_number"][0] > 1e-10:
                failures.append("zero_direct_number")
        for sample in segment["field"]:
            if sample["recorded_integrals"] is None:
                missing.append("full_basis_density")
            elif sample["recorded_integrals"]["direct_number"]["comparison"] == "outside":
                failures.append("direct_number")
            for key, name in (("bdd", "spread"), ("corrected", "vertex_spread")):
                if sample["cuts"][key]["spread_A_cm2"]["comparison"] == "outside":
                    failures.append(name)
    first = next((dict(stage="zero", step=row["step"], criterion="direct_number")
                  for row in segments[0]["zero_rounded_contributions"]
                  if row["fixed_array_intervals_N0"]["direct_number"][0] > 1e-10), None)
    last = segments[0]["field"][-1]
    return dict(source_kind="field_pair", recorded=segments, independent_reading=assessment,
                versions=pair["versions"], input_sha256=pair["input_sha256"],
                source_identity=pair["source_identity"], first_direct_number_failure=first,
                discrete=_decision(failures, missing),
                grid=grid_verdict(last["cuts"]))


def _zero(card, roots, pins, manifest, plan, device, snapshot):
    from .equilibrium_bdd_bound_zero import recorded_zero

    expected = {"schema", "workers", "summaries", "versions", "plan_sha256"}
    if snapshot is not None:
        expected.add("snapshot_sha256")
    _require(set(pins) == expected, "BDD adaptive source keys")
    report = audit_bdd_zero(roots[0], manifest, restarts=roots[1:], card=card, plan=plan,
                            device=device, snapshot=snapshot)
    _require(report["source"] == "runner_card" and len(report["segments"]) == len(roots),
             "BDD adaptive card source")
    measured, failures = recorded_zero(roots, report)
    missing = [*report["missing"], *UNAVAILABLE, "zero_to_field_transition"]
    if any(v["recorded_integrals"] is None for item in measured for v in item["roles"].values()):
        missing.append("direct_measurement_arrays")
    return dict(source_kind="adaptive_zero", recorded=measured, independent_reading=report,
                versions=report["versions"], input_sha256=report["input_sha256"],
                first_violation=report.get("first_violation"),
                discrete=_decision(failures, missing), grid=grid_verdict())


def assess_sources(card, original, restart, free, restart_free, binding, plan, device, pair, snapshot):
    """Формат описи задаёт допустимые файлы. Готовые отчёты и интервалы не читаются."""
    try:
        index, expected = binding
        index = Path(index)
        _require(all(p is not None and p.is_file() and not p.is_symlink() for p in (card, plan, device)),
                 "BDD binding needs card, plan and device")
        pins, sha = record(index, digest(expected))
        if pins["schema"] == "qcl-bdd-field-sources/v1":
            _require(pair is not None and snapshot is None and restart is not None
                     and free is not None and restart_free is not None, "BDD field binding needs full pair")
            out = _fixed(card, (original, restart), (free, restart_free), pins, plan, device, pair)
            record(pair, pins["pair_sha256"])
            for index_path, checksum in zip((free, restart_free), pins["free_sha256"], strict=True):
                record(index_path/"index.toml", checksum)
        else:
            _require(pins["schema"] == "qcl-bdd-zero-audit/v1" and pair is free is restart_free is None,
                     "BDD adaptive binding mixed with field")
            roots = (original, restart) if restart is not None else (original,)
            out = _zero(card, roots, pins, index, plan, device, snapshot)
            _require(out["independent_reading"]["manifest_sha256"] == sha, "BDD changed zero binding")
        record(index, sha)
        record(plan, pins["plan_sha256"])
        _require(record(card)[1] == out["input_sha256"], "BDD card changed during assessment")
        return dict(schema="qcl-bdd-source-assessment/v1", kind="bdd_source_assessment",
                    physical_validation="pending", diagnostic_only=True, binding_sha256=sha,
                    plan_file_sha256=pins["plan_sha256"],
                    scope="recorded_binary64_measure", **out)
    except (OSError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError, np.linalg.LinAlgError) as e:
        raise ValueError(f"invalid BDD source archive: {e}") from e
