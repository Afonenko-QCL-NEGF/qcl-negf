"""Prepare text-only V843 cutoff inputs and read completed cutoff cases."""
import argparse
import json
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
BASE_YAML = HERE / "v843-cold.yaml"
BASE_CARD = HERE / "v843-mesh-base.toml"
CATALOG = (HERE / "../v843-spectrum/devices.yaml").resolve()


def prepare(output):
    output.mkdir(parents=True, exist_ok=False)
    yaml = BASE_YAML.read_text(encoding="utf-8")
    card = BASE_CARD.read_text(encoding="utf-8")
    catalog_line = "catalog: ../v843-spectrum/devices.yaml"
    if yaml.count(catalog_line) != 1 or not CATALOG.is_file():
        raise ValueError("unexpected or unavailable V843 device catalog")
    yaml = yaml.replace(catalog_line, "catalog: " + json.dumps(str(CATALOG)))
    variants = {
        "k06-qz10": ("0.6", 17, "10", 161),
        "k12-qz10": ("1.2", 33, "10", 161),
        "k06-qz20": ("0.6", 17, "20", 321),
    }
    for name, (kmax, nk, qmax, nq) in variants.items():
        point = yaml
        for key, value in (("momentum_max", f"{kmax} nm^-1"),
                           ("momentum_nodes", str(nk)),
                           ("longitudinal_momentum_max", f"{qmax} nm^-1"),
                           ("longitudinal_momentum_nodes", str(nq))):
            point, count = re.subn(rf"(?m)^(\s+{key}:).*$", rf"\g<1> {value}", point)
            if count != 1:
                raise ValueError(f"expected one {key} in base YAML")
        # The template also sets momentum_nodes; keep it consistent with YAML.
        point_card, count = re.subn(r'(?m)^study = ".*"$',
                                   'study = ' + json.dumps(name + '.yaml'), card)
        if count != 1:
            raise ValueError("expected one study in base card")
        point_card, count = re.subn(r"(?m)^momentum_nodes = \d+$",
                                    f"momentum_nodes = {nk}", point_card)
        if count != 1:
            raise ValueError("expected one momentum node count in base card")
        (output / f"{name}.yaml").write_text(point, encoding="utf-8")
        (output / f"{name}.toml").write_text(point_card, encoding="utf-8")
    print(json.dumps({"directory": str(output.resolve()), "catalog": str(CATALOG),
                      "cases": list(variants)}, indent=2))


def summarize(directory):
    import numpy as np
    from read_q28 import compare_kernels, read_case

    k0 = read_case(directory, "k06")
    k1 = read_case(directory, "k12")
    q0 = read_case(directory, "qz10")
    q1 = read_case(directory, "qz20")
    model = "source_geometry_model_sha256"
    if k0[0]["input"][model] != k1[0]["input"][model] or k0[1]["z_nm"] != k1[1]["z_nm"]:
        raise ValueError("k cutoff comparison requires identical declared physics and current cuts")

    def ring_info(record):
        event = record[0]
        rings = np.asarray(event["metrics"]["projected_fresh"]["per_ring_raw_sheet_cm2"], dtype=float)
        if rings.ndim != 1 or not len(rings) or not np.isfinite(rings).all():
            raise ValueError("invalid per-ring raw sheet density")
        n_tail = max(1, int(np.ceil(len(rings) * 0.2)))
        return {"ring_count": len(rings), "raw_sheet_by_ring_cm2": rings.tolist(),
                "outer_20pct_signed_sheet_cm2": float(rings[-n_tail:].sum()),
                "outer_20pct_absolute_sheet_cm2": float(np.abs(rings[-n_tail:]).sum()),
                "total_signed_sheet_cm2": float(rings.sum())}

    j0 = np.asarray(k0[1]["current_density"], dtype=float)
    j1 = np.asarray(k1[1]["current_density"], dtype=float)
    report = {
        "k": {"comparison": "independent cold inputs; not a shared-state contrast",
              "k06_input_id": k0[0]["active_input_id"], "k12_input_id": k1[0]["active_input_id"],
              "k06": ring_info(k0), "k12": ring_info(k1),
              "z_nm": k0[1]["z_nm"], "k06_profile_A_cm2": j0.tolist(),
              "k12_profile_A_cm2": j1.tolist(),
              "max_profile_difference_A_cm2": float(np.max(np.abs(j1-j0))),
              "seam_differences_A_cm2": (j1-j0)[[0, -1]].tolist()},
        "qz": {"comparison": "same sealed source; changed kernel cutoff",
               "qz20_vs_qz10": compare_kernels(q1, q0)},
        "status": "measurements only; convergence and stationarity not established",
    }
    print(json.dumps(report, indent=2, allow_nan=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("prepare", "summary"))
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    (prepare if args.mode == "prepare" else summarize)(args.directory)


if __name__ == "__main__":
    main()
