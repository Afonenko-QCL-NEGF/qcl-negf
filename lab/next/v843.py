"""Offline adapters for the two saved V843 pool log formats. Never run archive code."""

import re
from collections import Counter
from datetime import datetime

if __package__:
    from . import batch
else:
    import batch


def design(directory):
    path = directory / "design/jobs.csv"
    return batch.read_rows(path) if path.is_file() else []


def slot_rows(lines, stamp, *, live=False):
    hosts = {}
    for line in lines:
        fields = line.split()
        if not fields or not re.fullmatch(r"slot\d+(_\d+)?@\S+", fields[0]):
            continue
        slot, host = fields[0].split("@")
        cpu, mib, disk, last = map(int, fields[3:7] if live else fields[4:8])
        node = hosts.setdefault(
            host, {"advertised_cpus": 0, "advertised_mib": 0, "reserved_cpus": 0}
        )
        node["advertised_cpus"] += cpu
        node["advertised_mib"] += mib
        if "_" in slot:
            node["reserved_cpus"] += cpu
        else:
            node.update(
                free_slot_cpus=cpu,
                free_slot_mib=mib,
                free_slot_disk_kib=disk,
                slot_age_s=round(stamp - last),
            )
    return hosts


def jobs(lines):
    ads, history, counts = [], [], Counter()
    for line in lines:
        f = line.split()
        if not f:
            continue
        if f[0] == "COUNT":
            counts[int(f[2])] += int(f[3])
        elif len(f) in (8, 10) and f[0].isdecimal() and f[1].startswith("n"):
            ad = {"ClusterId": int(f[0]), "ProcId": 0, "QCLAttempt": f[1]}
            if len(f) == 10:
                ad.update(
                    QCLFamily=f[2],
                    JobStatus=int(f[3]),
                    RequestCpus=int(f[4]),
                    RequestMemory=int(f[5]),
                    RemoteHost=f[6],
                    NumJobStarts=int(f[9]),
                )
                ads.append(ad)
            elif f[2] == "4" and f[3].isdecimal():
                ad.update(
                    JobStatus=4,
                    ExitCode=int(f[3]),
                    NumJobStarts=int(f[4]),
                    RemoteWallClockTime=float(f[5]),
                    RemoteUserCpu=float(f[6]),
                    RemoteSysCpu=float(f[7]),
                )
                history.append(ad)
    return ads, history, counts


def steps(lines, rows, progress):
    # A final tail without FIELD markers repeats multiple jobs. Use the first
    # contiguous block per revision/card, only if the binding is unique.
    found = {}
    for block in "\n".join(lines).split("\nFIELD ")[1:]:
        rev = re.search(r'revision = "([a-f0-9]+)"', block)
        card = re.search(r'card_sha256 = "([a-f0-9]+)"', block)
        if rev and card:
            match = [
                row
                for row in rows
                if row["card_sha"] == card[1] and row["rev"] == rev[1]
            ]
            if len(match) == 1:
                found[match[0]["name"]] = progress(block.split("QCL_PROGRESS ", 1)[0])
    return found


