"""Подготовить одноразовый DAG M и S. Команда plan не обращается к пулу."""

import argparse
import hashlib
import itertools
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import tomllib
from pathlib import Path

TOOLS = Path("lab/next/ms30/night")
PACK = Path("pack")
MIB = 2**20
WINDOW = 8 * 3600
FINAL_RESERVE = 1800


def require(ok, label):
    if not ok:
        raise ValueError(label)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write(path, data):
    with path.open("x") as stream:
        json.dump(
            data, stream, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False
        )
        stream.write("\n")


def shell(*args, cwd=None, timeout=60):
    return subprocess.check_output(args, text=True, cwd=cwd, timeout=timeout).strip()


def inventory(root):
    paths = sorted(root.rglob("*"))
    require(not root.is_symlink() and not any(p.is_symlink() for p in paths), "symlink")
    return [p for p in paths if p.is_file()]


def manifest(root, paths):
    return "".join(f"{sha(p)}  {p.relative_to(root)}\n" for p in sorted(paths))


def validate_pack():
    files = inventory(PACK)
    source = PACK / "sources.sha256"
    files.remove(source)
    require(
        manifest(PACK, files).splitlines()
        == sorted(source.read_text().splitlines(), key=lambda line: Path(line[66:])),
        "changed source inventory",
    )
    for p in files:
        require(not any(c in str(p) for c in "\n\r\\"), "ambiguous source path")
    tags = {
        key: (PACK / f"{key}.rev").read_text().strip()
        for key in ("app", "core", "tree")
    }
    require(all(re.fullmatch("[a-f0-9]{40}", s) for s in tags.values()), "version")
    (dep,) = tomllib.loads((PACK / "runner/Manifest.toml").read_text())["deps"][
        "QCLNEGF"
    ]
    require(
        (tags["core"], tags["tree"]) == (dep["repo-rev"], dep["git-tree-sha1"]),
        "unpinned Solver",
    )
    shell(
        sys.executable, "-IB", "lab/next/ms30/cards.py", "cards", "--verify", cwd=PACK
    )
    tags["source"] = sha(source)
    return tags


def check_entries(jobs):
    packages = list((PACK / "packages/QCLNEGF").glob("*/src/QCLNEGF.jl"))
    require(len(packages) == 1, "expected one Solver package")
    core = packages[0].parents[1]
    required = [
        core / "test/support/common.jl",
        core / "test/support/field_la_reference.jl",
        core / "test/support/bdd_joint.jl",
        PACK / "runner/src/QCLNEGFRunner.jl",
        PACK / "runner/examples/13_v843_phase_inputs.jl",
        PACK / "runner/scripts/resource_plan.jl",
        PACK / "runner/test/support/modular_s.jl",
        PACK / "runner/test/support/equilibrium_pair.jl",
        PACK / "runner/examples/config/reference-2019-70k.yaml",
        PACK / "examples/v843-spectrum/phases-140K.toml",
        PACK / "lab/next/shift28/test_inputs.jl",
        PACK / "analysis/src/qcl_negf_contracts/__init__.py",
        *[
            PACK / f"analysis/tests/test_equilibrium_{name}.py"
            for name in (
                "bdd_assess",
                "bdd_export",
                "bdd_replay",
                "contour",
                "matsubara",
            )
        ],
        PACK / "analysis/src/qcl_negf_results/modular.py",
        PACK / TOOLS / "start.sh",
        PACK / TOOLS / "run.jl",
        PACK / TOOLS / "worker.py",
        PACK / TOOLS / "collect.py",
        PACK / TOOLS / "hook.py",
        PACK / "lab/next/iv29/spectrum/reference.toml",
        PACK / "lab/next/iv29/spectrum/edges.jl",
        PACK / "lab/next/iv29/spectrum/wannier.jl",
        PACK / "lab/next/iv29/spectrum/check.py",
        PACK / "lab/next/iv29/spectrum/check_wannier.py",
        PACK / "lab/next/ms30/angular/probe.jl",
        PACK / "lab/next/ms30/angular/check.py",
        PACK / "lab/next/ms30/spectrum/scan.jl",
        PACK / "lab/next/ms30/spectrum/verify.py",
        PACK / "lab/next/ms30/spectrum/collect.py",
    ]
    for row in jobs.values():
        if row["kind"] in {"solver", "runner"}:
            root = (
                core / "test/numerics"
                if row["kind"] == "solver"
                else PACK / "runner/test/integration"
            )
            for stem in row["args"]:
                folder = (
                    root.parent / "contracts" if stem == "route_inventory" else root
                )
                required.append(folder / f"{stem}.jl")
    missing = [str(p) for p in required if not p.is_file()]
    require(not missing, f"missing runtime sources: {missing}")
    require(
        any((PACK / "analysis/tests").glob("test_modular*.py")), "missing pytest files"
    )
    require(
        os.access(PACK / TOOLS / "start.sh", os.X_OK), "start.sh must be executable"
    )


