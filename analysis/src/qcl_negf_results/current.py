"""Reconstruct the native projected BDD current on every link and both seams."""
from __future__ import annotations

import hashlib
from pathlib import Path

from .native import validate_native_handle
from .presentation import committed_generation, inside


def _complex(group, selection):
    return group["real"][selection] + 1j * group["imag"][selection]


def _read_current_profile(state, *, block_bytes: int) -> dict:
    import numpy as np

    grid = state["grids_dimensionless"]
    z, widths = grid["x"][:], grid["wx"][:]
    energy_weights, radial_weights = grid["wE"][:], grid["wk"][:]
    masses = state["profiles_dimensionless/mz_relative"][:]
    basis = _complex(state["basis_dimensionless/Phi"], slice(None))
    length = float(state["scales/L0_m"][()])
    energy = float(state["scales/E0_eV"][()])
    current_scale = float(state["scales/J0_A_per_m2"][()])
    spin = int(state["inputs/spin_degeneracy"][()])
    lesser, greater = (state[f"state_dimensionless/{field}"] for field in ("GL", "GG"))
    boundaries = [state[f"selfenergy_dimensionless/embedding_{side}"] for side in ("minus", "plus")]
    ne, nk, rank, second_rank = lesser["real"].shape
    expected = (len(energy_weights), len(radial_weights), rank, rank)
    groups = [lesser, greater] + [side[name] for side in boundaries for name in ("SL", "SG")]
    if second_rank != rank or any(group[part].shape != expected for group in groups for part in ("real", "imag")):
        raise ValueError("native state and quadrature axes do not agree")
    if (z.ndim != 1 or z.size == 0 or widths.shape != z.shape or masses.shape != z.shape
            or basis.shape != (z.size, rank)
            or not all(np.all(np.isfinite(array)) for array in (z, widths, masses, basis))
            or np.any(widths <= 0) or np.any(masses <= 0) or np.any(np.diff(z) <= 0)):
        raise ValueError("native projected BDD geometry does not agree with the state")
    if not all(array.ndim == 1 and array.size > 0 and np.all(np.isfinite(array)) and np.all(array > 0)
               for array in (energy_weights, radial_weights)):
        raise ValueError("invalid native E/k quadrature weights")
    if not all(np.isfinite(value) and value > 0 for value in (length, energy, current_scale, spin)):
        raise ValueError("invalid native current scales")

    left, right = z - widths / 2, z + widths / 2
    face_scale = max(float(np.max(np.abs(z))), float(np.max(widths)))
    face_roundoff = 32 * np.finfo(float).eps * face_scale
    cuts = np.r_[left[0], right]
    if (not np.all(np.isfinite(cuts)) or np.any(np.diff(cuts) <= 0)
            or np.any(np.abs(right[:-1] - left[1:]) > face_roundoff)):
        raise ValueError("native cell centers and widths do not define consecutive faces")

    # Keep each matrix intact. Stream a bounded number of energy slabs at once.
    per_energy = 16 * nk * rank**2 * len(groups)
    rows = max(1, block_bytes // per_energy)
    density = np.zeros((rank, rank), dtype=complex)
    absolute_density = np.zeros((rank, rank))
    exterior = np.zeros(2)
    exterior_scale = np.zeros(2)
    for first in range(0, ne, rows):
        section = slice(first, min(first + rows, ne))
        weight = energy_weights[section, None] * radial_weights
        gl, gg = (_complex(group, section) for group in (lesser, greater))
        density += np.einsum("ek,ekab->ab", weight, gl)
        absolute_density += np.einsum("ek,ekab->ab", weight, np.abs(gl))
        for index, boundary in enumerate(boundaries):
            sl, sg = (_complex(boundary[name], section) for name in ("SL", "SG"))
            outgoing = np.einsum("ekab,ekba->ek", sg, gl)
            incoming = np.einsum("ekab,ekba->ek", sl, gg)
            exterior[index] += np.sum(weight * (outgoing - incoming).real)
            exterior_scale[index] += (
                np.einsum("ek,ekab,ekba->", weight, np.abs(sg), np.abs(gl))
                + np.einsum("ek,ekab,ekba->", weight, np.abs(sl), np.abs(gg))
            )

    # CODATA constants and the independent nearest-neighbor BDD stencil.
    hbar = 1.054571817e-34
    electron_mass = 9.1093837139e-31
    electron_charge = 1.602176634e-19
    kinetic_scale = hbar**2 / (2 * electron_mass * energy * electron_charge * length**2)
    # Two half-cell mass resistances meet at each physical face. Convert
    # their coupling to the basis of cell-normalized amplitudes.
    root_width = np.sqrt(widths)
    mass_lengths = masses * widths
    hopping = -2 * kinetic_scale / (
        root_width[:-1] * root_width[1:] * (mass_lengths[:-1] + mass_lengths[1:])
    )
    projected = np.einsum("ia,ab,ib->i", basis[1:], density, basis[:-1].conj())
    prefactor = current_scale * spin / (2 * np.pi)
    current = np.r_[-exterior[0], 2 * hopping * projected.real, exterior[1]] * prefactor
    # Absolute sum of products times the worst accumulation depth of both
    # implementations. The bound concerns binary64 evaluation, not zero flux.
    depth = ne*nk + 2*rank**2 + 16
    gamma = depth*np.finfo(float).eps
    sheet_gamma = (depth+len(widths))*np.finfo(float).eps
    if sheet_gamma >= 1:
        raise ValueError("accumulation depth exceeds the binary64 error model")
    bound = 2*gamma/(1-gamma) * exterior_scale * prefactor
    # Cell-normalized amplitudes give the sheet in each cell without a
    # second multiplication by dx. Volume density needs division by dx.
    cell = np.einsum("ia,ab,ib->i", basis, density, basis.conj()).imag
    cell_scale = np.einsum("ia,ab,ib->i", np.abs(basis), absolute_density, np.abs(basis))
    sheet_factor = spin / (2 * np.pi * length**2)
    cell_bound = 2*sheet_gamma/(1-sheet_gamma) * cell_scale * sheet_factor
    volume = cell * sheet_factor / (length * widths)
    volume_bound = cell_bound / (length * widths)
    if any(not np.isfinite(a).all() for a in (current, bound, volume, volume_bound)):
        raise ValueError("nonfinite current in native state")
    return {
        "orientation": "+z electron flow",
        "units": "A/m^2",
        "z_nm": (cuts * length * 1e9).tolist(),
        "current_density": current.tolist(),
        "seam_roundoff_A_per_m2": bound.tolist(),
        "sheet_density_per_m2": float(cell.sum() * sheet_factor),
        "sheet_roundoff_per_m2": float(cell_bound.sum()),
        "density_per_m3": volume.tolist(),
        "density_roundoff_per_m3": volume_bound.tolist(),
    }


def committed_current_profile(artifact_root: Path, *, block_bytes: int = 8 * 1024**2) -> dict:
    """Read the immutable full state from a point's artifacts directory."""
    import h5py

    if block_bytes < 1:
        raise ValueError("block_bytes must be positive")
    generation, commit, digest = committed_generation(artifact_root)
    states = [item for item in commit["artifacts"] if item["role"] == "physics.full"]
    if len(states) != 1:
        raise ValueError("current profile requires one committed full state")
    item = states[0]
    path = inside(generation, item["path"])
    with path.open("rb") as stream:
        if path.stat().st_size != item["bytes"] or hashlib.file_digest(stream, "sha256").hexdigest() != item["sha256"]:
            raise ValueError("full state differs from the committed size or SHA-256")
        stream.seek(0)
        with h5py.File(stream, "r") as state:
            validate_native_handle(state, "physics.full", item["schema"])
            return {"commit_sha256": digest, **_read_current_profile(state, block_bytes=block_bytes)}


def linked_current_profile(result_path: Path) -> dict:
    """Rebuild J(z) from the linked solver's compact, energy-integrated state."""
    import numpy as np
    from .json_stream import read_json_fields

    result, size, digest = read_json_fields(result_path, {
        "schema": None,
        "result_size_bytes": None,
        "status": None,
        "exit_code": None,
        "input": {"id": None},
        "active_input_id": None,
        "state": dict.fromkeys((
            "schema", "current_midpoints_nm", "coordinate_frame_real", "coordinate_frame_imag",
            "packed_lesser_energy_moment_by_ring", "seam_real_lesser_energy_moment_by_ring",
            "hopping_by_ring", "radial_weights", "spin_degeneracy", "current_scale_A_cm2",
        )),
    })
    if result.get("schema") != "qcl-negf-linked-run/v1":
        raise ValueError("unsupported linked run schema")
    if result.get("result_size_bytes") != size:
        raise ValueError("linked result byte count does not match its declaration")
    status = result.get("status")
    if (status, result.get("exit_code")) not in (("completed", 0), ("reference_mismatch", 1)):
        raise ValueError("linked run has no usable terminal current profile")
    input_info = result.get("input")
    input_id = input_info.get("id") if isinstance(input_info, dict) else None
    if not isinstance(input_id, str) or not input_id:
        raise ValueError("linked result has no input identity")
    active_input_id = result.get("active_input_id",input_id)
    if not isinstance(active_input_id,str) or not active_input_id:
        raise ValueError("linked result has no active input identity")
    state = result.get("state")
    if not isinstance(state, dict) or state.get("schema") != "qcl-negf-linked-current-state/v1":
        raise ValueError("linked run has no supported terminal current state")
    try:
        cuts = np.asarray(state["current_midpoints_nm"], dtype=float)
        q_real = np.asarray(state["coordinate_frame_real"], dtype=float)
        q_imag = np.asarray(state["coordinate_frame_imag"], dtype=float)
        packed = np.asarray(state["packed_lesser_energy_moment_by_ring"], dtype=float)
        seams = np.asarray(state["seam_real_lesser_energy_moment_by_ring"], dtype=float)
        hopping = np.asarray(state["hopping_by_ring"], dtype=float)
        radial = np.asarray(state["radial_weights"], dtype=float)
        spin = float(state["spin_degeneracy"])
        scale = float(state["current_scale_A_cm2"])
    except (KeyError, TypeError) as error:
        raise ValueError("malformed linked current state") from error
    if q_real.ndim != 2 or q_real.shape != q_imag.shape or cuts.ndim != 1 or radial.ndim != 1:
        raise ValueError("invalid dimensions in linked current state")
    q = q_real + 1j * q_imag
    coordinates, rank = q.shape
    rings = radial.size
    if (coordinates < 2 or rank == 0 or rings == 0 or cuts.shape != (coordinates + 1,)
            or packed.shape != (rings, rank**2) or seams.shape != (rings, 2)
            or hopping.shape != (rings, cuts.size)):
        raise ValueError("linked current state arrays differ in their declared axes")
    if (not all(np.all(np.isfinite(values)) for values in (q, cuts, radial, packed, seams, hopping, spin, scale))
            or np.any(np.diff(cuts) <= 0) or np.any(radial <= 0) or spin <= 0 or scale <= 0):
        raise ValueError("invalid measure or nonfinite linked current state")

    moment = np.zeros((rings, rank, rank), dtype=complex)
    diagonal = np.arange(rank)
    moment[:, diagonal, diagonal] = packed[:, :rank]
    # The upper triangle is packed by successive columns in the Julia ABI.
    lower_row, lower_col = np.tril_indices(rank, k=-1)
    upper = packed[:, rank::2] + 1j * packed[:, rank + 1::2]
    moment[:, lower_col, lower_row] = upper
    moment[:, lower_row, lower_col] = upper.conj()
    interior = np.einsum("za,kab,zb->kz", q[1:], 1j * moment, q[:-1].conj()).real
    coherences = np.concatenate((seams[:, :1], interior, seams[:, 1:]), axis=1)
    current = (scale * spin / np.pi) * np.einsum("k,kz,kz->z", radial, hopping, coherences)
    if not np.all(np.isfinite(current)):
        raise ValueError("nonfinite current in linked state")
    return {
        "input_id": input_id,
        "active_input_id": active_input_id,
        "terminal_status": status,
        "result_sha256": digest,
        "orientation": "+z electron flow",
        "units": "A/cm^2",
        "z_nm": cuts.tolist(),
        "current_density": current.tolist(),
        "outward_current_density": [-float(current[0]), float(current[-1])],
    }
