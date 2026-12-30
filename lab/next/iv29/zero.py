"""Допуск к уточнённому полю по пяти шагам своего Z и повтору Zr."""
import json
import math
from pathlib import Path
import sys
import tomllib

sys.path.insert(0, str(Path(__file__).resolve().parent / "curves"))
import build

require = build.require
digest = build.read.digest
THERMAL = {"used", "fresh", "diag", "channel_LO", "channel_acoustic", "channel_impurity"}


class Branch:
    """Разделяем только Z и его повтор. Опись сводок всегда принадлежит полю."""

    def __init__(self, batch, zero):
        self.batch = batch
        self.zero = zero

    def __truediv__(self, key):
        require(isinstance(key, str) and key and Path(key).name == key and key != "..", "stage name")
        return (self.zero if key in ("Z", "Zr") else self.batch) / key


def thermal(cards, batch):
    """Сохранить KMS в нормировке Analysis, а также μ в единицах Solver."""
    from qcl_negf_results.modular_phase_run import verify_modular_phases

    z, repeat = batch/"Z", batch/"Zr"
    signatures = build.read.signatures(batch/"summaries.sha256")
    t = tomllib.loads((z/"summary.toml").read_text())
    require(digest(z/"summary.toml") == signatures["Z"], "zero summary")
    values = verify_modular_phases(cards/"Z.toml", z, convolve_la=True)
    again = verify_modular_phases(cards/"Zr.toml", repeat, restart=z, digest=signatures["Z"],
                                  replay=[(z, signatures["Z"], 5)], convolve_la=True)
    require(values["summary_sha256"] == signatures["Z"] and
            again["summary_sha256"] == signatures["Zr"] and
            len(values["steps"]) == 5 and again["steps"] == values["steps"][-1:], "zero replay")
    return dict(mu=t["mu"], scale_eV=t["axes"]["energy_scale_eV"],
                kms=[s["kms"] for s in values["steps"]], summaries=signatures)


def check(report, audit, model, la, index, *, iv6=None):
    require(report["h"] == 0 and report["identity"]["model"] == model and
            report["index_sha256"] == index, "other zero or index")
    build.describe(report, {}, False, la, iv6=iv6)
    require(audit["summaries"] == report["summaries"] and math.isfinite(audit["mu"]) and
            math.isfinite(audit["scale_eV"]) and audit["scale_eV"] > 0, "KMS source")
    for step, kms in zip(report["stages"]["Z"]["steps"], audit["kms"], strict=True):
        direct = step["independent"]
        require(not step["failures"] and not direct["failed"] and not direct["disagreements"],
                f"direct zero failed at {step['i']}")
        thermal = THERMAL | {"channel_"+name for name in build.bind.channels(model)}
        require(set(kms) == thermal and all(0 <= v <= 1.e-10 for v in kms.values()),
                f"KMS at {step['i']}")


def parent(root, model, la, index, *, arrays, iv6=None):
    """Проверяется до выделения ресурса и повторно в слоте с массивами."""
    require(root.is_absolute() and root.resolve(strict=True) == root, "changed parent path")
    data = root/"result"
    batch = data/"batch"
    receipt = data/"receipt"
    original = digest(receipt)
    signed = {}
    for line in receipt.read_text().splitlines():
        h, name = line.split("  ", 1)
        require(not Path(name).is_absolute() and ".." not in Path(name).parts and name not in signed
                and digest(data/name) == h, "changed independent return")
        signed[name] = h
    require({"suite.toml", "bound/receipt", "bound/point0.json", "thermal.json"} <= signed.keys(),
            "missing signed zero or thermal audit")
    suite = tomllib.loads((data/"suite.toml").read_text())
    app = iv6["app"] if iv6 else build.bind.APP
    require(suite["controls"].split() == [model, la, "fine"] and suite["app"] == app and
            suite["source"] == digest(root/"sources.sha256") and
            suite["receipt"] == digest(batch/"receipt.sha256"), "changed parent")
    report = json.loads((data/"bound/point0.json").read_text())
    require(report["identity"]["versions"] == suite["versions"] and
            build.entries(data/"bound/receipt") == {0: (data/"bound/point0.json", signed["bound/point0.json"])},
            "different return")
    check(report, json.loads((data/"thermal.json").read_text()), model, la, index, iv6=iv6)
    if arrays:
        seen = set()
        for line in (batch/"receipt.sha256").read_text().splitlines():
            h, name = line.split("  ", 1)
            require(not Path(name).is_absolute() and ".." not in Path(name).parts and name not in seen
                    and digest(batch/name) == h, "changed zero payload")
            seen.add(name)
        require({"Z/summary.toml", "Zr/summary.toml", "metrics.toml", "summaries.sha256"} <= seen,
                "incomplete zero payload")
        require(seen == {f.relative_to(batch).as_posix() for f in batch.rglob("*")
                         if f.is_file() and f != batch/"receipt.sha256"}, "unlisted file")
    require(original == digest(receipt) and suite["receipt"] == digest(batch/"receipt.sha256"),
            "parent changed during verification")
    return dict(batch=str(batch), receipt=suite["receipt"], report=original, **report["summaries"])
