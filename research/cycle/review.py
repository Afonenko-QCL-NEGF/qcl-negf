"""Сборка компактного отчёта. Все пути данных задаёт локальная опись."""

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .evidence import compare_summaries
from .maintenance import audit
from .memory import ROOT, read


def component(module, expression, paths, *, timeout=180):
    # Изолированные импорты не требуют Julia, HTCondor, uv sync или сетевого доступа.
    if module == "analysis":
        src = ROOT / "analysis/src"
        python = ROOT / "analysis/.venv/bin/python"
    else:
        src = ROOT / "lab/next"
        python = Path(sys.executable)
    code = (
        "import sys,json; from pathlib import Path; sys.path.insert(0,sys.argv[1]); "
        "paths=list(map(Path,sys.argv[2:])); "
        + expression
        + "; print(json.dumps(result,allow_nan=False))"
    )
    run = subprocess.run(
        [
            python if python.is_file() else sys.executable,
            "-I",
            "-B",
            "-c",
            code,
            src,
            *paths,
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
        env={**os.environ, "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"},
    )
    if run.returncode:
        message = run.stderr.strip().splitlines()
        detail = message[-1][-550:] if message else f"код {run.returncode}"
        raise ValueError(f"{module}: {detail}")
    return json.loads(run.stdout)


def review(folder, spec_path, core, *, maintenance=False, full=False, matrices=False):
    spec = read(spec_path)
    if full and "pair" not in spec:
        raise ValueError("Для сверки файлов укажите pair в описи")
    minsk(spec["as_of"])
    root = folder.resolve(strict=True)

    def path(name):
        if Path(name).is_absolute():
            raise ValueError("Нужен относительный путь")
        p = (root / name).resolve(strict=True)
        if not p.is_relative_to(root):
            raise ValueError("Путь за пределами пакета")
        return p

    if not isinstance(spec["reports"], list) or not spec["reports"]:
        raise ValueError("Нет независимых отчётов")
    reports = [path(p) for p in spec["reports"]]
    result = component(
        "analysis",
        "from qcl_negf_results.equilibrium_bdd_batch import review_bdd; "
        f"result=review_bdd(paths, allow_matrices={bool(matrices)})",
        reports,
        timeout=None if matrices else 180,
    )
    summary = {
        k: result[k]
        for k in (
            "accepted",
            "total",
            "diagnostic_only",
            "acceptance",
            "counts",
            "fields",
        )
    }
    summary.update(name=spec["name"], as_of=spec["as_of"])
    sensitivity = result.get("sensitivity") or {}
    linked = {a["id"] for a in result["attempts"] if a.get("id")}
    summary["pairs"] = [
        p
        for p in sensitivity.get("pairs", [])
        if {p["trial"], p["reference"]} <= linked
    ]
    attempts = result["attempts"]
    summary["attempts"] = [
        {
            k: a.get(k)
            for k in (
                "cluster",
                "files",
                "assessment",
                "physical",
                "first_violation",
                "steps",
                "primary_sha256",
                "restart_sha256",
                "input_sha256",
                "core_revision",
                "current_A_cm2",
            )
        }
        for a in attempts
    ]
    if "pair" in spec:
        pair = path(spec["pair"])
        origin = compare_summaries(pair, core, full=full)
        matches = [
            a
            for a in attempts
            if a.get("primary_sha256") == origin["hashes"]["primary/summary.toml"]
            and a.get("restart_sha256") == origin["hashes"]["replay/summary.toml"]
        ]
        if len(matches) != 1:
            raise ValueError("Исходная пара не связана с отчётом")
        if matches[0].get("receipt_sha256") not in (None, origin["receipt_sha256"]):
            raise ValueError("Квитанция не соответствует отчёту")
        if maintenance:
            names = ("primary/summary.toml", "replay/summary.toml")
            zero = component(
                "analysis",
                "from qcl_negf_results.equilibrium_bdd_batch import review_zero_pair; "
                "result=review_zero_pair(*paths)",
                [pair / name for name in names],
            )
            if zero is not None:
                if zero["summaries"] != [origin["hashes"][n] for n in names]:
                    raise ValueError("Сводки изменились во время сверки нуля")
                origin["zero"] = zero
        summary["provenance"] = dict(cluster=matches[0]["cluster"], **origin)
    if "design" in spec:
        data = component(
            "lab", "import batch; result=batch.audit(paths[0])", [path(spec["design"])]
        )
        summary["plan"] = {
            "count": data["count"],
            "shared_cards": len(data["shared_cards"]),
            "conflicts": len(data["conflicts"]),
            "unknown": data["unknown"],
            "groups": data["groups"],
        }
        jobs = {r["name"]: r for r in data["rows"]}
        for a in attempts:
            if a["files"] == "verified" and (
                a["attempt"] not in jobs
                or str(jobs[a["attempt"]]["cluster"]) != str(a["cluster"])
                or jobs[a["attempt"]].get("rev") != a.get("core_revision")
                or jobs[a["attempt"]].get("card_sha") != a.get("input_sha256")
            ):
                raise ValueError("Расхождение задания и плана")
    if "incident" in spec:
        latest = component(
            "lab",
            "import monitor; result=monitor.replay(paths[0])",
            [path(spec["incident"])],
        )
        summary["incident"] = {"as_of": latest["as_of"], "flags": latest["flags"]}
    if "pool" in spec:
        pool = component(
            "lab",
            "import monitor; result=monitor.replay(paths[0])",
            [path(spec["pool"])],
        )
        summary["pool"] = {
            k: pool[k]
            for k in ("as_of", "queue", "flags", "hosts", "forecast", "recommendations")
        }
    if maintenance and "audit" in spec:
        summary["audit"] = audit(path(spec["audit"]))
    return summary


def minsk(value):
    stamp = datetime.fromisoformat(value)
    if not stamp.tzinfo:
        raise ValueError("У времени снимка нет часового пояса")
    return stamp.astimezone(timezone(timedelta(hours=3))).strftime("%d.%m %H:%M:%S")


def lines(s):
    c = s["counts"]
    yield f"{s['name']} · результаты {s['as_of']} · время по Минску"
    ids = [
        str(a["cluster"])
        for a in s["attempts"]
        if a["files"] in ("verified", "not_reported")
        and all(
            step and step["balanced"] == step["target"] for step in a["steps"].values()
        )
    ]
    yield f"Физическая приёмка опорных полей · {s['accepted']} из {s['total'] or '?'}."
    yield (
        f"Запуск и рестарт · пар {c['attempts']}, численно прошли {c['numerical_pairs']}. "
        f"Баланс прошли {c['balanced_pairs']} из {c['attempts']}"
        + (f" ({', '.join(ids)})." if ids else ".")
    )
    yield (
        f"Независимая оценка попыток · отказов {c['rejected']}, без оценки {c['unknown']}."
    )
    if not s["acceptance"]["supported"]:
        yield "Свидетельства диагностические. Полная физическая приёмка этим форматом не подтверждается."
    for a in s["attempts"]:
        first = a["first_violation"]
        if first and "value" in first:
            yield (
                f"{a['cluster']} · {first['criterion']}, шаг {first['step']}, "
                f"{first['value']:.6g} {first['unit']} при пределе {first['limit']:.4g}."
            )
    if s.get("fields"):
        yield "Опоры без полной проверки: " + ", ".join(
            f"{r['reference']} ({len(r['missing'])} пропусков)"
            for r in s["fields"].values()
            if r.get("missing")
        )
    if "provenance" in s:
        origin = s["provenance"]
        status = {True: "совпадает", False: "отличается", None: "нет данных"}
        match = origin["same_as_checkout"]
        yield f"{origin['cluster']} · Solver {status[match['core']]}, Runner {status[match['runner']]} относительно рабочей копии."
        yield f"SHA-256 по квитанции · проверено файлов {origin['verified_outputs']} из {origin['declared_outputs']}."
        if zero := origin.get("zero"):
            yield (
                f"Нуль · сверены интегралы {zero['rows']} строк каждой сводки, "
                f"разность чисел в начале {zero['difference_N0']:.6g} N₀."
            )
    if "plan" in s:
        p = s["plan"]
        yield (
            f"Опись {p['count']}, конфликтов ключей {p['conflicts']}, "
            f"без полного физического ключа {p['unknown']['physics_key']}."
        )
    if "pool" in s:
        p = s["pool"]
        yield f"Ресурсы {minsk(p['as_of'])} · {', '.join(p['flags'][:3])}"
        for host, v in p["hosts"].items():
            f = "julia_cpu" if v.get("julia_cpu") is not None else "vm_cpu"
            used = v.get(f)
            measure = f"{used:.2f}" if used is not None else "?"
            yield (
                f"{host} · резерв {v.get('reserved_cpus')}/{v.get('advertised_cpus')}, "
                f"{f} {measure}, свободно в слоте {v.get('free_slot_mib')} МиБ."
            )
    if "incident" in s:
        codes = [
            f for f in s["incident"]["flags"] if "starter_error" in f or "zero" in f
        ]
        yield f"Отдельный журнал событий {minsk(s['incident']['as_of'])} · {', '.join(codes) or 'см. flags'}"
    if "audit" in s:
        a = s["audit"]
        yield f"Ревизия скриптов · {a['repeated']} с общими блоками из {a['unique']} версий."
