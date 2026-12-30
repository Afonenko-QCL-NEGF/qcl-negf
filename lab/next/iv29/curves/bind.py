"""Связать готовый point из shift28/read.py с возвратом подписанной серии v1.

Выполняется в том же слоте, после независимого чтения и до подписи receipt.
Не решает задачу, не читает матрицы и не меняет исходный отчёт.
"""
import argparse
import json
from pathlib import Path
import re
import sys
import tomllib

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from shift28 import diagnose, read


APP = "62590be6162050834244c2ec678e0caddcbf90b1"
CORE = "ea22401e21bcd7fdb825a01f3be2cf962602e84d"
TREE = "a783c7ea602608ecb8e14255152469766d7a6e35"
CHANNELS = {"LO", "acoustic", "impurity"}
IV6 = ("S3", "S4", "S5", "M6", "M7", "M8")
IV6_CORE = "f2473a1bb943ca45d72206c7d4cd78550d91b09e"
IV6_TREE = "3c4be36740283433c2a4557e30c875d93d1d467f"
require = read.require


def channels(model):
    require(model in IV6, "unknown IV model")
    extra = {"alloy"} if model in ("S4", "S5", "M7", "M8") else set()
    if model in ("S5", "M8"):
        extra.add("IFR")
    return CHANNELS | extra


def iv6_plan(args):
    """Версии и индексы берём из отдельной описи до расчёта, а не из возврата."""
    if args is None:
        return None
    path, sha = args
    path = Path(path)
    require(read.digest(path) == sha, "IV6 plan SHA-256")
    plan = json.loads(path.read_bytes())
    require(read.digest(path) == sha and plan["schema"] == "qcl-iv6-inputs/v1"
            and re.fullmatch("[0-9a-f]{40}", plan["app"])
            and plan["solver"] == IV6_CORE and plan["tree"] == IV6_TREE
            and plan["diagnostic_only"] is True and plan["indices"] == [0, -1, 1, 27, 35]
            and set(plan["indexes"]) == set(IV6) and len(set(plan["indexes"].values())) == 6
            and all(re.fullmatch("[0-9a-f]{64}", x) for x in plan["indexes"].values()),
            "invalid IV6 inputs")
    return dict(plan, sha256=sha)


def load(path, signature):
    require(read.digest(path) == signature, f"changed input {path}")
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    require(read.digest(path) == signature, f"changed during binding {path}")
    return data


def check_point(data, app, iv6=None):
    require(data["schema"] == read.SCHEMA and data["verified"] is True
            and data["accepted"] is False and data["diagnostic_only"] is True,
            "expected verified diagnostic point")
    v = data["identity"]["versions"]
    model = data["identity"]["model"]
    if iv6 is not None:
        require(model in IV6 and data["index_sha256"] == iv6["indexes"][model]
                and data["h"] in iv6["indices"], "different IV6 index or field")
    else:
        require(model in ("S3", "M6"), "archived IV29 model")
    require(app == v["runner"].get("commit", app) == (iv6["app"] if iv6 else APP)
            and v["tree_verified"] is True and v["core_revision"] == (IV6_CORE if iv6 else CORE)
            and v["core_git_tree_sha1"] == (IV6_TREE if iv6 else TREE),
            "different application or Solver revision")
    h = data["h"]
    require(type(h) is int and data["mV"] == h*read.UNIT_MV, "voltage per period")
    require(set(data["summaries"]) == {k for k, *_ in read.stages(h)}
            and set(data["stages"]) == {k.split("-")[-1] for k, *_, replay in read.stages(h)
                                        if not replay}, "incomplete chain")


def bind(cards, batch, point, app_file, *, iv6=None):
    source = read.digest(point)
    data = json.loads(point.read_text(encoding="utf-8"))
    app = app_file.read_text(encoding="utf-8").strip()
    check_point(data, app, iv6)
    require("execution" not in data, "already bound")
    info, hashes = data["identity"], data["summaries"]
    idx = load(cards/"index.toml", data["index_sha256"])
    require(idx["schema"] == "qcl-v843-phase-cards/v1" and idx["model"] == info["model"]
            and type(idx["preview"]) is bool and idx["settings"]["lo_steps"] == info["lo_steps"]
            and read.digest(cards/"profile.toml") == info["profile_sha256"] == idx["profile_sha256"]
            and read.digest(cards/"expanded.toml") == info["base_sha256"] == idx["base_sha256"],
            "different series index, profile or base")
    manifest = batch/"summaries.sha256"
    signed = read.signatures(manifest)
    require(read.digest(manifest) == data["manifest_sha256"], "changed summary manifest")
    records = {}
    for key, parent, mode, count, replay in read.stages(data["h"]):
        require(signed[key] == hashes[key], key+" unsigned summary")
        t = load(batch/key/"summary.toml", signed[key])
        entry = idx["cards"][key]
        card = load(cards/(key+".toml"), entry["sha256"])
        h = 0 if key in ("Z", "Zr") else data["h"]
        require(t["request"] == card and card["series_stage"] == key
                and t["input_sha256"] == entry["sha256"] and entry["parent"] == parent
                and entry["from"] == (mode or "fresh") and entry["repeat"] is replay
                and entry["index"] == h and entry["mV"] == h*read.UNIT_MV
                and entry["shift"] == card["shift"] == h*(info["lo_steps"]//64)
                and t.get("previous_sha256") == hashes.get(parent) and t.get("restart_mode") == mode
                and len(t["checks"]) == count and t["process"] == "completed", key+" lineage")
        require(t["versions"] == info["versions"] and t["model"]["id"] == info["model"]
                and t["base_sha256"] == info["base_sha256"] and t["axes"]["faces_nm"] == info["faces_nm"]
                and set(t["kernel_witness"]) == channels(info["model"]), key+" different V843 problem")
        if iv6:
            require(idx.get("series_version") == 1 and idx["preview"] is False
                    and t.get("series") == {k: idx[k] for k in ("profile_sha256", "settings", "preview")}
                    and t["execution_route"]["discretization_version"] == 1, key+" IV6 series")
        if replay:
            require(t["replay"] == [dict(summary_sha256=hashes[parent],
                                         step=records[parent]["method_usage"]["free_steps"])],
                    key+" wrong replay")
        else:
            stage = data["stages"][key.split("-")[-1]]
            for step, row in zip(stage["steps"], t["checks"], strict=True):
                require(step["i"] == row["i"] and step["faces"] == row["current"]
                        and step["reported_N"] == row["metrics"]["I"]
                        and step["failures"] == row["failures"], key+" changed report")
        records[key] = dict(series_stage=card["series_stage"], summary_sha256=signed[key],
                            previous_sha256=t.get("previous_sha256"), execution_route=t["execution_route"],
                            method_usage=t["method_usage"])
    require(read.digest(point) == source, "changed point report")
    data["execution"] = dict(app=app, preview=idx["preview"], settings=idx["settings"],
                             stages=records, source_sha256=source)
    if iv6:
        data["execution"]["iv6_sha256"] = iv6["sha256"]
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("cards", "batch", "point"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--app", type=Path, required=True, help="app.rev")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--iv6", nargs=2, metavar=("PLAN", "SHA256"))
    args = parser.parse_args()
    data = bind(args.cards, args.batch, args.point, args.app, iv6=iv6_plan(args.iv6))
    read.write(args.output, diagnose.canonical(data)+"\n")


if __name__ == "__main__":
    main()
