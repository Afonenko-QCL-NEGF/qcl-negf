"""Сборка компактного отчёта. Все пути данных задаёт локальная опись."""

import json
import math
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import delivery
from .evidence import compare_summaries, digest
from .maintenance import audit
from .memory import ROOT, fingerprint, read

DEFAULT_SPEC = ROOT / "research/knowledge/v843.toml"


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


def reports_in(root, spec, path):
    reports = [path(name) for name in spec["reports"]]
    if len(set(reports)) != len(reports):
        raise ValueError("Повтор отчёта в описи")
    for pattern in spec.get("discover", []):
        if (
            not isinstance(pattern, str)
            or Path(pattern).is_absolute()
            or ".." in Path(pattern).parts
            or "**" in pattern
        ):
            raise ValueError("Небезопасный шаблон поиска возвратов")
        for src in sorted(root.glob(pattern)):
            if src.is_symlink() or not src.is_file():
                raise ValueError("Ожидался файл возврата")
            item = path(src.relative_to(root))
            if item not in reports:
                reports.append(item)
    return reports


def costs(reports):
    # Учитываем только подтверждённые операции и только один раз по квитанции.
    by_receipt = {}
    for p in reports:
        if p.suffix.lower() != ".json":
            continue
        data = json.loads(p.read_bytes())
        if data.get("schema") != "qcl-weekend-pass1/v1":
            continue
        for row in data["results"]:
            if row["status"] not in ("verified", "receipt_only"):
                continue
            r = row.get("resources", {})
            item = {}
            for key in (
                "task_cpu_seconds",
                "elapsed_task_seconds",
                "returned_unix_s",
                "maxrss_bytes",
            ):
                value = r.get(key)
                if value is not None:
                    if (
                        type(value) not in (int, float)
                        or not math.isfinite(value)
                        or value < 0
                    ):
                        raise ValueError("Неверные затраты в квитанции")
                    item[key] = value
            if by_receipt.setdefault(row["receipt_sha256"], item) != item:
                raise ValueError("Противоречивые затраты одной квитанции")
    return by_receipt


def review(
    folder,
    spec_path,
    core,
    *,
    maintenance=False,
    full=False,
    matrices=False,
    inbox=None,
    stamps=None,
):
    spec = spec_path if isinstance(spec_path, dict) else read(spec_path)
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

    if not isinstance(spec["reports"], list) or (not inbox and not spec["reports"]):
        raise ValueError("Нет независимых отчётов")
    reports = reports_in(root, spec, path)
    discovered = len(reports) - len(spec["reports"])
    if spec.get("read_pair_history"):
        for role in ("primary", "replay"):
            reports.append(path(Path(spec["pair"]) / role / "summary.toml"))
    sources = {p.relative_to(root).as_posix(): p for p in reports}
    if inbox:
        if not inbox.is_dir():
            raise ValueError("Каталог локальных сводок не найден")
        known = set(costs(reports))
        present = {digest(p) for p in reports}
        for parent, files in delivery.packets(inbox):
            added = False
            for name in sorted(files):
                # Для той же квитанции берём полную проверку планировщика,
                # сохраняя независимые оценки и доступную историю шагов.
                if (name == "pass1.json" and parent.name in known) or files[
                    name
                ] in present:
                    continue
                sources[f"inbox/{parent.name}/{name}"] = parent / name
                present.add(files[name])
                added = True
            discovered += int(added)
        reports = list(sources.values())
    if not reports:
        raise ValueError("Нет независимых отчётов")
    hashes = {name: digest(p) for name, p in sources.items()}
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
    resources = costs(reports)
    if any(digest(sources[name]) != sha for name, sha in hashes.items()):
        raise ValueError("Отчёт изменился во время проверки")
    summary.update(
        name=spec["name"], as_of=spec["as_of"], reports=hashes, discovered=discovered
    )
    if summary["discovered"]:
        latest = max(
            (item.get("returned_unix_s", 0) for item in resources.values()), default=0
        )
        stamp = datetime.fromisoformat(spec["as_of"])
        summary["as_of"] = max(
            stamp, datetime.fromtimestamp(latest, stamp.tzinfo)
        ).isoformat()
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
                "attempt",
                "id",
                "stride",
                "receipt_sha256",
                "evidence",
                "files",
                "assessment",
                "physical",
                "first_violation",
                "first_peak",
                "zero_history",
                "steps",
                "primary_sha256",
                "restart_sha256",
                "input_sha256",
                "core_revision",
                "current_A_cm2",
            )
        }
        | {"resources": resources.get(a.get("receipt_sha256"), {})}
        for a in attempts
    ]
    if "pair" in spec:
        pair = path(spec["pair"])
        origin = compare_summaries(pair, core, full=full, stamps=stamps)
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
    if "pool" in spec or "pool_snapshots" in spec:
        if "pool_snapshots" in spec:
            folder = path(spec["pool_snapshots"])
            candidates = [
                p
                for p in folder.glob("pool-*.json")
                if p.is_file() and not p.is_symlink() and p.stem[5:].isdecimal()
            ]
            if not candidates:
                raise ValueError("Нет готового снимка пула")
            snapshot = max(candidates, key=lambda p: int(p.stem[5:]))
        else:
            snapshot = path(spec["pool"])
        reserve, disk = spec.get("reserve_mib"), spec.get("reserve_disk_mib")
        for value in (reserve, disk):
            if value is not None and (type(value) is not int or value < 0):
                raise ValueError("Неверный резерв узла")
        pool = component(
            "lab",
            f"import monitor; result=monitor.replay(paths[0],reserve_mib={reserve!r},reserve_disk_mib={disk!r})",
            [snapshot],
        )
        summary["pool"] = {
            k: pool[k]
            for k in (
                "as_of",
                "queue",
                "flags",
                "hosts",
                "forecast",
                "recommendations",
                "plan",
            )
            if k in pool
        }
    if maintenance and "audit" in spec:
        summary["audit"] = audit(path(spec["audit"]))
    return summary


