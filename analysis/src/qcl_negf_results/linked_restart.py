"""Independent inspection of Runner's linked restart arrays."""

import hashlib
from pathlib import Path
import tomllib

import h5py
import numpy as np


def _checked_digest(dataset, *, block_bytes: int) -> str:
    if dataset.dtype.kind != "f" or dataset.dtype.itemsize != 8:
        raise ValueError(f"expected a float64 restart dataset at {dataset.name}")
    digest = hashlib.sha256()

    def update(values):
        block = np.asarray(values, dtype="<f8", order="C")
        if not np.isfinite(block).all():
            raise ValueError(f"nonfinite restart data at {dataset.name}")
        digest.update(block)

    if dataset.ndim == 1:
        length = max(1, block_bytes // 8)
        for start in range(0, dataset.shape[0], length):
            update(dataset[start : start + length])
    else:
        length = max(1, block_bytes // (8 * dataset.shape[-1] * dataset.shape[-2]))
        for channel in range(dataset.shape[0]):
            for ring in range(dataset.shape[1]):
                for start in range(0, dataset.shape[2], length):
                    update(dataset[channel, ring, start : start + length, :, :])
    return digest.hexdigest()


def read_linked_restart(path: Path, *, block_bytes: int = 4 * 1024**2) -> dict:
    """Validate the receipt and packed source in HDF5 order, without loading the source."""
    if block_bytes < 1:
        raise ValueError("block_bytes must be positive")
    with h5py.File(path, "r") as file:
        payload = file["binding_toml"].asstr()[()]
        binding_digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        if binding_digest != file["binding_sha256"].asstr()[()]:
            raise ValueError("linked restart binding fails SHA-256 validation")
        binding = tomllib.loads(payload)
        if binding["schema"] != "qcl-negf-linked-restart/v1":
            raise ValueError("unsupported linked restart schema")
        if binding["julia_next_order"] != [
            "packed_hermitian", "kinetic_component", "energy", "ring", "channel"
        ] or binding["channels"] != ["LO", "acoustic", "impurity", "IFR", "alloy"]:
            raise ValueError("unknown restart axes or channel order")

        energy, weights, radial = (file[key] for key in ("energy", "energy_weights", "radial_weights"))
        source = file["next"]
        if energy.ndim != 1 or energy.size < 2 or weights.shape != energy.shape:
            raise ValueError("linked energy axis and weights differ")
        if radial.ndim != 1 or radial.size < 1 or source.ndim != 5:
            raise ValueError("invalid linked radial or source axes")
        if source.shape[:4] != (5, radial.size, energy.size, 2) or source.shape[-1] < 1:
            raise ValueError("linked source differs from its declared axes")
        for dataset in (energy, weights, radial, source):
            key = dataset.name.removeprefix("/")
            if _checked_digest(dataset, block_bytes=block_bytes) != binding["array_sha256"][key]:
                raise ValueError(f"linked restart dataset {key} fails SHA-256 validation")

        axis = energy[:]
        energy_weights, radial_weights = weights[:], radial[:]
        widths = np.diff(axis)
        if np.any(widths <= 0) or np.any(energy_weights <= 0) or np.any(radial_weights <= 0):
            raise ValueError("linked restart measures must be positive")
        if "max_nodes" in binding["recipe"]:
            hats = np.r_[widths[0], widths[:-1] + widths[1:], widths[-1]] / 2
            if not np.allclose(energy_weights, hats, rtol=5e-11, atol=2e-15):
                raise ValueError("linked energy weights differ from physical hat masses")

        return {
            "binding": binding,
            "binding_sha256": binding_digest,
            "energy_axis": axis,
            "energy_weights": energy_weights,
            "radial_weights": radial_weights,
            "disk_shape": source.shape,
        }