def load(path, data, progress):
    stamp = datetime.fromisoformat(data["end"]).timestamp()
    directory = path.parent
    rows = design(directory)
    (windows,) = [
        h for h in data["reserved_cpu"] if h in data and "julia_cpu" in data[h]
    ]
    (linux,) = [h for h in data["reserved_cpu"] if h != windows]
    hosts = {}
    ads = []
    for host, allocation in data["allocated_new"].items():
        if sum(allocation.values()) != data["reserved_cpu"][host]:
            raise ValueError(f"Inconsistent reservations on {host}")
        hosts[host] = {"reserved_cpus": data["reserved_cpu"][host]}
        for number, cpus in allocation.items():
            ads.append(
                {
                    "ClusterId": int(number),
                    "ProcId": 0,
                    "RemoteHost": "@" + host,
                    "JobStatus": 2,
                    "RequestCpus": cpus,
                }
            )
    result = {
        "as_of": data["end"],
        "hosts": hosts,
        "ads": ads,
        "history": [],
        "flags": [],
        "design": rows,
        "partial_queue": True,
    }
    first, _, last, post = data["readings"]
    if not all(type(v) is int and v >= 0 for v in data["readings"]):
        raise ValueError("Invalid archive references")
    cluster = directory.parent / "cluster"
    state = cluster / f"state{last}.log"
    if state.is_file():
        lines = state.read_text().splitlines()
        measured = datetime.fromisoformat(lines[0]).timestamp()
        if abs(measured - stamp) > 60:
            raise ValueError("Unrelated state sample")
        for host, fields in slot_rows(lines, stamp).items():
            if fields["reserved_cpus"] != hosts[host]["reserved_cpus"]:
                raise ValueError("Inconsistent state and allocation")
            hosts[host].update(fields)
        current, history, counts = jobs(lines)
        active = {h: {} for h in hosts}
        for ad in current:
            if ad["JobStatus"] == 2:
                host = ad["RemoteHost"].split("@")[-1]
                active[host][str(ad["ClusterId"])] = ad["RequestCpus"]
        if active != data["allocated_new"]:
            raise ValueError("Mismatched assignments in queue and load")
        result.update(
            ads=current, history=history, counts=counts, partial_queue=not counts
        )
        for line in lines:
            if line.startswith("Mem:"):
                f = line.split()
                hosts[linux].update(vm_total_mib=int(f[1]), vm_available_mib=int(f[-1]))
        start = cluster / f"state{first}.log"
        old = {}
        if start.exists() and "start" in data:
            prior = start.read_text().splitlines()
            prior_time = datetime.fromisoformat(prior[0]).timestamp()
            if abs(prior_time - datetime.fromisoformat(data["start"]).timestamp()) > 60:
                raise ValueError("Unrelated initial sample")
            old = steps(prior, rows, progress)
        new = steps(lines, rows, progress)
        for ad in current:
            name = ad["QCLAttempt"]
            if ad["JobStatus"] == 2 and name in new:
                ad.update(new[name])
                if name in old:
                    ad["previous_step"] = old[name]
    else:
        result["flags"].append("state_missing")
    hosts[windows].update(
        julia_cpu=data[windows]["julia_cpu"],
        julia_processes_both_samples=len(data[windows]["per_pid"]),
        seconds=data[windows]["seconds"],
        measured_at=stamp,
    )
    (cpu_key,) = [k for k in data["linux"] if re.fullmatch("cpu_[0-9]+", k)]
    hosts[linux].update(
        vm_cpu=data["linux"][cpu_key],
        vm_steal_pct=data["linux"]["steal_percent"],
        seconds=data["linux"]["seconds"],
        measured_at=stamp,
    )
    probe = directory / "health" / f"Post{post}.log"
    if probe.is_file():
        lines = probe.read_text().splitlines()
        when = datetime.fromisoformat(lines[0].split()[1]).timestamp()
        if abs(when - stamp) > 60:
            raise ValueError("Unrelated volume sample")
        for line in lines:
            if line.startswith("VOLUME "):
                hosts[windows].update(
                    storage_ok=line.split()[-2] == "Healthy",
                    disk_available_kib=int(line.split()[-1]) // 1024,
                )
            if line.startswith("SMB "):
                hosts[windows]["mapping_ok"] = line.split()[1] == "OK"
    return result


def incident(path):
    lines = path.read_text().splitlines()
    stamp = datetime.fromisoformat(lines[0]).timestamp()
    ads = []
    for line in lines:
        f = line.split()
        if len(f) == 15 and f[0].isdecimal():
            ad = {
                "ClusterId": int(f[0]),
                "ProcId": 0,
                "QCLAttempt": f[1],
                "JobStatus": int(f[2]),
                "RemoteHost": f[3],
                "RequestCpus": int(f[4]),
                "NumJobStarts": int(f[5]),
                "RemoteUserCpu": float(f[7]),
                "RemoteSysCpu": float(f[8]),
            }
            if f[6].isdecimal():
                ad["LastJobStatusUpdate"] = int(f[6])
            if f[12].isdecimal():
                ad["JobStartDate"] = int(f[12])
            if f[-1].isdecimal():
                ad["LastVacateTime"] = int(f[-1])
            ads.append(ad)
    if not ads:
        raise ValueError("No matching incident records")
    for ad in ads:
        cluster = ad["ClusterId"]
        if ad["JobStatus"] != 1 or not ad.get("LastVacateTime"):
            continue
        records = lines
        companion = path.parent / f"Job{cluster}a.log"
        if companion.exists():
            extra = companion.read_text().splitlines()
            if (
                ad["LastVacateTime"]
                <= datetime.fromisoformat(extra[0]).timestamp()
                <= stamp
            ):
                records = [*records, *extra]
        for i, line in enumerate(records):
            if line.startswith(f"004 ({cluster}.000.000)") and "Code 1007" in line:
                ad["VacateReasonCode"] = 1007
                ad["zero_return"] = any(
                    re.search(r"^\s*0\s+-\s+Run Bytes Sent By Job", r)
                    for r in records[i + 1 : i + 6]
                )
    return {
        "as_of": lines[0],
        "ads": ads,
        "hosts": slot_rows(lines, stamp, live=True),
        "history": [],
        "partial_queue": True,
        "design": design(path.parent.parent),
    }
