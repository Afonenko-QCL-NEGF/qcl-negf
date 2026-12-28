"""Проверить малую пару Runner H/C по полной, разделённой и повторной цепочкам."""
import json
from pathlib import Path
import sys
import tomllib

from qcl_negf_results.modular_phase_evolution import phase_evolution, phase_start_report
from qcl_negf_results.modular_phase_run import _digest, verify_modular_phases


def require(ok, label):
    if not ok:
        raise ValueError(label)


def check(root):
    sources, steps = {}, {}

    def ref(key):
        return root/key, sources[key]

    def read(key, card, count, parent=None, mode=None, replay=None):
        path = root/key
        summary = path/"summary.toml"
        sig = _digest(summary)
        t = tomllib.loads(summary.read_text())
        require(t.get("restart_mode") == mode, key+" restart mode")
        opts = {} if not parent else dict(restart=root/parent, digest=sources[parent])
        report = verify_modular_phases(root/(card+".toml"), path, replay=replay, **opts)
        require(report["summary_sha256"] == sig and len(report["steps"]) == count, key+" count or digest")
        sources[key], steps[key] = sig, report["steps"]
        return t

    read("Z", "zero", 2)
    field = read("Fp", "positive", 1, "Z", "fresh")
    swap = read("C0", "swap", 1, "Fp", "used")
    require(field["shift"] == 3 and swap["exchange"]["fraction"] == .01, "positive field / exchange")
    branches = {}
    for k, origin in (("H", "Fp"), ("C", "C0")):
        full = read(k+"8", "prepare_eight", 8, origin, "used")
        first = read(k+"1", "prepare_one", 1, origin, "used")
        tail = read(k+"7", "tail", 7, k+"1", "fresh")
        require(full["preparation"] == first["preparation"] and full["flux_steps"] == 2
                and len(full["preparation"]) == 4 and not tail.get("preparation"), k+" preparation")
        refs = [(*ref(k+"1"), 1)] + [(*ref(k+"7"), i) for i in range(1, 8)]
        proof = read(k+"proof", "repeat_eight", 8, k+"1", "used", refs)
        read(k+"last", "positive", 1, k+"8", "used", [(*ref(k+"8"), 8)])
        split = first["checks"] + tail["checks"]
        for i, (a, b, c) in enumerate(zip(full["checks"], split, proof["checks"], strict=True), 1):
            require(a["files"] == b["files"] == c["files"], f"{k} step {i} arrays")
            if i > 1:
                for rows in (full["checks"], split):
                    for line in ("n", "p", "U"):
                        require(rows[i-2]["files"]["fresh_"+line] == rows[i-1]["files"]["used_"+line],
                                f"{k} transition {i-1} {line}")
        require(steps[k+"8"] == steps[k+"1"] + steps[k+"7"] == steps[k+"proof"], k+" measurements")
        require(steps[k+"last"] == steps[k+"8"][-1:], k+" last step")
        continuous = phase_evolution([(root/(k+"8"), full)])
        resumed = phase_evolution([(root/(k+"1"), first), (root/(k+"7"), tail)])
        require(len(continuous) == 8 and continuous == resumed, k+" state changes")
        branches[k] = dict(free=8, transitions=7, replayed=len(refs), last=8,
                           failures=[s["failures"] for s in steps[k+"8"]],
                           transition_maxima=[s["maximum"] for s in continuous[:7]])
    straight = phase_start_report(ref("Fp"), ref("C0"), [ref("H8")], [ref("C8")])
    split = phase_start_report(ref("Fp"), ref("C0"), [ref("H1"), ref("H7")], [ref("C1"), ref("C7")])
    require(straight["initial"] == split["initial"] and len(straight["free"]) == 8
            and straight["free"] == split["free"], "start comparison")
    require(all(_digest(root/k/"summary.toml") == h for k, h in sources.items()), "changed source")
    return dict(verified=True, diagnostic_only=True, sources=sources, branches=branches)


if __name__ == "__main__":
    print(json.dumps(check(Path(sys.argv[1])), allow_nan=False, sort_keys=True))
