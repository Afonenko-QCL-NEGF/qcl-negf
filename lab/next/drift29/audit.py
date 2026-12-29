"""Проверка квитанции, в том числе с путями Windows, и прямое чтение V843."""
from pathlib import Path
import json
import os
import tomllib
import sys
sys.path.insert(0, str(Path("lab/next/shift28").resolve()))
from read import point, digest, require, write


def unpack(job):
    root = job/"result"
    if not (root/"suite.toml").is_file():
        root = Path("returned")
        root.mkdir()
        for f in job.iterdir():
            if f.name.startswith("result\\") and f.is_file():
                parts = f.name.split("\\")[1:]
                require(all(s and s not in (".","..") for s in parts) and not f.is_symlink(), "invalid return")
                target = root.joinpath(*parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                os.link(f, target)
    require((root/"tests.log").read_text().split() == [digest(root/"suite.toml"),"suite.toml"], "suite")
    meta = tomllib.loads((root/"suite.toml").read_text())
    batch = root/"batch"
    require(digest(batch/"receipt.sha256") == meta["receipt"] and
            meta["app"] == Path("app.rev").read_text().strip() and
            meta["versions"]["core_revision"] == Path("core.rev").read_text().strip()
            and meta["versions"]["tree_verified"] and meta["source"] == digest(job/"sources.sha256"),
            "wrong source")
    for line in (batch/"receipt.sha256").read_text().splitlines():
        h, name = line.split("  ",1)
        require(not Path(name).is_absolute() and ".." not in Path(name).parts and digest(batch/name)==h, name)
    return batch, meta


def field(root, meta):
    from dependency import batch, check, folder
    from read import measure
    from qcl_negf_results.modular_phase_run import verify_modular_phases

    m = tomllib.loads((root/"metrics.toml").read_text())
    require(m["process"]=="completed" and m["versions"]==meta["versions"] and
            m["app"]==meta["app"], "inconsistent return")
    seed = m["seed"]
    model, la, mode, arm, origin = meta["controls"].split()
    require([model,la,mode,arm,origin]==[m["model"],m["la"],m["mode"],m["arm"],seed["source"]],
            "inconsistent stage")
    check(folder(origin))
    names = (["F","Fr","C0"] if mode=="starts" else ["warm"+arm] if mode=="warm"
             else [arm,arm+"r"])
    require(set(names)==set(m["stages"]), "missing stages")
    results, hashes, direct = {}, {}, {}
    for key in names:
        ref = m["stages"][key]
        path = root/key
        card = root/"cards"/model/"examples/v843-spectrum"/ref["card"]
        if ref["parent"]:
            parent = root/ref["parent"]
            h = hashes[ref["parent"]]
        else:
            parent = batch(origin)/seed["stage"]
            h = seed["sha256"]
        hashes[key] = digest(path/"summary.toml")
        require(ref["input"]==digest(card) and hashes[key]==ref["sha256"], "stage digest")
        t = tomllib.loads((path/"summary.toml").read_text())
        replay = None
        if ref["repeat"]:
            replay = [(parent,h,len(direct[ref["parent"]]))]
        v = verify_modular_phases(card,path,restart=parent,digest=h,replay=replay,convolve_la=True)
        require(v["summary_sha256"]==hashes[key] and t["versions"]==meta["versions"] and
                t["restart_mode"]==("fresh" if key=="F" else "used"), "stage identity")
        if replay:
            require(v["steps"]==direct[ref["parent"]][-1:], "replay")
            continue
        direct[key] = v["steps"]
        steps = [measure(r,s) for r,s in zip(t["checks"],v["steps"],strict=True)]
        require(len(steps)==(8 if key in ("H","C") else 1), "step count")
        expected = {"starts":0,"warm":960,"baseline":1040}.get(mode,80)
        require(t["request"]["steps"]==expected and t["request"]["blend"]==.5 and
                t.get("flux_steps",0)==(16 if expected>80 else 0), "unequal budgets")
        if expected==80:
            require(v["charge"]["method"]==mode and v["charge"]["drift_verified"], "charge audit")
        if not any(s["failures"] for s in steps) and len(steps)==8:
            from qcl_negf_results.modular_phase_refinement import refine_phases
            from qcl_negf_results.modular_phase_run import _kernels, _rule, _arrays
            rule,terms = _rule(t),_kernels(path,t)
            axes = t["axes"]
            shape = axes["nz"],axes["ne"],axes["nk"],len(rule[0])
            for i,(r,s) in enumerate(zip(t["checks"],steps,strict=True),1):
                values = _arrays(path/f"step_{i}",r,shape)
                s["refinement"]=refine_phases(t,values,rule,terms,(1,2,-2),blocked_pair=True)
                del values
        results[key]=dict(steps=steps, charge=v.get("charge"), prepared=len(t.get("preparation",[])),
                          first_failure=next(([s["i"],s["failures"][0]] for s in steps if s["failures"]),None))
    return dict(model=model,la=la,mode=mode,arm=arm,source=meta,seed=seed,verified=True,accepted=False,
                summaries=hashes,stages=results,diagnostic_only=True,cpu=m["cpu"],seconds=m["seconds"])


def pair(left,right):
    from dependency import batch, check, folder
    from qcl_negf_results.modular_phase_evolution import phase_start_difference
    from qcl_negf_results.modular_phase_run import _rule, _arrays
    import numpy as np

    arms, refs, paths, labels = {}, {}, {}, []
    for arm,k in zip("HC",(left,right),strict=True):
        check(folder(k))
        p = json.loads((folder(k)/"result/point.json").read_text())
        require(p["verified"] and p["arm"]==arm, "unverified arm")
        paths[arm] = batch(k)/arm
        f = paths[arm]/"summary.toml"
        require(digest(f)==p["summaries"][arm], "wrong paired state")
        t = refs[arm] = tomllib.loads(f.read_text())
        arms[arm] = p["stages"][arm]
        seed = p["seed"]["source"]
        if p["mode"]!="baseline":
            check(folder(seed))
            warm = json.loads((folder(seed)/"result/point.json").read_text())
            require(warm["arm"]==arm and warm["mode"]=="warm" and
                    warm["summaries"]["warm"+arm]==p["seed"]["sha256"],"different warm parent")
            seed = warm["seed"]["source"]
        labels.append([p["model"],p["la"],p["mode"],seed])
    require(labels[0]==labels[1], "different field roots")
    h,c=refs.values()
    for key in ("versions","axes","operator","passport","mu","configuration","base_sha256",
                "request","iteration","model","kernel_witness","measure","units","source_identity"):
        require(h[key]==c[key],"mismatched arms "+key)
    axes = h["axes"]
    w = _rule(h)[1]
    shape = (axes["nz"],axes["ne"],axes["nk"],len(w))
    changes = []
    for i in range(1,9):
        x,y = (_arrays(paths[k]/f"step_{i}",refs[k]["checks"][i-1],shape) for k in "HC")
        d = phase_start_difference(x,y,axes,w)
        d["phase_number_rms"] = float(np.sqrt(np.dot(w,(np.array(d["phases"])-d["number"])**2)))
        changes.append(d)
        del x,y
    return dict(identity=labels[0],assemblies=h["versions"],arms=arms,comparison=changes,
                verified=True,accepted=False,diagnostic_only=True,pending=["mass","peaks","refinement"])


def main():
    from dependency import batch, check, folder
    words = Path("controls").read_text().split()
    if words[0]=="kernel":
        import subprocess
        for key in words[1:]:
            check(folder(key))
        subprocess.run([sys.executable,"-B","la_pair.py",*(batch(k) for k in words[1:]),"result/kernel.json"],
                       check=True)
        return
    if words[0]=="summary":
        from report import summary
        data = summary(words[1:])
    elif words[0]=="refine":
        from report import refine
        data = dict(refinement=refine(words[1]))
    elif words[0]=="pair":
        data = pair(*words[1:])
    else:
        job = folder(words[0])
        root,meta = unpack(job)
        if meta["controls"].endswith(" zero"):
            model,la,_ = meta["controls"].split()
            data = point(root/"cards"/model/"examples/v843-spectrum",root,0)
            require(data["identity"]["variant"] == model+("+LA-overlap-v1" if la=="overlap" else ""), "operator")
            data["source"] = meta
        else:
            data = field(root,meta)
    write(Path("result/point.json"), json.dumps(data,sort_keys=True,allow_nan=False)+"\n")
    if "Z" in data.get("stages",{}):
        require(data["stages"]["Z"]["first_failure"] is None, "zero did not pass")


if __name__ == "__main__":
    main()
