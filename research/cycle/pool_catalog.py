"""Лёгкая выборка HTCondor. Код передаётся по stdin только при включённом опросе."""

import hashlib
import json
import os
import re
import stat
import subprocess
import time
import tomllib
from pathlib import Path

RUNS = Path.home() / "research/runs"
ACTIVE = Path.home() / "research/active"
FIELDS = (
    "Iwd,ClusterId,ProcId,GlobalJobId,JobStatus,QDate,JobStartDate,EnteredCurrentStatus,"
    "CompletionDate,NumJobStarts,ExitBySignal,ExitCode,ExitSignal,RemoteWallClockTime,"
    "RemoteUserCpu,RemoteSysCpu,ResidentSetSize,MemoryUsage,DiskUsage,HoldReasonCode,"
    "HoldReasonSubCode,RemoteHost,LastRemoteHost,RequestCpus,RequestMemory,RequestDisk,"
    "JobCurrentStartDate,QCLAttempt,QCLFamily,QCLHypothesis,QCLProblemKey,QCLMethodKey,"
    "QCLImplementationKey,QCLPhysicsKey,Cmd,UserLog,DAGManJobId,DAGNodeName"
)
SKIP = {
    "env",
    "env-analysis",
    "venv",
    "packages",
    "depot",
    "py",
    "solver",
    "qclnegf",
    "runner",
    "analysis",
    "node_modules",
    "inputs",
    "input",
    "sources",
    "src",
    "__pycache__",
    "portable",
    "julia",
    "registries",
    "artifacts",
}
CHECKSUMS = {"receipt", "tests.log", "matrices.sha256", "stages.sha256", "sent.sha256"}
MANIFESTS = CHECKSUMS | {"receipt.toml", "summary.toml", "transport.toml"}
TRANSPORT_FILES = {"bdd_fresh_n.bin", "bdd_fresh_p.bin", "bdd_fresh_U.bin"}
LIGHT = {".toml", ".json", ".log", ".time", ".txt", ".sha256", ".submit", ".rev"}
MAX_BYTES = 1024 * 1024


def _claims(name, data, identity):
    text = data.decode()
    if name in CHECKSUMS:
        for line in text.splitlines():
            match = re.fullmatch(r"([0-9a-fA-F]{64}) [ *](.+)", line)
            if match:
                yield match[2], match[1]
            elif name != "tests.log" and line.strip():
                raise ValueError("invalid sha256sum")
        return
    info = tomllib.loads(text)
    for key in ("input_sha256", "job_sha256", "restart_sha256"):
        digest = info.get(key)
        if isinstance(digest, str) and re.fullmatch("[0-9a-f]{64}", digest):
            values = identity.setdefault(key, [])
            if digest not in values:
                values.append(digest)
    if name == "receipt.toml":
        yield from info["outputs"].items()
    elif name == "transport.toml":
        if info.get("schema") == "qcl-negf-bdd-transport/v1":
            yield "summary.toml", info["summary_sha256"]
            yield "causal.toml", info["causal_sha256"]
    else:
        for stem, row in info.get("mode_files", {}).items():
            yield stem + ".bin", row["sha256"]


