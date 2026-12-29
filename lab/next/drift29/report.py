"""Проверка опор и сводка независимых возвратов без присвоения физического допуска."""
import json
from pathlib import Path
import tomllib

from dependency import check, digest, folder, batch


def refine(key, name="Z"):
    from qcl_negf_results.modular_phase_refinement import refine_phases
    from qcl_negf_results.modular_phase_run import _kernels, _arrays, _rule
    from qcl_negf_results.modular_phase_fermi import equilibrium_profile
    from qcl_negf_results.modular_phase_evidence import phase_error_budget
    check(folder(key))
    doc = json.loads((folder(key)/"result/point.json").read_text())
    root = batch(key)/name
    source = root/"summary.toml"
    signature = doc["summaries"][name]
    if digest(source)!=signature:
        raise ValueError("changed stage")
    t = tomllib.loads(source.read_text())
    rules,terms = _rule(t),_kernels(root,t)
    a = t["axes"]
    shape = a["nz"],a["ne"],a["nk"],len(rules[0])
    rows = []
    for i,r in enumerate(t["checks"],1):
        v = _arrays(root/f"step_{i}",r,shape)
        q = refine_phases(t,v,rules,terms,(1,2,-2),blocked_pair=True)
        eq = equilibrium_profile(t,v,rules) if name=="Z" else None
        b = phase_error_budget(q,equilibrium=eq) if q["tails"]["available"] else None
        rows.append(dict(step=i,refinement=q,equilibrium=eq,budget=b))
        del v
        print("refined",key,name,i,flush=True)
    if digest(source)!=signature:
        raise ValueError("changed during refinement")
    return dict(source=signature,steps=rows,diagnostic_only=True,accepted=False)


def summary(keys):
    result = dict(accepted=False,diagnostic_only=True,complete={},missing={},zero={},kernel={})
    for key in keys:
        d=folder(key)
        try:
            check(d)
            if (d/"result/kernel.json").exists():
                result["kernel"][key]=json.loads((d/"result/kernel.json").read_text())
                continue
            p=json.loads((d/"result/point.json").read_text())
            if "refinement" in p:
                result["zero"][key]=[r["budget"]["failed"] if r["budget"] else None for r in p["refinement"]["steps"]]
                continue
            if not p["verified"] or p["accepted"]:
                raise ValueError("unverified pair")
            arms={}
            for arm,x in p["arms"].items():
                s=x["steps"]
                arms[arm]=dict(first=x["first_failure"],charge=x["charge"],prepared=x["prepared"],
                    Q=[r["N"]-1 for r in s],D=[b["N"]-a["N"] for a,b in zip(s,s[1:])],
                    B0=max(r["B0_max"] for r in s), Bphi=max(r["Bphi_max"] for r in s),
                    residual=[r["residual"]["residual"] for r in s],
                    failed=[r["failures"] for r in s],J=[r["J"] for r in s])
            result["complete"][key]=dict(identity=p["identity"],arms=arms,
                final=p["comparison"][-1],sha256=digest(d/"result/point.json"))
        except (OSError,ValueError,KeyError,TypeError) as err:
            result["missing"][key]=str(err)
    return result
