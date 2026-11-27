"""Check the bytes of all immutable inputs before building the campaign."""

import hashlib
from pathlib import Path
import tomllib


HERE = Path(__file__).resolve().parent
PROTOCOL = tomllib.loads((HERE / "protocol.toml").read_text())


def main():
    frozen = {
        HERE / "cases.json": PROTOCOL["case_inventory_sha256"],
        HERE / "inputs/h_anchor_Z288.bin": PROTOCOL["h"]["anchor_sha256"],
        HERE / "inputs/q_angles.toml": PROTOCOL["q"]["angle_inventory_sha256"],
        HERE / "inputs/basis.h5": PROTOCOL["q"]["source_basis_sha256"],
        HERE / "inputs/b11.json": PROTOCOL["q"]["source_plan_sha256"],
        HERE.parent / "v843-full-window-first-map/campaign.toml": PROTOCOL["q"]["source_protocol_sha256"],
        HERE.parents[1] / "runner/Manifest.toml": PROTOCOL["runner_manifest_sha256"],
    }
    for path, want in frozen.items():
        with path.open("rb") as stream:
            got = hashlib.file_digest(stream, "sha256").hexdigest()
        if got != want:
            raise ValueError(f"{path}: expected {want}, got {got}")
    print(f"Verified {len(frozen)} frozen inputs")


if __name__ == "__main__":
    main()
