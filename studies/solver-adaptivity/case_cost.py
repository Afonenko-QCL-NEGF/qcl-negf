"""Run one declared linked case per process or summarize its measured cost/error."""
import argparse
import json
from pathlib import Path
import subprocess
import tomllib

HERE = Path(__file__).resolve().parent
APP = HERE.parent.parent
DEFAULT_CARD = HERE / "v843-linked-cold.toml"


def upper_bound(error, uncertainty, tolerance, reference_limit):
    if uncertainty > reference_limit:
        return "uncertain"
    if error + uncertainty <= tolerance:
        return "pass"
    if error - uncertainty > tolerance:
        return "fail"
    return "uncertain"


def physical_gates(error, uncertainty):
    current = upper_bound(
        error["max_current_error_A_cm2"], uncertainty["max_current_error_A_cm2"],
        error["current_tolerance_A_cm2"], error["current_tolerance_A_cm2"] / 2,
    )
    lo = {}
    for regime, field, tolerance_key in (
        ("above_floor", "max_lo_rel_LG_above_floor", "lo_relative_tolerance_above_floor"),
        ("below_floor", "max_lo_abs_LG_below_floor", "lo_absolute_tolerance_below_floor"),
    ):
        tolerance = error[tolerance_key]
        lo[regime] = [
            upper_bound(measured, band, tolerance, tolerance / 2)
            for measured, band in zip(error[field], uncertainty[field], strict=True)
        ]
    return {"current": current, "lo_lesser_greater": lo}


def run_case(args):
    card = tomllib.loads(args.card.read_text(encoding="utf-8"))
    cases = [case for case in card["cases"] if case["id"] == args.case]
    if len(cases) != 1:
        raise ValueError("case must occur exactly once in the card")
    case = cases[0]
    if "resume" in case or "requires" in case:
        raise ValueError("dependent cases are not supported by this runner")
    common = card.get("common", {})
    options = {**common, **case.get("options", {})}
    result = args.output / f"{args.case}.json"
    action = args.output / f"{args.case}.lo.h5"
    checkpoint = args.output / f"{args.case}.h5"
    if any(p.exists() for p in (result, action, checkpoint)):
        raise FileExistsError("case output already exists")
    command = [args.julia, "--startup-file=no", str(APP / "runner/bin/qcl-negf"),
               "run-linked", str(args.input.resolve()), str(result.resolve())]
    for key, value in options.items():
        if not isinstance(value, (str, int, float)) or isinstance(value, bool):
            raise ValueError(f"non-scalar option: {key}")
        command.extend((f"--{key}", str(value)))
    command.extend(("--action", str(action.resolve())))
    if case.get("checkpoint", False):
        command.extend(("--checkpoint", str(checkpoint.resolve())))
    if args.dry_run:
        print(json.dumps(command))
        return 0
    if not args.input.is_dir():
        raise FileNotFoundError("freeze the shared input directory first")
    args.output.mkdir(parents=True, exist_ok=True)
    return subprocess.run(command, cwd=APP, check=False).returncode


def summary(args):
    # Import the independent reader only when reading results, not on dry-run.
    from read_q28 import compare, read_case

    names = list(dict.fromkeys([args.reference, args.reference_check, *args.case]))
    records = {name: read_case(args.output, name) for name in names}
    reference = records[args.reference]
    uncertainty = compare(records[args.reference_check], reference)
    report = {"reference": args.reference, "reference_check": args.reference_check,
              "reference_difference": uncertainty,
              "rss_scope": "whole fresh Julia process including input loading and compilation",
              "elapsed_scope": "run-linked event; includes input loading, excludes Julia startup",
              "dyson_scope": "actual node solves, including rejected probes, excluding pole search and setup",
              "cases": {}}
    for name in args.case:
        event = records[name][0]
        if event.get("exit_code") != 0:
            raise ValueError(f"case did not complete: {name}")
        error = compare(records[name], reference)
        report["cases"][name] = {
            "input_id": event["input"]["id"],
            "elapsed_seconds": event["elapsed_seconds"],
            "peak_rss_bytes": event["peak_rss_bytes"],
            "error_against_reference": error,
            "tolerance_status": physical_gates(error, uncertainty),
            "energy_adaptation": (event.get("linked_step") or {}).get("energy_adaptation"),
            "dyson_node_solves": event["dyson_node_solves"],
        }
    print(json.dumps(report, indent=2, allow_nan=False))
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    run = modes.add_parser("run")
    run.add_argument("case")
    run.add_argument("input", type=Path, help="shared linked-freeze directory")
    run.add_argument("output", type=Path)
    run.add_argument("--card", type=Path, default=DEFAULT_CARD)
    run.add_argument("--julia", default="julia")
    run.add_argument("--dry-run", action="store_true")
    report = modes.add_parser("summary")
    report.add_argument("output", type=Path)
    report.add_argument("--reference", default="reference")
    report.add_argument("--reference-check", default="reference_check")
    report.add_argument("--case", action="append", required=True)
    args = parser.parse_args()
    return run_case(args) if args.mode == "run" else summary(args)


if __name__ == "__main__":
    raise SystemExit(main())
