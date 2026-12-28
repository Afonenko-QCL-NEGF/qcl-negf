"""Проверка четырёх равных панелей Solver на сохранённом H через тот же Analysis."""
from pathlib import Path
import argparse
import json
import math
import tomllib

if __package__:
    from . import validate as audit
else:
    import validate as audit


def panels(rule, trial):
    x, w = rule["nodes"], rule["weights"]
    audit.require(len(x) == len(w) == 16 and x == sorted(set(x))
                  and all(audit.scalar(t) and -.5 < t < .5 for t in x)
                  and all(audit.scalar(v) and v > 0 for v in w), "узлы симметричного правила")
    for a in (-.5, -.25, 0., .25):
        panel = [(t, v) for t, v in zip(x, w) if a < t < a+.25]
        audit.require(len(panel) == 4, "положение четверти")
        for k in range(8):
            exact = ((a+.25)**(k+1)-a**(k+1))/(k+1)
            got = math.fsum(v*t**k for t, v in panel)
            audit.require(abs(got-exact) < 1.e-14, "момент четверти")
    audit.difference(x, [-t for t in reversed(x)], 1.e-14, "симметрия узлов")
    audit.difference(w, w[::-1], 1.e-14, "симметрия весов")
    audit.difference(x[:8], trial["offsets"][:8], 1.e-14, "узлы адаптивного деления слева")
    audit.difference(w[:8], trial["weights"][:8], 1.e-14, "веса адаптивного деления слева")
    return x, w


def check(root, archive, path, guard, measure):
    # Импорт только в выделенном слоте с исходным Analysis.
    from qcl_negf_results.modular_phase_refinement import _mass, _quadrature
    from qcl_negf_results.modular_phase_run import _arrays, _kernels, _rule
    import numpy as np

    basic = audit.validate(root, archive, path)
    previous = json.loads(guard.read_text())
    audit.require(basic["stage"] == "p38-H" and previous["basic"] == basic
                  and previous["diagnostic_only"] is True and previous["accepted"] is False
                  and previous["remaining_internal"] == []
                  and previous["calls"]["gl8"] == 16 and previous["calls"]["gl12"] == 24,
                  "источник независимой проверки")
    data = tomllib.loads(path.read_text())
    audit.require(data["selection"]["bounds"] == [-.5, -.25, 0., .5], "другое деление")
    x, w = panels(tomllib.loads(measure.read_text()), data["trials"]["adaptive"])
    folder = root/"result/batch"/basic["stage"]
    summary = folder/"summary.toml"
    audit.require(audit.read.digest(summary) == basic["summary_sha256"], "изменена сводка")
    t = tomllib.loads(summary.read_text())
    rule, terms = _rule(t), _kernels(folder, t)
    a = t["axes"]
    shape = a["nz"], a["ne"], a["nk"], len(rule[0])
    v = _arrays(folder/"step_8", t["checks"][7], shape)
    result = _quadrature(t, v, rule, terms, np.asarray(x), np.asarray(w), blocked_pair=True)
    audit.require(audit.read.digest(summary) == basic["summary_sha256"]
                  and audit.read.digest(path) == basic["result_sha256"], "вход изменён")
    return dict(basic=basic, guard_sha256=audit.read.digest(guard), measure_sha256=audit.read.digest(measure),
                calls=len(x), accepted=False, diagnostic_only=True, coverage_verified=False,
                profile=result["profile"].sum(axis=1).tolist(), faces=result["faces"].tolist(),
                mass=_mass(result["mass"]-np.eye(a["nz"])[:, :, None]),
                **{k: result[k] for k in ("number", "mean", "limited", "offsets", "weights",
                                          "mean_products", "phase_products")})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("root", "archive", "path", "guard", "measure"):
        parser.add_argument(name, type=Path)
    print(json.dumps(check(**vars(parser.parse_args())), sort_keys=True, allow_nan=False,
                     default=lambda x: x.item()))
