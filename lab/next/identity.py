"""Reconstruct the archived V843 inputs offline without extracting or running code."""

import argparse
import hashlib
import json
import math
import re
import tarfile
import tomllib
from collections import Counter, defaultdict
from itertools import accumulate, pairwise
from pathlib import Path

if __package__:
    from . import batch, dispatch
else:
    import batch
    import dispatch


def sections(configuration, passport, measure, runner, runner_sha256, core, core_tree):
    """Use the same descriptors for a new Runner check and historical inputs."""
    steps = dict(configuration)
    steps.pop("study")
    physics = {
        "input": batch.fingerprint(passport["resolved_physics"]),
        "initial_state": "matsubara_zero",
        "voltage_mV": steps["field_stride"] * passport["lo_meV"] / steps["lo_steps"],
    }
    for field in ("donor_center_nm", "roughness", "acoustic_model", "la_cutoff_meV"):
        physics[field] = steps.pop(field)
    return {
        "physics": physics,
        "method": {
            "steps": steps,
            "quadrature": {
                "measure": measure,
                "k_nm_inv": passport["k_nm_inv"],
                "radial_weights": passport["radial_weights"],
            },
        },
        "implementation": {
            "runner": runner,
            "runner_sha256": runner_sha256,
            "core": core,
            "core_tree": core_tree,
        },
    }


def _require(test, reason):
    if not test:
        raise ValueError(reason)


def _toml(path):
    with path.open("rb") as file:
        return tomllib.load(file)


def _attempt(root, row):
    name = dispatch.safe(row["name"])
    if row["group"] == "anchor":
        return root.parent / "cluster/universal/results" / name
    return root / "pack" / dispatch.safe(row["group"]) / name


def _sealed(directory, row, cache):
    # The 534 inputs share a few large hard-linked portable depots.
    def digest(name):
        path = directory / dispatch.safe(name)
        _require(not path.is_symlink() and path.is_file(), f"missing:{name}")
        stat = path.stat()
        key = stat.st_dev, stat.st_ino, stat.st_size, stat.st_ctime_ns
        if key not in cache:
            cache[key] = dispatch.digest(path)
        return cache[key]

    _require(not directory.is_symlink(), "linked_attempt")
    _require(digest("input.sha256") == row["input_sha"], "input_sha")
    _require(digest("job.toml") == row["job_sha"], "job_sha")
    job = _toml(directory / "job.toml")
    hashes = job["sha256"]
    _require(
        (job["cpus"], job["memory_bytes"], job["disk_bytes"])
        == (row["cpus"], row["memory_mib"] * 2**20, row["disk_mib"] * 2**20),
        "resource_mismatch",
    )
    sealed = {}
    for line in (directory / "input.sha256").read_text().splitlines():
        sha, name = line.split("  ", 1)
        _require(name not in sealed and digest(name) == sha, f"unsealed:{name}")
        sealed[name] = sha
    required = {
        "Project.toml",
        "Manifest.toml",
        "task.jl",
        "application.tar",
        "field.toml",
        "portable.tar",
    }
    _require(
        required <= hashes.keys()
        and "job.submit" in sealed
        and (hashes | {"job.toml": row["job_sha"]}).items() <= sealed.items()
        and batch.package_key(hashes) == row["key"],
        "binding_mismatch",
    )
    submit = (directory / "job.submit").read_text().splitlines()
    _require(
        f'+QCLAttempt = "{row["name"]}"' in submit
        and f'+QCLPhysicsKey = "{row["key"]}"' in submit
        and any(f'(TARGET.Machine == "{row["worker"]}")' in line for line in submit),
        "submit_mismatch",
    )
    return hashes


def runner_digest(sources):
    """Runner's _source_tree_identity, including Project.toml, excluding data."""
    stream = "".join(f"{p}\0{sources[p]}\n" for p in sorted(sources))
    return hashlib.sha256(stream.encode()).hexdigest()


