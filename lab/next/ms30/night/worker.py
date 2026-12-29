"""Одна попытка. Сохраняет неполные выходы и причину остановки."""

import json
import os
import re
import resource
import shutil
import signal
import subprocess
import sys
import time
import tomllib
from contextlib import nullcontext
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from graph import MIB, TOOLS, inventory, manifest, require, sha, shell, write


def verify_card(card, free=2):
    sys.path.insert(0, str(Path("analysis/src").resolve()))
    from qcl_negf_results import modular

    require(
        Path(modular.__file__).resolve().is_relative_to(Path("analysis/src").resolve()),
        "analysis",
    )
    result = modular.verify_modular(Path(card), Path("result/point"))
    history = result["history"]
    require(
        history["status"] == "checked"
        and history["matrix_steps_checked"] == free
        and len(history["earlier_free"]) == free - 1
        and result["physical_validation"] == "pending"
        and result["diagnostic_only"] is True,
        "incomplete independent reading",
    )
    write(Path("result/read.json"), result)


def capacity(row, job, machine):
    # Те же целочисленные ClassAd, что и в lab/next/bootstrap.jl.
    def value(text, key):
        found = re.findall(rf"(?im)^[ \t]*{key}[ \t]*=[ \t]*([0-9]+)[ \t]*$", text)
        require(len(found) == 1, f"integer ClassAd {key}")
        return int(found[0])

    assigned = {}
    for key, n in {
        "Cpus": row["cpu"],
        "Memory": row["memory"],
        "Disk": row["disk"] * 1024,
    }.items():
        assigned[key] = value(machine, key)
        require(value(job, "Request" + key) == n <= assigned[key], "slot " + key)
    require(assigned["Cpus"] == row["cpu"], "slot CPUs")
    return assigned


def slot(site, row):
    assigned = capacity(
        row,
        Path(os.environ["_CONDOR_JOB_AD"]).read_text(),
        Path(os.environ["_CONDOR_MACHINE_AD"]).read_text(),
    )
    write(Path("result/slot.json"), assigned)
    require(os.uname().nodename == site["machine"], "wrong host")
    require(Path.cwd().is_relative_to(Path(site["execute"]).resolve()), "wrong scratch")
    require(len(os.sched_getaffinity(0)) >= row["cpu"], "CPU affinity")
    require(shutil.disk_usage(".").free > row["disk"] * MIB, "scratch capacity")
    for key, n in {
        "CPUS": row["cpu"],
        "MEMORY_BYTES": row["memory"] * MIB,
        "DISK_BYTES": row["disk"] * MIB,
    }.items():
        require(int(os.environ["QCL_SLOT_" + key]) == n, "slot budget")
    for line in Path("/proc/self/cgroup").read_text().splitlines():
        if line.startswith("0::"):
            folder = Path("/sys/fs/cgroup") / line[3:].lstrip("/")
            for path in (folder, *folder.parents):
                limit = path / "memory.max"
                if limit.is_file() and (m := limit.read_text().strip()) != "max":
                    require(int(m) >= row["memory"] * MIB, "cgroup memory")


def stage(command, end, output=None):
    left = int(end - time.time())
    require(left >= 5, "closed time window")
    with nullcontext() if not output else Path(output).open("x") as handle:
        job = subprocess.Popen(command, stdout=handle, start_new_session=True)
        try:
            rc = job.wait(timeout=left)
        except subprocess.TimeoutExpired:
            os.killpg(job.pid, signal.SIGTERM)
            try:
                job.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(job.pid, signal.SIGKILL)
                job.wait()
            raise
        require(rc == 0, f"{command[:4]} exit {rc}")