def tasks(cards):
    """Бюджет в МиБ. Независимые ветви сравниваются только после возврата."""
    require(
        cards["schema"] == "ms30-cards/v1" and cards["diagnostic_only"] is True, "plan"
    )
    jobs = {}

    def add(key, kind, args, cpu, memory, disk, result, seconds, priority):
        require(re.fullmatch("[a-z][a-z0-9-]*", key) and key not in jobs, f"case {key}")
        jobs[key] = {
            "kind": kind,
            "args": args,
            "cpu": cpu,
            "memory": memory,
            "disk": disk,
            "result": result,
            "seconds": seconds,
            "priority": priority,
        }

    add("angular", "angular", [], 1, 3072, 1024, 16, 900, 200)
    for nz, phases, tails, panel in itertools.product(
        (576, 1152), (19, 39), (1, 4, 8), range(5)
    ):
        key = f"w{nz}-f{phases}-t{tails}-k{panel}"
        add(
            key,
            "spectrum",
            [nz, phases, tails, panel],
            2,
            4096 if nz == 1152 else 3072,
            1024,
            32,
            1800,
            170 if panel == 0 else 85,
        )
    tests = {
        "basis": ["linked_modular_s", "linked_modular_wfast"],
        "scatter": ["linked_modular_impurity", "linked_source_grid"],
        "route": [
            "route_inventory",
            "modular_execution_route",
            "equilibrium_modular_rank",
            "equilibrium_modular_impurity",
        ],
        "phase": [
            "modular_phase_series",
            "equilibrium_modular_phase_card",
            "equilibrium_modular_phase_run",
        ],
        "modular": [
            "equilibrium_modular",
            "equilibrium_modular_s",
            "equilibrium_modular_candidate_limit",
        ],
    }
    for key, names in tests.items():
        add(
            "test-" + key,
            "solver" if key in {"basis", "scatter"} else "runner",
            names,
            2,
            4096,
            3072,
            32,
            2400,
            250,
        )
    add("test-analysis", "pytest", [], 1, 4096, 3072, 32, 1800, 250)
    for case in cards["cases"]:
        key = case["id"]
        nk, ne = case["rings"], case["energy_nodes"]
        require(
            min(nk, ne) > 0 and case["free"] == 2 and case["command"] == "modular",
            "cards",
        )
        size = math.ceil(nk * ne / (4 * 1793))
        # Прямые шаги без истории, два комплекта матриц. Runner проводит
        # второй допуск по полной оценке до численной подстановки.
        cpu = min(nk, 4 if size == 1 else 6 if size <= 4 else 10)
        memory = 5120 + 1280 * size
        result = 320 * size + 96
        suffix = key.split("-", 1)[-1]
        if key in {"s3", "m6", "s3-k16", "m6-k16"}:
            priority = 190
        elif suffix in {"area-k16", "la64-k16", "area-la64-k16"}:
            priority = 185
        elif case["point"] == 1 and suffix.startswith(("area-la", "area48-la")):
            priority = 175
        else:
            priority = 130 if case["point"] == 1 else 90
        add(key, "card", case, cpu, memory, result + 1536, result, 3600, priority)
    return jobs


