"""Freeze V843 field pairs through Runner. No solve, submission or queue access."""

import argparse
import json
import shutil
import subprocess
import tempfile
import time
import tomllib
from pathlib import Path

if __package__:
    from . import batch, dispatch, identity, iv50, storage
else:
    import batch
    import dispatch
    import identity
    import iv50
    import storage

extraction_bytes = storage.extraction_bytes

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]
RUNNER = PROJECT / "runner"
DEVICE = PROJECT / "examples/v843-spectrum"
FIELDS = {
    "cpus",
    "memory_mib",
    "disk_mib",
    "nominal_min",
    "os",
    "worker",
    "julia",
    "job_priority",
}


def read(path):
    with path.open("rb") as file:
        return tomllib.load(file)


def allowed(table, fields):
    if not isinstance(table, dict) or set(table) - fields:
        raise ValueError(f"Unexpected declaration, allowed fields {sorted(fields)}")


def resources(defaults, variant, config):
    job = defaults | variant.get("resources", {})
    allowed(job, FIELDS)
    if job["cpus"] == "rings":
        job["cpus"] = config["rings"]
    for field in ("cpus", "memory_mib", "disk_mib", "nominal_min"):
        if type(job[field]) is not int or job[field] <= 0:
            raise ValueError(f"Expected positive {field}")
    if job["os"] not in ("LINUX", "WINDOWS"):
        raise ValueError("Invalid platform")
    if type(job.get("job_priority", 0)) is not int:
        raise ValueError("Expected integer job_priority")
    dispatch.safe(job["worker"])
    return job


def copy_input(path, target):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Expected a regular input: {path}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(path, target)


def stage(source, card, config):
    # The catalog contains relative links and SHA-256 for both device sources.
    # Preserve the hierarchy and do not transfer the rest of the checkout.
    device = source / "inputs/v843"
    copy_input(card, device / "case.toml")
    study = dispatch.safe(config["study"])
    for name in (study, "devices.yaml", "dupont-v843.yaml"):
        local = card.parent / name
        if local.is_symlink() or (local.exists() and
                (not local.is_file() or dispatch.digest(local) != dispatch.digest(DEVICE / name))):
            raise ValueError(f"{name} differs from the V843 study catalog")
        copy_input(DEVICE / name, device / name)
    reference = Path("runner/examples/config/reference-2019-70k.yaml")
    copy_input(PROJECT / reference, source / reference)
    for name in ("Project.toml", "Manifest.toml"):
        copy_input(RUNNER / name, source / name)
    for directory, pattern in (("src", "*.jl"), ("ext", "*.jl"), ("schema", "*.json")):
        for path in (RUNNER / directory).rglob(pattern):
            copy_input(path, source / path.relative_to(RUNNER))
    copy_input(HERE / "task.jl", source / "task.jl")


def source_digest(source):
    # Same portable content identity as Runner._source_tree_identity.
    files = ["Project.toml"]
    for directory in ("src", "ext", "schema"):
        files.extend(
            p.relative_to(source).as_posix()
            for p in (source / directory).rglob("*")
            if p.is_file()
        )
    return identity.runner_digest(
        {path: dispatch.digest(source / path) for path in files}
    )


def describe(source, job, config):
    check = read(source / "check.toml")
    env, version, pp = check["environment"], check["versions"], check["passport"]
    runner_sha = source_digest(source)
    if (
        check["process"] != "checked"
        or "pair_storage" not in check
        or env["source"] != "planned_slot"
        or version["tree_verified"] is not True
        or check["source_identity"]["runner"]["source_tree_sha256"] != runner_sha
        or check["toolchain"]["manifest_sha256"]
        != dispatch.digest(source / "Manifest.toml")
        or check["input_sha256"] != dispatch.digest(source / "inputs/v843/case.toml")
        or read(source / "inputs/v843/case.toml") != config
        or check["free_evidence"] != job["evidence"]
        or env["julia_threads"] != job["cpus"]
        or env["memory_budget_bytes"] != job["memory_mib"] * 2**20
        or env["available_disk_bytes"] != job["disk_mib"] * 2**20
    ):
        raise ValueError(f"Inconsistent Runner check for {job['name']}")
    portable = source / "portable.tar"
    manifest = dispatch.job_configuration(
        source,
        job["os"],
        job["cpus"],
        job["memory_mib"],
        job["disk_mib"],
        "status.toml",
        forecast=True,
    )
    estimate = tomllib.loads(manifest)["storage"]
    sections = identity.sections(
        check["configuration"],
        pp,
        check["measure"],
        version["runner"]["commit"],
        runner_sha,
        version["core_revision"],
        version["core_git_tree_sha1"],
    )
    return dict(
        job,
        **sections,
        source=source.name,
        require="status.toml",
        card_sha=check["input_sha256"],
        check_sha=dispatch.digest(source / "check.toml"),
        dimensions=check["dimensions"],
        runner_status=version["runner"]["source_status"],
        required_memory_bytes=env["required_memory_bytes"],
        pair_storage=check["pair_storage"],
        storage=estimate,
        pair_disk_bytes=check["pair_disk_bytes"],
        input_bytes=estimate["input_bytes"],
        portable_sha256=dispatch.digest(portable) if portable.exists() else None,
        extracted_bytes=estimate["extracted_bytes"],
        lattice_K=pp["lattice_K"],
        error_nm=pp["error_nm"],
        tolerance_nm=pp["tolerance_nm"],
    )


