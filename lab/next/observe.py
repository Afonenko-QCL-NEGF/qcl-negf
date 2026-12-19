"""Bounded read-only sampling on a Linux HTCondor manager."""

import json
import os
import shutil
import subprocess
import time
from datetime import UTC, datetime

if __package__:
    from . import batch, dispatch, pool_load
else:
    import batch
    import dispatch
    import pool_load

SLOTS = (
    "Machine,TotalSlotCpus,TotalSlotMemory,TotalCpus,TotalMemory,Cpus,Memory,Disk,"
    "LastHeardFrom,State,Activity"
)
ADS = (
    dispatch.FIELDS
    + ","
    + ",".join(batch.KEYS.values())
    + ",RemoteHost,LastRemoteHost,RequestCpus,RequestMemory,RequestDisk,NumShadowStarts,"
    "LastVacateTime,VacateReasonCode,JobCurrentStartDate,LastJobStatusUpdate,QCLStartBefore,JobPrio"
)


def read(*command):
    return subprocess.run(
        command, timeout=8, text=True, capture_output=True, check=True
    ).stdout.strip()


def query(fields, *command):
    rows = json.loads(read(*command, "-json", "-attributes", fields) or "[]")
    if not isinstance(rows, list):
        raise TypeError("Invalid ClassAd response")
    return rows


def host_record(slot):
    cpu = slot.get("TotalSlotCpus", slot.get("TotalCpus"))
    ram = slot.get("TotalSlotMemory", slot.get("TotalMemory"))
    return {
        "advertised_cpus": cpu,
        "advertised_mib": ram,
        "reserved_cpus": cpu - slot["Cpus"],
        "free_slot_cpus": slot["Cpus"],
        "free_slot_mib": slot["Memory"],
        "free_slot_disk_kib": slot["Disk"],
        "last_heard": slot["LastHeardFrom"],
        "state": slot.get("State"),
        "activity": slot.get("Activity"),
    }


def probe_local(host, slot, before, after, duration, execute):
    data = pool_load.summarize(
        before,
        after,
        {
            "Machine": host,
            "Cpus": slot["free_slot_cpus"],
            "TotalCpus": slot["advertised_cpus"],
            "TotalMemory": slot["advertised_mib"],
            "Memory": slot["free_slot_mib"],
        },
        0,
        0,
    )
    for k in ("idle_pool_jobs", "held_pool_jobs"):
        del data[k]
    cpus = os.cpu_count()
    data.update(
        measured_at=time.time(),
        seconds=duration,
        vm_cpus=cpus,
        julia_processes=len(after[2]),
        julia_cpu=cpus * data["julia_cpu_pct"] / 100,
        vm_cpu=cpus * data["vm_cpu_pct"] / 100,
    )
    if execute:
        data["disk_available_kib"] = shutil.disk_usage(execute).free // 1024
    return data


