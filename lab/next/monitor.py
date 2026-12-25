"""Read-only HTCondor monitoring, forecasts and offline replay (Python >= 3.11)."""

import argparse
import json
import re
import statistics
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

if __package__:
    from . import allocation, v843
else:
    import allocation
    import v843

STATES = (
    "unknown",
    "idle",
    "running",
    "removed",
    "completed",
    "held",
    "transferring",
    "suspended",
)


def progress(text):
    result = {}
    for line in text.splitlines():
        if line.startswith("QCL_STEP "):
            step = re.search(r"stage = :(\w+), (?:step|iteration) = (\d+)", line)
            if step:
                result.update(stage=step[1], step=int(step[2]))
        if line.startswith("QCL_PROGRESS "):
            heartbeat = re.search(r"unix_s=([0-9eE+.-]+) cpu_s=([0-9eE+.-]+)", line)
            if heartbeat:
                result.update(heartbeat=float(heartbeat[1]), cpu_s=float(heartbeat[2]))
    return result


def job_id(ad):
    return f"{int(ad['ClusterId'])}.{int(ad['ProcId'])}"


def binding(ad, rows):
    row = rows.get(ad.get("QCLAttempt"))
    if not row:
        return None
    if row.get("cluster") and f"{row['cluster']}.0" != job_id(ad):
        return None
    if row.get("job_id") and row["job_id"] != job_id(ad):
        return None
    if not (row.get("job_id") or row.get("cluster") or ad.get("QCLPhysicsKey")):
        return None
    if ad.get("QCLPhysicsKey") and ad["QCLPhysicsKey"] != row.get("key"):
        return None
    if any(
        ad.get(attr) and row.get(field) and ad[attr] != row[field]
        for field, attr in (
            ("physics_key", "QCLProblemKey"),
            ("method_key", "QCLMethodKey"),
            ("implementation_key", "QCLImplementationKey"),
        )
    ):
        return None
    if ad.get("RequestCpus", row["cpus"]) != row["cpus"]:
        return None
    if (
        ad.get("RequestMemory", row["memory_mib"]) != row["memory_mib"]
        or ad.get("RequestDisk", row["disk_mib"] * 1024) != row["disk_mib"] * 1024
    ):
        return None
    host = ad.get("RemoteHost") or ad.get("LastRemoteHost", "")
    if "@" in host and host.split("@")[-1] != row["worker"]:
        return None
    return row


def cohort(row):
    return row["worker"], row["group"], row["rev"], row["cpus"]


def memory_mib(ad, flags):
    """HTCondor JSON can preserve the standard RSS expression instead of its value."""
    if "MemoryUsage" not in ad:
        return None
    value = ad["MemoryUsage"]
    if type(value) in (int, float) and 0 <= value < 2**63:
        return value
    # Do not evaluate arbitrary ClassAd expressions from the queue or archive.
    if value == "/Expr(((ResidentSetSize + 1023) / 1024))/":
        rss = ad.get("ResidentSetSize")
        if type(rss) is int and 0 <= rss < 2**63:
            return (rss + 1023) // 1024
    flags.append("unknown_memory:" + job_id(ad))
    return None


def feedback(snapshot, rows, flags):
    samples = defaultdict(list)
    for ad in snapshot["history"]:
        job = job_id(ad)
        if ad.get("ExitBySignal") or ad.get("ExitCode", 0) != 0:
            flags.append("failed:" + job)
            continue
        row = binding(ad, rows)
        wall = ad.get("RemoteWallClockTime", 0)
        if (
            row
            and ad["JobStatus"] == 4
            and ad.get("ExitCode") == 0
            and ad.get("NumJobStarts") == 1
            and wall > 0
        ):
            memory = memory_mib(ad, flags)
            if memory is None and "MemoryUsage" in ad:
                continue
            samples[cohort(row)].append(
                (
                    job,
                    wall / (60 * row["nominal_min"]),
                    (ad["RemoteUserCpu"] + ad["RemoteSysCpu"]) / wall
                    if "RemoteUserCpu" in ad and "RemoteSysCpu" in ad
                    else None,
                    memory or 0,
                    ad.get("DiskUsage", 0),
                )
            )
    return samples


def estimate(row, ad, stamp, samples):
    values = samples[cohort(row)]
    ratio = statistics.median(v[1] for v in values) if values else 1
    duration = round(row["nominal_min"] * 60 * ratio)
    start = ad.get("JobCurrentStartDate")
    if not start and ad.get("NumJobStarts") == 1:
        start = ad.get("JobStartDate")
    elapsed = round(stamp - start) if start and start <= stamp else None
    return {
        "job_id": job_id(ad),
        "worker": row["worker"],
        "decision": row.get("decision", row.get("axis")),
        "duration_s": duration,
        "samples": len(values),
        "measured_jobs": [value[0] for value in values],
        "wall_ratio": ratio if values else None,
        "elapsed_s": elapsed,
        "remaining_s": duration - elapsed
        if elapsed is not None and duration > elapsed
        else None,
    }


