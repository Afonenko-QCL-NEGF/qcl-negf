"""Общая память QCL. Не отправляет задания и не изменяет каталог опыта."""

import argparse
import json
import sqlite3
import subprocess
import time
from datetime import datetime
from pathlib import Path

from cycle import (
    capture,
    catalog,
    coordination,
    delivery,
    evidence,
    maintenance,
    memory,
    registry,
    review,
)
from cycle.memory import ROOT

DEFAULT_BUNDLE = ROOT / ".build/next/day17/morning18"
DEFAULT_CORE = ROOT / ".build/next/QCLNEGF.jl"


def parser():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument(
        "--db", type=Path, default=memory.DB, help="Локальная история решений"
    )
    actions = cli.add_subparsers(dest="action", required=True)
    for name, description in {
        "receive": "Проверить и зарегистрировать возвращённые файлы за пределами каталога расчёта",
        "cycle": "Обновить общую память, проверить возвраты, загрузку, повторы и бюджет",
        "catalog": "Найти задания, файлы и копии по номеру, пути или SHA-256",
        "branch": "Занять вопрос, проверить актуальность ветви или освободить её",
        "brief": "Вопрос, предыдущие решения, пробелы внедрения и доступный срез",
        "review": "Аудит пакета, возвратов, версий и повторяющихся скриптов",
        "find": "Ограниченный поиск по решениям и журналам",
        "check": "Проверить основание для пересмотра гипотезы",
        "record": "Добавить версию решения в локальную историю",
        "gates": "Проверить закрепление ядра и свидетельства внедрения",
        "audit": "Найти общие блоки разных скриптов",
        "usage": "Подсчитать расход проекта по локальным сессиям Codex",
    }.items():
        sub = actions.add_parser(name, help=description, description=description)
        sub.add_argument("--json", action="store_true", help="Машиночитаемый отчёт")
        if name in ("brief", "review", "gates", "cycle"):
            sub.add_argument("--core", type=Path, default=DEFAULT_CORE)
        if name in ("brief", "review", "cycle"):
            sub.add_argument("--bundle", type=Path)
            sub.add_argument(
                "--history",
                action="store_true",
                help="Включить архивные опоры и полный исходный срез",
            )
        if name in ("brief", "review", "cycle", "branch"):
            sub.add_argument("--spec", type=Path, default=review.DEFAULT_SPEC)
        if name in ("receive", "brief", "review", "cycle", "catalog"):
            sub.add_argument(
                "--inbox", type=Path, help="Локальный каталог уже принятых сводок"
            )
        if name == "receive":
            sub.add_argument("card", type=Path)
            sub.add_argument("result", type=Path)
            sub.add_argument("--read-matrices", action="store_true")
        if name in ("cycle", "catalog"):
            sub.add_argument(
                "--catalog-config", type=Path, help="Локальная опись источников TOML"
            )
            sub.add_argument("--offline", action="store_true", help="Пропустить SSH")
        if name == "catalog":
            sub.add_argument("query", nargs="?", default="")
            sub.add_argument("--job", help="Номер HTCondor, например 8502 или 8502.0")
            sub.add_argument(
                "--history", action="store_true", help="Включить прежние версии"
            )
            sub.add_argument("--limit", type=int, default=10)
            sub.add_argument(
                "--since",
                type=int,
                help="С --sync перечитать историю с заданной секунды Unix",
            )
            sub.add_argument(
                "--sync",
                action="store_true",
                help="Обновить указатель без разбора научного пакета",
            )
        if name == "cycle":
            sub.add_argument(
                "--incoming",
                type=Path,
                help="Каталог завершённых возвратов, каждый в своём подкаталоге",
            )
            sub.add_argument("--samples", type=int, default=1)
            sub.add_argument("--interval", type=int, default=60)
            sub.add_argument("--sessions", type=Path)
            for key in ("start", "end"):
                sub.add_argument("--" + key, type=datetime.fromisoformat)
        if name == "branch":
            sub.add_argument("op", choices=("claim", "poll", "finish"))
            sub.add_argument(
                "id", help="ID вопроса для claim или номер ветви для poll и finish"
            )
            sub.add_argument("--depends", action="append", default=[])
            sub.add_argument("--minutes", type=int, default=20)
        if name in ("cycle", "review"):
            sub.add_argument(
                "--verify-files",
                action="store_true",
                help="Сверить весь список SHA в квитанции",
            )
        if name == "review":
            sub.add_argument(
                "--read-matrices",
                action="store_true",
                help="Разрешить Analysis читать матрицы из явного qcl-bdd-batch/v1",
            )
            sub.add_argument(
                "--track",
                action="store_true",
                help="Сравнить с прошлым срезом и запомнить хеши разделов",
            )
        if name == "find":
            sub.add_argument("query")
        if name in ("find", "audit"):
            sub.add_argument("--limit", type=int, default=5)
        if name == "record":
            sub.add_argument("file", type=Path)
        if name == "check":
            sub.add_argument("id")
        if name in ("check", "branch"):
            for key in ("change", "prediction", "control"):
                sub.add_argument("--" + key, default="")
        if name in ("audit", "usage"):
            sub.add_argument("directory", type=Path)
        if name == "usage":
            for key in ("start", "end"):
                sub.add_argument("--" + key, type=datetime.fromisoformat, required=True)
    return cli


