"""Версионированные решения и ограниченный поиск по первоисточникам."""

import hashlib
import json
import re
import sqlite3
import tomllib
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BOOK = ROOT / "research" / "knowledge" / "cases.toml"
DB = ROOT / ".build" / "research" / "memory.sqlite3"
STAGES = ("experiment", "direct", "integrated", "paired", "independent")
REQUIRED = {"id", "status", "scope", "finding", "next", "sources"}
OPTIONAL = {
    "previous",
    "hypothesis",
    "prediction",
    "change",
    "control",
    "evidence",
    "commit",
}


def read(path):
    with path.open("rb") as stream:
        return tomllib.load(stream)


def fingerprint(row):
    return hashlib.sha256(
        json.dumps(row, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def validate(row):
    if not REQUIRED <= row.keys() or row.keys() - REQUIRED - OPTIONAL:
        raise ValueError(f"Неполная или неизвестная структура записи {row.get('id')}")
    for k in row.keys() - {"sources", "evidence"}:
        if not isinstance(row[k], str) or not row[k].strip():
            raise ValueError(f"Пустое поле {k}")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", row["id"]):
        raise ValueError("Недопустимый ID")
    if row["status"] not in ("open", "excluded", "established"):
        raise ValueError("Неизвестный статус")
    if not isinstance(row["sources"], list) or not row["sources"]:
        raise ValueError("Нужны источники")
    for path in row["sources"]:
        if (
            not isinstance(path, str)
            or not path
            or Path(path).is_absolute()
            or ".." in Path(path).parts
        ):
            raise ValueError("Нужны относительные ссылки от корня")
    proof = row.get("evidence", {})
    if (
        ("evidence" in row and not proof)
        or not isinstance(proof, dict)
        or set(proof) != set(STAGES[: len(proof)])
        or len(proof) > len(STAGES)
    ):
        raise ValueError("Пропущена стадия внедрения")
    if any(v not in row["sources"] for v in proof.values()):
        raise ValueError("Свидетельства должны быть в sources")
    if "integrated" in proof and not re.fullmatch(
        "[0-9a-f]{40}", row.get("commit", "")
    ):
        raise ValueError("Укажите полный коммит внедрения в Solver")
    return row


def seed():
    result = {}
    for entry in read(BOOK)["case"]:
        k = validate(entry)["id"]
        if k in result:
            raise ValueError(f"Неоднозначная запись {k}")
        result[k] = entry
    return result


def apply_events(entries, db):
    for (value,) in db.execute("SELECT payload FROM events ORDER BY seq"):
        row = validate(json.loads(value))
        previous = entries.get(row["id"])
        if row.get("previous") != (fingerprint(previous) if previous else None):
            raise ValueError(
                f"Разошлась история {row['id']}. Сопоставьте версии до продолжения."
            )
        entries[row["id"]] = row
    return entries


def load(path=DB):
    entries = seed()
    if path.exists():
        with closing(
            sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        ) as db:
            apply_events(entries, db)
    return entries


def record(row, path=DB):
    validate(row)
    for s in row["sources"]:
        if not (ROOT / s.split("#")[0]).is_file():
            raise ValueError(f"Отсутствует источник {s}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY, ts TEXT, payload TEXT)"
        )
        old = apply_events(seed(), db).get(row["id"])
        if old == row:
            return fingerprint(old)
        if row.get("previous") != (fingerprint(old) if old else None):
            raise ValueError(
                "Изменена предыдущая версия. Сначала выполните find с --json."
            )
        if old and old["status"] != "open":
            reasons = (row.get(k, "") for k in ("change", "prediction", "control"))
            if check({old["id"]: old}, old["id"], *reasons)["decision"] != "review":
                raise ValueError("Для пересмотра нужны change, prediction и control")
        db.execute(
            "INSERT INTO events(ts, payload) VALUES(?, ?)",
            (datetime.now(UTC).isoformat(), json.dumps(row, ensure_ascii=False)),
        )
        from .coordination import invalidate

        invalidate(db, datetime.now(UTC))
    return fingerprint(row)


def operations(query):
    words = re.findall(r"[\w.-]+", query.casefold())
    matched = []
    for row in read(BOOK.with_name("operations.toml"))["operation"]:
        if any(word.startswith(key) for word in words for key in row["keywords"]):
            matched.append({k: row[k] for k in ("command", "source")})
    return matched


def check(entries, name, change="", prediction="", control=""):
    modules = operations(f"{name} {change} {prediction} {control}")
    row = entries.get(name)
    if row is None:
        return {
            "id": name,
            "decision": "unknown",
            "operations": modules,
            "reason": "Ищите совпадения по механизму и входу",
        }
    ready = all(s.strip() for s in (change, prediction, control))
    if ready and len({s.strip().casefold() for s in (change, prediction, control)}) < 3:
        raise ValueError("Изменение, прогноз и контроль должны различаться")
    return {
        "id": name,
        "decision": "review" if ready else "reuse",
        "operations": modules,
        "scope": row["scope"],
        "finding": row["finding"],
        "next": row["next"],
        "sources": row["sources"],
        "change": change,
        "prediction": prediction,
        "control": control,
    }


def find(entries, query, limit=5):
    terms = query.lower().split()
    if not terms or not 1 <= limit <= 30:
        raise ValueError("Нужны запрос и предел от 1 до 30")

    def matches(s):
        return all(t in s for t in terms)

    hits = []
    for row in entries.values():
        if matches(json.dumps(row, ensure_ascii=False).lower()):
            hits.append({**row, "version": fingerprint(row)})
    hits.sort(key=lambda r: r["id"] != query)
    sources = []
    docs = ROOT / "research"
    for p in sorted(docs.rglob("*.md")):
        if p.is_symlink() or "active" in p.relative_to(docs).parts:
            continue
        heading = ""
        for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if line.startswith("#"):
                heading = line.lstrip("# ").strip()
            if matches(line.lower()):
                index = max(0, line.lower().find(terms[0]) - 75)
                sources.append(
                    {
                        "path": str(p.relative_to(ROOT)),
                        "line": i,
                        "section": heading[:110],
                        "excerpt": line[index : index + 210],
                    }
                )
                break
    return {
        "matches": hits[:limit],
        "operations": operations(query)[:limit],
        "documents": sources[:limit],
        "matched": len(hits),
        "documents_matched": len(sources),
    }


def track(report, entries, path=DB, *, on_update=None):
    """Атомарно сравнить с последним срезом этой программы. Без повторной записи."""
    result = report["review"]
    stamp = datetime.fromisoformat(result["as_of"])
    if stamp.tzinfo is None:
        raise ValueError("У среза нет часового пояса")
    name = result["name"]
    # Объём сверки зависит от --verify-files. Идентичность файлов задают
    # сама квитанция и её хеш, а реализации — деревья исходников и ревизии.
    provenance = dict(result.get("provenance") or {})
    provenance.pop("verified_outputs", None)
    sections = {
        "физика": fingerprint(
            {
                k: result[k]
                for k in ("attempts", "fields", "counts", "pairs", "acceptance")
            }
        ),
        "внедрение": fingerprint(
            {"gates": report["gates"], "provenance": provenance or None}
        ),
        "решения": fingerprint(entries),
    }
    for k, title in (
        ("audit", "скрипты"),
        ("plan", "план"),
        ("pool", "ресурсы"),
        ("incident", "события"),
        ("identity", "идентификация"),
        ("reports", "источники"),
    ):
        if k in result:
            sections[title] = fingerprint(result[k])
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY, ts TEXT, payload TEXT)"
        )
        if apply_events(seed(), db) != entries:
            raise ValueError("Решение изменилось при чтении, повторите сводку")
        db.execute(
            "CREATE TABLE IF NOT EXISTS snapshots(seq INTEGER PRIMARY KEY, name TEXT, as_of TEXT, sections TEXT)"
        )
        old = db.execute(
            "SELECT as_of,sections FROM snapshots WHERE name=? ORDER BY seq DESC LIMIT 1",
            (name,),
        ).fetchone()
        if old and datetime.fromisoformat(old[0]) > stamp:
            raise ValueError(
                "Уже зарегистрирован более поздний срез. Для истории используйте review без --track"
            )
        prior = json.loads(old[1]) if old else {}
        if on_update:
            report["cycle"] = on_update(db)
            sections["бюджет"] = fingerprint(report["cycle"]["budget"])
        elif "бюджет" in prior:
            sections["бюджет"] = prior["бюджет"]
        if "идентификация" not in sections and "идентификация" in prior:
            sections["идентификация"] = prior["идентификация"]
        changed = sorted(
            k for k in prior.keys() | sections.keys() if prior.get(k) != sections.get(k)
        )
        if changed or not old or old[0] != result["as_of"]:
            db.execute(
                "INSERT INTO snapshots(name,as_of,sections) VALUES(?,?,?)",
                (name, result["as_of"], json.dumps(sections, ensure_ascii=False)),
            )
    return {"previous_as_of": old[0] if old else None, "changed": changed}