def recommend(hosts, rows, samples, reserve, stale):
    # Compare complete request shapes. Do not mix thread counts or assume linear scaling.
    result = []
    grouped = defaultdict(list)
    for row in rows:
        grouped[cohort(row)].append(row)
    for key, pending in grouped.items():
        host, group, rev, cpus = key
        node = hosts.get(host, {})
        observed = samples[key]
        bound = None
        ram = max(r["memory_mib"] for r in pending)
        disk = max(r["disk_mib"] for r in pending)
        observed_ram = max((v[3] for v in observed), default=0)
        observed_disk = max((v[4] for v in observed), default=0)
        usage = [v[2] for v in observed if v[2] is not None]
        memory = allocation.memory_budget(host, node, reserve)
        over_budget = any(
            observed_ram > r["memory_mib"] or observed_disk > r["disk_mib"] * 1024
            for r in pending
        )
        if (
            not stale
            and not node.get("flags")
            and not over_budget
            and memory is not None
            and all(
                node.get(k) is not None
                for k in (
                    "free_slot_cpus",
                    "free_slot_disk_kib",
                    "disk_available_kib",
                )
            )
        ):
            bound = min(
                len(pending),
                node["free_slot_cpus"] // cpus,
                memory // ram,
                min(node["disk_available_kib"], node["free_slot_disk_kib"])
                // (1024 * disk),
            )
        scale = statistics.median(v[1] for v in observed) if observed else None
        result.append(
            {
                "worker": host,
                "group": group,
                "rev": rev,
                "cpus": cpus,
                "pending": len(pending),
                "measured_jobs": [v[0] for v in observed],
                "median_wall_ratio": scale,
                "median_used_cpu": statistics.median(usage) if usage else None,
                "observed_peak_mib": observed_ram or None,
                "observed_disk_kib": observed_disk or None,
                "budget_exceeded": over_budget,
                "projected_returns_per_hour": bound
                * 60
                / (scale * statistics.mean(r["nominal_min"] for r in pending))
                if bound is not None and scale
                else None,
                "additional_upper_bound": bound,
                "memory_mib": ram,
                "disk_mib": disk,
                "forecast_cpu_hours": sum(r["nominal_min"] for r in pending)
                * cpus
                * (scale or 1)
                / 60,
            }
        )
    return sorted(
        result, key=lambda x: (x["worker"], -(x["projected_returns_per_hour"] or 0))
    )