def _inputs(directory, row, hashes, cache):
    field = _toml(directory / "field.toml")
    _require(
        field["revision"] == row["rev"]
        and field["card_sha256"] == row["card_sha"]
        and field["stride"] == int(row["stride"]),
        "field_mismatch",
    )
    card = "examples/v843-spectrum/" + dispatch.safe(field["card"])
    sources, inputs, seen = {}, {}, set()
    with tarfile.open(directory / "application.tar", "r:") as archive:
        for member in archive:
            if member.isdir():
                continue
            path = member.name
            _require(
                member.isfile()
                and path not in seen
                and not Path(path).is_absolute()
                and ".." not in Path(path).parts
                and member.size <= 16 * 2**20,
                "unsafe_member",
            )
            seen.add(path)
            content = archive.extractfile(member).read()
            sha = hashlib.sha256(content).hexdigest()
            if path == card:
                _require(sha == row["card_sha"], "card_sha")
                cfg = tomllib.loads(content.decode())
            elif path.endswith(".yaml"):
                inputs[path.removeprefix("examples/v843-spectrum/")] = sha
            elif path.startswith("runner/"):
                name = path.removeprefix("runner/")
                if name in ("Project.toml", "Manifest.toml"):
                    _require(sha == hashes[name], "environment_mismatch")
                if name == "Project.toml" or name.startswith(
                    ("src/", "ext/", "schema/")
                ):
                    sources[name] = sha
    _require(
        {
            card,
            "runner/Project.toml",
            "runner/Manifest.toml",
            "runner/src/QCLNEGFRunner.jl",
        }
        <= seen,
        "incomplete_tar",
    )
    for name in ("Manifest.toml", "Project.toml"):
        if hashes[name] not in cache:
            cache[hashes[name]] = _toml(directory / name)
    (core,) = cache[hashes["Manifest.toml"]]["deps"]["QCLNEGF"]
    project = cache[hashes["Project.toml"]]
    _require(
        core["repo-rev"] == row["rev"] == project["sources"]["QCLNEGF"]["rev"]
        and re.fullmatch("[a-f0-9]{40}", row["rev"])
        and re.fullmatch("[a-f0-9]{40}", core["git-tree-sha1"]),
        "solver_mismatch",
    )
    return cfg, inputs, sources, runner_digest(sources), core["git-tree-sha1"]


def _reference(root, rows, cache):
    (anchor,) = [row for row in rows if row["group"] == "anchor"]
    base = root.parent / "independent/basis/assess/v14"
    manifest = json.loads((base / "manifest.json").read_text())
    dry = base / "dry-data.toml"
    _require(
        manifest["schema"] == "v843-bdd-cards/v14"
        and manifest["ready"] is True
        and manifest["dry_sha256"] == dispatch.digest(dry),
        "dry_data_mismatch",
    )
    directory = _attempt(root, anchor)
    receipt = _toml(directory / "result/receipt.toml")
    path = directory / "result/check.toml"
    check = _toml(path)
    _require(
        receipt["job_sha256"] == anchor["job_sha"]
        and receipt["outputs"]["check.toml"] == dispatch.digest(path)
        and check["input_sha256"] == anchor["card_sha"]
        and check["process"] == "checked",
        "anchor_mismatch",
    )
    passport = check["passport"]
    yaml = manifest["yaml_sha256"]
    _require(
        passport["study_sha256"] == yaml[check["configuration"]["study"]]
        and all(
            yaml.get(x["name"], yaml.get("runner/examples/config/" + x["name"]))
            == x["sha256"]
            for x in passport["author_inputs"]
        ),
        "study_mismatch",
    )
    hashes = _sealed(directory, anchor, cache)
    card, files, sources, runner, tree = _inputs(directory, anchor, hashes, cache)
    _require(
        check["source_identity"]["runner"]["source_tree_sha256"] == runner
        and tree == manifest["tree"]
        and anchor["rev"] == manifest["revision"]
        and files == yaml
        and card.items() <= check["configuration"].items(),
        "anchor_environment",
    )
    defaults = {k: v for k, v in check["configuration"].items() if k not in card}
    sources.pop("Project.toml")
    return manifest, check, defaults, sources, _toml(dry)["rows"]


def _geometry(point, passport, cells):
    """Recheck layer boundaries at their actual indices and all interfaces."""
    tol = point["faces_tolerance_nm"]
    faces = point["faces"]
    required = passport["required_faces_nm"]
    _require(
        math.isfinite(tol)
        and 0 <= point["faces_error_nm"] <= tol <= passport["tolerance_nm"]
        and len(faces) == sum(cells) + 1
        and all(type(n) is int and n > 0 for n in cells)
        and all(a < b for a, b in pairwise(faces))
        and all(
            abs(faces[i] - nm) <= tol
            for i, nm in zip(accumulate(cells, initial=0), required, strict=True)
        )
        and all(
            abs(a - b) <= tol
            for a, b in zip(point["interfaces"], passport["interfaces_nm"], strict=True)
        ),
        "geometry_mismatch",
    )


