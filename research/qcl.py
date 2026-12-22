"""Локальная сводка QCL. Не отправляет задания и не изменяет каталог опыта."""

import argparse
import json
import sqlite3
import subprocess
import time
from datetime import datetime
from pathlib import Path

from cycle import (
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
        if name in ("brief", "review", "cycle", "branch"):
            sub.add_argument(
                "--spec", type=Path, default=ROOT / "research/knowledge/v843.toml"
            )
        if name in ("receive", "brief", "review", "cycle"):
            sub.add_argument(
                "--inbox", type=Path, help="Локальный каталог уже принятых сводок"
            )
        if name == "receive":
            sub.add_argument("card", type=Path)
            sub.add_argument("result", type=Path)
            sub.add_argument("--read-matrices", action="store_true")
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
    if action == "receive":
        if not a.inbox:
            raise ValueError("Укажите отдельный каталог --inbox")
        return delivery.receive(a.card, a.result, a.inbox, matrices=a.read_matrices)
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
        return memory.find(entries, a.query, a.limit) | registry.lookup(
            a.db, a.query, a.limit
        )
    gates = evidence.gates(entries, a.core)
    if action == "gates":
        return gates
    bundle = a.bundle or DEFAULT_BUNDLE
    if action == "cycle" and a.incoming:
        if not a.inbox:
            raise ValueError("Для автоматического приёма нужен --inbox")
        delivery.scan(a.incoming, a.inbox)
    if (
        action in ("review", "cycle")
        or a.inbox
        or a.bundle
        or (bundle / "weekend/pass2/sample4/report.json").is_file()
    ):
        result = review.review(
            bundle,
            a.spec,
            a.core,
            maintenance=action in ("review", "cycle"),
            full=action in ("review", "cycle") and a.verify_files,
            matrices=action == "review" and a.read_matrices,
            inbox=a.inbox,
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
        spec = memory.read(a.spec)
        catalog = None
        if "history" in spec:
            root = (bundle / spec["history"]).resolve(strict=True)
            if not root.is_relative_to(bundle.resolve()):
                raise ValueError("Архив за пределами пакета")
            catalog = review.component(
                "lab", "import identity; result=identity.index(paths[0])", [root]
            )
            result["identity"] = {
                k: catalog[k] for k in ("confidence", "unknown", "count")
            }
            result["identity"]["groups"] = {
                k: len(v) for k, v in catalog["duplicates"].items()
            }
        counters, start, end = coordination.measure(a.sessions, a.start, a.end)
        policy = coordination.budget(counters, spec.get("limits"))
        report["usage"] = counters
        report["delta"] = memory.track(
            report,
            entries,
            a.db,
            on_update=lambda db: registry.sync(
                db, report, spec, catalog, counters, start, end, policy
            ),
        )
    return report


def render(action, result):
    if action == "cycle":
        c = result["cycle"]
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
        if not delta["changed"]:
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
        print("Изменённые разделы · " + ", ".join(delta["changed"]))
    if action == "find":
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
                render(args.action, data)
    except (
        ValueError,
        TypeError,
        KeyError,
        OSError,
        sqlite3.Error,
        subprocess.SubprocessError,
    ) as error:
        cli.error(str(error))
