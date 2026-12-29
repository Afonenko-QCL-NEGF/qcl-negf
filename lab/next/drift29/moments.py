"""Знаковый дрейф и проекции для проверенных восьмёрок свободного поля."""
from __future__ import annotations

import json
from pathlib import Path
import math

from cross_read import digest, folder, point, read, require, write

METHODS = dict(a="anderson", b="metric", c="constrained", d="krylov", f="filling")


def identity(graph, tag):
    model = {"s": "S3", "m": "M6"}[tag[0]]
    if graph == "laf1":
        return [model, {"a": "aligned", "o": "overlap"}[tag[1]], "baseline", graph+"r"+tag+"x"]
    require(graph == "exp1", "unknown graph")
    return [model, "aligned", METHODS[tag[1]], graph+"r"+tag[0]+"x"]


def lineage(graph, tag, pair, arm):
    """Связать два участка подготовки по SHA. Контрольный ответ warm не входит в восьмёрку."""
    model, la, method, root = pair["identity"]
    starts = point(root)
    require(starts["mode"] == "starts" and starts["model"] == model and starts["la"] == la,
            "different field roots")
    stage = "F" if arm == "H" else "C0"
    parent = starts["summaries"][stage]
    key = graph+"r"+tag+arm.lower()
    doc = point(key)
    require(doc["stages"][arm] == pair["arms"][arm] and doc["arm"] == arm and
            [doc["model"], doc["la"], doc["mode"]] == [model, la, method], "changed paired reading")
    warm_steps, warm_cpu = 0, 0.
    if graph == "exp1":
        warm_key = graph+"r"+tag[0]+"w"+arm.lower()
        warm = point(warm_key)
        require(warm["mode"] == "warm" and warm["arm"] == arm and warm["seed"]["source"] == root
                and warm["seed"]["sha256"] == parent and warm["seed"]["stage"] == stage, "warm linkage")
        stage = "warm"+arm
        parent = warm["summaries"][stage]
        warm_steps = warm["stages"][stage]["prepared"]
        warm_cpu = warm["cpu"]
        require(doc["seed"]["source"] == warm_key and 0 < warm_steps <= 960, "warm steps")
    else:
        require(doc["seed"]["source"] == root, "baseline source")
    path, signature, t = read(key, arm)
    require(t["previous_sha256"] == doc["seed"]["sha256"] == parent and doc["seed"]["stage"] == stage
            and t["restart_mode"] == "used" and len(t["checks"]) == 8
            and t["versions"] == pair["assemblies"] and t["model"]["id"] == model
            and t["request"]["phase_rule"]["phase_la"] == la
            and t.get("charge_method", "baseline") == method, "arm lineage")
    n = len(t["preparation"])
    require(n == doc["stages"][arm]["prepared"] and 0 < n <= (80 if warm_steps else 1040), "steps")
    usage = doc["stages"][arm]["charge"]
    if graph == "exp1":
        require(usage["method"] == method and usage["drift_verified"], "charge evidence")
    info = dict(arm=arm, origin=parent, sha256=signature, warm_steps=warm_steps, steps=n,
                total_steps=n+warm_steps, warm_cpu_seconds=warm_cpu, cpu_seconds=doc["cpu"],
                charge=usage, first_failure=doc["stages"][arm]["first_failure"])
    return (path, signature), info


def transitions(ref, steps):
    from qcl_negf_results.modular_phase_drift import phase_drift
    rows = []
    numbers = [s["N"] for s in steps]
    require(len(numbers) == 8 and all(math.isfinite(x) for x in numbers), "direct numbers")
    for j in range(1, 8):
        result = phase_drift((*ref, j), (*ref, j+1))
        t = result["total"]
        require(abs(t["delta"]-(numbers[j]-numbers[j-1])) < 2.e-12 and
                abs(t["closure7"]) < 1.e-12, "inconsistent phase drift")
        rows.append(dict(step=j, total=t, absolute=result["absolute"], phases=result["phases"],
                         reader_minus_solver=result["reader_minus_solver"]))
    change = math.fsum(r["total"]["delta"] for r in rows)
    require(abs(change-(numbers[-1]-numbers[0])) < 2.e-12, "drift sum")
    return dict(Q=[n-1 for n in numbers], D=[r["total"]["delta"] for r in rows],
                delta=change, filling=math.fsum(r["total"]["filling"] for r in rows),
                spectrum=math.fsum(r["total"]["spectrum"] for r in rows), transitions=rows)


def pair_report(graph, tag):
    from qcl_negf_results.modular_phase_drift import phase_projection
    parent = graph+"p"+tag
    pair = point(parent)
    require(pair["identity"] == identity(graph, tag) and len(pair["comparison"]) == 8, "pair identity")
    arms, refs = {}, {}
    for arm in "HC":
        refs[arm], info = lineage(graph, tag, pair, arm)
        info.update(transitions(refs[arm], pair["arms"][arm]["steps"]))
        arms[arm] = info
        print("drift", parent, arm, info["delta"], flush=True)
    projections = {}
    if pair["identity"][1] == "aligned":
        for i in (1, 8):
            p = phase_projection((*refs["H"], i), (*refs["C"], i))
            projections[str(i)] = {k: p[k] for k in ("forward", "reverse")}
    for path, h in refs.values():
        require(digest(path/"summary.toml") == h, "changed field summary")
    return dict(identity=pair["identity"], pair=parent, source=digest(folder(parent)/"result/point.json"),
                arms=arms, projections=projections, start_difference=pair["comparison"][-1])


def collect(keys):
    complete, missing = {}, {}
    for key in keys:
        try:
            result = point(key)
            complete[key] = {arm: {k: v for k, v in data.items() if k != "transitions"}
                             for arm, data in result["arms"].items()}
        except (OSError, KeyError, ValueError, TypeError) as error:
            missing[key] = str(error)
    return dict(complete=complete, missing=missing)


if __name__ == "__main__":
    command, *args = Path("controls").read_text().split()
    if command == "report":
        write(collect(args))
    elif command == "pair":
        write(pair_report(*args))
    else:
        raise ValueError(command)
