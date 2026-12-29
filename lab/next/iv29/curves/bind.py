"""Связать готовый point из shift28/read.py с возвратом подписанной серии v1.

Выполняется в том же слоте, после независимого чтения и до подписи receipt.
Не решает задачу, не читает матрицы и не меняет исходный отчёт.
"""
import argparse
import json
from pathlib import Path
import sys
import tomllib

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from shift28 import diagnose, read


APP = "62590be6162050834244c2ec678e0caddcbf90b1"
CORE = "ea22401e21bcd7fdb825a01f3be2cf962602e84d"
TREE = "a783c7ea602608ecb8e14255152469766d7a6e35"
CHANNELS = {"LO", "acoustic", "impurity"}
require = read.require


def load(path, signature):
    require(read.digest(path) == signature, f"changed input {path}")
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    require(read.digest(path) == signature, f"changed during binding {path}")
    return data


def check_point(data, app):
    require(data["schema"] == read.SCHEMA and data["verified"] is True
            and data["accepted"] is False and data["diagnostic_only"] is True,
            "expected verified diagnostic point")
    v = data["identity"]["versions"]
    require(app == v["runner"].get("commit", app) == APP and v["tree_verified"] is True
            and v["core_revision"] == CORE and v["core_git_tree_sha1"] == TREE,
            "different application or Solver revision")
    h = data["h"]
    require(type(h) is int and data["mV"] == h*read.UNIT_MV, "voltage per period")
    require(set(data["summaries"]) == {k for k, *_ in read.stages(h)}
            and set(data["stages"]) == {k.split("-")[-1] for k, *_, replay in read.stages(h)
                                        if not replay}, "incomplete chain")


def bind(cards, batch, point, app_file):
    source = read.digest(point)
    data = json.loads(point.read_text(encoding="utf-8"))
    app = app_file.read_text(encoding="utf-8").strip()
    check_point(data, app)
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
                and set(t["kernel_witness"]) == CHANNELS, key+" different V843 problem")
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
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("cards", "batch", "point"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--app", type=Path, required=True, help="app.rev")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    data = bind(args.cards, args.batch, args.point, args.app)
    read.write(args.output, diagnose.canonical(data)+"\n")


if __name__ == "__main__":
    main()
