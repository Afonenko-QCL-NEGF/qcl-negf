"""Проверка общей конфигурации новых серий V843. Без решения и доступа к пулу."""

import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CARD = ROOT / "examples/v843-spectrum/iv50-default.toml"


def _output(*args):
    try:
        return subprocess.run(
            args, cwd=ROOT, text=True, capture_output=True, check=True, timeout=60
        ).stdout.strip()
    except subprocess.CalledProcessError as exc:
        raise ValueError(f"IV50: {exc.stderr.strip()}") from exc
    except subprocess.TimeoutExpired as exc:
        raise ValueError("IV50: время проверки истекло") from exc


def _main(path, *paths):
    cmd = ["git", "--no-lazy-fetch", "--no-optional-locks", "-C", str(path)]
    if (
        not (path / ".git").exists()
        or _output(*cmd, "branch", "--show-current") != "main"
    ):
        raise ValueError(f"IV50: нужна локальная main в {path}")
    if _output(*cmd, "status", "--porcelain", "--", *paths):
        raise ValueError(f"IV50: незакреплённые изменения входов или кода в {path}")
    return _output(*cmd, "rev-parse", "HEAD")


def environment():
    """Обе локальные main. Запись старой ревизии в Git не подтверждает её актуальность."""
    core = Path(
        os.environ.get("QCL_SOLVER_PATH", ROOT / ".build/next/QCLNEGF.jl")
    ).resolve()
    app = _main(
        ROOT,
        "runner",
        "examples/v843-spectrum",
        "lab/next",
        "analysis/src",
        "analysis/pyproject.toml",
        "analysis/uv.lock",
    )
    revision = _main(core)
    gates = json.loads(
        _output(
            sys.executable,
            "-B",
            "research/qcl.py",
            "gates",
            "--core",
            str(core),
            "--json",
        )
    )
    if not gates["tree_verified"] or gates["pin"]["revision"] != revision:
        raise ValueError(
            "IV50: закрепление Pkg отстаёт от main Solver или дерево не проверено"
        )
    return {
        "profile": "v843-iv50",
        "scope": "diagnostic",
        "application": app,
        "core": revision,
        "core_tree": gates["pin"]["tree"],
        "analysis_tree": _output("git", "rev-parse", f"{app}:analysis"),
    }


def validate_variant(variant, evidence):
    if evidence is not True:
        raise ValueError("IV50: необходима запись свободных шагов evidence=true")
    changes = variant.get("set", {})
    if not isinstance(changes, dict) or set(changes) - {"field_stride", "seed_meV"}:
        raise ValueError(
            "IV50: изменение метода или модели требует отдельной контрольной карточки"
        )
    if "field_stride" in changes and (
        type(changes["field_stride"]) is not int or not changes["field_stride"]
    ):
        raise ValueError("IV50: field_stride должен быть ненулевым целым числом")
    if "seed_meV" in changes and changes["seed_meV"] not in (0.25, 0.5):
        raise ValueError("IV50: ожидается начальная ширина 0,5 или 0,25 мэВ")


def verify_plan(source, route, config):
    """Сверить исполнителя и передать фактическую карточку независимому читателю."""
    source = source.resolve()
    plan = source / "check.toml"
    record = tomllib.loads(plan.read_text())
    version = record["versions"]
    if (
        version["runner"]["commit"] != route["application"]
        or version["core_revision"] != route["core"]
        or version["core_git_tree_sha1"] != route["core_tree"]
        or version["tree_verified"] is not True
        or record["configuration"] != config
        or record["free_evidence"] is not True
    ):
        raise ValueError("IV50: план Runner расходится с выбранной связкой и входом")
    python = ROOT / "analysis/.venv/bin/python"
    result = json.loads(
        _output(
            python if python.is_file() else sys.executable,
            "-I",
            "-B",
            "-c",
            "import sys, json; from pathlib import Path; sys.path.insert(0,sys.argv[1]); "
            "from qcl_negf_results.equilibrium_bdd_layout import verify_bdd_plan; "
            "print(json.dumps(verify_bdd_plan(Path(sys.argv[2]),Path(sys.argv[3]))))",
            ROOT / "analysis/src",
            source / "inputs/v843/case.toml",
            plan,
        )
    )
    if (
        result["kind"] != "bdd_plan"
        or result["physical_validation"] != "pending"
        or result["bdd_layout"]["identities"] != record["identities"]
    ):
        raise ValueError("IV50: нет независимой проверки плана")
    return result["bdd_layout"]["identities"]


def require_current(jobs):
    """Чтение архива всегда доступно. До упаковки сверить ещё раз."""
    if any("iv50" in job for job in jobs):
        current = environment()
        if any(job.get("iv50") != current for job in jobs):
            raise ValueError("IV50: связка main изменилась, заново подготовьте план")
        for key in ("model", "implementation"):
            values = {job["verified_identities"][key] for job in jobs}
            if len(values) != 1:
                raise ValueError(f"IV50: планы различаются по {key}")
