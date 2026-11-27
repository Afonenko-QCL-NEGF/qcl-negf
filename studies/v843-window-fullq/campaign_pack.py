"""Freeze, render, validate and optionally submit the V843 research DAG."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import zipfile

from campaign_worker import (
    EXPECTED_CORE, EXPECTED_MANIFEST, EXPECTED_TREE, FILE, HERE, PLACEHOLDER, STEM,
    digest, path_parts, read_json, read_receipt,
)


SCRIPT = Path(__file__).resolve()
TREE = SCRIPT.parents[2]
BASE = "afc8f9d68fed7c09ffcbd1f7606c6ce546e3db81"
RELEASE = "v843-window-fullq-transfer-20261127"
HANDOFF_SHA256 = "94b10c7ab7d66426b30206527903f3b234eaf3a52700f8200a171eba9599325a"
INPUTS = {
    "inputs/b11.json": "b7fbff6c750fcdd9c682d76cf0c05ad8b6ed2fc51ad4fd6610694a30553f3825",
    "inputs/basis.h5": "230bb2c2e2728c318999807f3c2c3ea068aa508ca89eb5ba133bc46cba8a0d22",
    "inputs/h_anchor_Z288.bin": "638f726e860c6b3ad0ef75a8545a7b840f9acacc335d3b5e0c1a009eddf02d80",
}
BASE_PREFIXES = (
    "runner/", "studies/v843-spectrum/", "studies/v843-overnight-front/",
    "studies/fath-v843/controls/v843-input/dupont/",
)
ARCHIVE = Path("/srv/qcl/home/qcl/campaigns/v843-overnight-40401ba.bGKtsoC1")
WINDOWS_DEPOT_SHA256 = "58efbcaa67f5fdb8571eb10e5577475de47b410ff855a18a20a58f6245c02957"
LINUX = {
    "qcl-condor": ("/opt/julia-1.13.4/bin/julia", "/srv/qcl/home/qcl/.julia", 38912),
    "cachyos-qcl-local": ("/usr/bin/julia", "/var/lib/qcl-worker/.julia", 5120),
}
WINDOWS_MEMORY = dict(zip((f"qcl-win-{i}" for i in range(1, 7)),
                          (18432, 19456, 13312, 14336, 15360, 13312)))
PORTABLE_PATH = re.compile(r"[A-Za-z0-9_./-]+\Z")
SAFE_TOKEN = re.compile(r"[A-Za-z0-9_.@-]+\Z")
ARTIFACT_RESERVED = {"status.json", "runtime.toml", "calculation.log"}


def write_json(path, data):
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(data, stream, indent=2, sort_keys=True, allow_nan=False)
        stream.write("\n")


def run(argv, **kwargs):
    kwargs.setdefault("text", True)
    return subprocess.run(argv, check=True, **kwargs)


def topological(cases):
    mapped = {case["id"]: case for case in cases}
    ordered = []
    waiting = dict(mapped)
    while waiting:
        progressed = [case for case in waiting.values() if all(parent not in waiting for parent in case["parents"])]
        if not progressed:
            raise ValueError(f"DAG contains a cycle involving {sorted(waiting)}")
        for case in progressed:
            del waiting[case["id"]]
            ordered.append(case)
    return ordered


def checked_cases(supplied):
    cases = supplied["cases"] if isinstance(supplied, dict) else supplied
    if not cases or not isinstance(cases, list):
        raise ValueError("case inventory must contain a nonempty case array")
    result = []
    seen = set()
    for entry in cases:
        row = dict(entry)
        name = row["id"]
        family = row["family"]
        if not STEM.fullmatch(name) or name in seen or name.startswith("READY_") or family not in ("H", "Q"):
            raise ValueError(f"invalid or duplicated case ID/family: {name} {family}")
        seen.add(name)
        args = row["args"]
        if not isinstance(args, list) or not all(isinstance(arg, str) and arg for arg in args):
            raise ValueError(f"{name}: args must be nonempty strings")
        if not any(arg in ("{output}", "{outdir}") for arg in args):
            args = [*args, "{output}"]
        row["args"] = args
        parents = row.setdefault("parents", [])
        if not isinstance(parents, list) or len(parents) != len(set(parents)):
            raise ValueError(f"{name}: missing or duplicated parents")
        if "worker_os" in row and row["worker_os"] not in ("linux", "windows"):
            raise ValueError(f"{name}: unknown worker OS")
        if "worker_domain" in row and not SAFE_TOKEN.fullmatch(row["worker_domain"]):
            raise ValueError(f"{name}: invalid worker domain")
        for key in ("cpus", "memory_mib", "disk_mib", "julia_threads", "blas_threads", "attempt"):
            if key in row and (type(row[key]) is not int or row[key] < 1):
                raise ValueError(f"{name}: {key} must be a positive integer")
        if "priority" in row and type(row["priority"]) is not int:
            raise ValueError(f"{name}: priority must be an integer")
        artifacts = [row.get("result", "result.toml"), *row.get("extras", [])]
        if len(artifacts) != len(set(artifacts)) or any(
            not FILE.fullmatch(artifact) or artifact in ARTIFACT_RESERVED for artifact in artifacts
        ) or "result.toml" in row.get("extras", []):
            raise ValueError(f"{name}: invalid output names {artifacts}")
        for arg in args:
            placeholder = PLACEHOLDER.fullmatch(arg)
            if placeholder:
                key, *parts = placeholder[1].split(":")
                if key == "source" and len(parts) == 1:
                    path_parts(parts[0])
                elif key == "parent" and len(parts) in (1, 2) and parts[0] in parents:
                    if len(parts) == 2 and not FILE.fullmatch(parts[1]):
                        raise ValueError(f"{name}: unrecognized parent artifact name")
                elif arg not in ("{output}", "{outdir}"):
                    raise ValueError(f"{name}: unrecognized argument {arg!r}")
            elif "{" in arg or "}" in arg:
                raise ValueError(f"{name}: invalid argument {arg!r}")
        result.append(row)
    for row in result:
        if set(row["parents"]) - seen:
            raise ValueError(f"{row['id']}: one or more unknown parent cases")
    return topological(result)


def source_bytes(batch):
    result = run(["git", "archive", "--format=tar", BASE, *(prefix.rstrip("/") for prefix in BASE_PREFIXES)],
                 cwd=TREE, text=False, stdout=subprocess.PIPE)
    payload = {}
    with tarfile.open(fileobj=io.BytesIO(result.stdout)) as source:
        for member in source:
            if member.isdir() or any(part.startswith(".") for part in Path(member.name).parts):
                continue
            path_parts(member.name)
            if not member.isfile():
                raise ValueError(f"unexpected Git archive entry {member.name}")
            payload[member.name] = source.extractfile(member).read()
    historical = "studies/v843-full-window-first-map/campaign.toml"
    original = Path("/tmp/qcl-v843-first-map-f413ff9")
    payload[historical] = run(
        ["git", "-C", str(original), "show", f"082de5a9c78a5251c222e2b2e9576dfff853f1a8:{historical}"],
        text=False, stdout=subprocess.PIPE,
    ).stdout
    if hashlib.sha256(payload[historical]).hexdigest() != "10c9afcee7df57ba03815f8b4fb11f9fbe257cb41f4c80167b66bd256a4031d5":
        raise ValueError("the original DAG154 protocol differs from its frozen hash")
    overlay = {}
    for path in SCRIPT.parent.rglob("*"):
        relative = path.relative_to(SCRIPT.parent)
        if any(part.startswith(".") or part == "__pycache__" for part in relative.parts):
            continue
        if path.is_symlink():
            raise ValueError(f"unexpected campaign symlink {path}")
        if path.is_file():
            name = f"{HERE}/{relative.as_posix()}"
            path_parts(name)
            content = path.read_bytes()
            payload[name] = content
            overlay[relative.as_posix()] = hashlib.sha256(content).hexdigest()
    if any(overlay.get(name) != expected for name, expected in INPUTS.items()):
        raise ValueError("DAG154 operator inputs are absent or differ from the sealed archive")
    if hashlib.sha256(payload["runner/Manifest.toml"]).hexdigest() != EXPECTED_MANIFEST:
        raise ValueError("archived Runner Manifest differs from handoff")
    if any(f"{HERE}/{name}" not in payload for name in ("runtime.jl", "h.jl", "q.jl")):
        raise ValueError("scientific executor overlay is incomplete")
    catalog = {name: hashlib.sha256(content).hexdigest() for name, content in sorted(payload.items())}
    with zipfile.ZipFile(batch / "source.zip", "x", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, value in [*sorted(payload.items()), ("source-catalog.json", json.dumps(catalog, sort_keys=True))]:
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            archive.writestr(info, value, compress_type=zipfile.ZIP_DEFLATED)
    return overlay


def prepare(cases_path, batch, attempt):
    if attempt < 1:
        raise ValueError("attempt must be positive")
    protocol_path = SCRIPT.parent / "protocol.toml"
    protocol = tomllib.loads(protocol_path.read_text(encoding="utf-8"))
    if digest(cases_path) != protocol["case_inventory_sha256"]:
        raise ValueError("case inventory differs from the frozen protocol")
    cases = checked_cases(read_json(cases_path))
    batch.mkdir(mode=0o700, parents=True, exist_ok=False)
    overlay = source_bytes(batch)
    if overlay["inputs/q_angles.toml"] != protocol["q"]["angle_inventory_sha256"]:
        raise ValueError("concrete Q angle inventory differs from the frozen protocol")
    manager_files = ("campaign_worker.py", "campaign_pack.py", "campaign_read.py", "check_reader.py",
                     "protocol.toml", "inputs/q_angles.toml", *(name for name in overlay if name.startswith("q_cases/")))
    for name in manager_files:
        target = batch / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(SCRIPT.parent / name, target)
        if digest(target) != overlay[name]:
            raise ValueError(f"{name}: source changed while packing")
    shutil.copyfile(cases_path, batch / "cases.json")
    write_json(batch / "freeze.json", {
        "campaign": RELEASE, "base_commit": BASE, "handoff_sha256": HANDOFF_SHA256,
        "core_commit": EXPECTED_CORE, "core_tree": EXPECTED_TREE, "protocol_sha256": digest(protocol_path),
        "runner_manifest_sha256": EXPECTED_MANIFEST,
        "cases_sha256": digest(batch / "cases.json"), "source_sha256": digest(batch / "source.zip"),
        "overlay_sha256": overlay, "attempt": attempt,
    })
    for name in ("cases.json", "freeze.json", "source.zip", *manager_files):
        (batch / name).chmod(0o400)
    print(f"Frozen {len(cases)} logical cases; source SHA-256 {digest(batch / 'source.zip')}")


def discover_slots():
    fields = ("Name", "Machine", "OpSys", "FileSystemDomain", "Cpus", "Memory", "Disk",
              "PartitionableSlot", "State", "Activity")
    slots = json.loads(run(["condor_status", "-json", "-attributes", ",".join(fields)],
                           stdout=subprocess.PIPE).stdout)
    observed = {}
    for ad in slots:
        domain = ad.get("FileSystemDomain")
        if not ad.get("PartitionableSlot") or domain not in LINUX.keys() | WINDOWS_MEMORY.keys():
            continue
        if ad["State"] != "Unclaimed" or ad["Activity"] != "Idle":
            continue
        if domain in observed:
            raise ValueError(f"{domain}: multiple available partitionable slot advertisements")
        osname = ad["OpSys"].lower()
        if osname == "linux" and domain in LINUX:
            julia, depot, memory = LINUX[domain]
        elif osname == "windows" and domain in WINDOWS_MEMORY:
            julia, depot, memory = "C:/QCL-Julia/bin/julia.exe", "", WINDOWS_MEMORY[domain]
        else:
            raise ValueError(f"{domain}: advertised OS differs from the native site configuration")
        observed[domain] = {
            "domain": domain, "machine": ad["Machine"], "worker_os": osname,
            "cpus": ad["Cpus"], "memory_mib": min(memory, ad["Memory"]), "disk_mib": ad["Disk"] // 1024,
            "julia": julia, "depot": depot,
        }
        if not SAFE_TOKEN.fullmatch(ad["Machine"]):
            raise ValueError(f"{domain}: invalid advertised Machine")
    if not observed:
        raise ValueError("there are no available owned slots")
    return list(observed.values())


def set_resources(case):
    family = case["family"]
    cpus = case.get("cpus", 6 if family == "H" else 8)
    julia_threads = case.get("julia_threads", 1 if family == "H" else cpus)
    blas_threads = case.get("blas_threads", cpus if family == "H" else 1)
    if julia_threads * blas_threads > cpus:
        raise ValueError(f"{case['id']}: Julia and BLAS threads oversubscribe the CPU claim")
    large_h = family == "H" and case["args"][:3] in (
        ["19", "11", "384"], ["19", "14", "384"],
    )
    return dict(cpus=cpus, julia_threads=julia_threads, blas_threads=blas_threads,
                memory_mib=case.get("memory_mib", (4096 if large_h else 3072) if family == "H" else 3072),
                disk_mib=case.get("disk_mib", 4096))


def choose_slots(science, slots):
    loads = {slot["domain"]: 0 for slot in slots}
    families_per_domain = {domain: set() for domain in loads}
    planned = {}
    for case in sorted(science, key=lambda row: -row.get("priority", 0)):
        resources = set_resources(case)
        suitable = [slot for slot in slots
                    if case.get("worker_os", slot["worker_os"]) == slot["worker_os"]
                    and case.get("worker_domain", slot["domain"]) == slot["domain"]
                    and all(resources[key] <= slot[key] for key in ("cpus", "memory_mib", "disk_mib"))]
        if not suitable:
            raise ValueError(f"{case['id']}: no suitable idle site resource")
        slot = min(suitable, key=lambda item: (
            loads[item["domain"]] / item["cpus"], item["domain"] != "qcl-condor", item["domain"]
        ))
        domain = slot["domain"]
        planned[case["id"]] = (slot, resources)
        loads[domain] += resources["cpus"]
        families_per_domain[domain].add(case["family"])
    return planned, families_per_domain


def dag_fixture_cases(slots, families_per_domain):
    fixtures = []
    for family in ("H", "Q"):
        for osname in ("linux", "windows"):
            suitable = [slot for slot in slots if slot["worker_os"] == osname
                        and family in families_per_domain[slot["domain"]]]
            if not suitable:
                continue
            # Keep two Windows fixtures independent whenever their domain alternatives allow it.
            slot = suitable[-1] if family == "Q" and osname == "windows" else suitable[0]
            case = {
                "id": f"READY_{family}_{osname.upper()}", "family": family,
                "args": ["--selftest" if family == "H" else "--fixtures", "{output}"],
                "parents": [], "priority": 1000, "cpus": 1, "memory_mib": 1536,
                "julia_threads": 1, "blas_threads": 1, "kind": "fixture",
            }
            fixtures.append((case, slot, set_resources(case)))
    return fixtures


def condor_site(batch, osname, python_windows, depot_windows):
    win = osname == "windows"
    python = python_windows / "python.exe" if win else Path("/usr/bin/python3.14")
    transfers = ["campaign_worker.py", "source.zip", "cases/$(case).json", "jobs/$(node).json"]
    if win:
        transfers += [str(path) for path in sorted(python_windows.iterdir())
                      if path.is_file() and path.name != "python.exe"]
        transfers.append(str(depot_windows))
    transfers.append("$(parents)")
    env = "QCL_JULIA=$(julia)" + ("" if win else " JULIA_DEPOT_PATH=$(depot)")
    return f"""universe = vanilla
