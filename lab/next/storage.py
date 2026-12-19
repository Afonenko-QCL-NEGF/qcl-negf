"""Disk estimate for one fresh BDD pair in a single transferred directory."""

import posixpath
import tarfile
from functools import cache
from pathlib import PurePosixPath

SCHEMA = "qcl-bdd-storage/v1"
PARTS = ("primary_bytes", "replay_bytes", "evidence_bytes")
SIZES = PARTS + (
    "pair_disk_bytes",
    "portable_bytes",
    "input_bytes",
    "launcher_bytes",
    "wrapper_bytes",
    "package_bytes",
    "extracted_bytes",
    "required_disk_bytes",
)


def _size(n):
    return type(n) is int and 0 <= n < 2**63


def _link_bytes(files, directories, links):
    """Reserve internal copies too, in case the volume cannot create symlinks."""
    if not links:
        return 0
    children = {name: [] for name in directories}
    for path in files.keys() | links.keys() | directories:
        if path != path.parent:
            children[path.parent].append(path)
    visiting = set()

    @cache
    def cost(path):
        if path in visiting:
            return 4096  # Cyclic and dangling links are never copied.
        visiting.add(path)
        if path in links:
            size = cost(links[path])
        elif path in children:
            size = 4096 + sum(cost(child) for child in sorted(children[path], key=str))
        else:
            size = files.get(path, 4096)
        visiting.remove(path)
        return size

    return sum(cost(link) for link in sorted(links, key=str))


def extraction_bytes(path):
    """4 KiB per allocated block including directories and link copies."""
    files, directories, links = {}, {PurePosixPath(".")}, {}
    total = 0
    try:
        with tarfile.open(path, "r:") as archive:
            for entry in archive:
                name = PurePosixPath(entry.name)
                if name.is_absolute() or ".." in name.parts or not _size(entry.size):
                    raise ValueError(f"Invalid portable.tar entry: {name}")
                directories.update(name.parents)
                if entry.isdir():
                    directories.add(name)
                    continue
                if entry.issym():
                    target = PurePosixPath(
                        posixpath.normpath(name.parent / entry.linkname)
                    )
                    if not target.is_absolute() and target not in name.parents:
                        links[name] = target
                        continue
                    size = 4096
                elif entry.islnk():
                    # Julia Tar copies the contents of an earlier regular file.
                    link = PurePosixPath(entry.linkname)
                    if link not in files:
                        raise ValueError(f"Unknown hard link in portable.tar: {name}")
                    size = files[link]
                elif entry.isfile():
                    size = max(4096, ((entry.size + 4095) // 4096) * 4096)
                else:
                    raise ValueError(f"Unsupported portable.tar entry: {name}")
                files[name] = size
                total += size
    except tarfile.TarError as exc:
        raise ValueError("Expected uncompressed portable.tar") from exc
    return total + 4096 * len(directories) + _link_bytes(files, directories, links)


def pair_bytes(check, cpus, memory, disk):
    """Pair costs come from Runner. Output disks add, the two runs are serial."""
    env = check["environment"]
    pair = check["pair_storage"]
    one = env["required_disk_bytes"]
    extra = check["evidence_disk_bytes"]
    total = check["pair_disk_bytes"]
    if (
        check["process"] != "checked"
        or env["source"] != "planned_slot"
        or env["julia_threads"] != cpus
        or env["memory_budget_bytes"] != memory
        or env["available_disk_bytes"] != disk
        or not all(
            _size(n)
            for n in (one, extra, total, env["safety_margin_bytes"], *pair.values())
        )
        or one == 0
        or pair["primary_bytes"] != one
        or pair["replay_bytes"] != one
        or pair["evidence_bytes"] != extra
        or (extra > 0) is not check["free_evidence"]
        or total != one * 2 + extra
        or pair["memory_bytes"] != env["required_memory_bytes"]
        or not 0 < pair["memory_bytes"] <= memory - env["safety_margin_bytes"]
        or pair["concurrent_runs"] != 1
    ):
        raise ValueError("Inconsistent Runner pair_storage or request")
    return {name: pair[name] for name in PARTS} | {"pair_disk_bytes": total}


def attach(text, parts, disk, inputs, launcher, bootstrap, portable):
    """Include the actual UTF-8 bytes of job.toml, including its own estimate."""
    estimate = dict(
        parts,
        portable_bytes=portable.stat().st_size if portable else 0,
        input_bytes=inputs,
        launcher_bytes=launcher,
        extracted_bytes=extraction_bytes(portable) if portable else 0,
    )
    header = text + f'\n[storage]\nschema = "{SCHEMA}"\n'
    length = 0
    while True:
        wrapper = bootstrap + launcher + length
        package = inputs + wrapper
        need = package + estimate["extracted_bytes"] + parts["pair_disk_bytes"]
        estimate.update(
            wrapper_bytes=wrapper, package_bytes=package, required_disk_bytes=need
        )
        if need > disk:
            raise ValueError(
                f"Insufficient disk for BDD package, extraction and pair: {need} > {disk} bytes"
            )
        result = header + "".join(f"{key} = {estimate[key]}\n" for key in SIZES)
        size = len(result.encode("utf-8"))
        if size == length:
            return result
        # The number of digits grows monotonically, bounded by the request.
        length = size


def validate(config):
    """The storage table first appeared after the original job.toml format."""
    if "storage" not in config:
        return
    s = config["storage"]
    if (
        not isinstance(s, dict)
        or s.keys() != {"schema", *SIZES}
        or s["schema"] != SCHEMA
        or not all(_size(s[k]) for k in SIZES)
        or s["primary_bytes"] != s["replay_bytes"]
        or s["primary_bytes"] == 0
        or s["pair_disk_bytes"] != sum(s[name] for name in PARTS)
        or s["portable_bytes"] > s["input_bytes"]
        or s["launcher_bytes"] >= s["wrapper_bytes"]
        or s["package_bytes"] != s["input_bytes"] + s["wrapper_bytes"]
        or s["required_disk_bytes"]
        != s["package_bytes"] + s["extracted_bytes"] + s["pair_disk_bytes"]
        or s["required_disk_bytes"] > config["disk_bytes"]
    ):
        raise ValueError("Inconsistent BDD job storage")


def check_receipt(config, slot):
    if "storage" not in config:
        return
    s = config["storage"]
    if (
        s != slot.get("storage")
        or not _size(slot.get("free_disk_before_extract_bytes"))
        or slot["free_disk_before_extract_bytes"]
        < s["extracted_bytes"] + s["pair_disk_bytes"]
        or not _size(slot.get("free_disk_bytes"))
        or slot["free_disk_bytes"] < s["pair_disk_bytes"]
    ):
        raise ValueError("BDD receipt storage or available disk mismatch")