def execute(control, site, started):
    row, tags = control["row"], control["tags"]
    kind, args = row["kind"], row["args"]
    require(
        time.time() < control["cutoff"]
        and sha(Path("sources.sha256")) == tags["source"],
        "start",
    )
    slot(site, row)
    depot = os.pathsep.join(
        [str(Path("depot").resolve()), str(Path.cwd()), *site["depots"], ""]
    )
    os.environ.update(
        JULIA_DEPOT_PATH=depot,
        JULIA_LOAD_PATH="@:@stdlib",
        JULIA_NUM_PRECOMPILE_TASKS="1",
        QCL_NEGF_SOLVER_PROJECT=str(Path("runner").resolve()),
    )
    julia = [
        "julia",
        "--project=runner",
        "--startup-file=no",
        "--history-file=no",
        "--check-bounds=yes",
        f"--threads={row['cpu']},0",
        f"--heap-size-hint={int(row['memory'] * 0.65)}M",
        "--compiled-modules=existing",
        "-O2",
    ]
    python = [site["python"], "-IB"]
    end = control["deadline"] - 150
    stop = min(started + row["seconds"], end - (300 if kind != "final" else 0))
    if kind == "final":
        stage([*python, TOOLS / "collect.py"], stop)
        return
    if kind == "pytest":
        os.environ["PYTHONPATH"] = os.pathsep.join(
            str(Path(p).resolve()) for p in ("analysis/src", "testdeps")
        )
        os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
        print(
            shell(
                site["python"],
                "-B",
                "-c",
                "import numpy, pytest; from qcl_negf_results import modular; "
                "print(numpy.__version__, pytest.__version__, modular.__file__)",
            ),
            flush=True,
        )
        tests = sorted(Path("analysis/tests").glob("test_modular*.py"))
        require(tests, "no tests")
        stage(
            [
                site["python"],
                "-B",
                "-m",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
                *tests,
            ],
            stop,
            "result/tests.txt",
        )
        return
    require(
        shell("julia", "--version") == "julia version " + site["julia_version"], "Julia"
    )
    if kind in {"card", "zero"}:
        zero = kind == "zero"
        root = Path("zeros" if zero else "cards")
        card = root / args["card"]
        extra = []
        if zero:
            require(
                control.get("zero_parent")
                and args["point"] == args["shift"] == 0
                and args["steps"] == 224
                and args["free"] == 5,
                "zero route",
            )
            extra = [str(args["steps"]), str(args["free"])]
        else:
            require(args["point"] and args["free"] == 2, "field route")
        require(
            sha(card) == args["sha256"]
            and sha(root / args["base"]) == args["base_sha256"],
            "card digest",
        )
        stage(
            [
                *julia,
                TOOLS / "run.jl",
                kind,
                card,
                args["model"],
                str(args["rings"]),
                str(args["energy_nodes"]),
                str(args["shift"]),
                *extra,
            ],
            stop,
        )
        stage(
            [*python, TOOLS / "worker.py", "verify-card", card, str(args["free"])],
            min(end, time.time() + 2400),
        )
    elif kind in {"runner", "solver"}:
        stage([*julia, TOOLS / "run.jl", kind, *args], stop, "result/tests.txt")
    else:
        folder = TOOLS.parent / kind
        name, script, check = {
            "spectrum": ("scan", "scan.jl", "verify.py"),
            "angular": ("angular", "probe.jl", "check.py"),
        }[kind]
        output = Path("result") / (name + ".toml")
        params = [tags["app"], output, *map(str, args)]
        stage([*julia, folder / script, *params], stop)
        stage(
            [*python, folder / check, *params],
            min(end, time.time() + 600),
            output.with_suffix(".json"),
        )
        v = tomllib.loads(output.read_text())["versions"]
        require(
            v["core_revision"] == tags["core"]
            and v["core_git_tree_sha1"] == tags["tree"]
            and v["tree_verified"] is True,
            "Solver version",
        )


def main():
    os.umask(0o077)
    control = json.loads(Path("control.json").read_text())
    site = json.loads(Path("site.json").read_text())
    out = Path("result")
    row = control["row"]
    stats = {
        "start": time.time(),
        "control": sha(Path("control.json")),
        "success": False,
    }
    try:
        execute(control, site, stats["start"])
        require(
            sum(p.stat().st_size for p in inventory(out)) <= row["result"] * MIB,
            "output budget",
        )
        stats["success"] = True
    except Exception as exc:
        stats["reason"] = repr(exc)
        raise
    finally:
        usage = resource.getrusage(resource.RUSAGE_CHILDREN)
        stats.update(
            end=time.time(),
            cpu_seconds=usage.ru_utime + usage.ru_stime,
            rss_kib=usage.ru_maxrss,
        )
        stats["mean_cpus"] = stats["cpu_seconds"] / max(
            0.001, stats["end"] - stats["start"]
        )
        write(out / "status.json", stats)
        (out / "receipt").write_text(manifest(out, inventory(out)))


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "verify-card":
        verify_card(sys.argv[2], int(sys.argv[3]))
    else:
        main()
