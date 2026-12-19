"""Локальная ревизия без выполнения исследовательских скриптов и выдачи текста чатов."""

import hashlib
import json
import os
import re
import stat
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from .memory import ROOT

SKIP = {
    ".git",
    ".venv",
    ".julia",
    "__pycache__",
    "packages",
    "artifacts",
    "compiled",
    "registries",
    "vendor",
    "node_modules",
    "lib",
    "site-packages",
    "dist-packages",
    "library",
    "src",
    "test",
    "tests",
    "integration",
    "runner",
    "QCLNEGF.jl",
    "qcl-negf",
    "numpy",
    "scipy",
    "matplotlib",
    "pip",
    "uv",
    "dist",
    "deps",
}
EXT = {
    ".jl",
    ".py",
    ".sh",
    ".bash",
    ".ps1",
    ".cmd",
    ".bat",
    ".awk",
    ".js",
    ".mjs",
    ".zsh",
    ".psm1",
}
OWNERS = {
    "Runner": r"QCLNEGFRunner\.(run_equilibrium|main)|QCL_GEOMETRY|checkpoint_sha256",
    "Solver": r"\b_field_(?:map|iterate|spectral|kinetic|chain|scattering)\w*!?\(",
    "Analysis": r"assess-bdd|verify-equilibrium|qcl_negf_results|np\.fromfile\(",
    "lab": r"condor_(submit|q|history|status)\b|QCLPhysicsKey|job\.submit|/proc/stat|Get-Process",
}


def audit(folder, limit=8):
    if not folder.is_dir() or folder.is_symlink() or not 1 <= limit <= 50:
        raise ValueError("Нужны каталог без символьной ссылки и предел от 1 до 50")
    copies = Counter()
    examples = {}
    groups = defaultdict(list)
    names = defaultdict(set)
    owners = defaultdict(set)
    counts = Counter()
    skipped = Counter()
    for root, dirs, files in os.walk(folder, onerror=raise_error):
        dirs[:] = sorted(
            d
            for d in dirs
            if d not in SKIP and "depot" not in d and not (Path(root) / d).is_symlink()
        )
        for name in sorted(files):
            path = Path(root) / name
            ext = path.suffix.lower()
            if ext and ext not in EXT:
                continue
            meta = path.lstat()
            if not stat.S_ISREG(meta.st_mode):
                skipped["non_regular"] += 1
                continue
            if meta.st_size > 8 * 2**20:
                skipped["too_large"] += 1
                continue
            with path.open("rb") as stream:
                if not ext:
                    if stream.read(2) != b"#!":
                        continue
                    stream.seek(0)
                data = stream.read()
            h = hashlib.sha256(data).hexdigest()
            names[name].add(h)
            copies[h] += 1
            if copies[h] > 1:
                continue
            examples[h] = path.relative_to(folder).as_posix()
            counts[ext or "#!"] += 1
            text = data.decode("utf-8", errors="replace")
            for owner, pattern in OWNERS.items():
                if re.search(pattern, text):
                    owners[owner].add(h)
            lines = [
                (i, x.strip())
                for i, x in enumerate(text.splitlines(), 1)
                if x.strip() and not x.lstrip().startswith("#")
            ]
            for i in range(len(lines) - 7):
                block = "\n".join(x for _, x in lines[i : i + 8])
                key = hashlib.blake2b(block.encode(), digest_size=16).digest()
                if not groups[key] or groups[key][-1][0] != h:
                    groups[key].append((h, lines[i][0]))
    repeated = {h for g in groups.values() if len(g) > 1 for h, _ in g}
    candidates = []
    for owner, hashes in owners.items():
        seen = set()
        for g in sorted(groups.values(), key=len, reverse=True):
            matches = [(h, i) for h, i in g if h in hashes]
            if len(matches) < 2 or all(h in seen for h, _ in matches):
                continue
            seen.update(h for h, _ in matches)
            candidates.append(
                {
                    "owner": owner,
                    "variants": len(matches),
                    "examples": [f"{examples[h]}:{i}" for h, i in matches[:2]],
                }
            )
            if (
                len(seen) >= len(hashes & repeated)
                or sum(c["owner"] == owner for c in candidates) >= limit
            ):
                break
    return {
        "files": sum(copies.values()),
        "unique": len(copies),
        "repeated": len(repeated),
        "exact_copies": sum(copies.values()) - len(copies),
        "languages": dict(counts),
        "block_lines": 8,
        "skipped": dict(skipped),
        "owners": {k: len(v & repeated) for k, v in owners.items()},
        "variants": dict(
            Counter({k: len(v) for k, v in names.items() if len(v) > 1}).most_common(
                limit
            )
        ),
        "candidates": sorted(candidates, key=lambda x: -x["variants"])[:limit],
    }


def raise_error(err):
    raise err


def usage(folder, begin, end, project=ROOT, *, live=False):
    if begin.tzinfo is None or end.tzinfo is None or begin >= end:
        raise ValueError("Укажите начало и конец с часовым поясом")
    if not folder.is_dir():
        raise ValueError("Нет каталога сессий")
    seen = set()
    counts = defaultdict(Counter)
    agents = defaultdict(set)
    malformed = 0
    for p in sorted(folder.rglob("*.jsonl")):
        if p.is_symlink() or not p.is_file():
            continue
        if live and p.stat().st_mtime < begin.timestamp():
            continue
        with p.open("rb") as stream:
            try:
                meta = json.loads(next(stream))["payload"]
            except (StopIteration, KeyError, ValueError):
                continue
            source = meta.get("thread_source")
            if meta.get("cwd") != str(project.resolve()) or source not in (
                "user",
                "agent_created_thread",
                "subagent",
            ):
                continue
            if datetime.fromisoformat(meta["timestamp"]) >= end:
                continue
            role = "branch" if source == "subagent" else "lead"
            for i, l in enumerate(stream, 1):
                # Только заголовок записи, тексты команд и сообщений не разбираются.
                if (
                    b'"token_usage_record"' not in l[:145]
                    and b'"compacted"' not in l[:145]
                ):
                    continue
                try:
                    d = json.loads(l)
                    t = datetime.fromisoformat(d["timestamp"])
                except (KeyError, ValueError):
                    malformed += 1
                    continue
                if not begin <= t < end:
                    continue
                if d["type"] == "compacted" and i > (
                    meta.get("subagent_history_start_ordinal") or 0
                ):
                    counts[role]["compactions"] += 1
                if d["type"] != "token_usage_record":
                    continue
                item = d["payload"]
                if item["thread_id"] != meta["id"] or item["response_id"] in seen:
                    continue
                seen.add(item["response_id"])
                agents[role].add(meta["id"])
                u = item["usage"]
                counts[role].update(
                    calls=1,
                    uncached=u["input_tokens"] - u.get("cached_input_tokens", 0),
                    output=u["output_tokens"],
                    cached=u.get("cached_input_tokens", 0),
                )
    total = sum(counts.values(), Counter())
    return {
        "start": begin.isoformat(),
        "end": end.isoformat(),
        "malformed": malformed,
        "threads": {k: len(v) for k, v in agents.items()},
        "roles": {k: dict(v) for k, v in counts.items()},
        "total": dict(total),
    }