def estimate(jobs):
    return {
        "n": len(jobs),
        "results_MiB": sum(row["result"] for row in jobs.values()),
        "max_slot_MiB": max(row["memory"] for row in jobs.values()),
        "max_slot_cpus": max(row["cpu"] for row in jobs.values()),
        "stage_limits_cpu_hours": round(
            sum(row["cpu"] * row["seconds"] for row in jobs.values()) / 3600, 1
        ),
        "window_seconds": WINDOW,
        "strict_points": 0,
    }


def snapshot():
    return {
        "epoch": int(time.time()),
        "slots": json.loads(
            shell(
                "condor_status",
                "-constraint",
                "PartitionableSlot",
                "-json",
                "-attributes",
                "Machine,Name,Cpus,TotalCpus,Memory,TotalMemory,Disk,TotalDisk,LastHeardFrom",
            )
        ),
        "queue": shell(
            "condor_q",
            "-allusers",
            "-af",
            "ClusterId",
            "ProcId",
            "JobStatus",
            "RemoteHost",
            "QCLAttempt",
            "RequestCpus",
            "MemoryUsage",
            "RemoteUserCpu",
            "DiskUsage",
        ),
        "free_mib": shutil.disk_usage(".").free // MIB,
    }


def admission(site, jobs, state, now):
    (host,) = [s for s in state["slots"] if s["Machine"] == site["machine"]]
    require(-30 <= now - host["LastHeardFrom"] <= 420, "stale slot")
    require(not state["queue"], "non-empty queue")
    require(
        host["Memory"] == host["TotalMemory"] and host["Cpus"] == host["TotalCpus"],
        "occupied",
    )
    require(
        all(
            row["memory"] <= host["Memory"] and row["cpu"] <= host["Cpus"]
            for row in jobs.values()
        ),
        "slot too small",
    )
    disk = sum(
        sorted((row["disk"] for row in jobs.values()), reverse=True)[
            : int(host["Cpus"])
        ]
    )
    require(host["Disk"] >= 1024 * disk, "EXECUTE reserve")
    require(
        state["free_mib"] >= 16384 + estimate(jobs)["results_MiB"], "returns reserve"
    )


def preflight(site, jobs, source):
    research = Path.home() / "research"
    active = research / "active"
    require(
        Path.cwd().parent == (active / "ms30").resolve(), "new SSD attempt required"
    )
    require(re.fullmatch(r"[a-zA-Z0-9_./-]+", str(Path.cwd())), "unsafe path")
    require(
        shell("findmnt", "-n", "-T", active, "-o", "TARGET") == str(active.resolve()),
        "active mount",
    )
    require(
        Path(site["execute"]).is_dir()
        and shell("condor_config_val", "-startd", "EXECUTE") == site["execute"]
        and shell("condor_config_val", "-startd", "STARTD_RECOMPUTE_DISK_FREE").lower()
        == "true",
        "EXECUTE configuration",
    )
    require(
        len(
            {
                p.stat().st_dev
                for p in (active, research / "runs", Path(site["execute"]))
            }
        )
        == 3,
        "active, runs, EXECUTE must be separate",
    )
    # Проверяем среду чтения до расхода слотов. Импорты из переданного
    # набора независимы от версии приложения, установленной на сервере.
    domain = shell("condor_config_val", "-startd", "UID_DOMAIN")
    require(
        domain and domain == shell("condor_config_val", "-schedd", "UID_DOMAIN"),
        "shared UID domain for FINAL",
    )
    require(
        site["depots"] and all(Path(d).is_dir() for d in site["depots"]), "Julia depots"
    )
    julia = shell("env", "PATH=/usr/local/bin:/usr/bin:/bin", "julia", "--version")
    require(julia == "julia version " + site["julia_version"], "Julia")
    environment = shell(
        site["python"],
        "-IB",
        "-c",
        "import sys, numpy, h5py; sys.path[:0] = ['analysis/src', 'testdeps']; "
        "import pytest; "
        "from qcl_negf_results.modular import verify_modular; "
        "print(sys.version, numpy.__version__, h5py.__version__, pytest.__version__, pytest.__file__)",
        cwd=PACK,
    )
    state = snapshot()
    state["uid_domain"] = domain
    state["julia"] = julia
    state["analysis"] = environment
    state["pytest_packed"] = (PACK / "testdeps/pytest/__init__.py").is_file()
    admission(site, jobs, state, time.time())
    require(
        not shell(
            "condor_history",
            "-constraint",
            f'QCLSource == "{source}"',
            "-limit",
            "1",
            "-af",
            "ClusterId",
        ),
        "matching previous submission",
    )
    for root in (active, research / "runs"):
        for earlier in (root / "ms30").glob("*/night.submitting"):
            old = json.loads((earlier.parent / "night.json").read_text())
            require(old["tags"]["source"] != source, f"previous attempt {earlier}")
            tags = json.loads(Path("night.json").read_text())["tags"]
            require(
                any(old["tags"][k] != tags[k] for k in ("app", "core", "tree"))
                or old["jobs"] != jobs,
                f"same operations and software {earlier}",
            )
    return state


