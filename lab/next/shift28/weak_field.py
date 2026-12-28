"""Контроль смены подготовки при +1. Для разных нулей сохранять обе привязки."""
import argparse
import json
from pathlib import Path

if __package__:
    from . import channels, diagnose as d
else:
    import channels
    import diagnose as d

PILOT = "8f8db9f453908031b3e0833de7234c7b23fc11e0"
NO_FLUX = "855b5df127f1266e50b6be535263cbecb6fb8988"


def select(paths, app, no_flux):
    out = {}
    report = d.diagnose(paths, app=app, no_flux=no_flux)
    for group in report["series"]:
        settings = group["settings"]
        i = settings["identity"]
        model = i["model"]
        versions = i["versions"]
        d.require(i["variant"] == model and model in ("S3","M6","M8")
                  and i["lo_steps"] == 64 and i["phase_rule"]["nodes"] == [-.25,.25]
                  and i["field_rule"]["phase_la"] == "aligned"
                  and versions["core_revision"] == channels.SOLVER
                  and versions["core_git_tree_sha1"] == channels.TREE
                  and i["base_sha256"] == channels.BASE and i["profile_sha256"] == channels.PROFILE
                  and versions.get("tree_method","Pkg.GitTools.tree_hash") in
                  ("windows-regular-files","Pkg.GitTools.tree_hash"),
                  "expected aligned evening preview")
        d.require(model not in out and not group["duplicates"], "ambiguous model")
        points = {p["h"]: p for p in group["points"]}
        d.require(set(points) == ({1} if no_flux else {-1,1}), "unexpected field set")
        # Оставляем версии и хеши в выводе. Между ОС может меняться платформа.
        domain = {k:v for k,v in i.items() if k != "versions"}
        domain.update(julia=versions["julia"],
                      runner={k:v for k,v in versions["runner"].items() if k != "commit"},
                      Z=settings["policy"]["Z"],
                      field=settings["policy"]["field"])
        d.require(domain["field"] == dict(prepare="transfer", requested=1040, blend=.5,
                                            history=16 if model=="S3" else 20)
                  and domain["Z"] == dict(prepare="thermal", requested=224, blend=.5, history=10),
                  "wrong preparation")
        out[model] = (domain, versions, points)
    return out


def pair(neg, pos):
    """Сначала вычитается собственная тепловая опора каждого направления."""
    p = d.secant(neg, pos)
    d.require(p["h"] == [-1,1], "expected -1 and +1")
    if neg["source"]["app"] != pos["source"]["app"]:
        p["flags"].append("different_runs")
    p["even_by_start"] = {}
    p["slope_after_zero"] = {}
    for arm in d.ARMS:
        a, b = [t["arms"][arm]["J"] - t["Z"]["J"] for t in (neg,pos)]
        p["even_by_start"][arm] = (a+b)/2
        p["slope_after_zero"][arm] = (b-a)/(pos["mV"]-neg["mV"])
    p["even_envelope"] = [sum(t["J_range"][i]-t["Z"]["J_range"][1-i]
                              for t in (neg,pos))/2 for i in (0,1)]
    p["even_C_minus_H"] = p["even_by_start"]["C"]-p["even_by_start"]["H"]
    return p


def compare(pilots, controls):
    p = select(pilots, PILOT, False)
    c = select(controls, NO_FLUX, True)
    d.require(c and c.keys() <= p.keys(), "missing baseline")
    models = {}
    for model,(domain,v,b) in c.items():
        ref,original,a = p[model]
        d.require(domain == ref and a[-1]["zero_sha256"] == a[1]["zero_sha256"],
                  "inconsistent input or pilot zero")
        def brief(r):
            return {k:r[k] for k in ("source","flux","zero_sha256","diagnostic","delta_J","Z")}
        models[model] = dict(domain=domain, pilot_versions=original, control_versions=v,
              minus=brief(a[-1]), plus_prepared=brief(a[1]), plus_without_flux=brief(b[1]),
              standard=pair(a[-1],a[1]), unbalanced=pair(a[-1],b[1]),
              change_plus={k:b[1]["arms"][k]["J"]-a[1]["arms"][k]["J"] for k in d.ARMS})
    return dict(schema="qcl-weak-preparation/v1", diagnostic_only=True, accepted=False,
                units=dict(current="A/cm²", slope="A/(cm² mV)"), models=models,
                missing=sorted({"M6","M8","S3"}-models.keys()))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--pilot", type=Path, nargs="+", required=True)
    cli.add_argument("--control", type=Path, nargs="+", required=True)
    cli.add_argument("--output", type=Path, required=True)
    a = cli.parse_args()
    res = compare(a.pilot, a.control)
    d.read.write(a.output, json.dumps(res, ensure_ascii=False, indent=2, allow_nan=False)+"\n")
    for model,r in res["models"].items():
        print(model, r["change_plus"], r["unbalanced"]["even_by_start"],
              r["unbalanced"]["even_envelope"], r["unbalanced"]["flags"])
