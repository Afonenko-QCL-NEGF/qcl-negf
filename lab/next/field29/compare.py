"""Сводка малых квитанций QC. Никаких матриц или автоматической приёмки."""
import hashlib
import json
from pathlib import Path
import sys
import tomllib


def need(ok, label):
    if not ok:
        raise ValueError(label)


def result(folder, name):
    local = folder/"result"/name
    return local if local.is_file() else folder/("result\\"+name.replace("/", "\\"))


def digest(path):
    need(path.is_file() and not path.is_symlink(), str(path))
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read(folder):
    receipt = result(folder, "receipt")
    records = {}
    for line in receipt.read_text().splitlines():
        h, name = line.split("  ", 1)
        need(name not in records and name.endswith(".json") and Path(name).name == name
             and "\\" not in name, "invalid receipt")
        path = result(folder, name)
        need(digest(path)==h, "changed report "+name)
        p = json.loads(path.read_text(encoding="utf-8"))
        need(p["verified"] and not p["accepted"], "invalid diagnostic status")
        records[name] = p
    if "point.json" in records:
        need(records["point.json"]["reader"]["inputs"]==digest(folder/"inputs.sha256"), "wrong inputs")
    elif "review.json" in records:
        review = records["review.json"]
        need(review["input"]==digest(folder/"check.sha256") and
             set(records)=={"review.json", *(k+".json" for k in review["controls"])}, "archive identity")
    else:
        raise ValueError("review missing")
    return records


def compact(data):
    steps = data["steps"]
    need(len(steps)==8 and [r["i"] for r in steps]==list(range(1,9)), "eight free steps")
    first = next(([r["i"], r["failures"][0]] for r in steps if r["failures"]), None)
    need(first==data["first_failure"], "wrong first failure")
    q = [r["N"]-1 for r in steps]
    charge = data["charge"]
    if charge:
        need(charge["drift_verified"] and charge["Q"]==q and
             charge["applied"]+charge["rejected"]==charge["attempts"], "charge status")
    return dict(first=first, Q1=q[0], Q8=q[-1], D1=q[1]-q[0], peak_Q=max(map(abs,q)),
                B0=max(s["B0_max"] for s in steps), Bphi=max(s["Bphi_max"] for s in steps),
                R8=steps[-1]["residual"]["residual"], J8=steps[-1]["J"],
                failures=sorted({m for s in steps for m in s["failures"]}),
                charge={k:charge[k] for k in ("method","applied","attempts","exhausted","reason")} if charge else None)


def summarize(records):
    out = {}
    for name,p in records.items():
        if "arm" in p and "stages" in p:
            out[name] = compact(p["stages"][p["arm"]])
        if "pair" in p or "arms" in p:
            pair = p.get("pair",p)
            need(pair["verified"] and not pair["accepted"] and len(pair["comparison"])==8, "pair")
            if name=="point.json":
                out["arms"] = {k:compact(v) for k,v in pair["arms"].items()}
            out["differences"] = [{k:r[k] for k in ("number","profile_L1","face_max","potential_max")}
                                   for r in (pair["comparison"][0],pair["comparison"][-1])]
        if p.get("bridge"):
            out["bridge"] = [p["model"],p["arm"],p["archive"]["sha256"],max(p["relative"].values())]
    return out


def same_trial(left,right):
    for k in ("previous_sha256","versions","operator","passport","axes","shift","mu","measure","model"):
        need(left[k]==right[k], "different "+k)
    first,second = left["preparation"],right["preparation"]
    need(len(first)==len(second)==80, "incomplete common preparation")
    for a,b in zip(first[:79],second[:79],strict=True):
        need(a["step"]==b["step"] and a["metrics"]==b["metrics"] and a["mixing"]==b["mixing"],
             "different path before first trial")
    x,y = (rows[78]["charge"]["detail"] for rows in (first,second))
    for k in ("initial_Q","initial_D","initial_residual","DIu","rank","columns","smin","smax"):
        need(k in x and x[k]==y[k], "different Krylov input or projection "+k)
    if "linear_minimum" in x and "linear_minimum" in y:
        need(abs(x["linear_minimum"]-y["linear_minimum"])<=1.e-12, "different linear minimum")
    return dict(control=x, constrained=y, compared_step=79, accepted=False)


def comparison(left,right):
    summaries = []
    for path,method in ((left,"krylov"),(right,"drift_krylov")):
        data = read(path)["point.json"]
        arm = data["arm"]
        need(data["mode"]==method, "different method")
        file = result(path, "batch/"+arm+"/summary.toml")
        need(digest(file)==data["summaries"][arm], "changed preparation")
        summaries.append(tomllib.loads(file.read_text()))
    return same_trial(*summaries)


if __name__=="__main__":
    if sys.argv[1]=="compare":
        report = comparison(*map(Path,sys.argv[2:]))
    else:
        report = {}
        for case in sys.argv[1:]:
            try:
                report[case]=summarize(read(Path(case)))
            except (OSError,ValueError,TypeError,KeyError) as exc:
                report[case]=dict(incomplete=str(exc))
    print(json.dumps(report,ensure_ascii=False,allow_nan=False))
