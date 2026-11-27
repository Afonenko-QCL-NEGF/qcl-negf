"""Run an immutable Dupont V843 case in one isolated HTCondor sandbox."""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import tomllib
import traceback
import zipfile


HERE = "studies/v843-window-fullq"
EXPECTED_MANIFEST = "0f682678bee9c0284ee4c6de0da17deb6add8a4e608561823afe4bb4afc45474"
EXPECTED_CORE = "0eba158d21148e0cb3f8c4dae31195aad1f2a43d"
EXPECTED_TREE = "8f9346f56da1ec40c58f4707035c2349bb31968f"
STEM = re.compile(r"[A-Za-z][A-Za-z0-9_-]*\Z")
FILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*\Z")
PLACEHOLDER = re.compile(r"\{([^{}]+)\}\Z")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def path_parts(name):
    parts = PurePosixPath(name).parts
    if not parts or PurePosixPath(name).as_posix() != name or any(not FILE.fullmatch(part) for part in parts):
        raise ValueError(f"unsafe archive path {name!r}")
    return parts


def read_receipt(packet, job_sha256, case_id, attempt, target=None):
    """Validate identities and content before exposing any returned member."""
    with zipfile.ZipFile(packet) as result:
        names = result.namelist()
        if len(set(names)) != len(names) or any(not FILE.fullmatch(name) for name in names):
            raise ValueError(f"{packet}: unexpected or repeated ZIP entry")
        status = json.loads(result.read("status.json"))
        if (status["schema"], status["case_id"], status["attempt"], status["job_sha256"]) != (
            "v843-worker-receipt-v1", case_id, attempt, job_sha256
        ):
            raise ValueError(f"{packet}: returned job identity mismatch")
        if set(names) != set(status["artifacts"]) | {"status.json"}:
            raise ValueError(f"{packet}: returned artifact inventory mismatch")
        for name, expected in status["artifacts"].items():
            with result.open(name) as stream:
                actual = hashlib.file_digest(stream, "sha256").hexdigest()
            if actual != expected:
                raise ValueError(f"{packet}: {name} checksum mismatch")
        if status["ok"]:
            if status["classification"] != "completed" or not status["result_sha256"] or any(
                status.get(f"{key}_sha256") != status.get(f"{key}_sha256_observed") for key in ("case", "source")
            ):
                raise ValueError(f"{packet}: incomplete success receipt")
            if status["result_sha256"] != status["artifacts"].get("result.toml"):
                raise ValueError(f"{packet}: result hash is absent or mismatched")
            runtime = tomllib.loads(result.read("runtime.toml").decode("utf-8"))
            if (
                runtime["julia_version"], runtime["core_git_tree_expected"], runtime["core_git_tree_observed"],
                runtime["runner_manifest_sha256"]
            ) != ("1.13.4", EXPECTED_TREE, EXPECTED_TREE, EXPECTED_MANIFEST):
                raise ValueError(f"{packet}: runtime does not match frozen composition")
            measurement = tomllib.loads(result.read("result.toml").decode("utf-8"))
        else:
            measurement = None
        if status["ok"] and target is not None:
            target.mkdir()
            for name in status["artifacts"]:
                with result.open(name) as source, (target / name).open("xb") as output:
                    while block := source.read(1024 * 1024):
                        output.write(block)
    return status, measurement


def extract_source(archive, target):
    target.mkdir()
    with zipfile.ZipFile(archive) as source:
        catalog = json.loads(source.read("source-catalog.json"))
        names = source.namelist()
        if len(names) != len(set(names)) or set(names) != set(catalog) | {"source-catalog.json"}:
            raise ValueError("source archive catalog differs from contents")
        for name, expected in catalog.items():
            dest = target.joinpath(*path_parts(name))
            dest.parent.mkdir(parents=True, exist_ok=True)
            with source.open(name) as stream, dest.open("xb") as output:
                while block := stream.read(1024 * 1024):
                    output.write(block)
            if digest(dest) != expected:
                raise ValueError(f"source archive member differs from catalog: {name}")
    project = target / "runner/Manifest.toml"
    core = tomllib.loads(project.read_text(encoding="utf-8"))["deps"]["QCLNEGF"][0]
    if (digest(project), core["repo-rev"], core["git-tree-sha1"]) != (EXPECTED_MANIFEST, EXPECTED_CORE, EXPECTED_TREE):
        raise ValueError("Runner Manifest or Core revision differs from frozen runtime")


