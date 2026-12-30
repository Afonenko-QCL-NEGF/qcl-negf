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


def read_card(out, args, tags, *, zero=False, reading=None):
    reading = out / "read.json" if reading is None else reading
    v = json.loads(reading.read_text())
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
        == (5 if zero else 2)
        and plan["execution_route"]["steps"] == (224 if zero else 0),
        "steps",
    )
    if zero:
        return zero_result(v, summary, args, sha(reading))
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
        "analysis_sha256": sha(reading),
        "discretization": summary["discretization"],
    }


def zero_result(v, summary, args, digest):
    """После тепловой подготовки μ неизменно во всех пяти свободных шагах."""
    history, route = v["history"], summary["execution_route"]
    grid, d = v["grid"], summary["discretization"]
    prepared = history["prepared"]
    require(
        args["point"] == args["shift"] == v["shift"] == summary["shift"] == 0
        and args["steps"] == route["steps"] == 224
        and args["free"] == route["free"] == history["free"] == d["free_steps"] == 5
        and history["status"] == "checked"
        and history["prepare"] == route["prepare"] == "thermal"
        and 0 < prepared <= 224
        and prepared == summary["method_usage"]["preparation_steps"]
        and summary["model"] == v["model"]
        and grid["nz"] == d["coordinates"] == sum(d["cells"])
        and grid["nk"] == d["rings"]
        and grid["ne"] == d["energy_centres"],
        "zero route or grid",
    )
    e0 = grid["E0_eV"]
    mu = summary["mu"] * e0 * 1000
    step = grid["step_E0"] * e0 * 1000
    require(
        v["mu_E0"] == summary["mu"]
        and 0 < e0 == summary["axes"]["energy_scale_eV"]
        and math.isfinite(mu)
        and 0 < step < math.inf,
        "zero chemical potential or energy scale",
    )
    points = [*history["earlier_free"], v]
    checks = summary["checks"]
    require(
        len(points) == len(checks) == 5
        and v["metrics"]["current_mean"] == v["mean_current_A_cm2"],
        "zero steps",
    )
    steps = []
    tail = 0
    for i, (point, check) in enumerate(zip(points, checks, strict=True), 1):
        require(
            check["step"] == prepared + i
            and (i == 5 or point["step"] == check["step"])
            and check["mode"] == "free"
            and check["mu"] == summary["mu"]
            and len(check["current"]) == grid["nz"] + 1
            and all(map(math.isfinite, check["current"]))
            and check.get("metrics", {}).get("maximum_current")
            == max(map(abs, check["current"])),
            "zero free step",
        )
        metrics = point["metrics"]
        number, current = metrics["I"], metrics["current_mean"]
        require(
            math.isfinite(number)
            and math.isfinite(current)
            and all(0 <= metrics[key] < math.inf for key in ("rP", "kms", "dU")),
            "zero observables",
        )
        # Analysis сверяет вектор токов каждой грани с матрицами. Для
        # нуля сохраняем также максимум, который средний ток может скрыть.
        bad, solver = point["diagnostic_failures"], check["failures"]
        # Хвост Solver учитывает также критерии, для которых в Analysis
        # нет независимого измерения. Не смешиваем его с приёмкой.
        tail = 0 if solver else tail + 1
        require(check["tail"] == tail, "zero solver tail")
        steps.append(
            {
                "free": i,
                "step": check["step"],
                "number_ratio": number,
                "rP": metrics["rP"],
                "kms": metrics["kms"],
                "dU": metrics["dU"],
                "dU_meV": metrics["dU"] * e0 * 1000,
                "J_mean_A_cm2": current,
                "max_abs_J_A_cm2": max(map(abs, check["current"])),
                "first_failure": bad[0] if bad else None,
                "violations": bad,
                "solver_first_failure": solver[0] if solver else None,
                "solver_violations": solver,
                "tail": tail,
            }
        )
    require(history["tail"] == tail, "zero history tail")

    def bounds(name):
        values = [step[name] for step in steps]
        return [min(values), max(values)]

    def first(name):
        return next(([s["free"], s[name]] for s in steps if s[name]), None)

    return {
        "model": args["model"],
        "point": 0,
        "rings": grid["nk"],
        "axis": args["axis"],
        "control": args["control"],
        "secondary_control": args.get("secondary_control"),
        "mu_meV": mu,
        "energy_step_meV": step,
        "prepared": prepared,
        "matrix_steps_checked": 5,
        "free_steps": steps,
        "tail": tail,
        "first_failure": first("first_failure"),
        "solver_first_failure": first("solver_first_failure"),
        "number_ratio_range": bounds("number_ratio"),
        "J_mean_range_A_cm2": bounds("J_mean_A_cm2"),
        "max_abs_J_range_A_cm2": bounds("max_abs_J_A_cm2"),
        "unverified": v["unverified"],
        "unverified_metrics": v["unverified_metrics"],
        "physical_validation": "pending",
        "grid": grid,
        "discretization": d,
        "analysis_sha256": digest,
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
    if job["kind"] in ("card", "zero"):
        zero = job["kind"] == "zero"
        require(not zero or key.startswith("z-"), "zero key")
        result.update(read_card(out, job["args"], tags, zero=zero))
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
                if "mu_meV" in row:
                    if "mu_meV" in control:
                        row[prefix + "delta_mu_meV"] = row["mu_meV"] - control["mu_meV"]
                    continue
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
    zero = bool(data["jobs"]) and all(
        j["kind"] == "zero" for j in data["jobs"].values()
    )
    if zero:
        require(data.get("zero_parent") == control.get("zero_parent"), "zero parent")
    if not zero:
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
    if not zero:
        spectrum = review_scans(data, rows)
    complete = sum(r["state"] == "verified" for r in rows.values())
    write(
        Path("result/review.json"),
        {
            "diagnostic_only": True,
            "physical_validation": "pending",
            "tags": data["tags"],
            **(
                {"zero_parent": data["zero_parent"]}
                if zero and "zero_parent" in data
                else {}
            ),
            "strict": [],
            "verified": complete,
            "incomplete": len(rows) - complete,
            "rows": rows,
        },
    )
    if not zero:
        write(Path("result/spectrum.json"), spectrum)


if __name__ == "__main__":
    main()
