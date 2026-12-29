"""Независимый разбор исходных возвратов в отдельном слоте QC."""
import hashlib
import json
import os
from pathlib import Path
import platform
import sys
import time
import tomllib
import zipfile


def digest(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(str(path))
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify(root, name):
    for line in (root/name).read_text().splitlines():
        h, f = line.split("  ", 1)
        if Path(f).is_absolute() or ".." in Path(f).parts or digest(root/f) != h:
            raise ValueError(f)


def run():
    work = Path.cwd()
    out = work/"result"
    out.mkdir(exist_ok=True)
    spec = json.loads(Path("audit.json").read_text())
    if (platform.node().upper() != "QC" or not str(work).lower().startswith("r:\\execute\\")
            or time.time() >= spec["stop"] or sys.version_info[:2] != (3, 14)):
        raise ValueError("outside admitted QC slot")
    verify(work, "check.sha256")
    for key in ("numpy", "h5py"):
        path = work/(key+".whl")
        if digest(path) != (work/(key+".lock")).read_text().split()[1]:
            raise ValueError("unverified wheel "+key)
        with zipfile.ZipFile(path) as wheel:
            wheel.extractall("deps")
    code = work/"source"
    sys.path[:0] = [str(work/"deps"), str(code), str(code/"analysis/src"), str(code/"lab/next/shift28")]
    import numpy as np
    import audit
    from dependency import check
    from read import require
    report = dict(controls=spec["jobs"], python=sys.version, numpy=np.__version__,
                  source=digest(code/"sources.sha256"), input=digest(work/"check.sha256"),
                  verified=False, accepted=False)
    require(report["source"] == spec["source"], "incorrect Analysis version")
    os.chdir(code)
    parts = []
    for key in spec["jobs"]:
        job = work/key
        print("QC_READ", key, time.time(), flush=True)
        batch, meta = audit.unpack(job)
        require(meta["controls"] == spec["jobs"][key] and meta["host"] == "QC", "different source")
        data = audit.field(batch, meta)
        dst = job/"result/point.json"
        if dst.exists():
            raise ValueError("existing review")
        dst.write_text(json.dumps(data, sort_keys=True, allow_nan=False)+"\n", encoding="utf-8")
        (job/"receipt").write_text(digest(dst)+"  result/point.json\n")
        check(job)
        (out/(key+".json")).write_bytes(dst.read_bytes())
        parts.append(key)
        print("QC_VERIFIED", key, time.time(), flush=True)
    if len(parts) == 2:
        report["pair"] = audit.pair(*parts)
    report["verified"] = True
    target = out/"review.json"
    target.write_text(json.dumps(report, sort_keys=True, allow_nan=False)+"\n", encoding="utf-8")
    (out/"receipt").write_text("".join(f"{digest(p)}  {p.name}\n" for p in sorted(out.glob("*.json"))))
    print("QC_REVIEW", digest(out/"receipt"), time.time(), flush=True)


if __name__ == "__main__":
    run()