def windows_metrics(process):
    from ctypes import wintypes

    class ProcessMemory(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
            (key, ctypes.c_size_t) for key in (
                "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
                "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage",
            )
        ]

    process.wait()
    handle = wintypes.HANDLE(int(process._handle))
    stamps = [wintypes.FILETIME() for _ in range(4)]
    cpu = None
    if ctypes.windll.kernel32.GetProcessTimes(handle, *(ctypes.byref(stamp) for stamp in stamps)):
        cpu = sum((stamp.dwHighDateTime << 32) + stamp.dwLowDateTime for stamp in stamps[2:]) * 1e-7
    memory = ProcessMemory()
    memory.cb = ctypes.sizeof(memory)
    success = ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(memory), memory.cb)
    return cpu, memory.PeakWorkingSetSize if success else None, "Win32 process handle"


def child_metrics(process):
    if not hasattr(os, "wait4"):
        return windows_metrics(process)
    _, code, usage = os.wait4(process.pid, 0)
    process.returncode = os.waitstatus_to_exitcode(code)
    return usage.ru_utime + usage.ru_stime, usage.ru_maxrss * 1024, "Linux wait4"


def scratch_bytes(root):
    total = 0
    for folder, _, names in os.walk(root, followlinks=False):
        for name in names:
            path = Path(folder, name)
            try:
                if not path.is_symlink():
                    total += path.stat().st_size
            except FileNotFoundError:
                continue
    return total


def run_child(command, work_root, log, env, telemetry):
    stop = threading.Event()
    usage = []

    def sample():
        while not stop.is_set():
            usage.append(scratch_bytes(work_root))
            stop.wait(5)

    monitor = threading.Thread(target=sample, daemon=True)
    monitor.start()
    start = time.monotonic()
    try:
        with log.open("xb") as stream:
            process = subprocess.Popen(command, stdout=stream, stderr=subprocess.STDOUT, env=env)
            cpu, rss, account = child_metrics(process)
            telemetry.update(cpu_seconds=cpu, peak_rss_bytes=rss, accounting_source=account,
                             exit_code=process.returncode)
    finally:
        telemetry["wall_seconds"] = time.monotonic() - start
        stop.set()
        monitor.join()
        usage.append(scratch_bytes(work_root))
        telemetry.update(scratch_high_water_bytes_observed=max(usage), scratch_samples=len(usage))
    if process.returncode != 0:
        raise RuntimeError(f"Julia returned {process.returncode}; see calculation.log")


def resolve_args(args, source, output, parent_roots):
    resolved = []
    for arg in args:
        placeholder = PLACEHOLDER.fullmatch(arg)
        if not placeholder:
            resolved.append(arg)
            continue
        key, *parts = placeholder[1].split(":")
        if key == "outdir" and not parts:
            path = output
        elif key == "output" and not parts:
            path = output / "result.toml"
        elif key == "source" and len(parts) == 1:
            path = source.joinpath(*path_parts(parts[0]))
            if not path.is_file():
                raise ValueError(f"source argument {parts[0]!r} is absent from archive")
        elif key == "parent" and len(parts) in (1, 2):
            filename = parts[1] if len(parts) == 2 else "result.toml"
            if not FILE.fullmatch(filename):
                raise ValueError(f"unsafe parent member {filename!r}")
            path = parent_roots[parts[0]] / filename
            if not path.is_file():
                raise ValueError(f"missing verified parent artifact: {parts[0]} {filename}")
        else:
            raise ValueError(f"unknown argument placeholder {arg!r}")
        resolved.append(str(path))
    return resolved


