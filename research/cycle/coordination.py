"""Разрешения на исследовательские ветви. Управляем только локальными заданиями агента."""

import json
import secrets
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

from . import maintenance, memory
from .memory import fingerprint

MINSK = timezone(timedelta(hours=3))
LIMITS = {"uncached": 12_000_000, "output": 3_000_000}


def leadership(config, entries):
    """Сверка версий в общем решении. Не меняет билеты и физические допуски."""
    if config is None:
        return None
    if not isinstance(config, dict) or set(config) != {"decision", "routes"}:
        raise ValueError("Для lead укажите decision и routes")
    key, routes = config["decision"], config["routes"]
    if (
        not isinstance(key, str)
        or not isinstance(routes, list)
        or not routes
        or not all(isinstance(k, str) for k in routes)
        or len(set(routes)) != len(routes)
        or key in routes
        or not {key, *routes} <= entries.keys()
    ):
        raise ValueError("Нужны разные известные ID общего решения и направлений")
    row = entries[key]
    versions = {k: fingerprint(entries[k]) for k in routes}
    references = set(row["finding"].split())
    return {
        "decision": key,
        "next": row["next"],
        "versions": versions,
        "pending": [k for k, v in versions.items() if f"{k}@{v}" not in references],
    }


def budget(counters, limits=None):
    overrides = dict(limits or {})
    # Старые описи содержат порог сжатий. Оставляем только статистику.
    overrides.pop("compactions", None)
    if overrides.keys() - LIMITS.keys():
        raise ValueError("Неизвестный счётчик бюджета")
    target = {k: v for k, v in (LIMITS | overrides).items() if v != "unlimited"}
    if any(type(n) is not int or n < 1 for n in target.values()):
        raise ValueError("Укажите положительный целый лимит или строку unlimited")
    spent = counters.get("total", {})
    exhausted = [k for k, v in target.items() if spent.get(k, 0) >= v]
    return {
        "limits": target,
        "exhausted": exhausted,
        "metered": bool(spent.get("calls")),
        "allow_new": not exhausted and not counters.get("malformed", 0),
    }


def measure(sessions=None, start=None, end=None):
    now = datetime.now(MINSK)
    if (start is None) != (end is None):
        raise ValueError("Укажите обе границы интервала")
    start = start or now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = end or now
    if not start.tzinfo or not end.tzinfo or start >= end:
        raise ValueError("Нужен корректный интервал с часовым поясом")
    path = sessions or Path.home() / ".codex/sessions"
    if sessions is None and not path.is_dir():
        return {}, start, end
    return (
        maintenance.usage(path, start, end, live=sessions is None and end == now),
        start,
        end,
    )


def refresh(db, name, program, now):
    entries = memory.apply_events(memory.seed(), db)
    stopped = {}
    for token, payload in db.execute(
        "SELECT ticket,payload FROM tasks WHERE program=? AND state='active'", (name,)
    ).fetchall():
        ticket = json.loads(payload)
        if datetime.fromisoformat(ticket["expires"]) <= now:
            reason = "expired"
        elif not program["budget"]["allow_new"]:
            reason = "budget"
        elif any(
            fingerprint(entries.get(k)) != v for k, v in ticket["versions"].items()
        ):
            reason = "decision_changed"
        elif any(program["scopes"].get(k) != h for k, h in ticket["scopes"].items()):
            reason = "evidence_changed"
        elif now - datetime.fromisoformat(program["observed"]) > timedelta(minutes=30):
            reason = "refresh_required"
        else:
            continue
        stopped[ticket["id"]] = reason
        db.execute("UPDATE tasks SET state=? WHERE ticket=?", (reason, token))
    return stopped


def branch(
    path,
    name,
    action,
    key,
    *,
    depends=(),
    change="",
    prediction="",
    control="",
    minutes=20,
    now=None,
):
    now = now or datetime.now(UTC)
    if not path.exists():
        raise ValueError("Сначала выполните cycle")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='programs'"
        ).fetchone():
            raise ValueError("Сначала выполните cycle")
        row = db.execute(
            "SELECT payload FROM programs WHERE name=?", (name,)
        ).fetchone()
        if not row:
            raise ValueError("Нет среза программы, выполните cycle")
        program = json.loads(row[0])
        refresh(db, name, program, now)
        entries = memory.apply_events(memory.seed(), db)
        if action == "claim":
            if not 1 <= minutes <= 30:
                raise ValueError("Время ветви от 1 до 30 минут")
            if now - datetime.fromisoformat(program["observed"]) > timedelta(
                minutes=30
            ):
                return {"state": "refresh_required"}
            if not program["budget"]["allow_new"]:
                return {"state": "budget"}
            gate = memory.check(entries, key, change, prediction, control)
            if gate["decision"] != "review":
                return {"state": gate["decision"], "prior": gate}
            keys = {key, *depends}
            if not keys <= entries.keys():
                raise ValueError("Неизвестная зависимость")
            active = [
                r[0]
                for r in db.execute(
                    "SELECT question FROM tasks WHERE program=? AND state='active'",
                    (name,),
                )
            ]
            if key in active:
                return {"state": "duplicate"}
            lead = leadership(program.get("lead"), entries)
            if lead and key in lead["pending"]:
                return {"state": "merge_required", "lead": lead}
            # По одному месту на зарегистрированное направление и ведущего.
            # Программы без такого разделения сохраняют прежние три места.
            capacity = max(3, 1 + len(lead["versions"])) if lead else 3
            if len(active) >= capacity:
                return {"state": "capacity"}
            topics = set().union(
                *(program["dependencies"].get(k, ["physics"]) for k in keys)
            )
            token = secrets.token_hex(12)
            ticket = {
                "id": key,
                "review_needed": sorted(
                    k
                    for k in keys
                    if program.get("pending", {}).get(k) == fingerprint(entries[k])
                ),
                "prediction": prediction,
                "control": control,
                "change": change,
                "expires": (now + timedelta(minutes=minutes)).isoformat(),
                "versions": {k: fingerprint(entries[k]) for k in sorted(keys)},
                "scopes": {k: program["scopes"][k] for k in topics},
            }
            db.execute(
                "INSERT INTO tasks VALUES(?,?,?,?,?)",
                (token, name, key, json.dumps(ticket), "active"),
            )
            return {"state": "active", "ticket": token, "prior": gate, **ticket}
        row = db.execute(
            "SELECT state,payload FROM tasks WHERE program=? AND ticket=?", (name, key)
        ).fetchone()
        if row is None:
            raise ValueError("Неизвестный номер ветви")
        state, data = row[0], json.loads(row[1])
        if action == "finish" and state == "active":
            state = "finished"
            db.execute("UPDATE tasks SET state=? WHERE ticket=?", (state, key))
        return {
            "state": state,
            "id": data["id"],
            "expires": data["expires"],
            "updated": [
                entries[k]
                for k, v in data["versions"].items()
                if k in entries and fingerprint(entries[k]) != v
            ],
            "refresh": state in ("evidence_changed", "refresh_required"),
        }


def invalidate(db, now):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='programs'").fetchone():
        for name, payload in db.execute("SELECT name,payload FROM programs").fetchall():
            refresh(db, name, json.loads(payload), now)
