"""Общий указатель заданий, копий и доказательств в базе исследовательского цикла."""

import json
import re
import sqlite3
import time
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from . import memory, registry


def _initialize(db):
    # Не использовать executescript: здесь уже открыта транзакция memory.track.
    for sql in (
        """CREATE TABLE IF NOT EXISTS catalog_runs(
            id INTEGER PRIMARY KEY, source TEXT, kind TEXT, job INTEGER, proc INTEGER,
            root TEXT, state TEXT, metadata TEXT, signature TEXT, seen INTEGER,
            current INTEGER, pending INTEGER)""",
        "CREATE UNIQUE INDEX IF NOT EXISTS current_run ON catalog_runs(source) WHERE current=1",
        "CREATE INDEX IF NOT EXISTS run_job ON catalog_runs(job,proc)",
        """CREATE TABLE IF NOT EXISTS catalog_files(
            run INTEGER, path TEXT, state TEXT, sha256 TEXT, bytes INTEGER, evidence TEXT,
            role TEXT, PRIMARY KEY(run,path))""",
        "CREATE INDEX IF NOT EXISTS file_hash ON catalog_files(sha256)",
        "CREATE TABLE IF NOT EXISTS catalog_sync(source TEXT PRIMARY KEY, stamp INTEGER)",
        """CREATE TABLE IF NOT EXISTS catalog_archive(
            job INTEGER, state TEXT, origin TEXT, location TEXT, sha256 TEXT,
            bytes INTEGER, evidence TEXT, utc TEXT)""",
        "CREATE INDEX IF NOT EXISTS archive_job ON catalog_archive(job)",
        "CREATE INDEX IF NOT EXISTS archive_hash ON catalog_archive(sha256)",
    ):
        db.execute(sql)


def _read(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)


def _ready(db):
    return db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='catalog_sync'"
    ).fetchone()


def checkpoint(path):
    """Только ранее зарегистрированные наблюдения. Пока идёт SSH, БД свободна."""
    if not path.is_file():
        return 0, {}
    with closing(_read(path)) as db:
        if not _ready(db):
            return 0, {}
        cursor = db.execute(
            "SELECT stamp FROM catalog_sync WHERE source='pool'"
        ).fetchone()
        pending = {
            f"{job}.{proc}": json.loads(data)
            for job, proc, data in db.execute(
                "SELECT job,proc,metadata FROM catalog_runs WHERE current AND pending"
            )
        }
    return cursor[0] if cursor else 0, pending


def local_stamps(path):
    if not path.is_file():
        return {}
    with closing(_read(path)) as db:
        if not _ready(db):
            return {}
        return {
            root: json.loads(data).get("stamp")
            for root, data in db.execute(
                "SELECT root,metadata FROM catalog_runs WHERE current AND kind='local'"
            )
        }


def _import(db, path):
    if (
        not path
        or db.execute("SELECT 1 FROM catalog_sync WHERE source='archive'").fetchone()
    ):
        return 0
    with closing(_read(path)) as old:
        old.execute("PRAGMA trusted_schema=OFF")
        rows = old.execute(
            "SELECT job,state,origin,location,sha256,bytes,evidence,utc FROM results"
        )
        count = db.executemany(
            "INSERT INTO catalog_archive VALUES(?,?,?,?,?,?,?,?)", rows
        ).rowcount
    db.execute("INSERT INTO catalog_sync VALUES('archive',?)", (int(time.time()),))
    return count


def _superseded_copy(db, item, seen):
    """Приём заменяет опись той же копии, включая запоздалый локальный обход."""
    if not item["key"].startswith(("local:", "receipt:")):
        return False
    sha = item["metadata"].get("receipt_sha256")
    if not sha:
        return False
    root = Path(item["root"])
    if item["key"].startswith("local:"):
        # Обход может начаться как с каталога задания, так и с самого result.
        sources = [
            f"receipt:{sha}:{memory.fingerprint(str(folder))}"
            for folder in (root, root / "result")
        ]
        accepted = db.execute(
            """SELECT 1 FROM catalog_runs WHERE current=1 AND source IN (?,?)
               AND (seen>=? OR state<>'missing') LIMIT 1""",
            (*sources, seen),
        ).fetchone()
        return accepted is not None
    parent = root.parent if root.name == "result" else root
    sources = ["local:" + memory.fingerprint(str(p)) for p in (root, parent)]
    matches = db.execute(
        """SELECT id,seen FROM catalog_runs WHERE current=1 AND source IN (?,?)
           AND json_extract(metadata,'$.receipt_sha256')=?""",
        (*sources, sha),
    ).fetchall()
    if any(stamp > seen for _, stamp in matches):
        return True
    db.executemany(
        "UPDATE catalog_runs SET current=0 WHERE id=?", ((i,) for i, _ in matches)
    )
    return False