def inspect_files(root: Path, *, dag=None) -> dict:
    """Обходит только каталог опыта. SHA матриц и архивов берутся из описей."""
    folder = Path(root).absolute()
    files, claims, problems, packed, identity = {}, {}, [], {}, {}
    # Отдельная квота сохраняет место для описей в конце обхода.
    budget = {True: 14 * MAX_BYTES, False: 2 * MAX_BYTES}

    def report(exc):
        problems.append(str(exc))

    def read_file(fd, filename, path):
        meta = os.stat(filename, dir_fd=fd, follow_symlinks=False)
        if not stat.S_ISREG(meta.st_mode):
            return
        row = files[path] = {"path": path, "size": meta.st_size, "state": "observed"}
        parent, _, name = path.replace("\\", "/").rpartition("/")
        manifest = name in MANIFESTS
        if not manifest and Path(name).suffix not in LIGHT:
            return
        if meta.st_size > min((2 if manifest else 1) * MAX_BYTES, budget[manifest]):
            if manifest:
                problems.append(f"metadata limit: {path}")
            return
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(filename, flags, dir_fd=fd), "rb") as stream:
            data = stream.read(meta.st_size + 1)
            budget[manifest] -= len(data)
            current = os.fstat(stream.fileno())
            if (
                len(data) != meta.st_size
                or not os.path.samestat(meta, current)
                or current.st_mtime_ns != meta.st_mtime_ns
            ):
                problems.append(f"changed: {path}")
                return
        row.update(sha256=hashlib.sha256(data).hexdigest(), evidence="sha256")
        if path in ("app.rev", "core.rev", "tree.rev") and re.fullmatch(
            rb"[0-9a-f]{40,64}", data.strip()
        ):
            identity[path] = data.strip().decode()
        if path in (
            "inputs.sha256",
            "job.toml",
            "receipt",
            "result/receipt.toml",
            r"result\receipt.toml",
        ):
            identity[path] = row["sha256"]
        if manifest:
            for target, digest in _claims(name, data, identity):
                rel = Path(target.replace("\\", "/"))
                if (
                    rel.is_absolute()
                    or not rel.parts
                    or ".." in rel.parts
                    or not re.fullmatch("[0-9A-Fa-f]{64}", digest)
                ):
                    raise ValueError("invalid declaration")
                key = str(Path(parent) / rel)
                if name == "transport.toml" and target == "summary.toml":
                    packed[key] = digest.lower()
                if key in claims and claims[key][0] != digest.lower():
                    problems.append(f"conflicting declarations: {key}")
                claims[key] = digest.lower(), path

    try:
        here = Path(folder.anchor)
        for part in folder.parts[1:]:
            here /= part
            if here.is_symlink():
                raise ValueError(f"symlink: {here}")
        for base, dirs, names, fd in os.fwalk(folder, onerror=report):
            if dag is not None:
                # У двух DAG бывает общий Iwd. Выходы узлов принадлежат дочерним заданиям.
                dirs.clear()
                names = [
                    name for name in names if name == dag or name.startswith(dag + ".")
                ]
            dirs[:] = sorted(
                d for d in dirs if not d.startswith(".") and d.lower() not in SKIP
            )
            for filename in sorted(names):
                if filename.startswith("."):
                    continue
                path = str((Path(base) / filename).relative_to(folder))
                try:
                    read_file(fd, filename, path)
                except (
                    OSError,
                    ValueError,
                    KeyError,
                    TypeError,
                    AttributeError,
                ) as exc:
                    problems.append(f"{path}: {exc}")
    except (OSError, ValueError) as exc:
        report(exc)

    # На Linux обратная косая черта в возврате QC бывает частью имени файла.
    seen = set()
    for path, row in files.items():
        key = path.replace("\\", "/")
        if key in claims:
            seen.add(key)
            digest, source = claims[key]
            if "sha256" not in row:
                row.update(sha256=digest, evidence=source, state="declared")
            elif row["sha256"] == digest:
                row.update(evidence=source, state="verified")
            else:
                problems.append(f"sha256 mismatch: {path}")
    for key in sorted(claims.keys() - seen):
        digest, source = claims[key]
        # BDD transport копирует исходную сводку полностью, а из матриц
        # только три свежих массива (equilibrium_bdd_transport.py).
        if (
            packed.get(source.replace("\\", "/")) == files[source]["sha256"]
            and Path(key).name not in TRANSPORT_FILES
        ):
            continue
        files[key] = {
            "path": key,
            "size": 0,
            "sha256": digest,
            "evidence": source,
            "state": "missing",
        }
        problems.append(f"missing: {key}")
    result = {"files": list(files.values())}
    if identity:
        result["identity"] = identity
    if problems or not files:
        result["incomplete"] = " | ".join(problems[:4]) or "empty Iwd"
    return result


def _allowed(folder):
    return ".." not in folder.parts and any(
        root in folder.parents for root in (RUNS, ACTIVE)
    )