def run(a):
    action = a.action
    if action in ("cycle", "receive", "catalog"):
        inbox = a.inbox or a.db.parent / "inbox"
        incoming = getattr(a, "incoming", None) or a.db.parent / "incoming"
    if action == "receive":
        database = a.db.resolve()
        if database.is_relative_to(a.result.resolve()):
            raise ValueError("База --db должна находиться вне каталога результата")
        result = delivery.receive(a.card, a.result, inbox, matrices=a.read_matrices)
        batch = {
            "seen": time.time_ns(),
            "items": list(delivery.catalog_entries(inbox, result["receipt"])),
        }
        result["catalog"] = catalog.save(database, batch)
        return result
    if action == "catalog":
        update = {}
        if a.since is not None and (not a.sync or a.offline or a.since <= 0):
            raise ValueError(
                "--since требует --sync с опросом пула и положительное время Unix"
            )
        if a.sync:
            catalog.validate_lookup(a.query, a.limit, a.job)
            options = capture.settings(a.db, a.catalog_config)
            if a.since is not None and not options.get("pool"):
                raise ValueError("Опрос пула не настроен")
            update["sync"] = catalog.save(
                a.db,
                capture.prepare(
                    a.db, options, inbox, incoming, a.offline, since=a.since
                ),
            )
        return update | catalog.lookup(
            a.db, a.query, a.limit, job=a.job, history=a.history
        )
    if action == "branch":
        return coordination.branch(
            a.db,
            memory.read(a.spec)["name"],
            a.op,
            a.id,
            depends=a.depends,
            change=a.change,
            prediction=a.prediction,
            control=a.control,
            minutes=a.minutes,
        )
    if action == "usage":
        return maintenance.usage(a.directory, a.start, a.end)
    if action == "audit":
        return maintenance.audit(a.directory, a.limit)
    if action == "record":
        row = memory.read(a.file)
        return {"id": row["id"], "version": memory.record(row, a.db)}
    entries = memory.load(a.db)
    if action == "check":
        return memory.check(entries, a.id, a.change, a.prediction, a.control)
    if action == "find":
        return (
            memory.find(entries, a.query, a.limit)
            | registry.lookup(a.db, a.query, a.limit)
            | {"catalog": catalog.lookup(a.db, a.query, a.limit, brief=True)}
        )
    gates = evidence.gates(entries, a.core)
    if action == "gates":
        return gates
    bundle = a.bundle or DEFAULT_BUNDLE
    # Метаданные файлов нужны только до регистрации, в научную сводку не входят.
    stamps = {} if action == "cycle" else None
    if action == "cycle":
        options = capture.settings(a.db, a.catalog_config)
        if a.incoming:
            delivery.scan(incoming, inbox)
    if (
        action in ("review", "cycle")
        or a.inbox
        or a.bundle
        or (bundle / "weekend/pass2/sample4/report.json").is_file()
    ):
        spec = memory.read(a.spec)
        result = review.review(
            bundle,
            spec,
            a.core,
            maintenance=action in ("review", "cycle"),
            full=action in ("review", "cycle") and a.verify_files,
            matrices=action == "review" and a.read_matrices,
            inbox=inbox if action == "cycle" and inbox.is_dir() else a.inbox,
            stamps=stamps,
        )
    else:
        result = None
    report = {
        "gates": gates,
        "decisions": len(entries),
        "open": [k for k, v in entries.items() if v["status"] == "open"],
        "review": result,
    }
    if action == "review" and a.track:
        report["delta"] = memory.track(report, entries, a.db)
    if action == "cycle":
        identities = None
        if "history" in spec:
            root = (bundle / spec["history"]).resolve(strict=True)
            if not root.is_relative_to(bundle.resolve()):
                raise ValueError("Архив за пределами пакета")
            identities = review.component(
                "lab", "import identity; result=identity.index(paths[0])", [root]
            )
            result["identity"] = {
                k: identities[k] for k in ("confidence", "unknown", "count")
            }
            result["identity"]["groups"] = {
                k: len(v) for k, v in identities["duplicates"].items()
            }
        batch = capture.prepare(a.db, options, inbox, incoming, a.offline)
        counters, start, end = coordination.measure(a.sessions, a.start, a.end)
        policy = coordination.budget(counters, spec.get("limits"))
        report["usage"] = counters
        batch["items"].extend(capture.reviewed(result, bundle, spec, stamps=stamps))

        def update(db):
            cycle = registry.sync(
                db, report, spec, identities, counters, start, end, policy
            )
            cycle["catalog"] = catalog.sync(db, batch)
            return cycle

        report["delta"] = memory.track(report, entries, a.db, on_update=update)
    if result is not None and not a.history:
        # У регистрации, сравнения снимков и проверки зависимостей единый
        # полный вход. Выбор сводки не меняет ни одну запись в общей памяти.
        visible = review.current(result, spec)
        report["review"] = visible
        if action == "cycle" and "archive_only" in visible:
            metrics = report["cycle"]["metrics"].copy()
            metrics.pop("accepted", None)
            if "pool" not in visible:
                metrics.pop("host_usage", None)
            report["cycle"] = report["cycle"] | {"metrics": metrics}
    return report


