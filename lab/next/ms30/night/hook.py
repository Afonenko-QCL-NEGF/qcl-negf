"""DAGMan исполняет эти проверки на узле подачи до и после узла DAG."""

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from graph import MIB, inventory, manifest, require, sha, snapshot, write


def verify_receipt(root):
    files = [
        p for p in inventory(root) if p not in (root / "outcome", root / "receipt")
    ]
    require(manifest(root, files) == (root / "receipt").read_text(), "damaged return")


def verified(folder, control):
    root = folder / "result"
    require((root / "outcome").read_text().strip() == "0", "nonzero wrapper")
    status = json.loads((root / "status.json").read_text())
    require(
        status["success"] is True and status["control"] == sha(folder / "control.json"),
        "outcome",
    )
    require(
        status["start"] < control["cutoff"] and status["end"] < control["deadline"],
        "time",
    )
    signed = (root / "receipt").read_text().splitlines()
    require(f"{sha(root / 'status.json')}  status.json" in signed, "unsigned status")
    return status


def main():
    key = sys.argv[1]
    root = Path(__file__).resolve().parents[5]
    folder = root / key
    control = json.loads((folder / "control.json").read_text())
    require(key == control["key"] and root == Path(control["root"]), "wrong DAG node")
    if len(sys.argv) == 2:
        try:
            require(sha(root / "night.json") == control["index"], "changed DAG")
            if "zero_parent" in control and key != "report":
                parent = control["zero_parent"]
                original = Path(parent["root"])
                require(
                    sha(original / "night.json") == parent["index"]
                    and sha(original / "night.sha256") == parent["manifest"]
                    and (original / "night.submitted").read_text().strip()
                    == parent["submitted"]
                    and sha(original / "pack/sources.sha256") == parent["source"]
                    and control["deadline"] < parent["end"],
                    "changed zero parent",
                )
            expected = {
                p: d
                for d, p in (
                    line.split("  ", 1)
                    for line in (root / "night.sha256").read_text().splitlines()
                )
            }
            for p in (
                folder / "job.submit",
                folder / "control.json",
                folder / "launch.sha256",
                root / "site.json",
                root / "pack/sources.sha256",
            ):
                require(sha(p) == expected[str(p.relative_to(root))], "changed input")
            require(
                not (folder / "result").exists() and not (folder / "job.log").exists(),
                "repeat",
            )
            require(time.time() + 30 < control["cutoff"], "closed start window")
            require(
                shutil.disk_usage(root).free > (control["row"]["result"] + 4096) * MIB,
                "return space",
            )
            (folder / "started").touch(exist_ok=False)
        except Exception as exc:
            write(folder / "skipped.json", {"reason": repr(exc), "epoch": time.time()})
            raise
    else:
        state = {"code": int(sys.argv[2]), "epoch": time.time()}
        try:
            try:
                state["pool"] = snapshot()
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                state["snapshot_error"] = repr(exc)
            require(state["code"] == 0, "job failed")
            state["status"] = verified(folder, control)
            if key == "report":
                verify_receipt(folder / "result")
            state["receipt"] = sha(folder / "result/receipt")
        except Exception as exc:
            state["failure"] = repr(exc)
            raise
        finally:
            write(folder / "post.json", state)


if __name__ == "__main__":
    main()
