"""Локальная сводка QCL. Не отправляет задания и не изменяет каталог опыта."""

import argparse
import json
import sqlite3
import subprocess
from datetime import datetime
from pathlib import Path

from cycle import evidence, maintenance, memory, review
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
        if name in ("brief", "review", "gates"):
            sub.add_argument("--core", type=Path, default=DEFAULT_CORE)
        if name in ("brief", "review"):
            sub.add_argument("--bundle", type=Path)
            sub.add_argument(
                "--spec", type=Path, default=ROOT / "research/knowledge/v843.toml"
            )
        if name == "review":
            sub.add_argument(
                "--read-matrices",
                action="store_true",
                help="Разрешить Analysis читать матрицы из явного qcl-bdd-batch/v1",
            )
            sub.add_argument(
                "--verify-files",
                action="store_true",
                help="Проверить SHA-256 всех выходов указанной пары по квитанции",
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
        return memory.find(entries, a.query, a.limit)
    gates = evidence.gates(entries, a.core)
    if action == "gates":
        return gates
    bundle = a.bundle or DEFAULT_BUNDLE
    if (
        action == "review"
        or a.bundle
        or (bundle / "weekend/pass2/sample4/report.json").is_file()
    ):
        result = review.review(
            bundle,
            a.spec,
            a.core,
            maintenance=action == "review",
            full=action == "review" and a.verify_files,
            matrices=action == "review" and a.read_matrices,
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
    return report


def render(action, result):
    if delta := result.get("delta"):
        if not delta["changed"]:
            print("Изменений в отчёте нет. Последний срез", result["review"]["as_of"])
            return
        print("Изменённые разделы · " + ", ".join(delta["changed"]))
    if action == "find":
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
        for doc in result["documents"]:
            print(f"{doc['path']}:{doc['line']} · {doc['section']} · {doc['excerpt']}")
        print(
            f"Всего решений {result['matched']}, документов {result['documents_matched']}."
        )
    elif action in ("brief", "review", "gates"):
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
        data = run(args)
        if args.json:
            print(json.dumps(data, ensure_ascii=False, allow_nan=False))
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
