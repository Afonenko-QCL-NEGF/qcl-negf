"""Проверка закрепления Solver и происхождения первичной и повторной сводок."""

import hashlib
import re
import subprocess
from pathlib import Path

from .memory import ROOT, STAGES, read


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def source_digest(root):
    # Контракт _source_tree_identity в runner/src/infrastructure/resources/package_paths.jl.
    paths = ["Project.toml"] + [
        p.relative_to(root).as_posix()
        for d in ("src", "ext", "schema")
        for p in (root / d).rglob("*")
        if p.is_file()
    ]
    h = hashlib.sha256()
    for name in sorted(paths):
        h.update(f"{name}\0{digest(root / name)}\n".encode())
    return h.hexdigest()


def pin(runner=ROOT / "runner"):
    quality = runner / "tools/quality"
    projects = [
        read(p / "Project.toml")["sources"]["QCLNEGF"]
        for p in [runner, runner / "docs", quality]
    ]
    deps = [read(p / "Manifest.toml")["deps"]["QCLNEGF"][0] for p in (runner, quality)]
    revision = deps[0]["repo-rev"]
    tree = deps[0]["git-tree-sha1"]
    url = deps[0]["repo-url"]
    if (
        not all(re.fullmatch(r"[a-f0-9]{40}", x) for x in (revision, tree))
        or any((p["rev"], p["url"]) != (revision, url) for p in projects)
        or any(
            (m["repo-rev"], m["git-tree-sha1"], m["repo-url"]) != (revision, tree, url)
            or "path" in m
            for m in deps
        )
    ):
        raise ValueError("Разошлись Project и Manifest Runner, docs или quality")
    return {"revision": revision, "tree": tree}


def git(core, *args):
    # Только локальные объекты, без загрузки недостающих пакетов.
    return subprocess.run(
        ["git", "--no-lazy-fetch", "--no-optional-locks", "-C", str(core), *args],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )


def gates(entries, core):
    fixed = pin()
    verified = False
    if core and (core / ".git").exists():
        obj = git(core, "rev-parse", "--verify", fixed["revision"] + "^{tree}")
        if not obj.returncode:
            if obj.stdout.strip() != fixed["tree"]:
                raise ValueError("Дерево Solver не соответствует Manifest")
            verified = True
    items = []
    for row in entries.values():
        proof = row.get("evidence")
        if not proof:
            continue
        missing = [
            s for s, p in proof.items() if not (ROOT / p.split("#")[0]).is_file()
        ]
        contained = None
        if verified and "integrated" in proof:
            code = git(
                core, "merge-base", "--is-ancestor", row["commit"], fixed["revision"]
            ).returncode
            contained = {0: True, 1: False}.get(code)
        pending = [
            s
            for s in STAGES
            if s not in proof
            or s in missing
            or (s == "integrated" and contained is not True)
        ]
        items.append(
            {
                "id": row["id"],
                "declared": STAGES[len(proof) - 1],
                "in_pin": contained,
                "missing_sources": missing,
                "first_gap": next(iter(pending), None),
                "next": row["next"],
                "evidence": proof,
            }
        )
    return {"pin": fixed, "tree_verified": verified, "improvements": items}


def output_file(pair, name, *, allow_missing=False):
    part = Path(name)
    if not part.parts or part.anchor or ".." in part.parts or part.as_posix() != name:
        raise ValueError(f"Недопустимый путь в квитанции: {name}")
    path = pair
    for step in part.parts:
        path /= step
        if path.is_symlink():
            raise ValueError(f"Ссылка в квитанции: {name}")
    if allow_missing and not path.exists():
        return None
    if not path.is_file() or not path.resolve().is_relative_to(pair.resolve()):
        raise ValueError(f"Нет обычного файла в паре: {name}")
    return path


def output_stamp(path):
    stat = path.stat()
    return stat.st_size, stat.st_dev, stat.st_ino, stat.st_ctime_ns, stat.st_mtime_ns


def verify_outputs(pair, outputs, names, *, stamps=None):
    hashes = {}
    for name in names:
        path = output_file(pair, name)
        if stamps is not None:
            stamp = output_stamp(path)
        hashes[name] = digest(path)
        if hashes[name] != outputs.get(name):
            raise ValueError(f"Файл не соответствует квитанции: {name}")
        if stamps is not None:
            if output_stamp(path) != stamp:
                raise ValueError(f"Файл изменился во время сверки: {name}")
            stamps[name] = stamp
    return hashes


def compare_summaries(pair, core, *, full=False, stamps=None):
    # Многогигабайтные матрицы читаем только по запросу.
    receipt_file = output_file(pair, "receipt.toml")
    receipt_hash = digest(receipt_file)
    outputs = read(receipt_file)["outputs"]
    names = ("check.toml", "primary/summary.toml", "replay/summary.toml")
    hashes = verify_outputs(pair, outputs, names, stamps=stamps)
    if full:
        verify_outputs(pair, outputs, outputs.keys() - hashes.keys(), stamps=stamps)
    if digest(receipt_file) != receipt_hash:
        raise ValueError("Квитанция изменилась во время проверки")
    docs = [read(pair / n) for n in names]

    # После решения паспорт дополняется квадратурами и проекционными потерями.
    def extends(plan, actual):
        if isinstance(plan, dict):
            return isinstance(actual, dict) and all(
                k in actual and extends(v, actual[k]) for k, v in plan.items()
            )
        return plan == actual

    passport = docs[0]["passport"]
    if (
        not extends(passport, docs[1]["passport"])
        or docs[1]["passport"] != docs[2]["passport"]
    ):
        raise ValueError("Разошлись паспорта исходной пары")
    if (
        not passport["faces_nm"]
        or not 0 <= passport["error_nm"] <= passport["tolerance_nm"]
    ):
        raise ValueError("Грани не подтверждены")
    for key in (
        "input_sha256",
        "source_identity",
        "configuration",
        "measure",
        "execution_options",
    ):
        if any(d[key] != docs[0][key] for d in docs[1:]):
            raise ValueError(f"Изменено между планом и повтором: {key}")
    doc = docs[0]
    trees = {
        p: doc["source_identity"][p]["source_tree_sha256"] for p in ("core", "runner")
    }
    match = {
        p: source_digest(path) == trees[p]
        if path and (path / "Project.toml").is_file()
        else None
        for p, path in (("runner", ROOT / "runner"), ("core", core))
    }
    return {
        "hashes": hashes,
        "receipt_sha256": receipt_hash,
        "verified_outputs": len(outputs) if full else len(hashes),
        "declared_outputs": len(outputs),
        "source_trees": trees,
        "same_as_checkout": match,
        "execution_options": doc["execution_options"],
        "input_sha256": doc["input_sha256"],
    }
