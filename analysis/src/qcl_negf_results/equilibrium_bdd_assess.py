"""Одна независимая проверка БДД по каталогам. Новые состояния не рассчитываются."""
from __future__ import annotations

from pathlib import Path

from . import equilibrium
from .commits import safe_path
from .equilibrium_bdd_bounds import arithmetic_audit
from .equilibrium_bdd_free import free_pair
from .equilibrium_bdd_record import _hash
from .equilibrium_bdd_sensitivity import compare_verified_bdd


def _requests(card, original, restart, controls):
    requests = [("original", card, original, None)]
    if restart is not None:
        requests.append(("restart", card, restart, original))
    requests.extend(("control", other, root, None) for other, root in controls)
    # Отсутствие явно указанных файлов проверяем до дорогого чтения первого состояния.
    directories = {}
    for _, path, root, origin in requests:
        for item in (path, safe_path(root, "summary.toml")):
            if not item.is_file():
                raise ValueError(f"assess-bdd missing file: {item}")
        key = (path.resolve(), origin)
        if directories.setdefault(root.resolve(), key) != key:
            raise ValueError(f"assess-bdd conflicting card or restart role: {root}")
    return requests


def assess_bdd(card: Path, original: Path, *, restart: Path | None = None, controls=(),
               free: Path | None = None, restart_free: Path | None = None,
               binding=None, plan=None, device=None, pair=None, snapshot=None):
    """Здесь restart указывает на выгрузку повтора. Для verify_equilibrium это его источник."""
    if binding is not None:
        from .equilibrium_bdd_sources import assess_sources

        if controls:
            raise ValueError("assess-bdd --binding excludes unbound controls")
        return assess_sources(card, original, restart, free, restart_free, binding, plan, device, pair, snapshot)
    if any(v is not None for v in (plan, device, pair, snapshot)):
        raise ValueError("assess-bdd source files require --binding")
    requests = _requests(card, original, restart, controls)
    if restart_free is not None and restart is None:
        raise ValueError("assess-bdd --restart-free requires --restart")
    sources = {"original": free, "restart": restart_free}
    for folder in sources.values():
        if folder is not None and not safe_path(folder, "index.toml").is_file():
            raise ValueError(f"assess-bdd missing index.toml: {folder}")
    cache, readings, tests = {}, [], []
    for role, path, root, origin in requests:
        key = root.resolve()
        if key not in cache:
            extra = dict(free=sources[role]) if sources.get(role) is not None else {}
            try:
                report = equilibrium.verify_equilibrium(path, root, restart=origin, **extra)
            except ValueError as error:
                raise ValueError(f"assess-bdd {role}: {error}") from error
            if (report.get("kind") != "matsubara" or "continuation" not in report
                    or "physical_decision" not in report):
                raise ValueError(f"assess-bdd requires a BDD field result: {root}")
            cache[key] = (len(readings), report)
        first, report = cache[key]
        field = report["continuation"]
        if role == "original":
            if field["resume"]:
                raise ValueError("assess-bdd ORIGINAL must be the primary result")
            base = report
        record = report.get("comparison_record", {})
        row = dict(role=role, card=str(path), results=str(root), status=field["status"],
                   discrete_stationary=report["discrete_stationary"],
                   verdict=report["physical_decision"]["verdict"],
                   summary_sha256=report["summary_sha256"], input_sha256=report["input_sha256"],
                   free_target=report["free_target"], numerical_free_count=field["numerical_free_count"],
                   free_count=field["free_count"], first_imbalance=field.get("first_imbalance"))
        if "impurity_angular_order" in report.get("operator", {}):
            row["impurity_angular_order"] = report["operator"]["impurity_angular_order"]
        if "thermal_window" in field.get("free_zero", {}):
            row["thermal_window"] = field["free_zero"]["thermal_window"]
        if "spectral_cell_mass" in field.get("zero_replay", {}):
            row["spectral_cell_mass"] = field["zero_replay"]["spectral_cell_mass"]
        if "free_chain" in field:
            row.update(free_chain=field["free_chain"], free_chain_sha256=_hash(field["free_chain"]))
        if "field_input" in field:
            s = field["field_input"]
            row["field_input"] = {k: s[k] for k in ("rule", "source", "index_sha256", "origin_sha256")}
            row["field_input"]["reading_sha256"] = _hash(s)
        if first != len(readings):
            row["reused_from"] = first
        if not record or "comparison_record" not in base:
            row["unavailable"] = "comparison_record" if not record else "original_comparison_record"
            row["open_checks"] = report["open_checks"]
        elif role != "original":
            row["pair_index"] = len(tests)
            tests.append(report)
        readings.append(row)
    comparison = compare_verified_bdd([base, *tests]) if tests else None
    result = dict(kind="bdd_assessment", diagnostic_only=True, physical_validation=base["physical_validation"],
                  readings=readings, comparison=comparison,
                  physical_decision=(comparison or base)["physical_decision"])
    pair = free_pair(original, restart, free, restart_free, readings)
    if pair is not None:
        result["free_pair"] = pair
    result["arithmetic"] = arithmetic_audit(result)
    return result