def report(
    snapshot, *, now=None, stale_after=600, reserve_mib=None, reserve_disk_mib=None
):
    observed = datetime.fromisoformat(snapshot["as_of"])
    if observed.tzinfo is None:
        raise ValueError("Missing timezone")
    stamp = observed.timestamp()
    now = now if now is not None else time.time()
    age = now - stamp
    flags = list(snapshot.get("flags", []))
    if age > stale_after:
        flags.append("stale_snapshot")
    if age < -5:
        flags.append("future_snapshot")
    if snapshot.get("partial_queue"):
        flags.append("partial_queue")
    if not snapshot["hosts"]:
        flags.append("missing_slots")
    rows = {r["name"]: r for r in snapshot.get("design", [])}
    if len(rows) != len(snapshot.get("design", [])):
        raise ValueError("Ambiguous design")
    samples = feedback(snapshot, rows, flags)
    hosts = {
        k: dict(v, jobs=[], flags=list(v.get("flags", [])))
        for k, v in snapshot["hosts"].items()
    }
    ads = snapshot["ads"]
    counts = snapshot.get("counts") or Counter(ad["JobStatus"] for ad in ads)
    queue = {
        name: int(counts.get(code, counts.get(str(code), 0)))
        for code, name in enumerate(STATES)
    }
    pending, forecast, candidates = [], [], []
    for ad in ads:
        job, state = job_id(ad), ad["JobStatus"]
        row = binding(ad, rows)
        if not row and ad.get("QCLAttempt") in rows:
            flags.append("binding_mismatch:" + job)
        deadline = min(
            ad.get("QCLStartBefore", float("inf")),
            row.get("start_before", float("inf")) if row else float("inf"),
        )
        if state == 1 and deadline <= max(stamp, now):
            flags.append("window_closed:" + job)
        elif (
            state == 1
            and row
            and not (
                ad.get("NumJobStarts", 0) > 0
                or ad.get("LastVacateTime")
                or ad.get("NumShadowStarts", 0) > 0
            )
        ):
            pending.append(row)
            candidates.append(
                allocation.candidate(
                    row, ad, estimate(row, ad, stamp, samples), samples[cohort(row)]
                )
            )
        if state == 5:
            flags.append("held:" + job)
        if ad.get("VacateReasonCode") == 1007:
            flags.append("starter_error_1007:" + job)
        if ad.get("zero_return"):
            flags.append("zero_return:" + job)
        if state == 1 and (ad.get("NumJobStarts", 0) > 0 or ad.get("LastVacateTime")):
            flags.append("requeued:" + job)
        if (
            state == 1
            and ad.get("NumShadowStarts", 0) > 0
            and ad.get("NumJobStarts") == 0
        ):
            flags.append("empty_start_suspected:" + job)
        if state != 2:
            continue
        host = ad.get("RemoteHost", "").split("@")[-1]
        if host not in hosts:
            flags.append("missing_slot:" + job)
            continue
        node = hosts[host]
        entry = {"job_id": job, "name": ad.get("QCLAttempt"), "cpus": ad["RequestCpus"]}
        memory = memory_mib(ad, flags)
        if memory is not None:
            entry["MemoryUsage"] = memory
        for key in (
            "stage",
            "step",
            "previous_step",
            "heartbeat",
            "cpu_s",
            "DiskUsage",
        ):
            if key in ad:
                entry[key] = ad[key]
        node["jobs"].append(entry)
        if "step" not in ad:
            flags.append("step_unknown:" + job)
        if "heartbeat" in ad and not -5 <= now - ad["heartbeat"] <= stale_after:
            flags.append("stale_progress:" + job)
        if "unchanged_since" in ad and now - ad["unchanged_since"] > stale_after:
            flags.append("step_unchanged:" + job)
        if (
            "LastJobStatusUpdate" in ad
            and not -5 <= now - ad["LastJobStatusUpdate"] <= stale_after
        ):
            flags.append("stale_job_ad:" + job)
        if entry.get("MemoryUsage", 0) > ad.get(
            "RequestMemory", float("inf")
        ) or ad.get("DiskUsage", 0) > ad.get("RequestDisk", float("inf")):
            flags.append("running_over_budget:" + job)
        if row:
            forecast.append(estimate(row, ad, stamp, samples))
    for host, node in hosts.items():
        alerts = node["flags"]
        if (
            node.get("state") in ("Drained", "Draining", "Owner")
            or node.get("activity") == "Retiring"
        ):
            alerts.append("not_available")
        if not -5 <= node.get("slot_age_s", stale_after + 1) <= stale_after:
            alerts.append("stale_slot")
        if "measured_at" not in node:
            alerts.append("no_probe")
        elif not -5 <= stamp - node["measured_at"] <= stale_after:
            alerts.append("stale_probe")
        if node.get("mapping_ok") is False or node.get("storage_ok") is False:
            alerts.append("storage_error")
        if allocation.uses_slot_memory(host):
            # Guest memory may differ from the scheduler's budget. Retain the
            # diagnostic in the report without blocking placement on the pool.
            guest, total = node.get("vm_total_mib"), node.get("advertised_mib")
            if type(guest) is int and type(total) is int:
                node["memory_overadvertised"] = guest < total
        elif node.get("vm_total_mib", float("inf")) < node.get("advertised_mib", 0):
            alerts.append("memory_overadvertised")
        if node.get("free_slot_disk_kib") == 0 or node.get("disk_available_kib") == 0:
            alerts.append("disk_full")
        if node.get("julia_processes") == 0 and any(j["name"] for j in node["jobs"]):
            alerts.append("empty_start_suspected")
        if node["reserved_cpus"] != sum(j["cpus"] for j in node["jobs"]):
            alerts.append("reservation_mismatch")
        flags.extend(k + ":" + host for k in alerts)
    forecast.sort(key=lambda f: (f["remaining_s"] is None, f["remaining_s"]))
    return {
        "as_of": snapshot["as_of"],
        "age_s": round(age),
        "flags": flags,
        "hosts": hosts,
        "queue": queue,
        "forecast": forecast,
        "plan": allocation.plan(
            snapshot,
            hosts,
            candidates,
            flags,
            now=now,
            age=age,
            max_age=stale_after,
            reserve=reserve_mib,
            disk_reserve=reserve_disk_mib,
        ),
        "recommendations": recommend(
            hosts,
            pending,
            samples,
            reserve_mib,
            not -5 <= age <= stale_after
            or snapshot.get("partial_queue")
            or snapshot.get("flags")
            or any(flag.startswith("unknown_memory:") for flag in flags),
        ),
    }