def _register(db, item, seen):
    source = item["key"]
    prior = db.execute(
        "SELECT id,signature,seen FROM catalog_runs WHERE source=? AND current=1",
        (source,),
    ).fetchone()
    if prior and prior[2] > seen:
        return None
    if _superseded_copy(db, item, seen):
        if prior and source.startswith("local:"):
            # Обход подтвердил замену по старому пути уже принятой копией.
            db.execute("UPDATE catalog_runs SET current=0 WHERE id=?", (prior[0],))
        return None
    sig = memory.fingerprint(item)
    if prior:
        if prior[1] == sig:
            db.execute("UPDATE catalog_runs SET seen=? WHERE id=?", (seen, prior[0]))
            return None
        db.execute("UPDATE catalog_runs SET current=0 WHERE id=?", (prior[0],))
    row = db.execute(
        """INSERT INTO catalog_runs(source,kind,job,proc,root,state,metadata,signature,
           seen,current,pending) VALUES(?,?,?,?,?,?,?,?,?,1,?)""",
        (
            source,
            source.split(":", 1)[0],
            item.get("job"),
            item.get("proc"),
            item["root"],
            item["state"],
            json.dumps(
                item["metadata"], ensure_ascii=False, sort_keys=True, allow_nan=False
            ),
            sig,
            seen,
            item.get("pending", False),
        ),
    )
    db.executemany(
        "INSERT INTO catalog_files VALUES(?,?,?,?,?,?,?)",
        (
            (
                row.lastrowid,
                f["path"],
                f["state"],
                f.get("sha256"),
                f.get("size"),
                f.get("evidence"),
                f.get("role"),
            )
            for f in item["files"]
        ),
    )
    return "updated" if prior else "added"


def sync(db, batch):
    _initialize(db)
    info = {
        "added": 0,
        "updated": 0,
        "files": 0,
        "imported": _import(db, batch.get("archive")),
        "pool": batch.get("pool"),
        "warnings": batch.get("warnings", []),
    }
    stamp = batch.get("as_of")
    if stamp:
        # Параллельный cycle мог завершить более свежий опрос до получения блокировки.
        changed = db.execute(
            """INSERT INTO catalog_sync VALUES('pool',?)
               ON CONFLICT(source) DO UPDATE SET stamp=excluded.stamp
               WHERE excluded.stamp>=stamp""",
            (stamp,),
        ).rowcount
        if changed:
            info["as_of"] = datetime.fromtimestamp(stamp, UTC).isoformat()
        else:
            info["pool"] = "superseded"
    # При попадании в кеш обновляем время только у той же версии описи.
    seen = batch["seen"]
    db.executemany(
        """UPDATE catalog_runs SET seen=? WHERE current=1 AND source=? AND seen<?
           AND json_extract(metadata,'$.stamp')=?""",
        (
            (seen, "local:" + memory.fingerprint(root), seen, version)
            for root, version in batch.get("unchanged", {}).items()
        ),
    )
    for item in batch["items"]:
        if item["key"].startswith("pool:") and "as_of" not in info:
            continue
        change = _register(db, item, seen)
        if change:
            info[change] += 1
            info["files"] += len(item["files"])
    info["pending"], info["incomplete"] = db.execute(
        """SELECT count(*), count(json_extract(metadata,'$.incomplete'))
           FROM catalog_runs WHERE current AND pending"""
    ).fetchone()
    return info


