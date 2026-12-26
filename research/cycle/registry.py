"""Локальная история возвратов, поиск по архиву и затраты одного среза."""

import json
import re
import sqlite3
from contextlib import closing
from datetime import UTC, datetime

from .memory import ROOT, apply_events, fingerprint, seed


def initialize(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY, ts TEXT, payload TEXT)"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS programs(name TEXT PRIMARY KEY, snapshot TEXT, payload TEXT)"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS returns(seq INTEGER PRIMARY KEY, program TEXT, signature TEXT, data TEXT, seen TEXT, UNIQUE(program,signature))"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS tasks(ticket TEXT PRIMARY KEY, program TEXT, question TEXT, payload TEXT, state TEXT)"
    )
    db.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS owner ON tasks(program,question) WHERE state='active'"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS history(program TEXT, name TEXT, payload TEXT, PRIMARY KEY(program,name))"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS documents(path TEXT PRIMARY KEY, digest TEXT)"
    )
    db.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS passages USING fts5(path UNINDEXED, line UNINDEXED, title, body)"
    )


def archive(db):
    present = set()
    for path in sorted((ROOT / "research").rglob("*.md")):
        if path.is_symlink() or "active" in path.relative_to(ROOT).parts:
            continue
        key = path.relative_to(ROOT).as_posix()
        present.add(key)
        text = path.read_text(encoding="utf-8")
        h = fingerprint(text)
        if db.execute(
            "SELECT digest FROM documents WHERE path=?", (key,)
        ).fetchone() == (h,):
            continue
        db.execute("DELETE FROM passages WHERE path=?", (key,))
        db.execute("INSERT OR REPLACE INTO documents VALUES (?,?)", (key, h))
        title = path.stem
        rows = []
        for i, line in enumerate(text.splitlines(), 1):
            if line.startswith("#"):
                title = line.lstrip("# ").strip()
            elif line.strip():
                rows.append((key, i, title, line))
        db.executemany("INSERT INTO passages VALUES(?,?,?,?)", rows)
    for (key,) in db.execute("SELECT path FROM documents").fetchall():
        if key not in present:
            db.execute("DELETE FROM passages WHERE path=?", (key,))
            db.execute("DELETE FROM documents WHERE path=?", (key,))
    return {
        "documents": len(present),
        "passages": db.execute("SELECT count(*) FROM passages").fetchone()[0],
    }


def lookup(path, query, limit):
    """Только локальная индексация. Выдержки никогда не подменяют решение."""
    if not path.is_file():
        return {}
    tokens = re.findall(r"\w+", query.casefold())
    if not tokens or len(tokens) > 12:
        return {}
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='passages'"
        ).fetchone():
            return {}
        expression = " AND ".join('"' + term + '"*' for term in tokens)
        docs = db.execute(
            "SELECT path,line,title,snippet(passages,3,'','','…',20) FROM passages WHERE passages MATCH ? ORDER BY rank LIMIT ?",
            (expression, limit),
        )

        def search(table, col):
            # Идентификаторы, хеши и имена опытов ищутся как литералы.
            if re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,10})?", query):
                field = "job_id" if "." in query else "cluster"
                return [
                    (name, json.loads(v))
                    for name, v in db.execute(
                        f"SELECT program,{col} FROM {table} WHERE CAST(json_extract({col},?) AS TEXT)=? ORDER BY rowid DESC LIMIT ?",
                        ("$." + field, query, limit),
                    )
                ]
            sql = (
                "SELECT program,"
                + col
                + " FROM "
                + table
                + " WHERE "
                + " AND ".join("instr(lower(" + col + "), ?) > 0" for _ in tokens)
                + " ORDER BY rowid DESC LIMIT ?"
            )
            return [
                (name, json.loads(v)) for name, v in db.execute(sql, (*tokens, limit))
            ]

        return {
            "passages": [
                {"path": p, "line": n, "section": h, "excerpt": t[:260]}
                for p, n, h, t in docs
            ],
            "returns": search("returns", "data"),
            "experiments": search("history", "payload"),
        }


def collect(db, summary, catalog, program, now):
    if catalog is not None:
        if catalog["conflicts"] or catalog["count"] != summary["plan"]["count"]:
            raise ValueError("Разошлись исторический индекс и план")
        names = {r["name"] for r in catalog["jobs"]}
        previous = db.execute("SELECT name FROM history WHERE program=?", (program,))
        removed = {row[0] for row in previous} - names
        db.executemany(
            "DELETE FROM history WHERE program=? AND name=?",
            ((program, k) for k in removed),
        )
        db.executemany(
            "INSERT INTO history VALUES(?,?,?) ON CONFLICT(program,name) DO UPDATE "
            "SET payload=excluded.payload WHERE payload<>excluded.payload",
            (
                (program, r["name"], json.dumps(r, sort_keys=True, ensure_ascii=False))
                for r in catalog["jobs"]
            ),
        )
    added = 0
    seconds = []
    used = set()
    for item in summary["attempts"]:
        receipt = item.get("receipt_sha256")
        if receipt and receipt not in used:
            used.add(receipt)
            if (cost := item.get("resources", {}).get("task_cpu_seconds")) is not None:
                seconds.append(cost)
        added += db.execute(
            "INSERT OR IGNORE INTO returns(program,signature,data,seen) VALUES(?,?,?,?)",
            (
                program,
                fingerprint(item),
                json.dumps(item, ensure_ascii=False),
                now.isoformat(),
            ),
        ).rowcount
    return {
        "added": added,
        "cpu_hours": sum(seconds) / 3600 if seconds else None,
        "metered_returns": len(seconds),
        "observed_receipts": len(used),
        **archive(db),
    }


