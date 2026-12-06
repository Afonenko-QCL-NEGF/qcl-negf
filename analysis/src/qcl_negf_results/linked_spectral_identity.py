"""Независимо проверить артефакт QD011 по закреплённым исходным массивам."""

import argparse
import hashlib
import json
from pathlib import Path
import tomllib

import h5py
import numpy as np


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def matrix(group, key):
    # Julia's HDF5 column-major arrays appear with reversed axes in h5py.
    return (group[key + "_real"][()] + 1j * group[key + "_imag"][()]).T


def relative(left, right):
    return float(np.linalg.norm(left - right) / np.linalg.norm(right))


def verify(plan_path, grid_directory, held_plan_path, archive_path, artifact_path):
    plan = tomllib.loads(plan_path.read_text())
    grid_path = grid_directory / "grid.toml"
    require(sha(grid_path) == plan["grid_sha256"], "Отпечаток сетки")
    require(sha(held_plan_path) == plan["held_plan_sha256"], "Отпечаток архивного плана")
    held_plan = json.loads(held_plan_path.read_text())
    require(held_plan["source_5055_plan"] == plan["historical_plan_sha256"], "План #5055")
    require(held_plan["kout0"] == plan["radial_index"] - 1 and
            held_plan["energy_meV"] == plan["energy_scaled"] * plan["energy_scale_meV"],
            "Архивный адрес")
    require(sha(archive_path) == plan["held_hdf_sha256"], "Отпечаток входного HDF")
    grid = tomllib.loads(grid_path.read_text())

    def asset(name, dtype):
        path = grid_directory / (name + ".bin")
        spec = grid["assets"][path.name]
        payload = path.read_bytes()
        require(hashlib.sha256(payload).hexdigest() == spec["sha256"], name)
        return np.frombuffer(payload, dtype).reshape(spec["shape"], order="F")

    faces = asset("faces_nm", "<f8")
    passport = np.array(plan["passport_faces_nm"])
    error = np.min(abs(faces[:, None] - passport), axis=0)
    rounding = 8 * np.spacing(passport[-1])
    require(np.max(error) <= rounding, "Паспортные грани")
    require(np.all(np.diff(faces) > 0) and
            np.max(abs(faces[[0, -1]] - passport[[0, -1]])) <= rounding, "Края периода")
    modes, q = asset("W", "<c16"), asset("Q", "<c16")
    require(len(faces) == len(q) + 1, "Число граней")
    energy = plan["energy_scaled"]
    ring = plan["radial_index"] - 1
    h = asset("H", "<c16")[:, :, ring]
    metric = modes.conj().T @ modes

    with h5py.File(archive_path, "r") as source:
        triplets = matrix(source, "triplets_ref")
        native = matrix(source, "triplets_ref_green")[:, :, 0]
        offsets = source["offsets"][:]
        shifted = source["shifted_energies"][:].ravel()
        require(np.max(abs(shifted - (energy + offsets * grid["voltage_scaled"])))
                <= 8 * np.spacing(1.0), "Энергетические адреса")
    # Assemble the mode-space self-energy by lifting each coordinate block.
    sigma = np.zeros_like(h)
    for block, local in zip(np.split(modes, len(offsets)), np.moveaxis(triplets[:, :, 0, :], -1, 0), strict=True):
        sigma += block.conj().T @ (q @ local @ q.conj().T) @ block
    width = 1j * (sigma - sigma.conj().T)

    tolerance = plan["relative_tolerance"]
    verdict = {}
    with h5py.File(artifact_path, "r") as raw:
        for key, expected in {
            "schema": plan["schema"], "plan_sha256": sha(plan_path),
            "grid_sha256": plan["grid_sha256"], "archive_sha256": plan["held_hdf_sha256"],
            "held_plan_sha256": plan["held_plan_sha256"],
        }.items():
            require(raw[key].asstr()[()] == expected, key)
        require(raw["energy_scaled"][()] == energy, "Энергия артефакта")
        require(np.array_equal(raw["faces_nm"][:], faces), "Грани артефакта")
        require(np.array_equal(raw["passport_face_error_nm"][:], error), "Промахи граней")
        for arm, eta in (("archived", 0.0), ("regulated", plan["eta_scaled"])):
            group = raw[arm]
            require(group["eta_scaled"][()] == eta, arm)
            d = (energy + 1j * eta) * metric - h - sigma
            r = np.linalg.solve(d, np.eye(len(d)))
            jump = 1j * (r - r.conj().T)
            full = r @ (width + 2 * eta * metric) @ r.conj().T
            omitted = r @ width @ r.conj().T
            expected = {"retarded": r, "jump": jump, "full": full, "omitted": omitted}
            errors = {key: relative(matrix(group, key), ref) for key, ref in expected.items()}
            require(max(errors.values()) <= tolerance, f"Независимые матрицы {arm}: {errors}")
            defect, control = relative(full, jump), relative(omitted, jump)
            require(defect <= tolerance, f"Спектральное тождество {arm}")
            if eta:
                require(control >= plan["omission_min_relative"], "Неразличимый контроль без η")
            else:
                require(control <= tolerance, "Контроль при нулевом η")
                require(relative(native, r) <= tolerance, "Ретарди́рованный архив")
            verdict[arm] = {
                "relative_reconstruction": errors,
                "complete_identity_relative": defect,
                "omit_eta_relative": control,
                "retarded_condition": float(np.linalg.cond(d)),
                "trace_metric_A_meV_inv": float(np.trace(metric @ jump).real / plan["energy_scale_meV"]),
            }

    return {
        "idea_id": plan["idea_id"],
        "accepted_held_address": True,
        "plan_sha256": sha(plan_path),
        "artifact_sha256": sha(artifact_path),
        "passport_max_error_nm": float(np.max(error)),
        "passport_tolerance_nm": float(rounding),
        "tolerance_relative": tolerance,
        "arms": verdict,
        "full_experiment_open": "physical energy quadrature and out-of-window tail",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("plan", "grid", "held_plan", "archive", "artifact", "receipt"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    verdict = verify(args.plan, args.grid, args.held_plan, args.archive, args.artifact)
    with args.receipt.open("x") as stream:
        json.dump(verdict, stream, indent=2, allow_nan=False)
        stream.write("\n")


if __name__ == "__main__":
    main()