def _reconstruct(root, row, reference, cache):
    manifest, check, defaults, common, dry = reference
    directory = _attempt(root, row)
    hashes = _sealed(directory, row, cache)
    cfg, yaml, sources, runner, tree = _inputs(directory, row, hashes, cache)
    sources.pop("Project.toml")
    _require(
        sources == common
        and yaml == manifest["yaml_sha256"]
        and hashes["task.jl"] == manifest["task_sha256"]
        and cfg["study"] == check["configuration"]["study"]
        and cfg["field_stride"] == int(row["stride"]),
        "unmatched_inputs",
    )
    point = dry[row["reference"]]
    k, weights = point["k"], point["wk"]
    _require(
        point["sha256"] == row["card_sha"]
        and point["lo_meV"] == check["passport"]["lo_meV"]
        and len(k) == len(weights) == cfg["rings"]
        and all(math.isfinite(x) and x >= 0 for x in k + weights)
        and all(a < b for a, b in pairwise(k))
        and min(weights) > 0,
        "preflight_mismatch",
    )
    _geometry(point, check["passport"], cfg["cells"])
    passport = dict(check["passport"], k_nm_inv=k, radial_weights=weights)
    if row["group"] == "anchor":
        _require(passport == check["passport"], "anchor_quadrature")
    data = sections(
        defaults | cfg, passport, check["measure"], None, runner, row["rev"], tree
    )
    _require(data["physics"]["voltage_mV"] == point["voltage_mV"], "voltage_mismatch")
    row.update(data)
    for section, value in data.items():
        row[section + "_key"] = batch.fingerprint(value)
    row["confidence"] = "passport" if row["group"] == "anchor" else "reconstructed"
    row["unknown_fields"] = ["runner_commit"]
    if row["group"] != "anchor":
        row["unknown_fields"].append("runtime_passport")


def _groups(rows, keys):
    groups = defaultdict(list)
    for row in rows:
        identity = tuple(row[k] for k in keys)
        if all(identity):
            groups[identity].append(row["name"])
    return [names for names in groups.values() if len(names) > 1]


def index(root):
    root = Path(root)
    rows = batch.read_rows(root / "design/jobs.csv")
    saved = root / "design/index.json"
    if saved.is_file():
        design = json.loads(saved.read_text())
        _require(
            design["schema"] == "v843-weekend-design/v2"
            and len(design["jobs"]) == len(rows)
            and all(
                str(row[k]) == str(v)
                for row in rows
                for k, v in design["jobs"][row["id"]].items()
            ),
            "inconsistent_design",
        )
    _require(
        rows
        and all(
            len({r[k] for r in rows}) == len(rows) for k in ("name", "id", "job_id")
        ),
        "ambiguous_design",
    )
    cache = {}
    errors = (OSError, ValueError, TypeError, KeyError, tarfile.TarError)
    try:
        reference = _reference(root, rows, cache)
    except errors as exc:
        missing = f"reference:{exc}"
        reference = None
    for row in rows:
        row.update(dict.fromkeys(batch.IDENTITY))
        try:
            if reference is None:
                raise ValueError(missing)
            _reconstruct(root, row, reference, cache)
        except errors as exc:
            row.update(dict.fromkeys(batch.IDENTITY))
            row.update(
                confidence="unknown",
                reason=str(exc),
                unknown_fields=list(batch.IDENTITY),
            )
    return {
        "schema": "qcl-v843-index/v1",
        "count": len(rows),
        "sources": {
            "design_sha256": dispatch.digest(root / "design/jobs.csv"),
            "dry_sha256": reference[0]["dry_sha256"] if reference else None,
            "passport_card_sha256": reference[1]["input_sha256"] if reference else None,
        },
        "unknown": {k: sum(not r[k] for r in rows) for k in batch.IDENTITY},
        "confidence": Counter(r["confidence"] for r in rows),
        "duplicates": {
            "bundle": _groups(rows, ("key",)),
            "physics": _groups(rows, batch.IDENTITY[:1]),
            "method": _groups(rows, batch.IDENTITY[:2]),
            "exact": _groups(rows, batch.IDENTITY),
        },
        "conflicts": [],
        "jobs": rows,
    }


def compare(result, candidates):
    normalized = []
    for job in candidates:
        row = dict(job)
        for key in batch.IDENTITY:
            section = key.removesuffix("_key")
            if section in row:
                digest = batch.fingerprint(row[section])
                _require(row.get(key, digest) == digest, f"mismatch:{key}")
                row[key] = digest
        normalized.append(row)
    report = batch.compare(normalized, result["jobs"])
    result["conflicts"] = report["conflicts"]
    result["candidate_unknown"] = report["unknown"]
    result["matches"] = {}
    for row in normalized:
        same = [
            old
            for old in result["jobs"]
            if row.get("physics_key") and row["physics_key"] == old["physics_key"]
        ]
        method = [old for old in same if row.get("method_key") == old["method_key"]]
        result["matches"][row["name"]] = {
            "physics": [old["name"] for old in same],
            "method": [old["name"] for old in method],
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("weekend", type=Path)
    parser.add_argument("--check", type=Path)
    parser.add_argument("--summary", action="store_true")
    args = parser.parse_args()
    try:
        result = index(args.weekend)
        if args.check:
            compare(result, batch.read_rows(args.check))
        if args.summary:
            del result["jobs"]
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
        return int(bool(result["conflicts"]))
    except (OSError, KeyError, ValueError, TypeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
