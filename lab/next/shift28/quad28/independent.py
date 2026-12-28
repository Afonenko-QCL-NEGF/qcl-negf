"""Дополнительная сверка в слоте через опубликованный Analysis возврата.

Использует существующий отклик скалярной цепи. Состояние из исходных
файлов Solver. При адаптации здесь проверяется интеграл на записанных
узлах. Выбор узлов остаётся за Solver. По запросу сопоставляет измерения
с двумя дополнительными порядками того же независимого читателя.
"""
from pathlib import Path
import argparse
import json
import sys
import time
import tomllib

import numpy as np

from qcl_negf_results.modular_phase_refinement import _compare, _mass, _panels, _quadrature
from qcl_negf_results.modular_phase_run import _arrays, _kernels, _rule
from qcl_negf_results.modular_phase_tail import phase_tail_bound

if __package__:
    from . import validate as audit
else:
    import validate as audit


def compare_new(root, archive, path, names, guard=False):
    basic = audit.validate(root, archive, path)
    result = tomllib.loads(path.read_text())
    folder = root / "result/batch" / basic["stage"]
    summary = folder / "summary.toml"
    audit.require(audit.read.digest(summary) == basic["summary_sha256"], "изменена сводка")
    t = tomllib.loads(summary.read_text())
    audit.require(t["mu"] == result["mu"], "изменился химический потенциал")
    rule, terms = _rule(t), _kernels(folder, t)
    a = t["axes"]
    shape = a["nz"], a["ne"], a["nk"], len(rule[0])
    values = _arrays(folder/"step_8", t["checks"][7], shape)
    # У оценки хвоста собственные, более узкие условия на оси и модель.
    # Отказ этой проверки не отменяет измерений внутри окна.
    try:
        tail = phase_tail_bound(t, values, rule)
    except ValueError as exc:
        tail = dict(available=False, number_limit=None, reason=str(exc))
    extra, measured = {}, {}
    counts = {}

    def response(key, nodes, weights):
        counts[key] = len(nodes)
        print(time.time(), basic["model"], basic["stage"], key, len(nodes), file=sys.stderr, flush=True)
        return _quadrature(t, values, rule, terms, nodes, weights, blocked_pair=True)

    audit.require(len(names) == len(set(names)) and (not guard or "adaptive" in names),
                  "неверный список правил сверки")
    for key in names:
        trial = result["trials"][key]
        if key == "gl4":
            nodes, weights = _panels(-4)
        elif key == "whole4":
            x, w = np.polynomial.legendre.leggauss(4)
            nodes, weights = x/2, w/2
        else:
            nodes, weights = np.array(trial["offsets"]), np.array(trial["weights"])
        for field, v in (("offsets", nodes), ("weights", weights)):
            audit.difference(trial[field], v.tolist(), 1.e-14, field)
        ref = measured[key] = response(key, nodes, weights)
        a0, ap = ref["mean_products"], ref["phase_products"]
        errors = audit.compare(key, trial, dict(
            number=ref["number"], mean=ref["mean"], B0=a0["field_plus_fresh"],
            Bphi=ap["field_plus_fresh"], LO0=a0["channel_LO"], LOphi=ap["channel_LO"],
            LA0=a0["channel_acoustic"], LAphi=ap["channel_acoustic"]))
        audit.require(ref["limited"] == trial["limited"], "изменилось восстановление пары")
        for label in ("mean_products", "phase_products"):
            for name in ("field_plus_used", "energy_continuity", "continuity_L1", "seam_L1"):
                limit = 1.e-7 if name.endswith("_L1") else 1.e-9
                errors[label+"."+name] = audit.difference(
                    [trial[label][name]], [ref[label][name]], limit, name)
        for field, v, limit in (
            ("profile", ref["profile"].sum(axis=1).tolist(), 1.e-10),
            ("faces", ref["faces"].tolist(), 1.e-7),
            ("mass", _mass(ref["mass"]-np.eye(a["nz"])[:, :, None]), 1.e-10),
        ):
            errors[field] = audit.difference(trial[field], v, limit, field)
        extra[key] = errors
    higher = {}
    if guard:
        previous = measured["adaptive"]
        for order in (8, 12):
            key = "gl"+str(order)
            check = response(key, *_panels(-order))
            higher[key] = dict(
                previous=_compare(check, previous),
                compared={k: _compare(check, v) for k, v in measured.items()},
                mass=_mass(check["mass"]-np.eye(a["nz"])[:, :, None]),
                **{k: check[k] for k in ("number", "mean", "limited", "offsets", "weights",
                                         "mean_products", "phase_products")})
            previous = check
    audit.require(audit.read.digest(summary) == basic["summary_sha256"]
                  and audit.read.digest(path) == basic["result_sha256"], "вход изменён")
    return dict(basic=basic, additional=extra, external_bound=tail, accepted=False,
                diagnostic_only=True, coverage_verified=False, higher=higher, calls=counts,
                remaining_internal=sorted(set(basic["internal_only"])-set(extra)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("root", "archive", "path"):
        parser.add_argument(name, type=Path)
    parser.add_argument("rules", nargs="+", choices=("gl4", "adaptive", "whole4"))
    parser.add_argument("--guard", action="store_true", help="Сопоставить с порядками 8 и 12")
    args = parser.parse_args()
    print(json.dumps(compare_new(args.root, args.archive, args.path, args.rules, args.guard),
                     sort_keys=True, allow_nan=False, default=lambda x: x.item()))
