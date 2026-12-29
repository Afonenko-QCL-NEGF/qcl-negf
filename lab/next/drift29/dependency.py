"""Проверка родительского возврата перед выделением слота DAGMan."""
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time
import tomllib


def digest(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"invalid input {path}")
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def folder(key):
    if not re.fullmatch("[a-z][a-z0-9]+", key):
        raise ValueError("invalid dependency")
    return Path("..")/key


def check(path):
    for line in (path/"receipt").read_text().splitlines():
        h, name = line.split("  ", 1)
        if Path(name).is_absolute() or ".." in Path(name).parts or digest(path/name) != h:
            raise ValueError(f"wrong receipt for {path/name}")


def batch(key):
    job = folder(key)
    out = job/("returned" if (job/"returned").exists() else "result")
    if (out/"batch").is_dir():
        return out/"batch"
    source = (job/"controls").read_text().strip()
    return folder(source)/"result/batch"


def attach(key, stage):
    job = folder(key)
    check(job)
    point = json.loads((job/"result/point.json").read_text())
    source = batch(key)/stage
    h = point["summaries"][stage]
    if digest(source/"summary.toml") != h or not point["verified"]:
        raise ValueError("unverified source")
    t = tomllib.loads((source/"summary.toml").read_text())
    if (t["versions"]["core_revision"] != Path("core.rev").read_text().strip() or
            point["source"]["app"] != Path("app.rev").read_text().strip()):
        raise ValueError("incompatible revision")
    if stage == "Z" and (len(t["checks"]) != 5 or any(row["failures"] for row in t["checks"])):
        raise ValueError("zero rejected")
    dest = Path("origin")
    dest.mkdir(exist_ok=True)
    if list(dest.iterdir()):
        raise ValueError("occupied origin")
    os.link(source/"summary.toml",dest/"summary.toml")
    step = "step_"+str(len(t["checks"]))
    (dest/step).mkdir()
    for k in ("n","p","U"):
        name = ("fresh_" if stage=="Z" else "used_")+k
        f = source/step/(name+".bin")
        if digest(f)!=t["checks"][-1]["files"][name]["sha256"]:
            raise ValueError("changed parent "+name)
        os.link(f,dest/step/f.name)
    (dest/"link.toml").write_text(f'source = "{key}"\nstage = "{stage}"\nsha256 = "{h}"\n')


def pre(inputs):
    limit = int(re.search(r"QCLStartBefore = (\d+)",Path("job.submit").read_text())[1])
    if time.time()+300 >= limit:
        raise TimeoutError("start window closed")
    for key in inputs:
        job = folder(key)
        if (job/"outcome").exists() and (job/"outcome").read_text().strip()!="0":
            raise ValueError("parent rejected "+key)
        if not (job/"receipt").exists() or not (job/"outcome").exists():
            raise SystemExit(42)
        check(job)
    words = Path("controls").read_text().split()
    if len(words)==5 and words[0] in ("S3","M6"):
        _,_,mode,arm,key=words
        stage = "Z" if mode=="starts" else ("F" if arm=="H" else "C0") if mode in ("baseline","warm") else "warm"+arm
        attach(key,stage)


if __name__=="__main__":
    try:
        pre(sys.argv[1:])
    except Exception as exc:
        Path("dependency.error").write_text(str(exc)+"\n")
        raise
