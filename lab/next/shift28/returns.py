"""Проверка возврата на общем диске. Разбор массивов выполнять в слоте."""
from pathlib import Path
import json
import os
import re
import sys
import time
import tomllib

from read import digest, require, point, write, plot, collect


def source(root, name):
    """HTCondor на Linux сохраняет разделители QC в имени файла."""
    require(not Path(name).is_absolute() and ".." not in Path(name).parts and
            "\\" not in name, "unsafe receipt path")
    path = "result/" + name
    return root / (path.replace("/", "\\") if (root/"launch.ps1").exists() else path)


def signature(root, expected_app, expected_core):
    suite = source(root, "suite.toml")
    require(source(root, "tests.log").read_text().split() == [digest(suite), "suite.toml"],
            "bad suite checksum")
    t = tomllib.loads(suite.read_text())
    require(t["versions"]["tree_verified"] and t["revision"] == expected_core and
            t["app"] == expected_app and t["pkg"] == digest(root/"runner/Manifest.toml")
            and t["base"] == digest(root/"sources.sha256") and
            t["controls"] == (root/"controls").read_text().split(), "wrong package or launch")
    receipt = source(root, "batch/receipt.sha256")
    require(t["receipt"] == digest(receipt), "bad batch receipt")
    return receipt


def ready(root, deadline):
    """Короткая проверка для SCRIPT DEFER, не ждёт в процессе."""
    log = (root/"job.log").read_text()
    if "Job terminated" not in log:
        require("Job was aborted" not in log and "Job was held" not in log and
                time.time() < deadline, "stopped or expired parent")
        sys.exit(42)
    # При ошибке Analysis сохраняется возможность проверить сам Solver в слоте.
    require(log.count("Job terminated") == 1, "unexpected restart")
    if (root/"launch.ps1").exists():
        require("Normal termination (return value 0)" in log, "QC execution failed")
    else:
        require((root/"receipt").is_file(), "missing signed Solver result")


def verified_batch(root, app, core):
    receipt = signature(root, app, core)
    windows = (root/"launch.ps1").exists()
    target = Path("batch") if windows else root/"result/batch"
    if windows:
        target.mkdir()
    files = set()
    for line in receipt.read_text().splitlines():
        h, name = line.split("  ", 1)
        require(re.fullmatch(r"[a-zA-Z0-9._/-]+", name) and
                not name.startswith("/") and name not in files, "receipt entry")
        src = source(root, "batch/"+name)
        require(digest(src) == h, "batch checksum "+name)
        files.add(name)
        if windows:
            out = target/name
            out.parent.mkdir(exist_ok=True, parents=True)
            os.link(src, out)
    require({"metrics.toml", "summaries.sha256", "Z/summary.toml", "Zr/summary.toml"} <= files,
            "incomplete parent")
    meta = tomllib.loads((target/"metrics.toml").read_text())
    require(meta["process"] == "completed" and meta["app"] == app and
            meta["versions"]["core_revision"] == core, "unfinished solve")
    return target, meta


def audit(root, app, core):
    target, meta = verified_batch(root, app, core)
    cards = target/"cards"/meta["model"]/"examples/v843-spectrum"
    paths = []
    for h in [0, *meta["indices"]]:
        dest = Path(f"point{h}.json")
        old = root/dest
        if not (root/"launch.ps1").exists() and old.exists() and (
                digest(old)+"  "+old.name in (root/"receipt").read_text().splitlines()):
            data = json.loads(old.read_text())
            require(data["manifest_sha256"] == digest(target/"summaries.sha256") and
                    data["index_sha256"] == digest(cards/"index.toml") and data["h"] == h,
                    "changed point")
        else:
            data = point(cards, target, h)
        write(dest, json.dumps(data, ensure_ascii=False, allow_nan=False, sort_keys=True)+"\n")
        paths.append(dest)
    save_map(paths)


def save_map(paths):
    report = collect(paths)
    write(Path("map.json"), json.dumps(report, ensure_ascii=False, allow_nan=False)+"\n")
    write(Path("map.svg"), plot(report))
    with open("verified.sha256", "x") as out:
        for path in [*paths, Path("map.json"), Path("map.svg")]:
            print(digest(path), path, sep="  ", file=out)


def merge(dirs):
    paths, missing = [], []
    for root in dirs:
        manifest = root/("verified.sha256" if root.name.startswith("audit") else "receipt")
        points = sorted(root.glob("point*.json"))
        if not manifest.is_file() or not points:
            missing.append(root.name)
            continue
        lines = manifest.read_text().splitlines()
        for p in points:
            if digest(p)+"  "+p.name not in lines:
                missing.append(str(p))
            elif p.name != "point0.json" or root.name.startswith("audit") or root.name == "nightfine":
                paths.append(p)
    write(Path("missing.json"), json.dumps(missing)+"\n")
    require(paths, "no verified reports")
    save_map(paths)


if __name__ == "__main__":
    cmd, *args = sys.argv[1:]
    if cmd == "ready":
        ready(Path(args[0]), int(args[1]))
    elif cmd == "audit":
        audit(Path(args[0]), *args[1:])
    elif cmd == "merge":
        merge(list(map(Path, args)))
    else:
        sys.exit("expected ready, audit or merge")
