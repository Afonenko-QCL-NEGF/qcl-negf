"""One read-only placement per snapshot. Never credit an expected return as free."""

import math
import statistics
from collections import Counter


def candidate(row, ad, forecast, samples):
    """Distinguish a measured duration from a nominal fallback."""
    worker = row["worker"]
    cpu = [v[2] for v in samples if v[2] is not None]
    request = {
        "cpus": row["cpus"],
        "memory_mib": row["memory_mib"],
        "disk_kib": row["disk_mib"] * 1024,
    }
    priority = ad.get("JobPrio", row.get("job_priority", 0))
    reason = None
    if isinstance(priority, str) and priority.removeprefix("-").isdecimal():
        priority = int(priority)
    if type(priority) is not int:
        reason, priority = "bad_priority", 0
    elif (
        any(type(v) is not int or v <= 0 for v in request.values())
        or any(
            type(ad.get(k)) is not int
            for k in ("RequestCpus", "RequestMemory", "RequestDisk")
        )
        or not row.get("key")
        or ad.get("QCLPhysicsKey") != row["key"]
        or ad.get("NumJobStarts") != 0
    ):
        reason = "unverified_request"
    elif (
        forecast["duration_s"] <= 0
        or any(not math.isfinite(v) or v < 0 for v in cpu)
        or any(v[3] < 0 or v[4] < 0 for v in samples)
    ):
        reason = "invalid_measurement"
    elif any(
        v[3] > request["memory_mib"] or v[4] > request["disk_kib"] for v in samples
    ):
        reason = "budget_exceeded"
    return {
        "job_id": forecast["job_id"],
        "name": row["name"],
        "worker": worker,
        "group": row["group"],
        "priority": priority,
        "request": request,
        "duration_s": forecast["duration_s"],
        "measured_jobs": forecast["measured_jobs"],
        "median_used_cpu": statistics.median(cpu) if cpu else None,
        "reason": reason,
    }


def uses_slot_memory(host):
    return host == "qcl-condor"


def memory_budget(host, node, reserve):
    """Return free MiB for both the shared plan and single-cohort estimates."""
    free = node.get("free_slot_mib")
    if reserve is None or free is None:
        return None
    if uses_slot_memory(host):
        # Memory already excludes the requests assigned to dynamic slots.
        total = node.get("advertised_mib")
        if type(free) is int and type(total) is int and 0 <= free <= total:
            return free
        return None
    available = node.get("vm_available_mib")
    if available is None:
        return None
    return min(free, max(0, available - reserve))


def _capacity(host, node, reserve, disk_reserve, now, max_age, age):
    fields = (
        "advertised_cpus",
        "reserved_cpus",
        "free_slot_cpus",
        "advertised_mib",
        "free_slot_mib",
        "disk_available_kib",
        "free_slot_disk_kib",
    )
    if not uses_slot_memory(host):
        fields += ("vm_available_mib", "vm_total_mib")
    if any(type(node.get(k)) is not int or node[k] < 0 for k in fields):
        return None
    if not uses_slot_memory(host) and node["vm_available_mib"] > node["vm_total_mib"]:
        return None
    if (
        node["advertised_cpus"] != node["reserved_cpus"] + node["free_slot_cpus"]
        or node["free_slot_mib"] > node["advertised_mib"]
        or node.get("vm_cpus", node["advertised_cpus"]) < node["advertised_cpus"]
        or not -5 <= now - node.get("measured_at", 0) <= max_age
        or not -5 <= age + node.get("slot_age_s", max_age + 1) <= max_age
        or node.get("state") != "Unclaimed"
        or node.get("activity") != "Idle"
    ):
        return None
    return {
        "cpus": node["free_slot_cpus"],
        "memory_mib": memory_budget(host, node, reserve),
        "disk_kib": max(
            0,
            min(
                node["free_slot_disk_kib"],
                node["disk_available_kib"] - disk_reserve * 1024,
            ),
        ),
    }


def _order(entry):
    # Higher HTCondor priority first. Prefer measured, faster completions at
    # equal priority, breaking ties by measured CPU efficiency and stable ID.
    used = entry["median_used_cpu"] or 0
    return (
        -entry["priority"],
        not entry["measured_jobs"],
        entry["duration_s"],
        -used / max(entry["request"]["cpus"], 1),
        entry["job_id"],
    )


def plan(
    snapshot, hosts, candidates, flags, *, now, age, max_age, reserve, disk_reserve
):
    blocked = list(flags)
    if snapshot.get("schema") != "qcl-pool/v1":
        blocked.append("archive_only")
    if any(type(v) is not int or v < 0 for v in (reserve, disk_reserve)):
        blocked.append("reserves_required")
    ads = snapshot["ads"]
    if snapshot.get("counts") and Counter(
        {int(k): v for k, v in snapshot["counts"].items()}
    ) != Counter(ad["JobStatus"] for ad in ads):
        blocked.append("queue_count_mismatch")
    for field in ("QCLAttempt", "QCLPhysicsKey"):
        values = [ad[field] for ad in ads if ad.get(field)]
        if len(values) != len(set(values)):
            blocked.append("duplicate:" + field)
    ids = [(ad["ClusterId"], ad["ProcId"]) for ad in ads]
    if len(set(ids)) != len(ids):
        blocked.append("duplicate:job_id")
    keys = ("QCLProblemKey", "QCLMethodKey", "QCLImplementationKey")
    identities = [
        tuple(ad[k] for k in keys) for ad in ads if all(ad.get(k) for k in keys)
    ]
    if len(identities) != len(set(identities)):
        blocked.append("duplicate:declared_input")
    if any(ad["JobStatus"] not in (1, 2, 4) for ad in ads):
        blocked.append("unsafe_job_state")
    if sum(ad["JobStatus"] == 1 for ad in ads) != len(candidates):
        blocked.append("unverified_idle")
    selected, deferred, remaining = [], [], {}
    if not blocked:
        for host, node in hosts.items():
            capacity = _capacity(host, node, reserve, disk_reserve, now, max_age, age)
            if capacity is None:
                blocked.append("unsafe_capacity:" + host)
            else:
                remaining[host] = capacity
    for entry in sorted(candidates, key=_order):
        capacity = remaining.get(entry["worker"])
        reason = entry["reason"]
        if blocked:
            reason = "blocked"
        elif not capacity:
            reason = "missing_host"
        elif not reason:
            request = entry["request"]
            reason = next(
                (k for k, amount in request.items() if amount > capacity[k]), None
            )
        if reason:
            deferred.append(dict(entry, reason=reason))
        else:
            for field, amount in entry["request"].items():
                capacity[field] -= amount
            selected.append(entry)
    return {
        "dry_run": True,
        "blocked": blocked,
        "selected": selected,
        "deferred": deferred,
        "remaining": {} if blocked else remaining,
        "forecast_cpu_hours": sum(
            v["duration_s"] * v["request"]["cpus"] for v in selected
        )
        / 3600,
        "projected_returns_per_hour": sum(3600 / v["duration_s"] for v in selected),
    }