def minsk(value):
    stamp = datetime.fromisoformat(value)
    if not stamp.tzinfo:
        raise ValueError("У времени снимка нет часового пояса")
    return stamp.astimezone(timezone(timedelta(hours=3))).strftime("%d.%m %H:%M:%S")


def current(summary, spec):
    """Отделить действующие данные от архивных опор после проверки всего пакета."""
    # В review_bdd число опор задаёт единственный v843-weekend-comparisons/v1.
    # Другие отчёты и пакеты inbox могут добавить попытки, но не сменить опоры.
    # Старые локальные описи не знают ролей. Сопоставляем источники
    # по содержимому, даже если изменились путь, заголовок или дата описи.
    archive = spec if "archive_fields_sha256" in spec else read(DEFAULT_SPEC)
    archived_fields = archive.get("archive_fields_sha256")
    if not archived_fields or archived_fields not in summary["reports"].values():
        return summary
    archive_only = archive.get("archive_reports") == fingerprint(summary["reports"])
    if archive_only:
        visible = {
            k: summary[k]
            for k in ("name", "as_of", "discovered", "audit")
            if k in summary
        }
    else:
        hidden = {"accepted", "total", "fields", "pairs"}
        visible = {k: v for k, v in summary.items() if k not in hidden}
        visible["counts"] = {
            k: v
            for k, v in summary["counts"].items()
            if k not in ("missing_references", "incomplete_controls")
        }
    if archive_only and "provenance" in summary:
        origin = summary["provenance"]
        visible["provenance"] = {
            k: origin[k] for k in ("verified_outputs", "declared_outputs")
        }
    # Обновляемые снимки площадки независимы от отчётов Analysis.
    stamp = datetime.fromisoformat(archive["as_of"])
    for key in ("pool", "incident"):
        if key in summary:
            snapshot = datetime.fromisoformat(summary[key]["as_of"])
            if not snapshot.tzinfo:
                raise ValueError("У времени снимка нет часового пояса")
            if snapshot.astimezone(stamp.tzinfo).date() > stamp.date():
                visible[key] = summary[key]
            else:
                visible.pop(key, None)
    return visible | {"archive_only": archive_only}


