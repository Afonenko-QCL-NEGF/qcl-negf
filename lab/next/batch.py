"""Prepare and audit a batch offline. No submission or queue modification."""

import argparse
import csv
import hashlib
import json
import re
import time
import tomllib
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

if __package__:
    from . import dispatch
else:
    import dispatch

KEYS = {
    "physics_key": "QCLProblemKey",
    "method_key": "QCLMethodKey",
    "implementation_key": "QCLImplementationKey",
    "key": "QCLPhysicsKey",  # historical name, refers to a particular bundle
    "name": "QCLAttempt",
    "hypothesis": "QCLHypothesis",
    "group": "QCLFamily",
}
IDENTITY = ("physics_key", "method_key", "implementation_key")


def fingerprint(data):
    encoded = json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def package_key(hashes):
    files = ("application.tar", "field.toml", "task.jl")
    if all(f in hashes for f in files):
        # Match the saved V843 application bundle convention.
        value = "".join(hashes[f] for f in files)
        return hashlib.sha256(value.encode()).hexdigest()
    return fingerprint(
        {
            k: v
            for k, v in hashes.items()
            if k not in ("portable.tar", "launch.ps1", "bootstrap.jl")
        }
    )


def read_rows(path):
    if path.suffix == ".csv":
        with path.open(newline="", encoding="utf-8-sig") as file:
            rows = list(csv.DictReader(file))
        for row in rows:
            row["hypothesis"] = row["id"]
            for field in ("cluster", "cpus", "memory_mib", "disk_mib", "nominal_min"):
                row[field] = int(row[field])
                if row[field] <= 0:
                    raise ValueError(f"Bad {field} in {row['name']}")
            row["job_id"] = f"{row['cluster']}.0"
            for key in IDENTITY:
                row[key] = row.get(key) or None
            if not all(
                re.fullmatch("[0-9a-f]{64}", row[k])
                for k in ("key", "job_sha", "input_sha", "card_sha")
            ):
                raise ValueError(f"Bad digest in {row['name']}")
        return rows
    if path.is_dir():
        rows = json.loads((path / "batch.json").read_text())["jobs"]
        for row in rows:
            attempt = path / dispatch.safe(row["name"])
            if (
                dispatch.digest(attempt / "input.sha256") != row["input_sha"]
                or dispatch.digest(attempt / "job.toml") != row["job_sha"]
                or any(
                    fingerprint(row[s]) != row[s + "_key"]
                    for s in ("physics", "method", "implementation")
                )
            ):
                raise ValueError(f"Wrong binding for {attempt.name}")
            cfg = dispatch.validate_inputs(attempt)
            submission = (attempt / "job.submit").read_text().splitlines()
            if (
                any(
                    f'+{ad} = "{row[key]}"' not in submission
                    for key, ad in KEYS.items()
                )
                or not any(
                    f'(TARGET.Machine == "{row["worker"]}")' in line
                    for line in submission
                )
                or f"+QCLStartBefore = {row['start_before']}" not in submission
                or [v for v in submission if v.startswith("priority = ")]
                != (
                    [f"priority = {row['job_priority']}"]
                    if "job_priority" in row
                    else []
                )
                or row["rev"] != row["implementation"]["core"]
                or package_key(cfg["sha256"]) != row["key"]
                or cfg.get("storage") != row.get("storage")
                or (cfg["cpus"], cfg["memory_bytes"], cfg["disk_bytes"], cfg["os"])
                != (
                    row["cpus"],
                    row["memory_mib"] * 2**20,
                    row["disk_mib"] * 2**20,
                    row["os"],
                )
            ):
                raise ValueError(f"Wrong ClassAd for {attempt.name}")
            if (attempt / "jobid.txt").exists():
                row["job_id"] = dispatch.job_id(attempt)
            elif (attempt / "submitted").exists():
                raise ValueError(f"Unknown submission outcome for {attempt.name}")
        return rows
    data = json.loads(path.read_text())
    if isinstance(data, dict):
        if data.get("schema") == "qcl-v843-index/v1":
            jobs = data["jobs"]
            if (
                not jobs
                or len(jobs) != data["count"]
                or len({j["name"] for j in jobs}) != len(jobs)
            ):
                raise ValueError("Incomplete V843 inventory")
            for job in jobs:
                for key in IDENTITY:
                    expected = (
                        None
                        if job["confidence"] == "unknown"
                        else fingerprint(job[key.removesuffix("_key")])
                    )
                    if job[key] != expected:
                        raise ValueError(f"Changed V843 identity: {job['name']}")
            return jobs
        if data.get("schema") == "qcl-bdd-plan/v1":
            if not data["jobs"]:
                raise ValueError("Empty BDD plan")
            return [describe(data, path.parent, job) for job in data["jobs"]]
        if data.get("schema") == "qcl-pool/v1":
            age = time.time() - datetime.fromisoformat(data["as_of"]).timestamp()
            if data.get("partial_queue") or not -5 <= age <= 600:
                raise ValueError("Incomplete or stale queue snapshot")
        data = data["ads"] if "ads" in data else data["jobs"]
    if not isinstance(data, list):
        raise TypeError("Expected an inventory or list of ads")
    rows = []
    for ad in data:
        if "ClusterId" in ad:
            row = {key: ad.get(attr) for key, attr in KEYS.items()}
            row["job_id"] = f"{ad['ClusterId']}.{ad['ProcId']}"
            rows.append(row)
        else:
            rows.append(ad)
    return rows


