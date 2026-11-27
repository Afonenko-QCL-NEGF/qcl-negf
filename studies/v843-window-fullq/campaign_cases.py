"""Generate the frozen V843 case inventory from the study protocol."""

import argparse
import itertools
import json
from pathlib import Path
import tomllib


HERE = Path(__file__).resolve().parent
STUDY = "studies/v843-window-fullq"
PROTOCOL = tomllib.loads((HERE / "protocol.toml").read_text())


def study_source(relative_path):
    return f"{{source:{STUDY}/{relative_path}}}"


def build_cases():
    h, q = (PROTOCOL[family] for family in ("h", "q"))
    cases = []
    for periods, rank, nodes in itertools.product(h["periods"], h["ranks"],
                                                  h["spatial_nodes_per_period"]):
        main = periods in h["main_periods"] and nodes == 288
        cases.append({
            "id": f"H_B{periods}_R{rank}_Z{nodes}", "family": "H",
            "args": [str(periods), str(rank), str(nodes), "{output}"],
            "parents": [], "priority": 100 if main else 40,
            "cpus": 6, "memory_mib": 4096 if periods == 19 and nodes == 384 else 3072,
        })

    frozen_inputs = [study_source("inputs/b11.json"), study_source("inputs/basis.h5")]
    cases.append({
        "id": "Q_REF", "family": "Q", "args": ["--references", *frozen_inputs, "{outdir}"],
        "parents": [], "result": "measurement.toml", "extras": ["references.h5"],
        "priority": 90, "cpus": 8, "memory_mib": 3072,
    })
    for nodes, divisor in itertools.product(q["angular_nodes"],
                                            (0, *q["sector_half_width_pi_divisors"])):
        id_ = f"Q_U{nodes}" if divisor == 0 else f"Q_S{divisor}_N{nodes}"
        main = nodes in q["required_angular_nodes"] and divisor in (0, 32)
        rule = "uniform" if divisor == 0 else "sector_midpoint"
        case_toml = (
            'schema = "v843-fullq-case/1"\n'
            f'id = "{id_}"\n'
            f'rule = "{rule}"\n'
            f'nodes = {nodes}\n'
            f'sector_half_width_pi_divisor = {divisor}\n'
        )
        args = [study_source(f"q_cases/{id_}.toml"), *frozen_inputs, "{outdir}"]
        if not main:
            args.append("{parent:Q_REF:references.h5}")
        cases.append({
            "id": id_, "family": "Q", "args": args, "parents": [] if main else ["Q_REF"],
            "result": "measurement.toml", "extras": ["measurement.h5"],
            "priority": 100 if main else 50, "cpus": 8, "memory_mib": 3072,
        })
        yield id_, case_toml
    yield None, {"cases": cases}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--check", action="store_true", help="compare the existing files")
    settings = cli.parse_args()
    for id_, data in build_cases():
        if id_ is None:
            path, data = HERE / "cases.json", json.dumps(data, indent=2) + "\n"
        else:
            path = HERE / "q_cases" / f"{id_}.toml"
        if settings.check:
            if path.read_text(encoding="utf-8") != data:
                raise SystemExit(f"Frozen inventory mismatch at {path}")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(data, encoding="utf-8")


if __name__ == "__main__":
    main()
