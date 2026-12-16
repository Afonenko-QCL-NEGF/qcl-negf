"""Independent inspection of Runner's linked restart arrays."""

import hashlib
from math import isqrt
from pathlib import Path
import tomllib

import h5py
import numpy as np

from .transport import compare_values, thermal_occupation


def _check_archive_model(binding):
    """Linked v1 stores only the elastic acoustic vertex, including nested recipes."""
    pending = [binding]
    while pending:
        node = pending.pop()
        if isinstance(node, list):
            pending.extend(item for item in node if isinstance(item, (list, dict)))
            continue
        for key, value in node.items():
            if (key in {"la", "inelastic_la"} or key.startswith("la_")
                    or (key == "acoustic_model" and value != "elastic")
                    or (key == "acoustic" and isinstance(value, dict)
                        and (value.get("model", "elastic") != "elastic"
                             or value.get("elastic", True) is not True))):
                raise ValueError("linked v1 cannot represent inelastic LA")
            if isinstance(value, (list, dict)):
                pending.append(value)


def _check_axis_units(binding):
    units = binding.get("axis_units")
    if units is None:
        return  # Early packed v1 did not declare its physical scale.
    if not isinstance(units, dict):
        raise ValueError("invalid linked axis units")
    scale = units.get("energy_scale_eV")
    if type(scale) not in (int, float) or not np.isfinite(scale) or scale <= 0:
        raise ValueError("invalid linked energy scale")
    shifts = [binding["recipe"][key] for key in ("direct_lo_displacement", "lo_displacement")
              if key in binding["recipe"]]
    # Packed synthetic or historical inputs may declare geometry but carry
    # only E0. A cold point must publish its full thermostat as a group.
    lo_fields = {"lo_phonon_energy_eV", "lo_temperature_K", "lo_displacement", "lo_bose", "lo_enabled"}
    if (lo_fields.intersection(units) or "length_scale_nm" in units) and not lo_fields.issubset(units):
        raise ValueError("missing linked LO axis units")
    if "length_scale_nm" in units:
        length = units["length_scale_nm"]
        if (type(length) not in (int, float) or not np.isfinite(length) or length <= 0
                or not np.isfinite(units.get("energy_reference_eV", np.nan))
                or units.get("energy_axis") != "(E - energy_reference_eV) / energy_scale_eV"
                or units.get("radial_measure") != "dimensionless kappa*d(kappa)/(2*pi), kappa=k*L0"):
            raise ValueError("invalid linked axis definitions")
    if "lo_phonon_energy_eV" in units:
        quantum = units["lo_phonon_energy_eV"]
        enabled = units.get("lo_enabled")
        if type(enabled) is not bool:
            raise ValueError("missing linked LO channel status")
        occupation = thermal_occupation(quantum, units["lo_temperature_K"])
        shifts.extend([units["lo_displacement"], quantum/scale])
        compare_values("linked thermal LO occupation", units["lo_bose"], occupation if enabled else 0.)
    for shift in shifts:
        if type(shift) not in (int, float) or not np.isfinite(shift) or shift <= 0:
            raise ValueError("invalid linked LO displacement")
        compare_values("linked LO displacement", shift, shifts[0])


def _update_state_digest(digest, dataset, *, block_bytes: int) -> None:
    if dataset.dtype.kind != "f" or dataset.dtype.itemsize != 8:
        raise ValueError(f"expected a float64 restart dataset at {dataset.name}")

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