def compare(rows, existing):
    conflicts, seen = [], {}
    cards = defaultdict(list)
    for row in rows:
        if row.get("card_sha"):
            cards[row["card_sha"]].append(row["name"])
    for index, row in enumerate([*existing, *rows]):
        keys = {k: row[k] for k in ("key", "name", "job_id") if row.get(k)}
        if row.get("cluster"):
            keys["job_id"] = f"{row['cluster']}.0"
        if all(row.get(k) for k in IDENTITY):
            keys["declared_input"] = tuple(row[k] for k in IDENTITY)
            impl = row.get("implementation", {})
            if all(impl.get(k) for k in ("runner_sha256", "core", "core_tree")):
                # V843 archives identify Runner by its sources, without a commit.
                keys["same_source"] = (
                    row["physics_key"],
                    row["method_key"],
                    fingerprint(dict(impl, runner=None)),
                )
        for kind, value in keys.items():
            position, previous = seen.setdefault((kind, value), (index, row))
            if position == index or index < len(existing):
                continue
            if (
                kind == "same_source"
                and previous["implementation_key"] == row["implementation_key"]
            ):
                continue  # already reported as declared_input
            if (
                previous.get("job_id")
                and position < len(existing)
                and previous.get("job_id") == keys.get("job_id")
                and previous.get("key")
                and previous["key"] == row.get("key")
                and previous.get("name") == row.get("name")
                and all(
                    not previous.get(k) or previous[k] == row.get(k) for k in IDENTITY
                )
            ):
                continue
            conflicts.append(
                {
                    "reason": kind,
                    "first": previous.get("name"),
                    "second": row.get("name"),
                }
            )
    return {
        "count": len(rows),
        "groups": dict(Counter(r.get("group") or "unknown" for r in rows)),
        "conflicts": conflicts,
        "shared_cards": [v for v in cards.values() if len(v) > 1],
        "unknown": {k: sum(not r.get(k) for r in rows) for k in IDENTITY},
        "unresolved_inventory": sum(
            not all(r.get(k) for k in IDENTITY) for r in existing
        ),
        "rows": rows,
    }


