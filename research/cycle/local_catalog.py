"""Локальные выкладки HTCondor вне стандартного приёма пар БДД."""

import hashlib
import os
import re
from pathlib import Path

from . import pool_catalog
from .evidence import output_file
from .maintenance import raise_error
from .memory import fingerprint

IDS = {"jobid.txt", "job.log"}
RECEIPTS = {"receipt.toml", "result/receipt.toml", r"result\receipt.toml"}
MARKERS = IDS | RECEIPTS | {"receipt", "submitted", "summary.toml", "transport.toml"}


def _folders(root):
    root = root.absolute()
    if not root.is_dir() or root.resolve() != root:
        raise ValueError(f"Нужен локальный каталог без ссылок: {root}")
    for base, dirs, names in os.walk(root, onerror=raise_error):
        folder = Path(base)
        dirs[:] = sorted(
            name
            for name in dirs
            if not name.startswith(".")
            and name.lower() not in pool_catalog.SKIP
            and not (folder / name).is_symlink()
        )
        markers = MARKERS.intersection(names)
        if "result" in dirs:
            markers.add("result/receipt.toml")
        if any(
            (folder / n).is_file() and not (folder / n).is_symlink() for n in markers
        ):
            # Вложенные квитанции относятся к той же группе файлов.
            dirs.clear()
            yield folder


def _numbers(folder, name, sha=None):
    path = output_file(folder, name)
    with path.open("rb") as stream:
        data = stream.read(pool_catalog.MAX_BYTES + 1)
    if len(data) > pool_catalog.MAX_BYTES or (
        sha and hashlib.sha256(data).hexdigest() != sha
    ):
        raise ValueError("unverified job id")
    if path.name == "job.log":
        for job, proc in re.findall(
            rb"(?m)^000[ \t]+\((\d{1,10})\.(\d{1,10})\.\d+\)", data
        ):
            yield int(job), int(proc)
    else:
        # condor_submit -terse печатает и одиночный процесс как диапазон.
        pair = rb"\d{1,10}\.\d{1,10}"
        if not data.strip():
            raise ValueError("empty job id")
        for line in data.strip().splitlines():
            if not re.fullmatch(pair + rb"(?:\s*-\s*" + pair + rb")?", line.strip()):
                raise ValueError("invalid job id")
            for item in line.split(b"-"):
                job, proc = item.split(b".")
                yield int(job), int(proc)


def job_identity(folder):
    """Привязать квитанцию к процессу, только если все доступные номера согласны."""
    jobs = set()
    try:
        for name in IDS:
            if (folder / name).is_file():
                jobs.update(_numbers(folder, name))
    except (ValueError, OSError):
        return {}
    if len(jobs) != 1:
        return {}
    job, proc = jobs.pop()
    return {"job": job, "proc": proc}


def _stamp(folder):
    """Лишь признаки изменения, не подтверждение хешей содержимого."""
    digest = hashlib.sha256(b"local-catalog-v3")
    for base, dirs, names, fd in os.fwalk(folder, onerror=raise_error):
        dirs[:] = sorted(
            d
            for d in dirs
            if not d.startswith(".") and d.lower() not in pool_catalog.SKIP
        )
        for name in sorted(names):
            if not name.startswith("."):
                st = os.stat(name, dir_fd=fd, follow_symlinks=False)
                data = (
                    base,
                    name,
                    st.st_dev,
                    st.st_ino,
                    st.st_size,
                    st.st_mtime_ns,
                    st.st_ctime_ns,
                )
                digest.update(repr(data).encode())
    return digest.hexdigest()


def entries(root: Path, known=None, *, unchanged=None):
    """Номер принадлежит группе только при единственной согласованной записи."""
    for folder in _folders(root):
        stamp = _stamp(folder)
        if known and known.get(str(folder)) == stamp:
            if unchanged is not None:
                unchanged[str(folder)] = stamp
            continue
        listing = pool_catalog.inspect_files(folder)
        files = listing["files"]
        metadata = {"stamp": stamp}
        if "identity" in listing:
            metadata["identity"] = listing["identity"]
        numbers, receipts = set(), set()
        issues = [listing["incomplete"]] if "incomplete" in listing else []
        identified = identity_error = False
        for row in files:
            name = row["path"]
            if (
                name in RECEIPTS
                and row.get("sha256")
                and row["state"] in ("observed", "verified")
            ):
                receipts.add(row["sha256"])
            if Path(name).name in IDS:
                try:
                    if not row.get("sha256") or row["state"] in ("missing", "declared"):
                        raise ValueError("unreadable job id")
                    found = set(_numbers(folder, name, row["sha256"]))
                    numbers.update(found)
                    if name in IDS and found:
                        identified = True
                except (ValueError, OSError) as exc:
                    identity_error = True
                    issues.append(f"{name}: {exc}")
        if len(receipts) == 1:
            metadata["receipt_sha256"] = receipts.pop()
        elif receipts:
            issues.append("ambiguous receipt")
        identity = {}
        if identified and len(numbers) == 1 and not identity_error:
            job, proc = numbers.pop()
            identity.update(job=job, proc=proc)
        elif numbers:
            metadata["job_candidates"] = [f"{j}.{p}" for j, p in sorted(numbers)]
            issues.append("ambiguous job id")
        elif any(f["path"] == "submitted" for f in files):
            issues.append("submitted without job id")
        if issues:
            metadata["incomplete"] = " | ".join(issues)
        yield {
            "key": "local:" + fingerprint(str(folder)),
            "root": str(folder),
            "state": "incomplete" if issues else "observed",
            "metadata": metadata,
            "files": files,
            **identity,
        }