def save(path, batch):
    """Явный receive и отдельный сбор без научного отчёта."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        registry.initialize(db)
        return sync(db, batch)


def validate_lookup(query, limit, job):
    if not 1 <= limit <= 1000:
        raise ValueError("Предел выдачи от 1 до 1000")
    query = query.strip()
    number = r"[0-9]{1,10}(?:\.[0-9]{1,10})?"
    if job is None and re.fullmatch(number, query):
        job, query = query, ""
    elif job is not None and not re.fullmatch(number, str(job)):
        raise ValueError("Нужен номер задания или задания.процесса")
    return query, job


def lookup(path, query="", limit=10, *, job=None, history=False, brief=False):
    """Номер HTCondor ищем точно, путь, ключ опыта и SHA — как литералы."""
    query, job = validate_lookup(query, limit, job)
    where, params = [], []
    proc = ""
    if job is not None:
        cluster, _, proc = str(job).partition(".")
        where.append("job=?")
        params.append(int(cluster))
        if proc:
            where.append("proc=?")
            params.append(int(proc))
    result = {"entries": [], "archive": []}
    if not path.is_file():
        return result
    with closing(_read(path)) as db:
        if not _ready(db):
            return result
        db.row_factory = sqlite3.Row
        if job is None and not query:
            result["counts"] = [
                dict(r)
                for r in db.execute(
                    """SELECT kind,state,count(*) AS n FROM catalog_runs WHERE current
                   GROUP BY kind,state UNION ALL SELECT 'archive',state,count(*)
                   FROM catalog_archive GROUP BY state ORDER BY 1,2"""
                )
            ]
            return result
        cond = where.copy()
        args = params.copy()
        if job is not None:
            # Без номера у локальной копии связь даёт лишь точный хеш квитанции.
            number = " AND ".join(where)
            cond = [
                f"""(({number}) OR (job IS NULL AND
                  json_extract(metadata,'$.receipt_sha256') IN
                    (SELECT json_extract(metadata,'$.receipt_sha256') FROM catalog_runs
                     WHERE current AND {number})))"""
            ]
            args += params
        if not history:
            cond.append("current=1")
        needle = query.lower().replace("\\", "/")
        if query:
            cond.append("""(instr(lower(root||' '||metadata||' '||state),?) OR EXISTS
                 (SELECT 1 FROM catalog_files WHERE run=id AND
                  (instr(lower(root||'/'||replace(path,char(92),'/')),?) OR instr(sha256,?))))""")
            args += [query.lower(), needle, query.lower()]
        sql = (
            "SELECT id,kind,job,proc,root,state,metadata,seen,current FROM catalog_runs WHERE "
            + " AND ".join(cond)
            + " ORDER BY current DESC,kind='pool' DESC,id DESC LIMIT ?"
        )
        for record in db.execute(sql, (*args, limit)):
            row = dict(record)
            row["seen"] = datetime.fromtimestamp(row["seen"] / 1e9, UTC).isoformat()
            row["metadata"] = json.loads(row["metadata"])
            row["files"] = [
                dict(f)
                for f in db.execute(
                    """SELECT path,state,sha256,bytes,evidence,role FROM catalog_files WHERE run=?
                       ORDER BY state='observed',path""",
                    (row["id"],),
                )
            ]
            if query:
                matches = [
                    f
                    for f in row["files"]
                    if needle
                    in (row["root"] + "/" + f["path"]).lower().replace("\\", "/")
                    or query.lower() in (f["sha256"] or "")
                ]
                if matches:
                    row["files"] = matches
            if brief:
                row["file_count"] = len(row["files"])
                row["files"] = row["files"][:2]
            result["entries"].append(row)
        if not proc and len(result["entries"]) < limit:
            if query:
                where.append("instr(lower(origin||' '||location||' '||sha256),?)")
                params.append(query.lower())
            if not history:
                where.append("""(state<>'exit0' OR NOT EXISTS
                  (SELECT 1 FROM catalog_runs r WHERE r.current AND r.kind='pool'
                    AND r.job=catalog_archive.job AND r.root=catalog_archive.location))""")
            sql = "SELECT * FROM catalog_archive WHERE " + " AND ".join(where)
            result["archive"] = [
                dict(r)
                for r in db.execute(
                    sql + " LIMIT ?", (*params, limit - len(result["entries"]))
                )
            ]
    return result
