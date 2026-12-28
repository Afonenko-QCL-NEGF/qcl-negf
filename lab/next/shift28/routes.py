"""Контроль одной V843 после проверки входов и хешей в read.py.

Для H и C восстанавливаем первый и последний отклики из n,p,U отдельной
скалярной цепью. При сгущении инжекции остаются фиксированными. Вывод
не переносится на шаг со сменой меры в самой итерации.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import tomllib

if __package__:
    from .read import digest, require, signatures, stages, write
else:
    from read import digest, require, signatures, stages, write


def verify_split(step):
    import math
    measured = step["independent"]
    required = {"continuity_L1", "seam_L1", "phase_continuity", "field_plus_used",
                "phase_field_plus_used", "field_plus_fresh", "phase_field_plus_fresh"}
    require(not required.intersection(measured["unchecked"]), "missing independent balances")
    require(not measured["disagreements"], "disagreement on free-step decision")
    values = step["power_split"]
    channels = set(step["channels"])
    require(channels and set(values) == channels | {"used", "fresh"}, "power split channels")
    count = len(step["window"])
    for key, parts in values.items():
        require(count and set(parts) == {"difference", "covariance", "moment"}
                and all(len(v) == count for v in parts.values()), "power split ring count")
        for d, c, m in zip(parts["difference"], parts["covariance"], parts["moment"], strict=True):
            require(abs(d-c-m) <= 1e-9+1e-9*abs(d), "power split components")
        if key in channels:
            b, p = step["channels"][key]
        elif key == "fresh":
            b, p = step["B0"], step["Bphi"]
        else:
            b, p = (step["balances"][k]["field_plus_used"] for k in ("cell","phase"))
        require(abs(math.fsum(parts["difference"])-b+p) <= 1e-9+1e-9*abs(b-p), "power split total")
    for term in values["fresh"]:
        for j, result in enumerate(values["fresh"][term]):
            error = math.fsum(values[c][term][j] for c in sorted(channels))-result
            require(abs(error) <= 1e-9+1e-9*abs(result), "power split channel sum")


def controls(root, source, *, refine=False):
    from qcl_negf_results.modular_phase_refinement import _panels, _quadrature
    from qcl_negf_results.modular_phase_run import _arrays, _kernels, _rule

    signature = digest(source)
    point = json.loads(source.read_text())
    manifest = root/"summaries.sha256"
    require(point["verified"] is True and point["accepted"] is False
            and point["diagnostic_only"] is True and digest(manifest) == point["manifest_sha256"],
            "unverified point")
    hashes = signatures(manifest)
    results = {}
    for key, _, _, n, repeat in stages(point["h"]):
        stage = key.split("-")[-1]
        folder = root/key
        summary = folder/"summary.toml"
        require(not folder.is_symlink() and digest(summary) == hashes[key] == point["summaries"][key],
                "changed phase summary")
        if repeat:
            continue
        steps = point["stages"][stage]["steps"]
        require([s["i"] for s in steps] == list(range(1,n+1)), "incomplete measurements")
        for s in steps:
            verify_split(s)
        if stage not in ("Z", "F", "D2", "H", "C"):
            continue
        t = tomllib.loads(summary.read_text())
        rule, terms = _rule(t), _kernels(folder, t)
        a = t["axes"]
        shape = (a["nz"], a["ne"], a["nk"], len(rule[0]))
        for i in sorted({1,n}):
            v = _arrays(folder/f"step_{i}", t["checks"][i-1], shape)
            rows = []
            orders = (1, 2, -2) if refine and stage in ("H", "C") and i == n else (1,)
            for order in orders:
                check = _quadrature(t, v, rule, terms, *_panels(order), blocked_pair=True)
                if order == 1:
                    s = steps[i-1]
                    require(abs(check["number"]-s["N"]) <= 1e-10
                            and max(abs(check["faces"]-s["faces"])) <= 1e-7
                            and max(abs(check["profile"].sum(axis=1)-s["profile"])) <= 1e-10,
                            "independent lane response")
                rows.append(dict(order=order, **{k: check[k] for k in (
                    "identities", "offsets", "weights", "limited", "number", "mean", "rP", "dU",
                    "mean_products", "phase_products")}))
            results[f"{key}/{i}"] = rows
            del v
        require(digest(summary) == hashes[key], "changed control summary")
    require(digest(source) == signature and digest(manifest) == point["manifest_sha256"], "changed input")
    return dict(schema="qcl-v843-route-check/v1", diagnostic_only=True, accepted=False,
                point_sha256=signature, controls=results, identity=point["identity"], h=point["h"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("point", type=Path)
    parser.add_argument("--refine", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    opt = parser.parse_args()
    data = controls(opt.root, opt.point, refine=opt.refine)
    write(opt.output, json.dumps(data, sort_keys=True, allow_nan=False)+"\n")
