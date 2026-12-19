"""One frozen input directory per HTCondor job. Python >= 3.11."""

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import time
import tomllib
from pathlib import Path

BASE = Path(__file__).resolve().parent


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def safe(path):
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", path):
        raise ValueError(f"Unsafe name {path!r}")
    return path


def field_rings(source):
    card = source / "case.toml"
    if not card.is_file():
        raise ValueError("--cpus rings requires case.toml")
    case = tomllib.loads(card.read_text(encoding="utf-8"))
    rings = case.get("rings")
    if (
        case.get("schema") != "qcl-negf-equilibrium/v1"
        or case.get("mode") != "field"
        or type(rings) is not int
        or rings < 1
    ):
        raise ValueError(
            "--cpus rings requires a field case with a positive ring count"
        )
    return rings


def prepare(
    source,
    target,
    os,
    cpus,
    memory,
    disk,
    julia=None,
    require="summary.toml",
    check_bounds=False,
    opt_level=2,
):
    budgets = (memory, disk) if cpus == "rings" else (cpus, memory, disk)
    if os not in ("LINUX", "WINDOWS") or any(
        type(n) is not int or n < 1 for n in budgets
    ):
        raise ValueError("Invalid platform or budget")
    if type(opt_level) is not int or opt_level not in range(4):
        raise ValueError("Julia opt_level must be an integer from 0 to 3")
    if julia and not re.fullmatch(r"[a-zA-Z0-9_./:\\-]+", julia):
        raise ValueError("Invalid Julia path")
    if target.resolve().is_relative_to(source.resolve()):
        raise ValueError("Attempt directory must be outside the input directory")
    for entry in ("Project.toml", "Manifest.toml", "task.jl"):
        if not (source / entry).is_file():
            raise ValueError(f"Missing {entry}")
    for path in source.rglob("*"):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ValueError(f"Non-regular input {path}")
        safe(path.name)
    if cpus == "rings":
        cpus = field_rings(source)
    files = sorted(path.name for path in source.iterdir())
    reserved = {
        "result",
        "job.toml",
        "bootstrap.jl",
        "launch.sh",
        "launch.ps1",
        "job.submit",
        "jobid.txt",
        "submitted",
        "job.ad",
        "job.out",
        "job.err",
        "job.log",
        "depot",
        "portable",
        "history.json",
        "julia.out",
        "julia.err",
        "input.sha256",
        "progress.jsonl",
    }
    if reserved.intersection(files):
        raise ValueError("Reserved file in inputs")
    target.mkdir(mode=0o700)
    shutil.copytree(source, target, dirs_exist_ok=True)
    target.chmod(0o700)
    shutil.copy2(BASE / "bootstrap.jl", target)
    files.append("bootstrap.jl")
    if os == "LINUX":
        cmd = "executable = launch.sh"
        shutil.copy2(BASE / "launch.sh", target)
    else:
        cmd = r"""executable = C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe
arguments = -NoLogo -NoProfile -NonInteractive -ExecutionPolicy RemoteSigned -File launch.ps1
transfer_executable = False"""
        shutil.copy2(BASE / "launch.ps1", target)
        files.append("launch.ps1")
    hashes = {
        p.relative_to(target).as_posix(): digest(p)
        for p in sorted(target.rglob("*"))
        if p.is_file() and p != target / "launch.sh"
    }
    config = (
        f"cpus = {cpus}\nmemory_bytes = {memory * 2**20}\ndisk_bytes = {disk * 2**20}\n"
        f"check_bounds = {str(check_bounds).lower()}\n"
        f'cpu_target = "native"\nopt_level = {opt_level}\n'
        f'os = "{os}"\nrequire = "{safe(require)}"\n[sha256]\n'
    )
    config += "".join(f'"{p}" = "{d}"\n' for p, d in hashes.items())
    (target / "job.toml").write_text(config)
    files.append("job.toml")
    executable = f" QCL_JULIA={julia}" if julia else ""
    bounds = "yes" if check_bounds else "auto"
    (target / "job.submit").write_text(f"""{cmd}
universe = vanilla
getenv = False
environment = "QCL_CPUS={cpus}{executable} QCL_BOUNDS={bounds} QCL_OPT_LEVEL={opt_level} JULIA_PKG_OFFLINE=true JULIA_PKG_PRECOMPILE_AUTO=0 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1"
run_as_owner = False
requirements = (TARGET.OpSys == "{os}") && (TARGET.Arch == "X86_64") && ((TARGET.DynamicSlot =!= true) || (TARGET.Cpus == RequestCpus))
request_cpus = {cpus}
request_memory = {memory}MB
request_disk = {disk}MB
should_transfer_files = YES
when_to_transfer_output = ON_EXIT
transfer_input_files = {",".join(files)}
transfer_output_files = result
log = job.log
output = job.out
error = job.err
queue 1
""")
    (target / "input.sha256").write_text(
        "".join(
            f"{digest(p)}  {p.relative_to(target)}\n"
            for p in sorted(target.rglob("*"))
            if p.is_file()
        )
    )