executable = {python}
transfer_executable = {str(win)}
initialdir = {batch}
arguments = campaign_worker.py source.zip $(case).json $(node).json $(packet)
should_transfer_files = YES
when_to_transfer_output = ON_EXIT
transfer_input_files = {', '.join(transfers)}
transfer_output_files = $(packet)
transfer_output_remaps = "$(packet)=returned/$(packet)"
output = logs/$(node).out
error = logs/$(node).err
log = logs/$(node).log
request_cpus = $(cpus)
request_memory = $(memory)MB
request_disk = $(disk)MB
requirements = (TARGET.OpSys == "{osname.upper()}") && (TARGET.FileSystemDomain == "$(domain)") && (TARGET.Machine == "$(machine)")
getenv = False
environment = "{env}"
+QclV843Campaign = "{RELEASE}"
+QclV843Case = "$(case)"
+QclV843Attempt = $(attempt)
+QclV843SourceSha = "$(source)"
queue 1
"""


def vars_row(case, slot, job):
    return {
        "case": case["id"], "node": job["node"], "packet": job["packet"],
        "cpus": job["cpus"], "memory": job["memory_mib"], "disk": job["disk_mib"],
        "domain": slot["domain"], "machine": slot["machine"], "julia": slot["julia"],
        "depot": slot["depot"] or "-",
        "parents": ",".join("returned/" + parent["packet"] for parent in job["parents"].values()) or "freeze.json",
        "attempt": job["attempt"], "source": job["source_sha256"],
    }


def render(batch, fixture_slots=None):
    if not PORTABLE_PATH.fullmatch(str(batch)):
        raise ValueError("submit-host batch directory must use a portable absolute path")
    freeze = read_json(batch / "freeze.json")
    for filename, hash_key in (("source.zip", "source_sha256"), ("cases.json", "cases_sha256")):
        if digest(batch / filename) != freeze[hash_key]:
            raise ValueError(f"frozen {filename} was modified")
    for name in ("campaign_worker.py", "campaign_pack.py"):
        if digest(batch / name) != freeze["overlay_sha256"][name]:
            raise ValueError(f"frozen {name} was modified")
    cases = checked_cases(read_json(batch / "cases.json"))
    slots = discover_slots() if fixture_slots is None else fixture_slots
    placements, families_per_domain = choose_slots(cases, slots)
    fixtures = dag_fixture_cases(slots, families_per_domain)
    all_placements = [*fixtures, *((case, *placements[case["id"]]) for case in cases)]
    for name in ("cases", "jobs", "logs", "returned", "checks"):
        (batch / name).mkdir(mode=0o700)
    python_windows = ARCHIVE / "preflight/python314"
    depot_windows = ARCHIVE / "preflight/windows-depot.tar.gz"
    os_set = {slot["worker_os"] for _, slot, _ in all_placements}
    if "windows" in os_set and (
        not (python_windows / "python.exe").is_file() or digest(depot_windows) != WINDOWS_DEPOT_SHA256
    ):
        raise ValueError("prior Windows native runtime bundle is unavailable or changed")
    for osname in sorted(os_set):
        (batch / f"site-{osname}.sub").write_text(
            condor_site(batch, osname, python_windows, depot_windows), encoding="utf-8"
        )
    manifest = {"schema": "v843-dag-manifest-v1", **freeze, "slots": slots, "jobs": {}}
    if "windows" in os_set:
        manifest["windows_runtime"] = {
            "depot_path": str(depot_windows), "depot_sha256": WINDOWS_DEPOT_SHA256,
            "python_path": str(python_windows),
            "python_sha256": {path.name: digest(path) for path in sorted(python_windows.iterdir()) if path.is_file()},
        }
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    manifest["rendered_utc"] = now
    dag = ["NODE_STATUS_FILE campaign.status 10 ALWAYS-UPDATE"]
    categories = {}
    dependencies = []
    for case, slot, resources in all_placements:
        name = case["id"]
        attempt = case.get("attempt", freeze["attempt"])
        node = f"{name}_a{attempt:02}"
        native = case.get("kind") == "fixture"
        case_file = batch / "cases" / f"{name}.json"
        write_json(case_file, case)
        parent_ids = case["parents"]
        if not native:
            readiness = f"READY_{case['family']}_{slot['worker_os'].upper()}"
            parent_ids = [readiness, *parent_ids]
        parents = {parent: {key: manifest["jobs"][parent][key] for key in ("attempt", "job_sha256", "packet")}
                   for parent in parent_ids}
        job = {
            "id": name, "family": case["family"], "kind": "fixture" if native else "science",
            "node": node, "packet": f"{name}.a{attempt:02}.zip", "attempt": attempt,
            "case_sha256": digest(case_file), "source_sha256": freeze["source_sha256"],
            "windows_depot_sha256": WINDOWS_DEPOT_SHA256 if slot["worker_os"] == "windows" else None,
            "worker_os": slot["worker_os"], "worker_domain": slot["domain"], "parents": parents, **resources,
        }
        job_file = batch / "jobs" / f"{node}.json"
        write_json(job_file, job)
        variables = vars_row(case, slot, job)
        category = slot["domain"].replace("-", "_")
        categories.setdefault(category, []).append((slot, resources))
        dag += [
            f"JOB {node} site-{slot['worker_os']}.sub",
            f"VARS {node} " + " ".join(f'{key}="{value}"' for key, value in variables.items()),
            f"CATEGORY {node} {category}", f"PRIORITY {node} {case.get('priority', 0)}",
            f"SCRIPT POST {node} /usr/bin/python3.14 {batch / 'campaign_pack.py'} verify {batch} {name} $RETURN",
        ]
        if parents:
            dag_parents = " ".join(manifest["jobs"][parent]["node"] for parent in parents)
            dependencies.append(f"PARENT {dag_parents} CHILD {node}")
        manifest["jobs"][name] = dict(job, job_sha256=digest(job_file), variables=variables)
        job_file.chmod(0o400)
        case_file.chmod(0o400)
    for category, assignments in categories.items():
        slot = assignments[0][0]
        concurrency = min(
            slot[key] // max(resources[key] for _, resources in assignments)
            for key in ("cpus", "memory_mib", "disk_mib")
        )
        dag.append(f"MAXJOBS {category} {concurrency}")
    dag.extend(dependencies)
    dag_path = batch / "campaign.dag"
    with dag_path.open("x", encoding="utf-8") as file:
        file.write("\n".join(dag) + "\n")
    manifest["dag_sha256"] = digest(dag_path)
    manifest["submit_sha256"] = {name: digest(batch / name) for name in
                                 (f"site-{osname}.sub" for osname in sorted(os_set))}
    write_json(batch / "manifest.json", manifest)
    for name in ("campaign.dag", "manifest.json", *manifest["submit_sha256"]):
        (batch / name).chmod(0o400)
    print(f"Rendered {len(cases)} logical cases and {len(fixtures)} native fixture jobs")


def verify(batch, name, return_code):
    manifest = read_json(batch / "manifest.json")
    job = manifest["jobs"][name]
    record = {"case_id": name, "attempt": job["attempt"], "worker_return_code": return_code, "state": "technical"}
    try:
        packet = batch / "returned" / job["packet"]
        status, measurement = read_receipt(packet, job["job_sha256"], name, job["attempt"])
        if status["family"] != job["family"] or status["source_sha256"] != job["source_sha256"] or (
            status["case_sha256"] != job["case_sha256"]
        ):
            raise ValueError("returned family/source/case identity differs from manifest")
        if return_code != 0 or not status["ok"]:
            raise ValueError(status.get("error") or f"worker returned {return_code}")
        if job["kind"] == "fixture":
            expected_schema = "v843-common-anchor-h-fixture-v1" if job["family"] == "H" else "v843-fullq-fixture-v1"
            tests = measurement["tests"]
            if measurement["schema"] != expected_schema or measurement["status"] != "pass" or not tests or not all(
                value is True for value in tests.values()
            ):
                raise ValueError("native fixture failed its serialized checks")
        if name == "Q_REF":
            if (
                measurement["schema"] != "v843-fullq-reference/1"
                or measurement["science_status"] != "pass"
                or measurement["reference_shape_julia"] != [30, 30, 17, 17, 2, 3]
                or measurement["reference_nodes"] != [1024, 2048, 4096]
                or measurement["references_h5_sha256"] != status["artifacts"]["references.h5"]
            ):
                raise ValueError("the serialized Q reference shape, nodes or HDF5 identity differs")
        record.update(state="completed", packet_sha256=digest(packet), result_sha256=status["result_sha256"])
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as error:
        record["error"] = str(error)
    write_json(batch / "checks" / f"{job['node']}.json", record)
    print(json.dumps(record))
    return int(record["state"] != "completed")


def check_manifest(batch):
    manifest = read_json(batch / "manifest.json")
    files = {**manifest["submit_sha256"], "campaign.dag": manifest["dag_sha256"],
             "source.zip": manifest["source_sha256"], "campaign_worker.py":
             manifest["overlay_sha256"]["campaign_worker.py"], "campaign_pack.py":
             manifest["overlay_sha256"]["campaign_pack.py"]}
    for name, job in manifest["jobs"].items():
        files[f"jobs/{job['node']}.json"] = job["job_sha256"]
        files[f"cases/{name}.json"] = job["case_sha256"]
    for name, expected in manifest["overlay_sha256"].items():
        if name in ("campaign_read.py", "check_reader.py", "protocol.toml", "inputs/q_angles.toml") or name.startswith("q_cases/"):
            files[name] = expected
    if "windows_runtime" in manifest:
        windows = manifest["windows_runtime"]
        if digest(Path(windows["depot_path"])) != windows["depot_sha256"]:
            raise ValueError("certified Windows depot changed after rendering")
        for name, expected in windows["python_sha256"].items():
            if digest(Path(windows["python_path"]) / name) != expected:
                raise ValueError(f"certified Windows Python file changed after rendering: {name}")
    for path, expected in files.items():
        if digest(batch / path) != expected:
            raise ValueError(f"frozen batch file changed: {path}")
    return manifest


def validate(batch):
    manifest = check_manifest(batch)
    # Validate submit ClassAds before parents exist by substituting the frozen manifest
    # for the future packet list. The DAG parser checks the actual graph separately.
    with tempfile.TemporaryDirectory(prefix="validate-", dir=batch) as temp:
        dest = Path(temp)
        for job in manifest["jobs"].values():
            options = {**job["variables"], "parents": "freeze.json"}
            ad = dest / f"{job['node']}.classad"
            run(["condor_submit", "-dry-run", str(ad), f"site-{job['worker_os']}.sub",
                 *(f"{key}={value}" for key, value in options.items())],
                cwd=batch, stdout=subprocess.DEVNULL)
            ad_text = ad.read_text(encoding="utf-8")
            for attr, expected in (("RequestCpus", job["cpus"]), ("RequestMemory", job["memory_mib"]),
                                   ("QclV843Attempt", job["attempt"])):
                if not re.search(rf"^{attr}\s*=\s*{expected}\s*$", ad_text, flags=re.MULTILINE | re.IGNORECASE):
                    raise ValueError(f"{job['node']}: generated ClassAd changes {attr}")
            for attr, expected in (
                ("QclV843Case", job["id"]), ("QclV843Campaign", RELEASE),
                ("QclV843SourceSha", job["source_sha256"]),
            ):
                if not re.search(rf'^{attr}\s*=\s*"{re.escape(expected)}"\s*$', ad_text,
                                 flags=re.MULTILINE | re.IGNORECASE):
                    raise ValueError(f"{job['node']}: generated ClassAd changes {attr}")
        for name in ("campaign.dag", *manifest["submit_sha256"]):
            shutil.copyfile(batch / name, dest / name)
        run(["condor_submit_dag", "-no_submit", "campaign.dag"], cwd=dest, stdout=subprocess.DEVNULL)
    write_json(batch / "submit-validation.json", {
        "dag_sha256": manifest["dag_sha256"], "source_sha256": manifest["source_sha256"],
        "jobs": len(manifest["jobs"]), "validated_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
    })
    print(f"Validated {len(manifest['jobs'])} native submit descriptions and one DAG graph")


def submit_once(batch):
    manifest = check_manifest(batch)
    validation = read_json(batch / "submit-validation.json")
    if (validation["dag_sha256"], validation["source_sha256"], validation["jobs"]) != (
        manifest["dag_sha256"], manifest["source_sha256"], len(manifest["jobs"])
    ):
        raise ValueError("native validation is stale")
    with (batch / "submit.once").open("x", encoding="utf-8") as stream:
        stream.write(manifest["dag_sha256"] + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    # Log the live submission directly so an interrupted connection preserves output.
    with (batch / "submit.log").open("x", encoding="utf-8") as log:
        proc = subprocess.run(["condor_submit_dag", "campaign.dag"], cwd=batch,
                              stdout=log, stderr=subprocess.STDOUT, check=False, text=True)
    message = (batch / "submit.log").read_text(encoding="utf-8")
    match = re.search(r"submitted to cluster (\d+)", message, re.IGNORECASE)
    if proc.returncode or not match:
        raise ValueError("submission uncertain; reconcile submit.log and queue before another attempt")
    science = [job for job in manifest["jobs"].values() if job["kind"] == "science"]
    receipt = {
        "campaign": RELEASE, "dag_id": f"{match[1]}.0", "remote_path": str(batch),
        "submitted_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "dag_sha256": manifest["dag_sha256"], "source_sha256": manifest["source_sha256"],
        "cases_sha256": manifest["cases_sha256"], "base_commit": manifest["base_commit"],
        "cases": {family: sum(job["family"] == family for job in science) for family in ("H", "Q")},
        "logical_cases": len(science), "nodes": len(manifest["jobs"]),
    }
    write_json(batch / "scheduler-receipt.json", receipt)
    print(json.dumps(receipt))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="action", required=True)
    local = subs.add_parser("prepare")
    local.add_argument("--cases", required=True, type=Path)
    local.add_argument("--out", required=True, type=Path)
    local.add_argument("--attempt", default=1, type=int)
    for action in ("render", "verify", "validate", "submit"):
        command = subs.add_parser(action)
        command.add_argument("batch", type=Path)
        if action == "verify":
            command.add_argument("case")
            command.add_argument("return_code", type=int)
    args = parser.parse_args()
    if args.action == "prepare":
        prepare(args.cases, args.out.resolve(), args.attempt)
        return 0
    batch = args.batch.resolve()
    if args.action == "verify":
        return verify(batch, args.case, args.return_code)
    {"render": render, "validate": validate, "submit": submit_once}[args.action](batch)
    return 0


if __name__ == "__main__":
    sys.exit(main())