def print_sync(info):
    print(
        f"Каталог · добавлено {info['added']}, обновлено {info['updated']}, "
        f"файлов в новых версиях {info['files']}, из архива {info['imported']}. "
        f"Пул {info['pool']} {info.get('as_of', '')} · на контроле {info['pending']}, "
        f"из них неполных описей {info['incomplete']}."
    )
    for warning in info["warnings"]:
        print("Предупреждение ·", warning)


def print_catalog(data, *, brief=False):
    for item in data.get("counts", []):
        print(item["kind"], item["state"], item["n"], sep=" · ")
    for item in data["entries"]:
        job = str(item["job"]) if item["job"] is not None else "—"
        if item["proc"] is not None:
            job += "." + str(item["proc"])
        meta = item["metadata"]
        details = [
            str(meta[k])
            for k in (
                "LastRemoteHost",
                "QCLAttempt",
                "attempt",
                "physical",
                "incomplete",
            )
            if meta.get(k)
        ]
        if not item["current"]:
            details.append("версия " + item["seen"])
        print(job, item["kind"], item["state"], item["root"], *details, sep=" · ")
        files = item["files"]
        for f in files[:2] if brief else files:
            print("  ", f["state"], f["path"], f["sha256"] or "")
        if brief and item["file_count"] > len(files):
            print("   Всего файлов", item["file_count"])
    for r in data["archive"]:
        print(
            r["job"] or "—",
            "archive",
            r["state"],
            r["origin"],
            r["location"],
            r["sha256"],
            sep=" · ",
        )