def prepare(specification, root, *, start_before, max_runs):
    copy_input(specification, root / "series.toml")
    spec = read(root / "series.toml")
    allowed(
        spec,
        {"schema", "family", "card", "resources", "variants", "evidence", "portable"},
    )
    if spec["schema"] != "qcl-bdd-series/v1":
        raise ValueError("Unknown series schema")
    variants = spec["variants"]
    if not isinstance(variants, list) or not 1 <= len(variants) <= max_runs:
        raise ValueError("Expected 1..max-runs variants")
    plan = {
        "schema": "qcl-bdd-plan/v1",
        "family": dispatch.safe(spec["family"]),
        "start_before": start_before,
        "jobs": [],
    }
    card = specification.parent / spec["card"] if "card" in spec else iv50.CARD
    common = card.resolve() == iv50.CARD.resolve()
    if spec["family"] == "v843-iv50" and not common:
        raise ValueError("IV50: v843-iv50 requires the standard iv50-default.toml card")
    if "evidence" in spec and type(spec["evidence"]) is not bool:
        raise ValueError("Expected boolean evidence")
    if common and spec.get("evidence", True) is not True:
        raise ValueError("IV50: evidence is required for the common series")
    base = read(card)
    jobs = {}
    for variant in variants:
        allowed(
            variant, {"name", "hypothesis", "decision", "set", "resources", "evidence"}
        )
        name = dispatch.safe(variant["name"])
        if name.casefold() in jobs or name.casefold() in (
            "plan.json",
            "series.toml",
            "batch.json",
        ):
            raise ValueError(f"Duplicate or reserved name {name}")
        evidence = variant.get("evidence", spec.get("evidence", common))
        if common:
            iv50.validate_variant(variant, evidence)
        changes = variant.get("set", {})
        if not isinstance(changes, dict):
            raise ValueError("Expected a table of card overrides")
        config = base | changes
        job = resources(spec["resources"], variant, config)
        job.update(
            name=name,
            hypothesis=dispatch.safe(variant["hypothesis"]),
            decision=variant["decision"],
            evidence=evidence,
        )
        if (
            not isinstance(job["decision"], str)
            or not job["decision"].strip()
            or type(job["evidence"]) is not bool
        ):
            raise ValueError("Expected decision text and boolean evidence")
        stage(root / name, card, config)
        if "portable" in spec:
            copy_input(
                specification.parent / spec["portable"], root / name / "portable.tar"
            )
        jobs[name.casefold()] = (job, config)
    if common:
        route = iv50.environment()
    subprocess.run(
        [
            "julia",
            "--threads=1,0",
            "--startup-file=no",
            "--compiled-modules=existing",
            f"--project={RUNNER}",
            str(HERE / "check_series.jl"),
            str(root / "series.toml"),
            str(root),
            str(common).lower(),  # Default evidence for the resolved card.
        ],
        check=True,
        stdout=subprocess.DEVNULL,
    )
    rows = []
    for job, config in jobs.values():
        source = root / job["name"]
        entry = describe(source, job, config)
        if common:
            entry["iv50"] = route
            entry["verified_identities"] = iv50.verify_plan(source, route, config)
        key = batch.source_key(root / job["name"])
        entry["frozen_sha256"] = batch.frozen_digest(entry, key)
        row = batch.describe(plan, root, entry)
        rows.append(row)
        plan["jobs"].append(entry)
    iv50.require_current(plan["jobs"])
    conflicts = batch.compare(rows, [])["conflicts"]
    if conflicts:
        raise ValueError(f"Repeated variants: {conflicts[:5]}")
    return plan


def freeze(specification, target, *, start_before, max_runs):
    if type(start_before) is not int or start_before <= time.time():
        raise ValueError("Expected future start_before (Unix seconds)")
    if target.exists() or target.is_symlink():
        raise ValueError("Choose a new series directory")
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        root = Path(temp)
        plan = prepare(
            specification, root, start_before=start_before, max_runs=max_runs
        )
        if start_before <= time.time():
            raise ValueError("Start window expired during planning")
        (root / "plan.json").write_text(
            json.dumps(plan, ensure_ascii=False, allow_nan=False, indent=2)
        )
        root.rename(target)
    return plan


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("specification", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("--max-runs", type=int, required=True)
    parser.add_argument(
        "--start-before", type=int, required=True, help="Unix seconds for batch.prepare"
    )
    args = parser.parse_args()
    try:
        plan = freeze(**vars(args))
    except (
        ValueError,
        KeyError,
        TypeError,
        OSError,
        subprocess.CalledProcessError,
    ) as exc:
        parser.error(str(exc))
    summary = {"plan": str(args.target / "plan.json"), "count": len(plan["jobs"])}
    if "iv50" in plan["jobs"][0]:
        summary["iv50"] = plan["jobs"][0]["iv50"]
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
