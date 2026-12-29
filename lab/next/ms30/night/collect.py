"""FINAL. Разобрать все доступные возвраты, в том числе после неудачи соседа."""

import json
import math
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from graph import TOOLS, require, sha, shell, write
from hook import verified, verify_receipt


def read_card(out, args, tags):
    v = json.loads((out / "read.json").read_text())
    plan = tomllib.loads((out / "plan.toml").read_text())
    summary = tomllib.loads((out / "point/summary.toml").read_text())
    require(v["summary_sha256"] == sha(out / "point/summary.toml"), "analysis SHA")
    require(
        v["versions"] == summary["versions"] == plan["versions"]
        and v["versions"]["core_revision"] == tags["core"]
        and v["versions"]["core_git_tree_sha1"] == tags["tree"]
        and v["versions"]["tree_verified"],
        "Pkg",
    )
    require(
        v["input_sha256"]
        == summary["input_sha256"]
        == plan["input_sha256"]
        == args["sha256"]
        and v["base_sha256"]
        == summary["base_sha256"]
        == plan["base_sha256"]
        == args["base_sha256"],
        "case SHA",
    )
    require(
        v["model"] == plan["model"]
        and v["model"]["id"] == args["model"]
        and v["diagnostic_only"] is True
        and v["physical_validation"] == "pending"
        and v["grid"]["nk"] == args["rings"]
        and v["grid"]["ne"] == args["energy_nodes"]
        and v["grid"]["nz"] == 11
        and v["shift"] == args["shift"]
        and abs(v["bias_mV"] - args["voltage_mV"]) <= 1.0e-10,
        "case",
    )
    require(
        summary["execution_route"] == plan["execution_route"]
        and summary["discretization"] == plan["discretization"]
        and summary["method_usage"]["free_steps"]
        == v["history"]["matrix_steps_checked"]
        == 2
        and plan["execution_route"]["steps"] == 0,
        "steps",
    )
    (first,) = v["history"]["earlier_free"]
    a, b = first["metrics"]["current_mean"], v["mean_current_A_cm2"]
    require(math.isfinite(a) and math.isfinite(b), "current")
    return {
        "model": args["model"],
        "point": args["point"],
        "rings": args["rings"],
        "axis": args["axis"],
        "control": args["control"],
        "secondary_control": args.get("secondary_control"),
        "J1_A_cm2": a,
        "J2_A_cm2": b,
        "violations": v["diagnostic_failures"],
        "first_violations": first["diagnostic_failures"],
        "unverified": v["unverified"],
        "matrix_steps_checked": 2,
        "analysis_sha256": sha(out / "read.json"),
        "discretization": summary["discretization"],
    }


def stage_scan(out, key):
    # В scans/ допускаем только целые пары. Черновики не попадут под rglob.
    stage = Path("drafts") / key
    stage.mkdir(parents=True)
    for name in ("scan.toml", "scan.json"):
        shutil.copyfile(out / name, stage / name)
        require(sha(stage / name) == sha(out / name), "scan copy")
    digest = sha(stage / "scan.toml")
    require(
        json.loads((stage / "scan.json").read_text())["sha256"] == digest, "scan SHA"
    )
    stage.rename(Path("scans") / key)
    return digest