def _query(tool, extra="true", *options):
    roots = "|".join(re.escape(str(root)) for root in (RUNS, ACTIVE))
    prefix = json.dumps(f"^({roots})/")
    constraint = f'Owner == "qcl" && regexp({prefix}, Iwd) && ({extra})'
    command = [
        tool,
        *options,
        "-constraint",
        constraint,
        "-json",
        "-attributes",
        FIELDS,
    ]
    data = subprocess.run(command, capture_output=True, check=True, timeout=30)
    rows = json.loads(data.stdout.strip() or "[]")
    if not isinstance(rows, list):
        raise TypeError(f"{tool}: expected ClassAds")
    result = []
    names = {field.lower(): field for field in FIELDS.split(",")}
    for row in rows:
        ad = {names[k.lower()]: v for k, v in row.items() if k.lower() in names}
        folder = Path(ad["Iwd"])
        if not _allowed(folder):
            continue
        result.append(dict(ad, files=[]))
    return result


def _collect(since, pending, retry=None):
    as_of = int(time.time())
    floor = max(0, since - 120) if since else as_of - 86400
    criteria = [
        f"{key} >= {floor}"
        for key in ("CompletionDate", "EnteredCurrentStatus", "QDate")
    ]
    ads = _query("condor_q")
    history = _query(
        "condor_history",
        " || ".join(criteria),
        "-since",
        f"CompletionDate > 0 && CompletionDate < {floor}",
    )
    retry = retry or {}
    found = {f"{ad['ClusterId']}.{ad['ProcId']}" for ad in ads + history}
    unseen = set(pending) - found - retry.keys()
    if unseen:
        jobs = []
        for job in sorted(unseen):
            cluster, proc = job.split(".")
            jobs.append(f"(ClusterId == {cluster} && ProcId == {proc})")
        history += _query(
            "condor_history",
            " || ".join(jobs),
            "-limit",
            str(len(jobs)),
            "-scanlimit",
            "2000",
        )
    cache = {}

    def inspect(iwd):
        folder = Path(iwd)
        if not _allowed(folder):
            return {"files": [], "incomplete": "invalid Iwd"}
        if folder not in cache:
            cache[folder] = inspect_files(folder)
        return cache[folder]

    for row in history + ads:
        if row["JobStatus"] in (3, 4):
            if Path(row.get("Cmd", "")).name == "condor_dagman":
                log = Path(row.get("UserLog", ""))
                if log.name.endswith(".dagman.log") and log.parent == Path(row["Iwd"]):
                    row.update(
                        inspect_files(
                            log.parent, dag=log.name.removesuffix(".dagman.log")
                        )
                    )
                else:
                    row["incomplete"] = "DAG log unavailable"
            else:
                row.update(inspect(row["Iwd"]))
    rechecked = {job: inspect(iwd) for job, iwd in retry.items() if job not in found}
    return {"as_of": as_of, "ads": ads, "history": history, "rechecked": rechecked}


def fetch(since: int, pending: list[str], retry: dict[str, str] | None = None) -> dict:
    """Запрашивается вызывающим кодом только при включённом источнике qcl-condor."""
    retry = retry or {}
    if (
        type(since) is not int
        or since < 0
        or any(not re.fullmatch(r"[0-9]+\.[0-9]+", job) for job in [*pending, *retry])
        or any(not isinstance(iwd, str) for iwd in retry.values())
    ):
        raise ValueError("invalid history cursor")
    source = Path(__file__).read_text()
    args = json.dumps([since, pending, retry])
    source += f"\nprint(json.dumps(_collect(*json.loads({args!r}))))\n"
    try:
        reply = subprocess.run(
            [
                "ssh",
                "-o",
                "BatchMode=yes",
                "-o",
                "ConnectTimeout=8",
                "qcl-condor",
                "python3",
                "-IB",
                "-",
            ],
            input=source,
            capture_output=True,
            text=True,
            timeout=90,
            check=True,
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise OSError(f"qcl-condor: {exc.stderr or exc}") from exc
    data = json.loads(reply.stdout)
    if not isinstance(data, dict) or not {"as_of", "ads", "history"} <= data.keys():
        raise ValueError("invalid qcl-condor response")
    return data
