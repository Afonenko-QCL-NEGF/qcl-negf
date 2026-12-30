"""Прочесть один сохранённый нуль после отказа Analysis, без вызова Solver."""

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from collect import read_card
from graph import require, sha, write
from hook import verify_receipt


def reread(root, key, index, destination, reader):
    """Исходный каталог и исходная оценка FINAL остаются неизменными."""
    from qcl_negf_results import modular

    require(re.fullmatch(r"z-[a-z0-9-]+", key), "zero key")
    require(re.fullmatch(r"[a-f0-9]{40}", reader), "reader revision")
    require(sha(root / "night.json") == index, "original graph")
    graph = json.loads((root / "night.json").read_text())
    job, tags = graph["jobs"][key], graph["tags"]
    folder = root / key
    out = folder / "result"
    control = json.loads((folder / "control.json").read_text())
    require(
        control["key"] == key
        and control["index"] == index
        and control["tags"] == tags
        and control["row"] == job
        and job["kind"] == "zero"
        and control["zero_parent"] == graph["zero_parent"]
        and Path(control["root"]) == root
        and sha(root / "pack/sources.sha256") == tags["source"],
        "wrong source",
    )
    require(
        not destination.resolve().is_relative_to(root.resolve()),
        "separate output directory required",
    )
    verify_receipt(out)
    status = json.loads((out / "status.json").read_text())
    require(
        status["control"] == sha(folder / "control.json")
        and status["success"] is False
        and "verify-card" in status["reason"]
        and (out / "outcome").read_text().strip() == "1"
        and "ValueError: invalid equilibrium modular free correction"
        in (folder / "job.err").read_text(),
        "unexpected original failure",
    )
    args = job["args"]
    card = root / "pack/zeros" / args["card"]
    require(sha(card) == args["sha256"], "card")
    result = modular.verify_modular(card, out / "point")
    require(result["history"]["matrix_steps_checked"] == 5, "incomplete reading")
    destination.mkdir()
    reading = destination / "read.json"
    write(reading, result)
    row = read_card(out, args, tags, zero=True, reading=reading)
    row.update(
        state="verified",
        key=key,
        original_graph=index,
        original_receipt=sha(out / "receipt"),
        original_failure=status["reason"],
        tags=tags,
        reader=reader,
        strict=[],
    )
    write(destination / "review.json", row)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("key")
    parser.add_argument("index")
    parser.add_argument("destination", type=Path)
    parser.add_argument("reader")
    args = parser.parse_args()
    src = HERE.parents[3] / "analysis/src"
    sys.path.insert(0, str(src))
    from qcl_negf_results import modular

    require(Path(modular.__file__).resolve().is_relative_to(src), "analysis source")
    reread(args.root, args.key, args.index, args.destination, args.reader)


if __name__ == "__main__":
    main()