def render(action, result, *, history=False):
    if action == "catalog":
        if "sync" in result:
            print_sync(result["sync"])
        print_catalog(result)
        if not (result.get("counts") or result["entries"] or result["archive"]):
            print("В каталоге совпадений нет.")
        return
    if action == "cycle":
        c = result["cycle"]
        print_sync(c["catalog"])
        if lead := c.get("lead"):
            print("Общее решение", lead["decision"], "·", lead["next"])
            print("Пробелы внедрения по gates", lead["gaps"])
            for key in lead["pending"]:
                print("Свести до повторного claim", key + "@" + lead["versions"][key])
        print(
            f"Новых версий {c['added']}, CPU·ч на срез {c['cpu_hours']}, "
            f"закрыто вопросов за интервал {c['metrics']['resolved']}, "
            f"переходов к integrated по тем же ID {len(c['metrics']['integration_seconds'])}."
        )
        if not c["budget"]["allow_new"]:
            print("Новые ветви приостановлены.", c["budget"]["exhausted"])
        elif not c["budget"]["metered"]:
            print("Расход токенов за интервал неизвестен.")
        if c["stopped"] or c["review_needed"]:
            print("Остановлены", c["stopped"], "· пересмотреть", c["review_needed"])
    if delta := result.get("delta"):
        if not delta["changed"] and not history:
            print("Изменений в отчёте нет. Последний срез", result["review"]["as_of"])
            origin = result["review"].get("provenance", {})
            if origin.get("verified_outputs"):
                print(
                    "Сверено файлов по квитанции",
                    origin["verified_outputs"],
                    "из",
                    origin["declared_outputs"],
                )
            return
        if delta["changed"]:
            print("Изменённые разделы · " + ", ".join(delta["changed"]))
    if action == "find":
        print_catalog(result["catalog"], brief=True)
        for op in result["operations"]:
            print(f"{op['command']} · {op['source']}")
        for program, row in result.get("returns", []):
            print(
                f"{program} · {row.get('cluster')} · {row.get('physical')} · {row.get('first_violation')}"
            )
        for program, row in result.get("experiments", []):
            print(
                f"{program} · {row['name']} · {row.get('confidence')} · {row.get('method_key')}"
            )
        for row in result["matches"]:
            print(
                row["id"],
                row["status"],
                row["scope"],
                row["finding"],
                row["next"],
                sep=" · ",
            )
            print("  " + " ".join(row["sources"]))
        for doc in result.get("passages") or result["documents"]:
            print(f"{doc['path']}:{doc['line']} · {doc['section']} · {doc['excerpt']}")
        print(
            f"Всего решений {result['matched']}, документов {result['documents_matched']}."
        )
    elif action in ("brief", "review", "gates", "cycle"):
        if action != "gates":
            print(
                f"Решений {result['decisions']}. Открыты {', '.join(result['open']) or 'нет записей'}."
            )
            if result["review"]:
                print(*review.lines(result["review"]), sep="\n")
            else:
                print(
                    "Локальный пакет отсутствует. Сверьте research/CURRENT.md и источники по ID."
                )
        gates = result.get("gates", result)
        print(
            f"Solver {gates['pin']['revision'][:10]}, дерево сверено: {gates['tree_verified']}."
        )
        for item in gates["improvements"]:
            print(
                f"{item['id']} · {item['declared']} · пробел {item['first_gap'] or 'не выявлен'}"
                + (" · " + item["next"] if action == "gates" else "")
            )
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    cli = parser()
    args = cli.parse_args()
    try:
        samples = getattr(args, "samples", 1)
        if not 1 <= samples <= 1440 or getattr(args, "interval", 60) < 1:
            raise ValueError("Нужно от 1 до 1440 циклов с положительным интервалом")
        for step in range(samples):
            if step:
                time.sleep(args.interval)
            data = run(args)
            if args.json:
                print(json.dumps(data, ensure_ascii=False, allow_nan=False), flush=True)
            else:
                render(args.action, data, history=getattr(args, "history", False))
    except (
        ValueError,
        TypeError,
        KeyError,
        OSError,
        sqlite3.Error,
        subprocess.SubprocessError,
    ) as error:
        cli.error(str(error))