def run(target, *command):
    return subprocess.check_output(command, cwd=target, text=True)


def validate_inputs(target):
    for line in (target / "input.sha256").read_text().splitlines():
        sha, name = line.split("  ", 1)
        if digest(target / name) != sha:
            raise ValueError(f"Changed input {name}")
    return tomllib.loads((target / "job.toml").read_text())


def capacity(target, *, free_cpus, free_memory_mib, free_disk_kib, usable_memory_mib):
    """Upper bound for identical requests on one partitionable machine."""
    if any(
        type(n) is not int or n < 0
        for n in (free_cpus, free_memory_mib, free_disk_kib, usable_memory_mib)
    ):
        raise ValueError("Expected nonnegative integer capacities")
    cfg = validate_inputs(target)
    cpu, ram, disk = cfg["cpus"], cfg["memory_bytes"], cfg["disk_bytes"]
    if any(type(n) is not int or n < 1 for n in (cpu, ram, disk)):
        raise ValueError("Invalid frozen request")
    limits = {
        "cpus": free_cpus // cpu,
        "slot_memory": free_memory_mib * 2**20 // ram,
        "usable_memory": usable_memory_mib * 2**20 // ram,
        "disk": free_disk_kib * 2**10 // disk,
    }
    return {
        "request": {"cpus": cpu, "memory_bytes": ram, "disk_bytes": disk},
        "limits": limits,
        "upper_bound": min(limits.values()),
    }


def submit(target):
    if (target / "submitted").exists():
        raise FileExistsError("Already submitted. Inspect job.log and condor_q")
    cfg = validate_inputs(target)
    run(target, "condor_submit", "-dry-run", "job.ad", "job.submit")
    ad = (target / "job.ad").read_text()
    for key, n in {
        "Cpus": cfg["cpus"],
        "Memory": cfg["memory_bytes"] // 2**20,
        "Disk": cfg["disk_bytes"] // 2**10,
    }.items():
        if not re.search(rf"(?mi)^Request{key}\s*=\s*{n}\s*$", ad):
            raise ValueError(f"Bad dry-run Request{key}")
    (target / "submitted").touch(exist_ok=False)
    answer = run(target, "condor_submit", "-terse", "job.submit")
    (target / "jobid.txt").write_text(answer)
    print(answer.strip())


FIELDS = (
    "ClusterId,ProcId,JobStatus,QDate,JobStartDate,EnteredCurrentStatus,CompletionDate,"
    "NumJobStarts,ExitBySignal,ExitCode,RemoteWallClockTime,RemoteUserCpu,RemoteSysCpu,"
    "ResidentSetSize,MemoryUsage,DiskUsage,HoldReasonCode,HoldReasonSubCode"
)


def job_id(target):
    job = (target / "jobid.txt").read_text().split()[0]
    if not re.fullmatch(r"\d+\.\d+", job):
        raise ValueError("Invalid job ID")
    return job


def snapshot(target, *, current=False):
    job = job_id(target)
    if current:
        queue = run(target, "condor_q", job, "-json", "-attributes", FIELDS)
        # HTCondor 26.0.1 can return success with empty stdout for no match.
        if records := json.loads(queue.strip() or "[]"):
            return records
    history = run(
        target,
        "condor_history",
        job,
        "-limit",
        "1",
        "-json",
        "-attributes",
        FIELDS,
    )
    return json.loads(history.strip() or "[]")


def status(target):
    records = snapshot(target, current=True)
    if len(records) != 1:
        raise ValueError("No matching job found")
    record = {
        "observed_unix_s": time.time(),
        "ad": records[0],
        "last_write_unix_s": {
            name: (target / name).stat().st_mtime
            for name in ("job.log", "job.out", "job.err")
            if (target / name).is_file()
        },
    }
    line = json.dumps(record)
    with (target / "progress.jsonl").open("a") as out:
        out.write(line + "\n")
    print(line)


