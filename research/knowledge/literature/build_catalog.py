"""Проверка каталога и выпуск указателей. Основа — build_catalog.py из 1032ec1."""
import argparse
import json
import re
from collections import Counter
from datetime import date
from pathlib import Path
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parent
STATUS = {
    "read_full": "текст",
    "abstract_only": "аннотация",
    "metadata_only": "метаданные",
    "unavailable": "нет доступа",
}
FIELDS = set(
    "id authors title year venue doi arxiv url full_text_url access checked_on "
    "topics locator annotation rights version_relation inspection_extent".split()
)
REVIEWS = {
    "current.md": "Точность тока",
    "nonlinear.md": "Нелинейные методы",
    "quadrature.md": "Квадратуры и дисперсия",
    "dyson.md": "Уравнение Дайсона",
    "modes.md": "Заполнения и релаксация",
    "developers.md": "Практика разработчиков",
    "open-code.md": "Открытый код",
    "devices.md": "Проверка на приборе",
    "../../archive/s27x/sources.md": "Разбор S27X",
}


def read_catalog():
    records = []
    identifiers = set()
    for line in (ROOT / "catalog.jsonl").read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if not FIELDS <= row.keys() or row["access"] not in STATUS:
            raise ValueError(f"Недостаточно данных в {row.get('id')}")
        key = row["id"]
        date.fromisoformat(row["checked_on"])
        if not re.fullmatch(r"[a-z0-9-]+", key):
            raise ValueError(f"Неверный ID {key}")
        for field in ("authors", "topics", "title", "annotation", "locator", "inspection_extent"):
            if not row[field]:
                raise ValueError(f"{key} — нет {field}")
        for field in ("url", "full_text_url"):
            if not row[field] and field == "full_text_url" and row["access"] != "read_full":
                continue
            url = urlparse(row[field] or "")
            if url.scheme != "https" or not url.netloc:
                raise ValueError(f"{key} — проверить {field}")
        for field in ("id", "doi", "arxiv"):
            if row[field]:
                value = row[field].casefold()
                if field == "arxiv":
                    value = re.sub(r"v\d+$", "", value)
                if (field, value) in identifiers:
                    raise ValueError(f"Повтор {field} {value}")
                identifiers.add((field, value))
        if row.get("review") and row["review"] not in REVIEWS:
            raise ValueError(f"{key} — неизвестный раздел")
        records.append(row)
    for name in REVIEWS:
        body = (ROOT / name).read_text(encoding="utf-8")
        if name.startswith("../"):
            continue
        cards = re.findall(r"^### ([a-z0-9-]+) · ", body, re.M)
        mapped = [r["id"] for r in records if r.get("review") == name]
        if sorted(cards) != sorted(mapped):
            raise ValueError(f"Проверить привязку карточек в {name}: {set(cards) ^ set(mapped)}")
    return records


def bibtex(records):
    blocks = []
    for row in records:
        kind = "article" if row["year"] and row["doi"] else "misc"
        if row["id"] in {"gautschi1993-rational", "johansson2018-ball", "takagi2020"}:
            kind = "incollection"
        venue = {"article": "journal", "incollection": "booktitle"}.get(kind, "howpublished")
        authors = " and ".join(row["authors"])
        if not row["year"] and len(row["authors"]) == 1:
            authors = "{" + authors + "}"
        fields = {
            "author": authors,
            "title": "{" + row["title"] + "}",
            "year": row["year"],
            venue: row["venue"],
            "doi": row["doi"],
            "eprint": row["arxiv"],
            "archivePrefix": "arXiv" if row["arxiv"] else None,
            "url": row["url"],
        }
        lines = [f"  {k} = {{{v}}}" for k, v in fields.items() if v]
        blocks.append(f"@{kind}{{{row['id']},\n" + ",\n".join(lines) + "\n}")
    return "\n\n".join(blocks) + "\n"


def index(records):
    lines = [
        "# Указатель источников и выводов",
        "",
        "[Как пользоваться библиотекой](README.md) · [BibTeX](catalog.bib) · [Данные](catalog.jsonl)",
        "",
        "Статус «текст» означает доступ к тексту и проверку указанного места. "
        "Объём чтения и версия указаны в данных. Для поиска по каталогу используйте ID, "
        "фамилию или DOI. Даты относятся к указанным версиям источников.",
    ]
    for file, section in [*REVIEWS.items(), (None, "Другие материалы прежнего каталога")]:
        rows = [r for r in records if r.get("review") == file]
        label = f"[{section}]({file})" if file else section
        lines.extend(["", f"## {label}", ""])
        for r in sorted(rows, key=lambda x: x["id"]):
            url = r["url"]
            full = r["full_text_url"]
            title = r["title"].replace("[", r"\[").replace("]", r"\]")
            head = f"### {r['id']}"
            link = f"[{title}]({url})"
            if full and full != url:
                link += f" · [Текст]({full})"
            if r["doi"]:
                link += " · " + r["doi"]
            authors = ", ".join(r["authors"])
            year = r["year"] or "без даты"
            lines.extend([
                head, "", link, "",
                f"{authors} ({year}) · {STATUS[r['access']]} · {r['locator']}",
                "", r["annotation"], "",
            ])
    return "\n".join(lines).strip() + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="Пересобрать оба указателя")
    records = read_catalog()
    write = parser.parse_args().write
    for name, content in [("catalog.bib", bibtex(records)), ("index.md", index(records))]:
        path = ROOT / name
        if write:
            path.write_text(content, encoding="utf-8")
        elif path.read_text(encoding="utf-8") != content:
            raise ValueError(f"{name} расходится с catalog.jsonl")
    print(len(records), "карточек", dict(Counter(r["access"] for r in records)))


if __name__ == "__main__":
    main()