def audit(path, *, queue=None, archive=None):
    existing = [r for p in (queue, archive) if p for r in read_rows(p)]
    rows = read_rows(path)
    report = compare(rows, existing)
    if queue and archive and path.is_dir():
        known = {r.get("job_id") for r in existing}
        for row in rows:
            if row.get("job_id") and row["job_id"] not in known:
                report["conflicts"].append(
                    {
                        "reason": "missing_job",
                        "name": row["name"],
                        "job_id": row["job_id"],
                    }
                )
    return report


def source_key(source):
    return package_key(
        {
            p.relative_to(source).as_posix(): dispatch.digest(p)
            for p in source.rglob("*")
            if p.is_file() and p != source / "portable.tar"
        }
    )


def frozen_digest(job, key):
    """Bind the declarations and transferred files before batch preparation."""
    fields = {k: v for k, v in job.items() if k != "frozen_sha256"}
    return fingerprint({"job": fields, "key": key})


def describe(plan, root, job):
    source = root / job["source"]
    if source.is_symlink() or any(p.is_symlink() for p in source.rglob("*")):
        raise ValueError("Symlinks not allowed")
    for field, names in (
        ("physics", ("input", "initial_state")),
        ("method", ("steps", "quadrature")),
        ("implementation", ("runner", "core")),
    ):
        if not all(job[field].get(k) for k in names):
            raise ValueError(f"Incomplete {field}")
    if not all(
        re.fullmatch("[a-f0-9]{40}", job["implementation"][k])
        for k in ("runner", "core")
    ):
        raise ValueError("Full runner and core revisions required")
    if type(job["nominal_min"]) is not int or job["nominal_min"] <= 0:
        raise ValueError("Expected positive nominal_min")
    project = tomllib.loads((source / "Project.toml").read_text())
    manifest = tomllib.loads((source / "Manifest.toml").read_text())
    (core,) = manifest["deps"]["QCLNEGF"]
    if (
        core["repo-rev"] != job["implementation"]["core"]
        or project["sources"]["QCLNEGF"]["rev"] != core["repo-rev"]
        or not re.fullmatch("[a-f0-9]{40}", core["git-tree-sha1"])
    ):
        raise ValueError("Core revision mismatch")
    row = {k: dispatch.safe(job[k]) for k in ("name", "hypothesis", "worker")}
    if row["name"].casefold() == "batch.json":
        raise ValueError("Reserved batch name")
    row.update(
        group=dispatch.safe(plan["family"]),
        rev=job["implementation"]["core"],
        cpus=job["cpus"],
        memory_mib=job["memory_mib"],
        disk_mib=job["disk_mib"],
        nominal_min=job["nominal_min"],
        decision=job["decision"],
        os=job["os"],
        start_before=plan["start_before"],
    )
    for section in ("physics", "method", "implementation"):
        row[section] = job[section]
        row[section + "_key"] = fingerprint(job[section])
    row["key"] = source_key(source)
    if "storage" in job:
        row["storage"] = job["storage"]
    if "job_priority" in job:
        if type(job["job_priority"]) is not int:
            raise ValueError("Expected integer job_priority")
        row["job_priority"] = job["job_priority"]
    if plan.get("schema") == "qcl-bdd-plan/v1" or "frozen_sha256" in job:
        portable = source / "portable.tar"
        depot_hash = dispatch.digest(portable) if portable.exists() else None
        if depot_hash != job.get("portable_sha256"):
            raise ValueError("Changed portable.tar, freeze the series again")
        row["portable_sha256"] = depot_hash
        if frozen_digest(job, row["key"]) != job.get("frozen_sha256"):
            raise ValueError(f"Changed frozen input for {row['name']}")
        row.update(card_sha=job["card_sha"], check_sha=job["check_sha"])
    return row