def replay(path, **options):
    path = Path(path)
    if path.suffix == ".log":
        snapshot = v843.incident(path)
    else:
        snapshot = json.loads(path.read_text())
        if "allocated_new" in snapshot:
            snapshot = v843.load(path, snapshot, progress)
        elif snapshot.get("schema") != "qcl-pool/v1":
            raise ValueError("Unsupported snapshot")
    return report(snapshot, **options)


def compact(result):
    q = result["queue"]
    scope = "видимая часть" if "partial_queue" in result["flags"] else "очередь"
    lines = [
        (
            f"{result['as_of']} · возраст {result['age_s']} с · {scope} · "
            f"работают {q['running']}, ждут {q['idle']}, удержаны {q['held']}"
        )
    ]
    for host, node in result["hosts"].items():

        def number(field, node=node):
            return round(node[field], 2) if field in node else "?"

        jobs = ", ".join(
            f"{j['job_id']} {j.get('stage', '?')}/{j.get('step', '?')}"
            for j in node["jobs"]
        )
        memory = (
            f"RAM слота свободно/всего {number('free_slot_mib')}/{number('advertised_mib')}"
            if allocation.uses_slot_memory(host)
            else f"RAM доступно/слот {number('vm_available_mib')}/{number('free_slot_mib')}"
        )
        lines.append(
            f"{host} CPU {number('reserved_cpus')}/{number('advertised_cpus')} · "
            f"Julia {number('julia_cpu')} · все {number('vm_cpu')} · "
            f"{memory} МиБ · "
            f"диск доступно/слот {number('disk_available_kib')}/{number('free_slot_disk_kib')} КиБ · {jobs}"
        )
    for f in result["forecast"]:
        remaining = f["remaining_s"]
        eta = (
            f"остаток {remaining} с"
            if remaining is not None
            else f"остаток неизвестен, оценка всего {f['duration_s']} с"
        )
        lines.append(f"{f['job_id']} {f['decision']} · {eta}, возвратов {f['samples']}")
    for item in result["recommendations"]:
        bound = item["additional_upper_bound"]
        rate = item["projected_returns_per_hour"]
        lines.append(
            f"{item['worker']} {item['group']} · {item['cpus']} CPU × {item['pending']}, "
            f"дополнительно ≤ {bound if bound is not None else '?'} · {item['forecast_cpu_hours']:.2f} CPU·ч"
            + (f" · {rate:.2f} возвратов/ч" if rate is not None else "")
            + (" · расход выше бюджета" if item["budget_exceeded"] else "")
        )
    plan = result["plan"]
    if plan["blocked"]:
        lines.append("План заблокирован · " + ", ".join(plan["blocked"]))
    else:
        names = ", ".join(f"{r['job_id']} → {r['worker']}" for r in plan["selected"])
        lines.append(
            f"План без подачи · {names or 'нет назначений'} · отложено {len(plan['deferred'])}"
        )
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    play = commands.add_parser("replay")
    play.add_argument("path", type=Path)
    watch = commands.add_parser("watch")
    watch.add_argument("--samples", type=int, default=1)
    watch.add_argument("--interval", type=int, default=60)
    watch.add_argument("--output", type=Path, required=True)
    watch.add_argument("--design", type=Path)
    watch.add_argument("--probe", type=Path, action="append", default=[])
    watch.add_argument("--execute", type=Path)
    for command in (play, watch):
        command.add_argument("--json", action="store_true")
        command.add_argument("--stale-after", type=int, default=600)
        command.add_argument("--reserve-mib", type=int)
        command.add_argument("--reserve-disk-mib", type=int)
        command.add_argument(
            "--dry-run",
            action="store_true",
            help="Explicit read-only planning (always on)",
        )
    args = parser.parse_args()
    if args.stale_after <= 0 or any(
        v is not None and v < 0 for v in (args.reserve_mib, args.reserve_disk_mib)
    ):
        parser.error("Invalid age or resource reserve")
    options = {
        "stale_after": args.stale_after,
        "reserve_mib": args.reserve_mib,
        "reserve_disk_mib": args.reserve_disk_mib,
    }
    try:
        if args.action == "watch":
            if __package__:
                from .observe import watch_pool
            else:
                from observe import watch_pool

            reports = (report(s, **options) for s in watch_pool(args, progress))
        else:
            reports = [replay(args.path, **options)]
        for result in reports:
            print(
                json.dumps(result, allow_nan=False, ensure_ascii=False)
                if args.json
                else compact(result),
                flush=True,
            )
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