def read_linked_restart(path: Path, *, block_bytes: int = 4 * 1024**2) -> dict:
    """Validate the receipt and packed source in HDF5 order, without loading the source."""
    if block_bytes < 1:
        raise ValueError("block_bytes must be positive")
    with h5py.File(path, "r") as file:
        payload = file["binding_toml"].asstr()[()]
        binding = tomllib.loads(payload)
        if binding["schema"] != "qcl-negf-linked-restart/v1":
            raise ValueError("unsupported linked restart schema")
        _check_archive_model(binding)
        _check_axis_units(binding)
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
        packed_size = source.shape[-1]
        if isqrt(packed_size)**2 != packed_size:
            raise ValueError("linked source packing axis must equal rank squared")
        digest = hashlib.sha256(payload.encode("utf-8") + b"\0")
        for dataset in (energy, weights, radial, source):
            _update_state_digest(digest, dataset, block_bytes=block_bytes)
        state_digest = digest.hexdigest()
        if state_digest != file["state_sha256"].asstr()[()]:
            raise ValueError("linked restart state failed SHA-256 validation")

        axis = energy[:]
        energy_weights, radial_weights = weights[:], radial[:]
        widths = np.diff(axis)
        if np.any(widths <= 0) or np.any(energy_weights <= 0) or np.any(radial_weights <= 0):
            raise ValueError("linked restart measures must be positive")
        cuts = binding.get("current_cuts_nm")
        if cuts is not None:
            cuts = np.asarray(cuts, dtype=float)
            if cuts.ndim != 1 or cuts.size < 3 or not np.isfinite(cuts).all() or np.any(np.diff(cuts) <= 0):
                raise ValueError("invalid linked current cuts")
        required_faces = binding.get("required_spatial_faces_nm")
        if required_faces is not None:
            required_faces = np.asarray(required_faces, dtype=float)
            if (cuts is None or required_faces.ndim != 1 or required_faces.size < 2
                    or not np.isfinite(required_faces).all() or np.any(np.diff(required_faces) <= 0)):
                raise ValueError("invalid linked layer boundaries or interfaces")
            relative_cuts = cuts - required_faces[0]
            boundaries = required_faces - required_faces[0]
            tolerance = 16 * np.finfo(float).eps * boundaries[-1]
            left = np.searchsorted(relative_cuts, boundaries - tolerance)
            right = np.searchsorted(relative_cuts, boundaries + tolerance, side="right")
            if (np.max(np.abs(relative_cuts[[0, -1]] - boundaries[[0, -1]])) > tolerance
                    or np.any(right - left != 1) or np.any(np.diff(left) <= 0)):
                raise ValueError("linked layer boundary or interface does not match a unique current cut")
        radial_nodes = binding.get("radial_nodes_per_nm")
        if radial_nodes is not None:
            radial_nodes = np.asarray(radial_nodes, dtype=float)
            if (radial_nodes.shape != radial_weights.shape or not np.isfinite(radial_nodes).all()
                    or np.any(radial_nodes < 0) or np.any(np.diff(radial_nodes) <= 0)):
                raise ValueError("invalid linked radial nodes")
        faces = binding.get("spatial_faces_nm")
        interfaces = binding.get("heterointerfaces_nm")
        if faces is not None:
            faces = np.asarray(faces, dtype=float)
            interfaces = np.asarray(interfaces, dtype=float)
            model = binding.get("physical_model_id")
            if (not isinstance(model,str) or not model or not np.array_equal(faces,cuts)
                    or interfaces.ndim != 1 or not np.isfinite(interfaces).all()
                    or np.any(np.diff(interfaces) <= 0)):
                raise ValueError("invalid linked spatial mesh metadata")
            atol = 16 * np.finfo(float).eps * max(np.max(np.abs(faces)), faces[-1] - faces[0])
            # Earlier cold bindings stored the full list of layer edges here,
            # including both sides of the periodic seam.
            if ("axis_units" in binding and interfaces.size > 1 and abs(interfaces[0] - faces[0]) <= atol
                    and abs(interfaces[-1] - faces[-1]) <= atol):
                raise ValueError("duplicate periodic linked heterointerface")
            if any(np.count_nonzero(np.abs(faces - coordinate) <= atol) != 1 for coordinate in interfaces):
                raise ValueError("linked heterointerface does not match a unique cell face")
        if binding.get("kinetic_components", ["lesser", "greater"]) != ["lesser", "greater"]:
            raise ValueError("invalid linked kinetic component order")
        if "max_nodes" in binding["recipe"]:
            hats = np.r_[widths[0], widths[:-1] + widths[1:], widths[-1]] / 2
            if not np.allclose(energy_weights, hats, rtol=5e-11, atol=2e-15):
                raise ValueError("linked energy weights differ from physical hat masses")

        producer = binding.get("producer")
        producer_core = producer.get("core") if isinstance(producer, dict) else None
        producer_core_verified = producer_core is not None
        if producer_core_verified and not isinstance(producer_core, dict):
            raise ValueError("invalid Core provenance in the linked restart binding")
        if "producer_core_toml" in file:
            recorded = tomllib.loads(file["producer_core_toml"].asstr()[()])
            if producer_core_verified and recorded != producer_core:
                raise ValueError("linked restart producer Core differs from the verified binding")
            # Early v1 restarts carried this metadata outside the state digest.
            if not producer_core_verified:
                producer_core = recorded

        return {
            "binding": binding,
            "producer_core": producer_core,
            "producer_core_verified": producer_core_verified,
            "state_sha256": state_digest,
            "energy_axis": axis,
            "energy_weights": energy_weights,
            "radial_weights": radial_weights,
            "radial_nodes_per_nm": radial_nodes,
            "current_cuts_nm": cuts,
            "required_spatial_faces_nm": required_faces,
            "spatial_faces_nm": faces,
            "heterointerfaces_nm": interfaces,
            "disk_shape": source.shape,
        }
