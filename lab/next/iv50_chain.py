"""Полное чтение продолжения из iv50_chain.jl, включая повтор и остановку."""

from __future__ import annotations

import argparse
import hashlib
import json
import tomllib
from pathlib import Path


def require(condition, label):
    if not condition:
        raise ValueError(f"iv50 chain {label}")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return tomllib.loads(path.read_text(encoding="utf-8"))


def roles(index):
    n = index["free_steps"]
    require(type(n) is int and 1 <= n <= 5, "free count")
    complete = index["process"] == "completed"
    require(complete or index["process"] == "stopped", "process")
    require((n == 5 and index["first_failure"] == "pending") if complete
            else index["first_failure"] != "pending", "termination")
    require(index["diagnostic_only"] is True and index["physical_validation"] == "pending"
            and index["replayed"] is True, "scope")
    names = ["late", "free", "replay"] + [f"free{j}" for j in range(2, n+1)]
    require(index["stage"] == names[-1], "last stage")
    require(set(index["summaries"]) == set(names) and set(index["mass_sha256"]) == set(names[1:]),
            "summaries")
    require(index["mass_sha256"]["free"] == index["mass_sha256"]["replay"], "replayed mass")
    return names


def verify(base, origin_path, dest):
    """Использовать проверенный отчёт исходного нуля и перечитать новые массивы."""
    from qcl_negf_results.equilibrium_bdd_causal import verify_causal_step
    from qcl_negf_results.equilibrium_bdd_causal_chain import audit_causal_chain
    from qcl_negf_results.equilibrium_bdd_causal_mass import verify_mass_step
    from qcl_negf_results.equilibrium_bdd_causal_zero import _failure

    zero, card = base / "zero", base / "field.toml"
    origin = json.loads(origin_path.read_text(encoding="utf-8"))
    index_path = dest / "index.toml"
    signature = digest(index_path)
    index, plan = read(index_path), read(zero / "check.toml")
    names = roles(index)
    require(index["input_sha256"] == digest(card) == origin["input_sha256"]
            and index["source_sha256"] == digest(zero / "summary.toml") == origin["summary_sha256"]
            and index["plan_sha256"] == digest(zero / "check.toml") == origin["plan_sha256"]
            and index["fine_sha256"] == digest(zero / "fine/summary.toml") == origin["summaries"]["fine"]
            and origin["replayed"] and origin["failure_agrees"]
            and origin["first_failure"] == origin["independent_first_failure"] == "direct_number",
            "source")
    reports, steps, masses = {}, [], {}
    prior = zero / "fine"
    for role in names:
        folder = dest / role
        restart = dest / "late" if role == "replay" else prior
        sha = index["summaries"][role]
        require(sha == digest(folder / "summary.toml"), role)
        report = verify_causal_step(card, zero / "seed", folder, restart=restart)
        require(sha == report["summary_sha256"] and report["diagnostic_only"]
                and report["radial"] == origin["stages"]["fine"]["radial"], role)
        reports[role] = report
        if role != "late":
            mass = index["mass_sha256"][role]
            masses[role] = verify_mass_step(folder, plan, step_sha256=sha, mass_sha256=mass)
            failure = _failure(report["result"]["metrics"], report["transfer"])
            if role == "replay":
                require(report["result"] == reports["free"]["result"]
                        and report["transfer"] == reports["free"]["transfer"], "replay")
                continue
            steps.append((folder, report, mass))
            require(failure == (index["first_failure"] if len(steps) == index["free_steps"]
                                else "pending"), role+" first failure")
        prior = folder
        print(role, report["result"]["metrics"], flush=True)
    chain = None
    if len(steps) == 5:
        chain = audit_causal_chain(zero, origin, (dest / "late", reports["late"]), dest / "replay", steps)
    require(digest(index_path) == signature, "index changed")
    return dict(diagnostic_only=True, physical_validation="pending", index_sha256=signature,
                first_failure=index["first_failure"], free_steps=len(steps), mass=masses,
                steps=reports, chain=chain)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("origin", type=Path)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    result = verify(args.base, args.origin, args.directory)
    data = json.dumps(result, allow_nan=False, ensure_ascii=False)
    with (args.directory / "verified.json").open("x", encoding="utf-8") as out:
        out.write(data)


if __name__ == "__main__":
    main()