def inspect(root, key, job, index, tags):
    folder = root / key
    if (folder / "skipped.json").is_file():
        raise ValueError(json.loads((folder / "skipped.json").read_text())["reason"])
    post = json.loads((folder / "post.json").read_text())
    out = folder / "result"
    if post["code"] != 0 or "failure" in post:
        failure = {
            "state": "incomplete",
            "code": post["code"],
            "reason": post.get("failure", "post"),
        }
        try:
            status = json.loads((out / "status.json").read_text())
            if isinstance(status, dict) and isinstance(status.get("reason"), str):
                failure["worker_reason"] = status["reason"]
        except (OSError, ValueError):
            pass
        if (folder / "job.err").is_file():
            failure["stderr"] = key + "/job.err"
        return failure
    require(post["receipt"] == sha(out / "receipt"), "post")
    control = json.loads((folder / "control.json").read_text())
    require(
        control["tags"] == tags
        and control["index"] == index
        and control["row"] == job
        and control["key"] == key
        and Path(control["root"]) == root,
        "changed case",
    )
    status = verified(folder, control)
    require(status == post["status"], "changed status")
    verify_receipt(out)
    result = {
        "state": "verified",
        "cpu_requested": job["cpu"],
        "cpu_seconds": status["cpu_seconds"],
        "mean_cpus": status["mean_cpus"],
        "rss_kib": status["rss_kib"],
        "receipt": post["receipt"],
    }
    if job["kind"] == "card":
        result.update(read_card(out, job["args"], tags))
    elif job["kind"] == "spectrum":
        result["scan_sha256"] = stage_scan(out, key)
    elif job["kind"] == "angular":
        shutil.copyfile(out / "angular.json", Path("result/angular.json"))
    return result


def compare(rows):
    for row in rows.values():
        for prefix in ("", "secondary_"):
            control = rows.get(row.get(prefix + "control"))
            if control and control["state"] == "verified":
                for field in ("J1_A_cm2", "J2_A_cm2"):
                    row[prefix + "delta_" + field] = row[field] - control[field]


def review_scans(data, rows):
    jobs = {k: j for k, j in data["jobs"].items() if j["kind"] == "spectrum"}
    expected = {
        tuple(j["args"]): rows[k]["scan_sha256"]
        for k, j in jobs.items()
        if rows[k]["state"] == "verified"
    }
    try:
        spectrum = json.loads(
            shell(
                sys.executable,
                "-IB",
                TOOLS.parent / "spectrum/collect.py",
                data["tags"]["app"],
                "scans",
                timeout=600,
            )
        )
        checked = {tuple(r["case"]): r["sha256"] for r in spectrum["cases"]}
        require(
            len(checked) == len(spectrum["cases"]) == spectrum["received"]
            and spectrum["expected"] == len(jobs)
            and {tuple(job["args"]) for job in jobs.values()} - checked.keys()
            == {tuple(case) for case in spectrum["missing"]}
            and all(k in expected and expected[k] == v for k, v in checked.items())
            and spectrum["complete"]
            == (len(checked) == spectrum["expected"] and not spectrum["invalid"]),
            "unexpected spectrum cases",
        )
    except (
        ValueError,
        KeyError,
        TypeError,
        OSError,
        subprocess.SubprocessError,
    ) as exc:
        checked = {}
        spectrum = {"complete": False, "received": 0, "reason": repr(exc)}
    for key, job in jobs.items():
        case = tuple(job["args"])
        if case in expected and case not in checked:
            rows[key].update(state="incomplete", reason="spectrum recheck failed")
    return spectrum


def main():
    control = json.loads(Path("control.json").read_text())
    root = Path(control["root"])
    require(control["index"] == sha(root / "night.json"), "night manifest")
    data = json.loads((root / "night.json").read_text())
    require(data["tags"] == control["tags"], "wrong batch")
    Path("scans").mkdir()
    progress = Path("result/progress")
    progress.mkdir()
    rows = {}
    for key, job in data["jobs"].items():
        try:
            rows[key] = inspect(root, key, job, control["index"], data["tags"])
        except (
            ValueError,
            KeyError,
            TypeError,
            OSError,
            IndexError,
            OverflowError,
        ) as exc:
            rows[key] = {"state": "incomplete", "reason": repr(exc)}
        write(progress / f"{key}.json", {"provisional": True, **rows[key]})
    compare(rows)
    spectrum = review_scans(data, rows)
    complete = sum(r["state"] == "verified" for r in rows.values())
    write(
        Path("result/review.json"),
        {
            "diagnostic_only": True,
            "physical_validation": "pending",
            "tags": data["tags"],
            "strict": [],
            "verified": complete,
            "incomplete": len(rows) - complete,
            "rows": rows,
        },
    )
    write(Path("result/spectrum.json"), spectrum)


if __name__ == "__main__":
    main()