def bind(target, row):
    cfg = dispatch.validate_inputs(target)
    if "storage" in cfg:
        if "storage" in row and cfg["storage"] != row["storage"]:
            raise ValueError("Changed BDD storage during preparation")
        row["storage"] = cfg["storage"]
    if (
        "portable_sha256" in row
        and cfg["sha256"].get("portable.tar") != row["portable_sha256"]
    ):
        raise ValueError("Changed portable.tar during preparation")
    if package_key(cfg["sha256"]) != row["key"]:
        raise ValueError("Bundle changed during preparation")
    submit = target / "job.submit"
    text = submit.read_text()
    if text.count("\nrequest_cpus") != 1 or not text.endswith("queue 1\n"):
        raise ValueError("Unexpected dispatch submit format")
    stop = row["start_before"]
    match = (
        f' && (TARGET.Machine == "{row["worker"]}") && (time() < {stop})'
        " && (TARGET.Cpus >= RequestCpus) && (TARGET.Memory >= RequestMemory)"
        " && (TARGET.Disk >= RequestDisk)"
    )
    text = text.replace("\nrequest_cpus", match + "\nrequest_cpus").removesuffix(
        "queue 1\n"
    )
    if "job_priority" in row:
        text += f"priority = {row['job_priority']}\n"
    text += "".join(f'+{attr} = "{row[k]}"\n' for k, attr in KEYS.items())
    text += f"+QCLStartBefore = {stop}\nperiodic_hold = (JobStatus == 1) && (time() >= {stop})\nqueue 1\n"
    submit.write_text(text)
    index = target / "input.sha256"
    lines = index.read_text().splitlines()
    index.write_text(
        "".join(
            (
                f"{dispatch.digest(submit)}  job.submit"
                if line.endswith("  job.submit")
                else line
            )
            + "\n"
            for line in lines
        )
    )
    row.update(
        input_sha=dispatch.digest(index),
        job_sha=dispatch.digest(target / "job.toml"),
        cpus=cfg["cpus"],
    )


def prepare(plan, target, *, queue, archive):
    data = json.loads(plan.read_text())
    if type(data["start_before"]) is not int or data["start_before"] <= time.time():
        raise ValueError("Expected future start_before (Unix seconds)")
    inventories = read_rows(queue) + read_rows(archive)
    rows = [describe(data, plan.parent, job) for job in data["jobs"]]
    report = compare(rows, inventories)
    if not rows or report["conflicts"]:
        raise ValueError(f"Empty or conflicting batch: {report['conflicts'][:5]}")
    if any("iv50" in job for job in data["jobs"]):
        if __package__:
            from . import iv50
        else:
            import iv50
        iv50.require_current(data["jobs"])
    for job in data["jobs"]:
        if target.resolve().is_relative_to((plan.parent / job["source"]).resolve()):
            raise ValueError("Batch must be outside source")
    target.mkdir(mode=0o700)
    for job, row in zip(data["jobs"], rows, strict=True):
        attempt = target / row["name"]
        dispatch.prepare(
            plan.parent / job["source"],
            attempt,
            row["os"],
            row["cpus"],
            row["memory_mib"],
            row["disk_mib"],
            julia=job.get("julia"),
            require=job.get("require", "summary.toml"),
            expected_storage=job.get("storage"),
        )
        bind(attempt, row)
    with (target / "batch.json").open("x") as file:
        json.dump({"jobs": rows}, file, ensure_ascii=False, indent=2)
    return audit(target, queue=queue, archive=archive)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for command in ("audit", "prepare"):
        sub = commands.add_parser(command)
        sub.add_argument("path", type=Path)
        if command == "prepare":
            sub.add_argument("target", type=Path)
        for name in ("queue", "archive"):
            sub.add_argument("--" + name, type=Path, required=command == "prepare")
    args = parser.parse_args()
    inputs = {"queue": args.queue, "archive": args.archive}
    try:
        if args.action == "prepare":
            result = prepare(args.path, args.target, **inputs)
        else:
            result = audit(args.path, **inputs)
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    return int(bool(result["conflicts"]))


if __name__ == "__main__":
    raise SystemExit(main())
