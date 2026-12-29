"""Разброс разностей C−H по фазам на трёх подписанных парах M6."""
import json
from pathlib import Path
import sys

from compare import need, read, summarize


def spread(samples):
    need(len(samples)==24 and all(len(row["phases"])==9 for row in samples), "expected 24 vectors of M6")
    vectors = [[v-row["number"] for v in row["phases"]] for row in samples]
    widths = [max(col)-min(col) for col in zip(*vectors,strict=True)]
    mean = [row["number"] for row in samples]
    norm = min(row["phase_number_rms"] for row in samples)
    need(norm>0, "null phase difference")
    return dict(range_per_phase=widths,maximum=max(widths),min_rms=norm,
                relative=max(widths)/norm,range_mean=max(mean)-min(mean))


def review(root):
    states, samples = {}, []
    for k,method in (("b","metric"),("d","krylov"),("f","filling")):
        reports = read(root/("r"+k+"3"))
        summarize(reports)
        pair = reports["review.json"]["pair"]
        need(pair["identity"]==["M6","aligned",method,"exp1rmx"], "different M6 root")
        for arm in "HC":
            report = reports["exp1m"+k+arm.lower()+".json"]
            src = report["source"]
            identity = (src["app"],src["source"],src["versions"],report["seed"])
            need(states.setdefault(arm,identity)==identity and report["arm"]==arm and
                 report["mode"]==method and report["stages"][arm]==pair["arms"][arm] and
                 pair["arms"][arm]["prepared"]==80, "incompatible arms")
        samples.extend(pair["comparison"])
    need(states["C"][-1]["sha256"]!=states["H"][-1]["sha256"], "repeated start")
    return spread(samples)


if __name__=="__main__":
    print(json.dumps(review(Path(sys.argv[1])),allow_nan=False))
