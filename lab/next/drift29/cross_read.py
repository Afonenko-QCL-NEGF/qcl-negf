"""Дополнительное чтение подписанных возвратов V843. Исполняется только в слоте."""
from __future__ import annotations

import json
from pathlib import Path
import tomllib

from dependency import batch, check, digest, folder

RELEASE = ("286a61ad88010f337bbc4cec82f942e0afe32bae", "cacf444802ec12aedd0c25dd65e458530f77dbf9")
EXPERIMENT = ("dadabff95d98d5486666bac0af05ee9932cc533f", "d6f221b1c41e153e31cabce500851b50d9295f39")


def require(ok, label):
    if not ok:
        raise ValueError(label)


def point(key, name="point"):
    root = folder(key)
    check(root)
    path = root/"result"/(name+".json")
    require(digest(path)+"  result/"+path.name in (root/"receipt").read_text().splitlines(),
            "unsigned result "+key)
    doc = json.loads(path.read_text())
    require(doc["verified"] and not doc.get("accepted", False) and doc["diagnostic_only"], key+" status")
    return doc


def read(key, stage):
    doc = point(key)
    source = doc["source"]
    root = batch(key)/stage
    path = root/"summary.toml"
    signature = doc["summaries"][stage]
    require(digest(path) == signature, key+" changed summary")
    t = tomllib.loads(path.read_text())
    require(t["process"] == "completed" and t["versions"] == source["versions"] and
            t["versions"]["tree_verified"] and t["physical_validation"] == "pending" and
            (source["app"], t["versions"]["core_revision"]) ==
            (EXPERIMENT if key.startswith("exp1") else RELEASE), key+" wrong version")
    return root, signature, t


def compare_files(left, right, stage):
    """Каждый файл уже прочитан своим Analysis. Заново сверяем подписи обоих массивов."""
    mismatches = []
    count = 0
    replay = stage in ("Fr", "Zr")
    if replay:
        for root, _, t in (left, right):
            original = root.parent/stage[:-1]/"summary.toml"
            source = tomllib.loads(original.read_text())
            require(t["replay"] == [dict(summary_sha256=digest(original), step=len(source["checks"]))]
                    and t["checks"] == [dict(source["checks"][-1], i=1)]
                    and not (root/"step_1").exists(), "changed reference in "+stage)
    for field in ("model", "configuration", "base_sha256", "operator", "axes", "mu", "shift",
                  "passport", "kernel_witness", "units", "measure", "request", "voltage", "mode_endian"):
        require(left[2][field] == right[2][field], stage+" differs in "+field)
    for i, (x, y) in enumerate(zip(left[2]["checks"], right[2]["checks"], strict=True), 1):
        require(x["i"] == y["i"] == i and x["files"].keys() == y["files"].keys(), stage+" files")
        for name in sorted(x["files"]):
            if x["files"][name] != y["files"][name]:
                mismatches.append([stage, i, name])
            for origin, row in (() if replay else ((left, x), (right, y))):
                f = origin[0]/f"step_{i}"/(name+".bin")
                require(digest(f) == row["files"][name]["sha256"], str(f))
            count += 1
    return dict(count=count, replay=replay, mismatches=mismatches, summaries=[left[1], right[1]])


def bridge(label):
    require(label in ("s", "m"), "model")
    roots = ("la2r"+label+"a", "exp1r"+label+"z")
    starts = ("laf1r"+label+"ax", "exp1r"+label+"x")
    for z, x in zip(roots, starts, strict=True):
        require(point(x)["seed"]["sha256"] == point(z)["summaries"]["Z"]
                and point(x)["seed"]["source"] == z and point(x)["la"] == "aligned", "field origin")
    results = {}
    for pair, stages in ((roots, ("Z", "Zr")), (starts, ("F", "Fr", "C0"))):
        for stage in stages:
            results[stage] = compare_files(*(read(key, stage) for key in pair), stage)
    same_steps = all(point(x)["stages"] == point(y)["stages"] for x, y in (roots, starts))
    return dict(model=point(starts[0])["model"], stages=results, same_steps=same_steps,
                compatible=same_steps and not any(x["mismatches"] for x in results.values()))


def exchange(label):
    from field_exchange import compare
    from qcl_negf_results.modular_phase_evolution import phase_start_difference
    from qcl_negf_results.modular_phase_run import _rule, _arrays

    inputs = ["laf1r"+label+v+"x" for v in "ao"]
    kernel = point("laf1k"+label, "kernel")
    result = compare(*(batch(key) for key in inputs), kernel)
    initial = {}
    for key in inputs:
        doc = point(key)
        paths = [read(key, step) for step in ("F", "C0")]
        t = paths[0][2]
        a, w = t["axes"], _rule(t)[1]
        shape = (a["nz"], a["ne"], a["nk"], len(w))
        x, y = (_arrays(root/"step_1", data["checks"][0], shape) for root, _, data in paths)
        d = phase_start_difference(x, y, a, w)
        raw = [doc["stages"][name]["steps"][0] for name in ("F", "C0")]
        require(abs(d["number"]-(raw[1]["N"]-raw[0]["N"])) < 2.e-12, "exchange number")
        initial[doc["la"]] = dict(d, delta_J=raw[1]["J"]-raw[0]["J"])
        del x, y
    result["initial"] = initial
    return result


def write(result):
    result.update(diagnostic_only=True, accepted=False, verified=True)
    with Path("result/point.json").open("x") as f:
        f.write(json.dumps(result, sort_keys=True, allow_nan=False)+"\n")


if __name__ == "__main__":
    command, letter = Path("controls").read_text().split()
    require(letter in ("s", "m"), "unknown model")
    write({"bridge": bridge, "exchange": exchange}[command](letter))