def observation_lines(s):
    c = s["counts"]
    ids = [
        str(a["cluster"])
        for a in s["attempts"]
        if a["files"] in ("verified", "not_reported")
        and all(
            step and step["balanced"] == step["target"] for step in a["steps"].values()
        )
    ]
    if "accepted" in s:
        yield f"Физическая приёмка опорных полей · {s['accepted']} из {s['total'] or '?'}."
    local = [a for a in s["attempts"] if a["files"] == "receipt_only"]
    counted = sum(a["files"] in ("verified", "not_reported") for a in s["attempts"])
    if local:
        paired = sum(
            all(
                row and row["target"] == row["numerical"] for row in a["steps"].values()
            )
            for a in local
        )
        yield f"По квитанциям без истории планировщика · {len(local)}, численно совпали со своей целью {paired}."
    if counted:
        yield (
            f"Запуск и рестарт · попыток {counted}, численно прошли {c['numerical_pairs']}. "
            f"Баланс прошли {c['balanced_pairs']} из {counted}"
            + (f" ({', '.join(ids)})." if ids else ".")
        )
    yield (
        f"Независимая оценка попыток · отказов {c['rejected']}, без оценки {c['unknown']}."
    )
    if not s["acceptance"]["supported"]:
        yield "Свидетельства диагностические. Полная физическая приёмка этим форматом не подтверждается."
    shown = 0
    for a in s["attempts"]:
        first = a["first_violation"]
        if first and "value" in first:
            if shown >= 3:
                yield "Остальные нарушения перечислены в --json."
                break
            shown += 1
            yield (
                f"{a['cluster'] or str(a.get('attempt'))[:12]} · {first['criterion']}, шаг {first['step']}, "
                f"{first['value']:.6g} {first['unit']} при пределе {first['limit']:.4g}."
            )
    if s.get("fields"):
        yield "Опоры без полной проверки: " + ", ".join(
            f"{r['reference']} ({len(r['missing'])} пропусков)"
            for r in s["fields"].values()
            if r.get("missing")
        )


def lines(s):
    yield f"{s['name']} · результаты {s['as_of']} · время по Минску"
    if "archive_only" in s:
        yield "Архивные опоры доступны по команде python3 research/qcl.py review --history."
    if s.get("discovered"):
        yield f"Новых файлов сверх базовой описи · {s['discovered']}. Время относится к возвратам с известной датой."
    if not s.get("archive_only"):
        yield from observation_lines(s)
    if "provenance" in s:
        origin = s["provenance"]
        status = {True: "совпадает", False: "отличается", None: "нет данных"}
        if match := origin.get("same_as_checkout"):
            yield f"{origin['cluster']} · Solver {status[match['core']]}, Runner {status[match['runner']]} относительно рабочей копии."
        yield f"SHA-256 по квитанции · проверено файлов {origin['verified_outputs']} из {origin['declared_outputs']}."
        if zero := origin.get("zero"):
            yield (
                f"Нуль · сверены интегралы {zero['rows']} строк каждой сводки, "
                f"разность чисел в начале {zero['difference_N0']:.6g} N₀."
            )
    if "identity" in s:
        table = s["identity"]
        yield f"Индекс {table['count']} · подтверждено паспортом {table['confidence'].get('passport', 0)}, восстановлено {table['confidence'].get('reconstructed', 0)}, неизвестно {table['confidence'].get('unknown', 0)}, групп с совпадением всех ключей {table['groups']['exact']}."
    elif "plan" in s:
        p = s["plan"]
        yield (
            f"Исходная CSV-опись {p['count']}, без физического ключа {p['unknown']['physics_key']}. Реконструкция доступна в cycle."
        )
    if "pool" in s:
        p = s["pool"]
        yield f"Ресурсы {minsk(p['as_of'])} · {', '.join(p['flags'][:3])}"
        if plan := p.get("plan"):
            yield f"Расстановка без подачи · выбрано {len(plan['selected'])}, ограничений {len(plan['blocked'])}."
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
