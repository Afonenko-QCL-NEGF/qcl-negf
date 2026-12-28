"""Декларация независимых проверок V843 и чтение завершённых подстановок.

Генерация плана не подаёт задания. Двоичные результаты читает Analysis
в выделенном слоте после проверки квитанций версий и всех файлов batch.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import sys
import tomllib

if __package__:
    from . import read, routes
else:
    import read
    import routes

# Имя, оператор, число фаз, индексы, обязательный проверенный расчёт,
# используется ли его нуль. Остальные получают собственный нуль.
CASES = (
    ("s2", "S3", 2, (38, 64), None, False),
    ("m2", "M6", 2, (38, 64), None, False),
    ("e2", "M8", 2, (-1, 1), None, False),
    ("sl", "S3", 2, (-1, 1), "s2", True),
    ("ml", "M6", 2, (-1, 1), "m2", True),
    ("s3", "S3", 3, (38, 64), "s2", False),
    ("m3", "M6", 3, (38, 64), "m2", False),
    ("s4", "S3", 4, (38, 64), "s2", False),
    ("m4", "M6", 4, (38, 64), "m2", False),
    ("area", "S3IIArea", 2, (38, 64), "s2", False),
    ("pairs", "S3IIPairs", 2, (38, 64), "s2", False),
)


def plan():
    rows = {}
    for key, model, n, fields, parent, inherit in CASES:
        indices = ",".join(str(i) for i in fields)
        rows[key] = ("series", f"{model} {n} {indices} {parent if inherit else '-'}")
        rows["a"+key] = ("audit", key)
    rows["report"] = ("summary", "report")
    return rows


def dag(prefix):
    read.require(re.fullmatch(r"[a-z][a-z0-9]+", prefix), "unsafe directory prefix")
    lines = [f"NODE_STATUS_FILE {prefix}.status 60"]
    for index, (key, _, _, _, parent, _) in enumerate(CASES):
        for label, category, priority in ((key, "solve", 100-index), ("a"+key, "read", 200)):
            lines.extend((f"JOB {label} job.submit DIR {prefix}{label}",
                          f"CATEGORY {label} {category}", f"PRIORITY {label} {priority}"))
        lines.append(f"PARENT {key} CHILD a{key}")
        if parent:
            lines.append(f"PARENT a{parent} CHILD {key}")
    lines.extend(["MAXJOBS solve 3", "MAXJOBS read 2", f"FINAL report job.submit DIR {prefix}report"])
    return "\n".join(lines)+"\n"


def output(path, data):
    read.write(path, json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False)+"\n")


def phase_usage(folder, names):
    stats = {}
    for key in names:
        t = tomllib.loads((folder/key/"summary.toml").read_text())
        m = t["method_usage"]
        p = m["phase"]
        prep = len(t.get("preparation", []))
        rule = t["request"]["phase_rule"]
        read.require(rule["transfer"] == "resolved" and rule["phase_la"] == "aligned"
                     and rule["gamma_degree"] == 7 and t["request"]["accelerator"] == "diagonal"
                     and t["operator"]["grouped_free_la"] is True, "unexpected phase operator")
        read.require(m["preparation_steps"] == prep and m["free_steps"] == len(t["checks"]),
                     "inconsistent executed steps")
        if prep:
            read.require(p["operator_counts"] == "recorded" and rule["reduce_la"] is True
                         and p["common_la_calls"] == prep*len(rule["nodes"])
                         and p["blocked_la_calls"] == 0, "missing common LA in preparation")
        else:
            read.require(p["operator_counts"] == "no_preparation", "unexpected preparation")
        stats[key] = m
    return stats


def audit(source, key, result):
    _, model, n, indices, _, inherit = next(row for row in CASES if row[0] == key)
    root = source/"result/batch"
    meta = tomllib.loads((root/"metrics.toml").read_text())
    read.require(meta["app"] == Path("app.rev").read_text().strip() and
                 meta["versions"]["core_revision"] == Path("core.rev").read_text().strip() and
                 meta["versions"]["core_git_tree_sha1"] == Path("tree.rev").read_text().strip() and
                 meta["versions"]["tree_verified"] is True and meta["model"] == model and
                 meta["preview"] is True and meta["midpoints"] == n and meta["phase_la"] == "aligned"
                 and meta["balance_flux"] is True and meta["indices"] == list(indices)
                 and ("seed_receipt" in meta) == inherit, "unexpected parent or version")
    report = dict(accepted=False, diagnostic_only=True, app=meta["app"], solver=meta["versions"]["core_revision"],
                  batch=read.digest(root/"receipt.sha256"), process=meta["process"], points={})
    # При остановке расчёта читаем каждую законченную точку отдельно.
    # Сбой чтения одной точки не блокирует проверку оставшихся.
    for h in (0, *indices):
        try:
            path = result/f"point{h}.json"
            data = read.point(root/"cards"/model/"examples/v843-spectrum", root, h)
            output(path, data)
            output(result/f"control{h}.json", routes.controls(root, path, refine=True))
            usage = phase_usage(root, data["summaries"])
            report["points"][str(h)] = dict(verified=True, usage=usage, diagnostic=data["diagnostic"])
        except Exception as exc:
            report["points"][str(h)] = dict(verified=False, error=f"{type(exc).__name__} {exc}")
    report["complete"] = meta["process"] == "completed" and all(x["verified"] for x in report["points"].values())
    output(result/"audit.json", report)
    return report["complete"]


def summary(prefix, result):
    """Финальный разбор, включая причины пропусков и сохранённые частичные возвраты."""
    import subprocess
    status, points = {}, []
    for key, model, n, indices, parent, inherit in CASES:
        source, check = Path("../"+prefix+key), Path("../"+prefix+"a"+key)
        try:
            subprocess.run(["sha256sum", "--quiet", "--strict", "-c", "receipt"], cwd=check, check=True)
            data = json.loads((check/"result/audit.json").read_text())
            read.require(data["batch"] == read.digest(source/"result/batch/receipt.sha256") and
                         data["app"] == Path("app.rev").read_text().strip() and
                         data["solver"] == Path("core.rev").read_text().strip(), "wrong return")
            status[key] = dict(complete=data["complete"], batch=data["batch"], points={})
            for h in (0, *indices):
                row = data["points"][str(h)]
                if not row["verified"]:
                    status[key]["points"][str(h)] = row["error"]
                    continue
                status[key]["points"][str(h)] = "verified"
                if h or not inherit:
                    points.append(check/f"result/point{h}.json")
        except Exception as exc:
            status[key] = dict(complete=False, parent=parent, error=f"{type(exc).__name__} {exc}",
                               solver_started=(source/"job.log").is_file(),
                               reader_started=(check/"job.log").is_file())
    complete = all(x["complete"] for x in status.values())
    output(result/"status.json", dict(accepted=False, diagnostic_only=True, complete=complete, branches=status))
    if points:
        report = read.collect(points)
        output(result/"map.json", report)
        if any(row["h"] for row in report["points"]):
            read.write(result/"map.svg", read.plot(report))
    return complete


if __name__ == "__main__":
    action, prefix, key = sys.argv[1:]
    read.require(re.fullmatch(r"[a-z][a-z0-9]+", prefix), "unsafe run prefix")
    if action == "audit":
        complete = audit(Path("../"+prefix+key), key, Path("result"))
    elif action == "summary":
        complete = summary(prefix, Path("result"))
    else:
        raise ValueError("unknown action")
    sys.exit(0 if complete else 3)