def calculate(case, job, source, output, work, telemetry, parent_roots):
    cpus = job["cpus"]
    julia_threads = job["julia_threads"]
    blas_threads = job["blas_threads"]
    visible = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count()
    if visible is not None and cpus > visible:
        raise ValueError(f"assigned {cpus} CPUs but can only observe {visible}")
    telemetry.update(julia_threads_requested=julia_threads, blas_threads_requested=blas_threads, cpus_visible=visible)
    env = os.environ.copy()
    env.pop("QCL_NEGF_PROJECT", None)
    env.update(JULIA_NUM_THREADS=f"{julia_threads},0", JULIA_NUM_GC_THREADS="1",
               JULIA_NUM_PRECOMPILE_TASKS="1", JULIA_PKG_OFFLINE="true",
               JULIA_LOAD_PATH="@:@stdlib" if os.name == "posix" else "@;@stdlib",
               OPENBLAS_NUM_THREADS=str(blas_threads), OMP_NUM_THREADS=str(blas_threads),
               MKL_NUM_THREADS=str(blas_threads), QCL_V843_CORE_TREE=EXPECTED_TREE,
               QCL_V843_JULIA_THREADS=str(julia_threads), QCL_V843_BLAS_THREADS=str(blas_threads),
               QCL_V843_RUNTIME_OBSERVATION=str(output / "runtime.toml"))
    if job["worker_os"] != platform.system().lower():
        raise ValueError("worker OS differs from the submitted job")
    if os.name == "nt":
        depot = Path("windows-depot.tar.gz")
        observed = digest(depot)
        telemetry["windows_depot_sha256_observed"] = observed
        if observed != job["windows_depot_sha256"]:
            raise ValueError("Windows depot archive hash mismatch")
        local_depot = work / "depot"
        with tarfile.open(depot, "r:gz") as payload:
            payload.extractall(local_depot, filter="data")
        home = work / "home"
        home.mkdir()
        env.update(HOME=str(home), USERPROFILE=str(home), JULIA_DEPOT_PATH=str(local_depot)+os.pathsep)
    julia = env["QCL_JULIA"]
    folder = source / HERE
    args = resolve_args(case["args"], source, output, parent_roots)
    script = folder / ("h.jl" if case["family"] == "H" else "q.jl")
    command = [julia, "--startup-file=no", f"--threads={julia_threads},0", "--gcthreads=1",
               f"--project={source / 'runner'}", "--load", str(folder / "runtime.jl"), str(script), *args]
    print(f"Starting {case['id']} on {platform.system()}; Julia={julia_threads} BLAS={blas_threads}", flush=True)
    run_child(command, work, output / "calculation.log", env, telemetry)
    runtime = tomllib.loads((output / "runtime.toml").read_text(encoding="utf-8"))
    telemetry.update(julia_threads_observed=runtime["julia_threads"], blas_threads_observed=runtime["blas_threads"])
    primary = output / case.get("result", "result.toml")
    tomllib.loads(primary.read_text(encoding="utf-8"))
    files = {"result.toml": primary}
    for name in case.get("extras", []):
        files[name] = output / name
        if not files[name].is_file() or not files[name].stat().st_size:
            raise ValueError(f"missing declared output {name}")
    return files


def main(args):
    source_file, case_file, job_file, packet = map(Path, args)
    parent_roots = {}
    telemetry = dict.fromkeys((
        "wall_seconds", "cpu_seconds", "peak_rss_bytes", "scratch_high_water_bytes_observed",
        "julia_threads_requested", "blas_threads_requested", "julia_threads_observed", "blas_threads_observed",
        "windows_depot_sha256_observed",
    ))
    with tempfile.TemporaryDirectory(prefix="v843-work-", dir=Path.cwd()) as temp:
        work = Path(temp)
        output = work / "output"
        output.mkdir()
        observed_case = observed_source = None
        files = {}
        job = read_json(job_file)
        status = {"schema": "v843-worker-receipt-v1", "case_id": job["id"], "family": job["family"],
                  "attempt": job["attempt"], "job_sha256": digest(job_file), "case_sha256": job["case_sha256"],
                  "source_sha256": job["source_sha256"], "classification": "technical", "ok": False,
                  "error": None, "result_sha256": None, "parents": {}, "telemetry": telemetry}
        started = time.monotonic()
        try:
            observed_case, observed_source = digest(case_file), digest(source_file)
            if (observed_case, observed_source) != (job["case_sha256"], job["source_sha256"]):
                raise ValueError("transferred case or source checksum differs")
            case = read_json(case_file)
            if (case["id"], case["family"]) != (job["id"], job["family"]):
                raise ValueError("case identity differs from job")
            source = work / "source"
            extract_source(source_file, source)
            for parent_id, parent in job["parents"].items():
                name = parent["packet"]
                packet_in = Path(name)
                parent_roots[parent_id] = work / "parents" / parent_id
                parent_roots[parent_id].parent.mkdir(exist_ok=True)
                receipt, _ = read_receipt(
                    packet_in, parent["job_sha256"], parent_id, parent["attempt"], target=parent_roots[parent_id]
                )
                if not receipt["ok"]:
                    raise ValueError(f"parent {parent_id} is technically incomplete")
                status["parents"][parent_id] = {"attempt": parent["attempt"], "packet_sha256": digest(packet_in),
                                                 "artifacts": receipt["artifacts"]}
            files = calculate(case, job, source, output, work, telemetry, parent_roots)
            status.update(ok=True, classification="completed", result_sha256=digest(files["result.toml"]))
        except Exception:
            status["error"] = traceback.format_exc()
            print(status["error"], file=sys.stderr, flush=True)
        for name in ("runtime.toml", "calculation.log"):
            if (output / name).is_file():
                files[name] = output / name
        if telemetry["scratch_high_water_bytes_observed"] is None:
            telemetry["scratch_high_water_bytes_observed"] = scratch_bytes(work)
        status.update(case_sha256_observed=observed_case, source_sha256_observed=observed_source,
                      worker_wall_seconds=time.monotonic() - started,
                      artifacts={name: digest(path) for name, path in files.items()})
        with zipfile.ZipFile(packet, "x", compression=zipfile.ZIP_DEFLATED) as result:
            for name, path in files.items():
                result.write(path, name)
            result.writestr("status.json", json.dumps(status, indent=2, allow_nan=False) + "\n")
    return 0 if status["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