def verify(target, *, offline=False):
    cfg = validate_inputs(target)
    job = job_id(target)
    history = target / "history.json"
    records = json.loads(history.read_text()) if offline else snapshot(target)
    if len(records) != 1:
        raise ValueError("No matching finished job. Inspect condor_q and job.log")
    if not offline:
        history.write_text(json.dumps(records, indent=2) + "\n")
    ad = records[0]
    if (
        f"{ad['ClusterId']}.{ad['ProcId']}" != job
        or ad["JobStatus"] != 4
        or ad["ExitBySignal"] is not False
        or ad["ExitCode"] != 0
    ):
        raise ValueError(f"Process failed: {ad}")
    # Windows transfers can arrive on Linux with literal backslashes in filenames.
    if cfg["os"] == "WINDOWS" and not offline:
        for path in target.iterdir():
            if path.is_file() and path.name.startswith("result\\"):
                parts = path.name.split("\\")
                dest = target.joinpath(*(safe(part) for part in parts))
                dest.parent.mkdir(parents=True, exist_ok=True)
                if dest.exists() and digest(dest) != digest(path):
                    raise ValueError("Conflicting Windows output")
                if not dest.exists():
                    shutil.copyfile(path, dest)
    receipt = target / "result/receipt.toml"
    if (
        f"QCL_RECEIPT {digest(receipt)}"
        not in (target / "job.out").read_text(errors="replace").splitlines()
    ):
        raise ValueError("Receipt checksum mismatch")
    info = tomllib.loads(receipt.read_text())
    if info["job_sha256"] != digest(target / "job.toml"):
        raise ValueError("Wrong job configuration")
    slot = info["slot"]
    if cfg.get("check_bounds") and slot.get("check_bounds") is not True:
        raise ValueError("Missing Julia bounds checks")
    # Earlier receipts did not record compiler options. Do not infer their values.
    if ("cpu_target" in cfg or "opt_level" in cfg) and (
        cfg.get("cpu_target") != "native"
        or slot.get("cpu_target") != "native"
        or type(cfg.get("opt_level")) is not int
        or cfg["opt_level"] not in range(4)
        or type(slot.get("opt_level")) is not int
        or slot["opt_level"] != cfg["opt_level"]
    ):
        raise ValueError("Julia compiler options mismatch")
    if any(
        slot[k] != cfg[k] or slot.get("allocated_" + k, cfg[k]) < cfg[k]
        for k in ("cpus", "memory_bytes", "disk_bytes")
    ):
        raise ValueError("Allocated resources mismatch")
    if (
        slot["julia_threads"] != cfg["cpus"]
        or slot["interactive_threads"] != 0
        or slot["blas_threads"] != 1
        or slot.get("fftw_threads", 1) != 1
    ):
        raise ValueError("Thread budget mismatch")
    expected = info["outputs"]
    if cfg["require"] not in expected:
        raise ValueError("Missing mandatory output")
    actual = {
        p.relative_to(target / "result").as_posix(): digest(p)
        for p in (target / "result").rglob("*")
        if p.is_file() and p != receipt
    }
    if expected != actual:
        raise ValueError("Returned files do not match receipt")
    print(
        json.dumps(
            {
                "job": job,
                "process": "completed",
                "checksums": "verified",
                "physics": "unverified",
                "history_source": "archive" if offline else "condor_history",
                "slot": slot,
                "history": ad,
            }
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    prep = commands.add_parser("prepare")
    prep.add_argument("source", type=Path)
    prep.add_argument("target", type=Path)
    prep.add_argument("--os", choices=("LINUX", "WINDOWS"), required=True)
    prep.add_argument(
        "--cpus",
        type=lambda x: x if x == "rings" else int(x),
        required=True,
        metavar="N|rings",
    )
    for name in ("memory", "disk"):
        prep.add_argument("--" + name, type=int, required=True)
    prep.add_argument("--julia")
    prep.add_argument("--check-bounds", action="store_true")
    prep.add_argument("--opt-level", type=int, choices=range(4), default=2)
    prep.add_argument("--require", default="summary.toml")
    for action in ("submit", "status"):
        commands.add_parser(action).add_argument("target", type=Path)
    check = commands.add_parser("verify")
    check.add_argument("target", type=Path)
    check.add_argument("--offline", action="store_true")
    fit = commands.add_parser("capacity", help="upper bound for jobs on one machine")
    fit.add_argument("target", type=Path)
    for name in ("free-cpus", "free-memory-mib", "free-disk-kib", "usable-memory-mib"):
        fit.add_argument("--" + name, type=int, required=True)
    values = vars(parser.parse_args())
    action = values.pop("action")
    if action == "capacity":
        print(json.dumps(capacity(**values)))
    else:
        {"prepare": prepare, "submit": submit, "status": status, "verify": verify}[
            action
        ](**values)