def collect(args, progress, previous):
    errors = []

    def attempt(tag, fetch, fallback=None):
        try:
            return fetch()
        except (
            subprocess.SubprocessError,
            OSError,
            ValueError,
            KeyError,
            TypeError,
        ) as exc:
            errors.append(tag + ":" + type(exc).__name__)
            return fallback

    local = attempt(
        "hostname", lambda: read("condor_config_val", "-startd", "FULL_HOSTNAME")
    )
    before = attempt("sample", pool_load.sample)
    begin = time.monotonic()
    time.sleep(args.interval)
    after = attempt("sample", pool_load.sample)
    duration = time.monotonic() - begin
    slots = attempt(
        "slots",
        lambda: query(
            SLOTS, "condor_status", "-constraint", "PartitionableSlot == true"
        ),
        [],
    )
    hosts = {}
    for slot in slots:
        name = slot["Machine"]
        if name in hosts:
            raise ValueError("Expected one partitionable slot per host")
        hosts[name] = host_record(slot)
    if local in hosts and before and after:
        data = attempt(
            "local_probe",
            lambda: probe_local(
                local, hosts[local], before, after, duration, args.execute
            ),
        )
        if data:
            hosts[local].update(data)
    for path in args.probe:
        probe = attempt(
            "worker_probe",
            lambda path=path: json.loads(path.read_text(encoding="utf-8-sig")),
            {},
        )
        name = probe.get("machine")
        if name not in hosts or "measured_at" in hosts[name]:
            errors.append("probe_unmatched")
            continue
        fields = (
            "measured_at",
            "julia_processes",
            "julia_processes_both_samples",
            "julia_cpu",
            "vm_cpu",
            "vm_total_mib",
            "vm_available_mib",
            "disk_available_kib",
            "storage_ok",
            "mapping_ok",
            "seconds",
        )
        hosts[name].update({k: probe[k] for k in fields if k in probe})
    ads = attempt(
        "queue",
        lambda: query(ADS, "condor_q", "-allusers", "-constraint", "JobUniverse == 5"),
    )
    history = attempt(
        "history",
        lambda: query(
            ADS,
            "condor_history",
            "-constraint",
            "QCLAttempt =!= undefined",
            "-limit",
            "250",
            "-scanlimit",
            "1000",
        ),
        [],
    )
    old = {
        (ad["ClusterId"], ad["ProcId"], ad.get("JobCurrentStartDate")): ad
        for ad in previous
    }
    tasks = [ad for ad in ads or [] if ad["JobStatus"] == 2 and ad.get("QCLAttempt")]
    for ad in tasks[:8]:
        cluster, proc = int(ad["ClusterId"]), int(ad["ProcId"])
        job = f"{cluster}.{proc}"
        text = attempt(
            "tail:" + job,
            lambda job=job: read("condor_tail", "-maxbytes", "65536", "-stderr", job),
        )
        if text:
            ad.update(progress(text))
        last = old.get((cluster, proc, ad.get("JobCurrentStartDate")), {})
        if "step" in last and "step" in ad and ad.get("JobCurrentStartDate"):
            ad["previous_step"] = {k: last[k] for k in ("stage", "step")}
            if ad["previous_step"] == {k: ad[k] for k in ("stage", "step")}:
                ad["unchanged_since"] = last.get("unchanged_since", last["sampled_at"])
        ad["sampled_at"] = time.time()
    if len(tasks) > 8:
        errors.append("tails_limited")
    stamp = datetime.now(UTC)
    for node in hosts.values():
        node["slot_age_s"] = round(stamp.timestamp() - node.pop("last_heard"))
    return {
        "schema": "qcl-pool/v1",
        "as_of": stamp.isoformat(),
        "hosts": hosts,
        "flags": errors,
        "ads": ads or [],
        "partial_queue": ads is None,
        "history": history,
    }


def watch_pool(args, progress):
    if (
        not 1 <= args.samples <= 1440
        or not 1 <= args.interval <= 3600
        or args.interval * args.samples > 86400
    ):
        raise ValueError("Use 1..1440 intervals of 1..3600 seconds, total <= 86400")
    rows = batch.read_rows(args.design) if args.design else []
    # Exclude source paths and free-form input descriptors from telemetry.
    fields = (
        "name",
        "key",
        "job_id",
        "cluster",
        "cpus",
        "worker",
        "rev",
        "group",
        "nominal_min",
        "memory_mib",
        "disk_mib",
        "axis",
        "decision",
        "job_priority",
        "start_before",
        *batch.IDENTITY,
    )
    design = [{k: row[k] for k in fields if k in row} for row in rows]
    args.output.mkdir(mode=0o700, parents=True, exist_ok=True)
    old = []
    for _ in range(args.samples):
        snapshot = collect(args, progress, old)
        snapshot["design"] = design
        path = args.output / f"pool-{time.time_ns()}.json"
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w") as file:
            json.dump(snapshot, file, allow_nan=False, ensure_ascii=False)
        old = snapshot["ads"]
        yield snapshot
