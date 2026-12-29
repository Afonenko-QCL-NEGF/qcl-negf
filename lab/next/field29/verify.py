"""Проверка результата отдельным процессом Analysis до выдачи разрешения потомкам."""
from pathlib import Path
import hashlib
import json
import os
import platform
import sys
import time
import tomllib
import zipfile


def digest(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(str(path))
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def need(ok, what):
    if not ok:
        raise ValueError(what)


def bridge(batch, meta, labels):
    from qcl_negf_results.modular_phase_run import verify_modular_phases
    from read import measure
    model, la, mode, arm, origin = labels
    metrics = tomllib.loads((batch/"metrics.toml").read_text())
    old = tomllib.loads(Path("origin/summary.toml").read_text())
    link = metrics["seed"]
    stage = "warm"+arm
    need(metrics["process"]=="completed" and metrics["versions"]==meta["versions"]
         and metrics["model"]==model and metrics["arm"]==arm and metrics["app"]==meta["app"]
         and link["source"]==origin and link["stage"]==stage and la=="aligned"
         and link["sha256"]==digest(Path("origin/summary.toml")) and metrics["archive_versions"]==old["versions"]
         and old["previous_sha256"]==link["start"] and old["versions"]["tree_verified"]
         and max(metrics["relative"].values())<1.e-10 and abs(metrics["charge_error"])<5.e-14,
         "unverified transfer")
    state = batch/stage
    t = tomllib.loads((state/"summary.toml").read_text())
    ref = metrics["stages"][stage]
    card = batch/"cards"/model/"examples/v843-spectrum"/ref["card"]
    direct = verify_modular_phases(card, state, convolve_la=True)
    need(ref["sha256"]==direct["summary_sha256"] and t["versions"]==meta["versions"]
         and len(t["checks"])==len(old["checks"])==1 and not t.get("preparation")
         and t["request"]["prepare"]=="none" and "previous_sha256" not in t, "bridge step")
    for k in ("used_n","used_p","used_U"):
        need(t["checks"][0]["files"][k]==old["checks"][0]["files"][k], k)
    row = measure(t["checks"][0], direct["steps"][0])
    need(row["failures"]==old["checks"][0]["failures"], "changed diagnosis")
    return dict(model=model, la=la, arm=arm, verified=True, accepted=False,
                mode="warm", bridge=True, source=meta, archive=link,
                seed=dict(source=link["common"],sha256=link["start"]),
                summaries={stage:ref["sha256"]}, direct=row, relative=metrics["relative"])


def run():
    work = Path.cwd()
    out = work/"result"
    need(platform.node().upper()=="QC" and str(work).lower().startswith("r:\\execute\\")
         and sys.version_info[:2]==(3,14), "QC slot expected")
    for key in ("numpy", "h5py"):
        path = work/(key+".whl")
        if digest(path) != (work/(key+".lock")).read_text().split()[1]:
            raise ValueError("unverified wheel "+key)
        with zipfile.ZipFile(path) as wheel:
            wheel.extractall("deps")
    sys.path[:0] = [str(work/p) for p in ("deps",".","analysis/src","lab/next/shift28","analysis/integration","testlib")]
    import numpy as np
    import audit
    mode = Path("controls").read_text().split()
    if mode[0]=="pair":
        (work/"reader").mkdir()
        os.chdir(work/"reader")
        data = audit.pair(*mode[1:])
    else:
        batch, meta = audit.unpack(work)
        need(meta["controls"].split()==mode and meta["host"]=="QC", "loaded assembly")
        if len(mode)==1:
            need((batch/"passed").read_text().strip()==mode[0], "test status")
            if mode==["integration"]:
                from test_modular_phase_audit import check_phase_series
                check_phase_series(batch/"phase")
            data = dict(test=mode[0], verified=True, source=meta)
        elif mode[2]=="bridge":
            data = bridge(batch, meta, mode)
        else:
            folder = work/"reader"
            folder.mkdir()
            os.chdir(folder)
            data = audit.field(batch, meta)
    need(data["verified"] and not data.get("accepted"), "review status")
    data["reader"] = dict(python=sys.version, numpy=np.__version__, script=digest(work/"verify.py"),
                          inputs=digest(work/"inputs.sha256"), time=time.time())
    dst = out/"point.json"
    dst.write_text(json.dumps(data, sort_keys=True, allow_nan=False)+"\n", encoding="utf-8")
    (out/"receipt").write_text(digest(dst)+"  point.json\n")
    print("QC_VERIFIED", *mode, digest(dst), time.time(), flush=True)


if __name__=="__main__":
    run()