def submit_text(key, row, site, tags, cutoff, deadline, entries):
    cpu, mem, disk = row["cpu"], row["memory"], row["disk"]
    controls = f"QCL_SLOT_CPUS={cpu} QCL_SLOT_MEMORY_BYTES={mem * MIB} QCL_SLOT_DISK_BYTES={disk * MIB}"
    return f"""universe = vanilla
executable = ../pack/{TOOLS}/start.sh
getenv = False
environment = "{controls} JULIA_PKG_OFFLINE=true JULIA_PKG_PRECOMPILE_AUTO=0 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 OMP_NUM_THREADS=1"
requirements = (MY.NumJobStarts == 0) && (time() < {cutoff}) && (TARGET.OpSys == "LINUX") && (TARGET.Arch == "X86_64") && (TARGET.Cpus >= RequestCpus) && (TARGET.Memory >= RequestMemory) && (TARGET.Disk >= RequestDisk) && ((TARGET.DynamicSlot =!= true) || (TARGET.Cpus == RequestCpus)) && (TARGET.Machine == "{site["machine"]}")
request_cpus = {cpu}
request_memory = {mem}MB
request_disk = {disk}MB
should_transfer_files = YES
when_to_transfer_output = ON_EXIT_OR_EVICT
transfer_input_files = {",".join(entries)},../site.json,control.json,launch.sha256
transfer_output_files = result
log = job.log
output = job.out
error = job.err
+QCLAttempt = "ms30-{key}"
+QCLFamily = "ms30"
+QCLSource = "{tags["source"]}"
+QCLStartBefore = {cutoff}
periodic_remove = ((JobStatus == 1) && ((time() >= {cutoff}) || (NumJobStarts > 0))) || (time() >= {deadline})
queue 1
"""


