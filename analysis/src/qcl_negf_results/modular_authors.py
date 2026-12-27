"""Проверка явных ссылок study → каталог → исходные файлы в порядке наложения."""
from __future__ import annotations

import hashlib
from pathlib import Path, PureWindowsPath
import re

from .equilibrium import _require
from .equilibrium_bdd_checkpoint import _digest


def _literal(s):
    if len(s) >= 2 and s[0] in ("'", '"') and s[-1] == s[0]:
        s = s[1:-1]
    _require(re.fullmatch(r"[a-zA-Z0-9._/-]+", s), "modular author literal")
    return s


def _source_name(s):
    """Абсолютный путь с исходной машины годится только для сверки имени."""
    bare = s[1:-1] if len(s) >= 2 and s[0] in ("'", '"') and s[-1] == s[0] else s
    if bare.startswith("/"):
        return bare
    if PureWindowsPath(bare).is_absolute():
        return PureWindowsPath(bare).as_posix()
    return _literal(s)


def _lines(raw):
    # Только блочные записи с явными ссылками. Не интерпретируем YAML-теги и алиасы.
    result = []
    for line in raw.decode("utf-8-sig").splitlines():
        line = line.partition("#")[0].rstrip()
        if line and line != "---":
            _require("\t" not in line, "modular author indentation")
            result.append((len(line)-len(line.lstrip()), line.lstrip()))
    return result


def _fields(lines):
    """Выделить один уровень отступа, сохраняя блоки списков и вложенных полей."""
    out = {}
    offset = lines[0][0]
    for indent, line in lines:
        _require(indent >= offset, "modular author block")
        if indent == offset and not line.startswith("- "):
            name, sep, value = line.partition(":")
            name = _literal(name.strip())
            _require(sep and name not in out, "modular author key")
            children = []
            out[name] = value.strip(), children
        else:
            _require(out, "modular author list")
            children.append((indent, line))
    return out


def _value(fields, key):
    value, children = fields[key]
    _require(not children, "modular author scalar")
    return _literal(value)


def _block(fields, key):
    value, children = fields[key]
    _require(not value and children, "modular author block "+key)
    return children


def _path(folder, name):
    rel = Path(name)
    _require(not rel.is_absolute() and rel.suffix.lower() in (".yaml", ".yml", ".json"),
             "modular author path")
    path = folder / rel
    _require(path.is_file() and not path.is_symlink(), "modular author file")
    return path.resolve()


def _entries(lines):
    entries = []
    first = lines[0][0]
    for depth, item in lines:
        if depth == first:
            _require(item.startswith("- "), "modular author catalog list")
            entries.append([(depth+2, item[2:])])
        else:
            _require(entries and depth == first+2, "modular author catalog entry")
            entries[-1].append((depth, item))
    for entry in entries:
        fields = _fields(entry)
        _require(fields.keys() == {"path", "sha256"}, "modular author catalog fields")
        yield _value(fields, "path"), _value(fields, "sha256")


def author_chain(study, passport):
    """Проверить идентичность файлов. Раскрытие физических переопределений остаётся в Runner."""
    receipts = passport["author_inputs"]
    for row in receipts:
        _digest(row["sha256"])
    raw = study.read_bytes()
    _require(hashlib.sha256(raw).hexdigest() == passport["study_sha256"], "modular study SHA-256")
    if not any("name" in row for row in receipts) and "device" not in passport and b"configuration" not in raw:
        return (), dict(status="unavailable", reason="missing_author_names")
    doc = _fields(_lines(raw))
    _require(_value(doc, "schema") == "qcl-negf-study-v2", "modular author study schema")
    config = _fields(_block(doc, "configuration"))
    sources = []
    folder = study.parent
    report = dict(status="checked", count=len(receipts))
    if "device" in config or "catalog" in config:
        name = _value(config, "device")
        _require("sources" not in config and name == passport["device"], "modular author device")
        catalog = _path(folder, _value(config, "catalog"))
        raw = catalog.read_bytes()
        report.update(device=name, catalog_sha256=hashlib.sha256(raw).hexdigest())
        sources.append((catalog, report["catalog_sha256"]))
        fields = _fields(_lines(raw))
        _require(_value(fields, "schema") == "qcl-negf-device-catalog-v1", "modular author catalog schema")
        devices = _fields(_block(fields, "devices"))
        rows = list(_entries(_block(devices, name)))
        folder = catalog.parent
    else:
        _require(not passport.get("device"), "modular author unexpected device")
        rows = []
        for _, line in _block(config, "sources"):
            _require(line.startswith("- "), "modular author source list")
            rows.append((_source_name(line[2:]), None))

    _require(len(rows) == len(receipts), "modular author input count")
    seen = set()
    for (name, declared), row in zip(rows, receipts, strict=True):
        digest = row["sha256"]
        _require(Path(name).name == row["name"] and (declared is None or digest == declared),
                 "modular author receipt")
        if declared is None and (Path(name).is_absolute() or PureWindowsPath(name).is_absolute()):
            report.update(status="partial", reason="absolute_author_paths")
            report.setdefault("unverified", []).append(row["name"])
            continue
        path = _path(folder, name)
        _require(path not in seen and hashlib.sha256(path.read_bytes()).hexdigest() == digest,
                 "modular author SHA-256")
        seen.add(path)
        sources.append((path, digest))
    return tuple(sources), report
