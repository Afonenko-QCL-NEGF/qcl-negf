"""Одна независимая проверка БДД по каталогам. Новые состояния не рассчитываются."""
from __future__ import annotations

from pathlib import Path

from . import equilibrium
from .commits import safe_path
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


def assess_bdd(card: Path, original: Path, *, restart: Path | None = None, controls=()):
    """Здесь restart указывает на выгрузку повтора. Для verify_equilibrium это его источник."""
    requests = _requests(card, original, restart, controls)
    cache, readings, tests = {}, [], []
    for role, path, root, origin in requests:
        key = root.resolve()
        if key not in cache:
            report = equilibrium.verify_equilibrium(path, root, restart=origin)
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
    return dict(kind="bdd_assessment", diagnostic_only=True, physical_validation=base["physical_validation"],
                readings=readings, comparison=comparison,
                physical_decision=(comparison or base)["physical_decision"])
