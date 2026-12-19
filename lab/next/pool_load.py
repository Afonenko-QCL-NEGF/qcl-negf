"""One Linux sample for a local HTCondor manager with one partitionable slot."""

import argparse
import json
import os
import subprocess
import time
from pathlib import Path


def sample(proc=Path("/proc")):
    # Fields 9 and 10 (guest) are already counted in user and nice.
    ticks = list(map(int, (proc / "stat").read_text().splitlines()[0].split()[1:9]))
    memory = {}
    for line in (proc / "meminfo").read_text().splitlines():
        key, value = line.split(":", 1)
        if key in ("MemTotal", "MemAvailable"):
            memory[key] = int(value.split()[0]) // 1024
    julia, background = {}, {}
    for path in proc.glob("[0-9]*/stat"):
        try:
            line = path.read_text(errors="replace")
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
        # comm can contain spaces and parentheses. The remaining fields start at 3.
        prefix, _, fields = line.rpartition(")")
        pid, _, name = prefix.partition(" (")
        parts = fields.split()
        if len(parts) < 20:
            continue
        key = (pid, parts[19])  # starttime guards against PID reuse
        work = int(parts[11]) + int(parts[12])
        if name == "julia":
            julia[key] = work
        if len(parts) >= 39 and int(parts[38]) == getattr(os, "SCHED_IDLE", 5):
            background[key] = work
    return ticks, memory, julia, background


def summarize(start, end, slot, idle, held):
    ticks = [b - a for a, b in zip(start[0], end[0], strict=True)]
    total = sum(ticks)
    if len(ticks) != 8 or total <= 0 or min(ticks) < 0:
        raise ValueError("Invalid /proc/stat interval")
    work = sum(ticks[i] for i in (0, 1, 2, 5, 6))

    def usage(first, last):
        common = first.keys() & last.keys()
        return round(100 * sum(last[k] - first[k] for k in common) / total, 2), len(common)

    julia, processes = usage(start[2], end[2])
    background, readers = usage(start[3], end[3])
    free = int(slot["Cpus"])
    capacity = int(slot["TotalCpus"])
    memory = end[1]
    return {
        "machine": slot["Machine"],
        "reserved_cpus": capacity - free,
        "advertised_cpus": capacity,
        "free_slot_cpus": free,
        "vm_cpu_pct": round(100 * work / total, 2),
        "vm_iowait_pct": round(100 * ticks[4] / total, 2),
        "vm_steal_pct": round(100 * ticks[7] / total, 2),
        "julia_cpu_pct": julia,
        "julia_processes_both_samples": processes,
        "sched_idle_cpu_pct": background,
        "sched_idle_processes_both_samples": readers,
        "vm_total_mib": memory["MemTotal"],
        "vm_available_mib": memory["MemAvailable"],
        "advertised_mib": slot["TotalMemory"],
        "free_slot_mib": slot["Memory"],
        "memory_overadvertised": slot["TotalMemory"] > memory["MemTotal"],
        "idle_pool_jobs": idle,
        "held_pool_jobs": held,
    }


def condor(*args):
    return subprocess.check_output(args, text=True, timeout=30).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=60)
    args = parser.parse_args()
    if args.seconds < 1:
        parser.error("--seconds must be positive")
    host = condor("condor_config_val", "-startd", "FULL_HOSTNAME")
    start = sample()
    t = time.monotonic()
    time.sleep(args.seconds)
    end = sample()
    duration = time.monotonic() - t
    slots = json.loads(condor(
        "condor_status", "-constraint", "PartitionableSlot == true", "-json",
        "-attributes", "Machine,TotalCpus,Cpus,TotalMemory,Memory,LastHeardFrom",
    ))
    local, = [s for s in slots if s["Machine"] == host]
    states = condor("condor_q", "-allusers", "-constraint", "JobUniverse == 5",
                    "-af", "JobStatus").split()
    data = summarize(start, end, local, states.count("1"), states.count("5"))
    data["seconds"] = round(duration, 2)
    data["vm_cpus"] = os.cpu_count()
    data["slot_age_s"] = int(time.time()) - local["LastHeardFrom"]
    data["upload_limit_per_user"] = int(condor(
        "condor_config_val", "-schedd", "-evaluate", "MAX_CONCURRENT_UPLOADS_PER_USER"
    ))
    print(json.dumps(data, indent=2))


if __name__ == "__main__":
    main()