def build(site, tags, jobs, now):
    end = now + WINDOW
    entries = [str(Path("..") / p) for p in sorted(PACK.iterdir())]
    require(
        all(re.fullmatch("[a-zA-Z0-9./_-]+", e) for e in entries), "invalid pack entry"
    )
    lines = ["NODE_STATUS_FILE night.status 30 ALWAYS-UPDATE"]
    write(
        Path("night.json"),
        {
            "tags": tags,
            "jobs": jobs,
            "start": now,
            "end": end,
            "budget": estimate(jobs),
        },
    )
    paths = [Path("night.json"), Path("site.json"), PACK / "sources.sha256"]
    final = {
        "kind": "final",
        "args": [],
        "cpu": 1,
        "memory": 3072,
        "disk": 3072,
        "result": 256,
        "seconds": 1350,
    }
    for key, row in (jobs | {"report": final}).items():
        folder = Path(key)
        folder.mkdir()
        node = key.replace("-", "_")
        is_final = key == "report"
        deadline = end - (90 if is_final else FINAL_RESERVE)
        cutoff = deadline - (900 if is_final else min(row["seconds"], 2100) + 360)
        spec = {
            "key": key,
            "row": row,
            "tags": tags,
            "root": str(Path.cwd()),
            "cutoff": cutoff,
            "deadline": deadline,
            "index": sha(Path("night.json")),
        }
        write(folder / "control.json", spec)
        (folder / "launch.sha256").write_text(
            f"{sha(folder / 'control.json')}  control.json\n{sha(Path('site.json'))}  site.json\n"
            f"{tags['source']}  sources.sha256\n"
        )
        ad = submit_text(key, row, site, tags, cutoff, deadline, entries)
        (folder / "job.submit").write_text(ad)
        shell("condor_submit", "-dry-run", "job.ad", "job.submit", cwd=folder)
        forecast = (folder / "job.ad").read_text()
        for item in (
            f"RequestCpus={row['cpu']}",
            f"RequestMemory={row['memory']}",
            f"RequestDisk={row['disk'] * 1024}",
            f'TARGET.Machine == "{site["machine"]}"',
            "TARGET.Cpus >= RequestCpus",
            "TARGET.Memory >= RequestMemory",
            "TARGET.Disk >= RequestDisk",
            "TARGET.Cpus == RequestCpus",
            f"time() < {cutoff}",
            "MY.NumJobStarts == 0",
        ):
            require(item in forecast, f"ClassAd {item}")
        paths.extend(inventory(folder))
        kind = "FINAL" if is_final else "JOB"
        lines.append(f"{kind} {node} job.submit DIR {key}")
        hook = (PACK / TOOLS / "hook.py").resolve()
        lines.append(f"SCRIPT PRE {node} /usr/bin/python3 -IB {hook} {key}")
        lines.append(f"SCRIPT POST {node} /usr/bin/python3 -IB {hook} {key} $RETURN")
        if not is_final:
            lines.append(f"PRIORITY {node} {row['priority']}")
    dag = Path("night.dag")
    dag.write_text("\n".join(lines) + "\n")
    shell(
        "condor_submit_dag", "-no_submit", "-maxjobs", "48", "-maxidle", "20", str(dag)
    )
    sub = Path("night.dag.condor.sub")
    text = sub.read_text()
    require(text.count("\nqueue") == 1, "DAGMan submit template")
    sub.write_text(
        text.replace(
            "\nqueue",
            f'\n+QCLFamily = "ms30"\n+QCLAttempt = "ms30-graph"\n'
            f'+QCLSource = "{tags["source"]}"\nperiodic_remove = time() >= {end}\nqueue',
        )
    )
    shell("condor_submit", "-dry-run", "night.ad", str(sub))
    require(tags["source"] in Path("night.ad").read_text(), "DAGMan tag")
    paths.extend([dag, sub, Path("night.ad")])
    Path("night.sha256").write_text(manifest(Path("."), paths))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("plan", "prepare", "submit"))
    args = parser.parse_args()
    os.umask(0o077)
    tags = validate_pack()
    jobs = tasks(json.loads((PACK / "cards/plan.json").read_text()))
    check_entries(jobs)
    print(json.dumps(dict(tags=tags, **estimate(jobs)), sort_keys=True), flush=True)
    if args.action == "plan":
        return
    site = json.loads(Path("site.json").read_text())
    require(
        not (PACK / "PREVIEW-NO-SUBMIT").exists()
        and site.get("preview_only") is not True,
        "preview only",
    )
    require(
        re.fullmatch("[A-Za-z0-9.-]+", site["machine"]) and site["machine"] != "QC",
        "target",
    )
    require(
        all(Path(p).is_absolute() for p in [site["python"], *site["depots"]]),
        "environment",
    )
    if args.action == "prepare":
        require(not Path("night.json").exists(), "new attempt required")
        build(site, tags, jobs, int(time.time()))
        print(sha(Path("night.sha256")))
        return
    shell("sha256sum", "--check", "--strict", "--quiet", "night.sha256")
    index = json.loads(Path("night.json").read_text())
    require(index["tags"] == tags and index["jobs"] == jobs, "changed plan")
    require(0 <= time.time() - index["start"] < 600, "expired plan")
    state = preflight(site, jobs, tags["source"])
    write(Path("night.preflight.json"), state)
    Path("night.submitting").touch(exist_ok=False)
    job = shell("condor_submit", "-terse", "night.dag.condor.sub")
    Path("night.submitted").write_text(job + "\n")
    print(job)


if __name__ == "__main__":
    main()
