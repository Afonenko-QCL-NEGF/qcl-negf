"""Извлечь вход третьего кольца QD011 из проверенного архива V843 #5055.0."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import tempfile

import h5py
import numpy as np


ARCHIVE_ROOT = Path("/srv/qcl-hot/qcl")
PLAN_SHA = "cda5baba4126708e35c1655799929a3682ff6c478b14d4926e836bcda0cd2594"
SEED_SHA = "0fffa24556771479a43fd225c563c17cc1c5af62fcb16c3c595cabe212e69aa3"
ANCHOR_SHA = "a7fb3e8c7f1a0e7a3028dc77476b66d9435072f699c990bc4dadf05053e0cf0d"
RANK = 28
SEED_SHAPE = (5, 5, 953, 2, RANK**2)
RING = 3
CHANNELS = ("LO", "acoustic", "impurity", "IFR", "alloy")


def digest_file(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def require_sha(label: str, actual: str, expected: str) -> None:
    if actual != expected:
        raise ValueError(f"{label}: SHA-256 {actual}, ожидался {expected}")


def archive_path(authored: Path, root: Path) -> Path:
    relative = authored.relative_to(ARCHIVE_ROOT)
    if ".." in relative.parts:
        raise ValueError(f"Недопустимый архивный путь {authored}")
    return root / relative


def extract(
    plan_path: Path,
    root: Path,
    output: Path,
    *,
    plan_sha: str = PLAN_SHA,
    seed_sha: str = SEED_SHA,
    anchor_sha: str = ANCHOR_SHA,
) -> dict:
    if output.exists():
        raise FileExistsError(output)

    plan_bytes = plan_path.read_bytes()
    require_sha("Исходный план #5055.0", hashlib.sha256(plan_bytes).hexdigest(), plan_sha)
    plan = json.loads(plan_bytes)
    require_sha("Packed SHA-256 в исходном плане", plan["seed_packed_sha256"], seed_sha)
    energy_path = Path(plan["geom"]) / "energy.bin"
    seed_path = Path(plan["seed"])
    anchor_path = Path(plan["anchor"])

    expected_files = {Path(item["path"]): item["sha256"] for item in plan["hash"]}
    if len(expected_files) != len(plan["hash"]):
        raise ValueError("Исходный план содержит повторные пути в списке hash")
    for path in (energy_path, seed_path, anchor_path):
        if path not in expected_files:
            raise ValueError(f"Исходный план не закрепляет файл {path}")
    require_sha("Anchor SHA-256 в исходном плане", expected_files[anchor_path], anchor_sha)
    for path, digest in expected_files.items():
        require_sha(str(path), digest_file(archive_path(path, root)), digest)

    energy_bytes = archive_path(energy_path, root).read_bytes()
    require_sha("Прочитанная ось E", hashlib.sha256(energy_bytes).hexdigest(),
                expected_files[energy_path])
    energy = np.frombuffer(energy_bytes, dtype="<f8")
    if energy.shape != (SEED_SHAPE[2],) or not np.isfinite(energy).all() or not (np.diff(energy) > 0).all():
        raise ValueError("Некорректная историческая ось E953")

    anchor_bytes = archive_path(anchor_path, root).read_bytes()
    require_sha("Прочитанный anchor", hashlib.sha256(anchor_bytes).hexdigest(), anchor_sha)
    # Julia хранит anchor в порядке (row, column, k, channel) по столбцам.
    anchor = np.frombuffer(anchor_bytes, dtype="<c16").reshape(5, 5, RANK, RANK)[:, RING - 1]
    if not np.isfinite(anchor).all():
        raise ValueError("Anchor третьего кольца содержит нечисловые значения")

    receipt = {
        "schema": "qcl-qd011-x395-ring/v1",
        "idea_id": "QD011",
        "historical_job": "5055.0",
        "historical_plan_sha256": plan_sha,
        "seed_file_sha256": expected_files[seed_path],
        "seed_packed_sha256": seed_sha,
        "anchor_sha256": anchor_sha,
        "anchor_ring_sha256": hashlib.sha256(anchor.tobytes(order="C")).hexdigest(),
        "energy_sha256": expected_files[energy_path],
        "plan_hash_entries_verified": len(expected_files),
        "packed_ring_index_1based": RING,
        "packed_axes": ["channel", "energy", "LG", "packed"],
        "anchor_axes": ["channel", "column", "row"],
        "energy_units": "dimensionless",
        "channel_order": CHANNELS,
    }
    # Публикуем HDF5 вместе с квитанцией одной атомарной операцией.
    with tempfile.NamedTemporaryFile(dir=output.parent, suffix=".h5", delete=False) as pending:
        temporary = Path(pending.name)
    try:
        with h5py.File(archive_path(seed_path, root), "r") as source, h5py.File(temporary, "w") as target:
            next_state = source["next"]
            if next_state.shape != SEED_SHAPE or next_state.dtype.kind != "f" or next_state.dtype.itemsize != 8:
                raise ValueError(f"Неверный формат /next: {next_state.shape}, {next_state.dtype}")
            seed_energy = source["energy"]
            if (seed_energy.shape != energy.shape or seed_energy.dtype.kind != "f"
                    or seed_energy.dtype.itemsize != 8
                    or np.asarray(seed_energy, dtype="<f8").tobytes() != energy_bytes):
                raise ValueError("Ось /energy в seed отличается от geom/energy.bin")
            packed = target.create_dataset("packed", shape=(5, *SEED_SHAPE[2:]), dtype="<f8")
            packed_digest = hashlib.sha256()
            ring_digest = hashlib.sha256()
            for channel in range(SEED_SHAPE[0]):
                for ring in range(SEED_SHAPE[1]):
                    slab = np.ascontiguousarray(next_state[channel, ring], dtype="<f8")
                    slab_bytes = memoryview(slab).cast("B")
                    packed_digest.update(slab_bytes)
                    if ring == RING - 1:
                        if not np.isfinite(slab).all():
                            raise ValueError(f"Не конечные значения в канале {CHANNELS[channel]}")
                        packed[channel] = slab
                        ring_digest.update(slab_bytes)
            require_sha("Полный packed /next", packed_digest.hexdigest(), seed_sha)
            receipt["packed_ring_sha256"] = ring_digest.hexdigest()
            target["anchor/real"] = anchor.real
            target["anchor/imag"] = anchor.imag
            target["energy"] = energy
            target["receipt"] = json.dumps(receipt, ensure_ascii=False, sort_keys=True)
            for key, value in receipt.items():
                if key.endswith("_sha256") or key in ("schema", "packed_ring_index_1based"):
                    target.attrs[key] = value

        with temporary.open("rb") as stream:
            os.fsync(stream.fileno())
        os.link(temporary, output)
    finally:
        temporary.unlink()
    return receipt


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True, help="Оригинальный plan.json опыта #5055.0")
    parser.add_argument("--archive-root", type=Path, default=ARCHIVE_ROOT,
                        help="Корень архива, соответствующий /srv/qcl-hot/qcl в исходном плане")
    parser.add_argument("output", type=Path, help="Путь для нового файла HDF5")
    args = parser.parse_args()
    try:
        receipt = extract(args.plan, args.archive_root, args.output)
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.exit(2, f"{error}\n")
    print(json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