def metrics(db, summary, counters, start, end, ledger):
    """Числитель и знаменатель относятся к одному интервалу по времени возврата."""
    recent = {}
    before = {k: v["status"] for k, v in seed().items()}
    started = {}
    integrated = {}
    for event_time, raw in db.execute("SELECT ts,payload FROM events ORDER BY seq"):
        stamp = datetime.fromisoformat(event_time)
        if stamp >= end:
            continue
        row = json.loads(raw)
        key = row["id"]
        proof = row.get("evidence", {})
        if "experiment" in proof and "integrated" not in proof:
            started.setdefault(key, stamp)
        if "integrated" in proof and key in started:
            origin = started.pop(key)
            if stamp >= start:
                integrated[key] = (stamp - origin).total_seconds()
        if stamp < start:
            before[key] = row["status"]
        else:
            recent[key] = row["status"]
    finished = sum(
        s != "open" and before.get(k, "open") == "open" for k, s in recent.items()
    )
    costs = {}
    for a in summary["attempts"]:
        r = a.get("resources", {})
        if (
            "returned_unix_s" in r
            and start.timestamp() <= r["returned_unix_s"] < end.timestamp()
        ):
            costs[a["receipt_sha256"]] = r.get("task_cpu_seconds")
    measured = bool(costs) and None not in costs.values()
    total = counters.get("total", {})
    hosts = summary.get("pool", {}).get("hosts", {})
    use = {}
    for name, row in hosts.items():
        measure = "julia_cpu" if row.get("julia_cpu") is not None else "vm_cpu"
        used = row.get(measure)
        cpu = row.get("advertised_cpus")
        if used is not None and cpu:
            use[name] = {"measure": measure, "fraction": used / cpu}
    attempts = len(summary["attempts"])
    reused = attempts - ledger["added"]
    return {
        "interval": [start.isoformat(), end.isoformat()],
        "decision_updates": len(recent),
        "resolved": finished,
        "accepted": summary["accepted"],
        "returned_in_interval": len(costs),
        "cpu_h_per_resolution": sum(costs.values()) / (3600 * finished)
        if measured and finished
        else None,
        "tokens_per_resolution": (total.get("uncached", 0) + total.get("output", 0))
        / finished
        if finished and total.get("calls")
        else None,
        "known_versions": reused,
        "known_fraction": reused / attempts if attempts else None,
        "tracked_attempts": attempts,
        "host_usage": use,
        "integration_seconds": integrated,
        "duplicate_groups": summary.get("identity", {}).get("groups", {}).get("exact"),
    }


def sync(db, report, spec, catalog, counters, start, end, policy):
    from .coordination import leadership, refresh

    initialize(db)
    s = report["review"]
    name = s["name"]
    now = datetime.now(UTC)
    latest = db.execute(
        "SELECT snapshot,payload FROM programs WHERE name=?", (name,)
    ).fetchone()
    old = json.loads(latest[1]) if latest else {}
    if latest and datetime.fromisoformat(latest[0]) > datetime.fromisoformat(
        s["as_of"]
    ):
        raise ValueError("Устаревший срез программы")
    receipts = {a.get("receipt_sha256") for a in s["attempts"]}
    dropped = old.get("reports", {}).keys() - s["reports"].keys()
    if any(
        not (
            path.startswith("inbox/")
            and path.endswith("/pass1.json")
            and path.split("/")[1] in receipts
        )
        for path in dropped
    ):
        raise ValueError(
            "Пропал ранее проверенный отчёт. Проверьте опись или задайте другую программу."
        )
    ledger = collect(db, s, catalog, name, now)
    # Отдельные причины пересмотра. Смена времени опроса не меняет физику.
    scopes = {
        "physics": fingerprint(
            [s["attempts"], s["fields"], s["pairs"], s["acceptance"]]
        ),
        "implementation": fingerprint(
            [report["gates"], s.get("provenance", {}).get("source_trees")]
        ),
        "pool": fingerprint(
            [
                s.get("pool", {}).get("flags"),
                s.get("pool", {}).get("plan"),
                s.get("incident"),
            ]
        ),
    }
    changed = [k for k in scopes if old.get("scopes", {}).get(k) != scopes[k]]
    dependencies = spec.get("dependencies", {})
    for k, topics in dependencies.items():
        if not isinstance(topics, list) or not set(topics) <= scopes.keys():
            raise ValueError("Неизвестный раздел зависимости " + k)
    status = {
        "scopes": scopes,
        "dependencies": dependencies,
        "reports": s["reports"],
        "budget": policy,
        "observed": now.isoformat(),
        "usage": counters.get("total", {}),
        "metrics": metrics(db, s, counters, start, end, ledger),
    }
    entries = apply_events(seed(), db)
    lead = leadership(spec.get("lead"), entries)
    if lead:
        status["lead"] = spec["lead"]
        gaps = {
            item["id"]: item["first_gap"]
            for item in report["gates"].get("improvements", [])
        }
        lead["gaps"] = {k: gaps.get(k, "experiment") for k in lead["versions"]}
    pending = old.get("pending", {})
    status["pending"] = {
        k: fingerprint(entries.get(k))
        for k, topics in dependencies.items()
        if (old and set(topics) & set(changed))
        or pending.get(k) == fingerprint(entries.get(k))
    }
    status["review_needed"] = sorted(status["pending"])
    db.execute(
        "INSERT OR REPLACE INTO programs VALUES(?,?,?)",
        (name, s["as_of"], json.dumps(status)),
    )
    stopped = refresh(db, name, status, now)
    return {
        **ledger,
        **({"lead": lead} if lead else {}),
        "metrics": status["metrics"],
        "budget": policy,
        "stopped": stopped,
        "review_needed": status["review_needed"],
    }
