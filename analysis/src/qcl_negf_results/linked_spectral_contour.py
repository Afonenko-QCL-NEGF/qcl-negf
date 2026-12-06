"""Независимая контурная проверка весов QD011 на исходном X395."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import tomllib

import h5py
import numpy as np
from numpy.polynomial.legendre import leggauss

from .linked_spectral_identity import matrix, relative, require, sha


def unpack_width(packed):
    rank = int(np.sqrt(packed.shape[-1]))
    require(rank**2 == packed.shape[-1], "Плотность уширения имеет неверный ранг")
    width = np.zeros((*packed.shape[:-1], rank, rank), dtype=complex)
    ii = np.arange(rank)
    width[..., ii, ii] = packed[..., :rank]
    index = rank
    for j in range(1, rank):
        for i in range(j):
            value = packed[..., index] + 1j * packed[..., index + 1]
            width[..., i, j] = value
            width[..., j, i] = value.conjugate()
            index += 2
    return width


def cauchy_coefficients(queries, support):
    """Интегралы линейных шляпок в верхней полуплоскости с мерой dE/(2π)."""
    a, b, c = support[:-2], support[1:-1], support[2:]
    left, right = b - a, c - b
    x = queries[..., None] - b
    return ((x + left) / left * np.log1p(left / x)
            + (x - right) / right * np.log1p(-right / x)) / (2 * np.pi)


def contour_nodes(a, b, height, eta, step, order):
    """Составная квадратура для левой вертикали, верха и правой вертикали."""
    horizontal = np.linspace(a, b, int(np.ceil((b - a) / step)) + 1)
    vertical = np.r_[0., eta * np.exp2(np.arange(np.ceil(np.log2(height / eta)))), height]
    nodes, weights = leggauss(order)

    def panels(cuts):
        left = cuts[:-1, None]
        width = np.diff(cuts)[:, None] / 2
        return (left + width * (1 + nodes)).ravel(), (width * weights).ravel()

    x, dx = panels(horizontal)
    y, dy = panels(vertical)
    return np.r_[a + 1j*y, x + 1j*height, b + 1j*y], np.r_[1j*dy, dx, -1j*dy]


def integrate_windows(windows, height, order, support, offsets, voltage, bases, static,
                      width, eta_values, plan):
    identity = np.eye(len(static))
    shifts = offsets * voltage
    rows = []
    for a, b in zip(windows[:-1], windows[1:], strict=True):
        nodes, weights = contour_nodes(
            a, b, height, min(eta_values), plan["contour_step_scaled"], order
        )
        integral = np.zeros(len(eta_values), dtype=complex)
        for start in range(0, len(nodes), plan["batch_size"]):
            batch = slice(start, start + plan["batch_size"])
            z = nodes[batch]
            coefficients = cauchy_coefficients(z[:, None] + shifts, support)
            local = (coefficients @ width.reshape(len(width), -1)).reshape(
                len(z), len(shifts), *width.shape[-2:]
            )
            sigma = sum(basis.conj().T @ local[:, i] @ basis for i, basis in enumerate(bases))
            frozen = z[:, None, None] * identity - static - sigma
            for i, eta in enumerate(eta_values):
                matrices = np.linalg.solve(frozen + 1j * eta * identity,
                                           np.broadcast_to(identity, frozen.shape))
                trace = np.trace(matrices, axis1=-2, axis2=-1)
                integral[i] += np.dot(weights[batch], trace)
        rows.append(-integral.imag / np.pi)
    return np.asarray(rows)


def contour_reference(plan_path, grid_directory, ring_path, ring_sha):
    plan = tomllib.loads(plan_path.read_text())
    require(plan["schema"] == "qcl-qd011-panels/v1", "Версия плана панелей")
    grid_path = grid_directory / "grid.toml"
    require(sha(grid_path) == plan["grid_sha256"], "Отпечаток сетки")
    require(sha(ring_path) == ring_sha, "Отпечаток кольца")
    grid = tomllib.loads(grid_path.read_text())

    def asset(name, dtype):
        path = grid_directory / (name + ".bin")
        spec = grid["assets"][path.name]
        payload = path.read_bytes()
        require(sha256(payload).hexdigest() == spec["sha256"], name)
        return np.frombuffer(payload, dtype).reshape(spec["shape"], order="F")

    faces = asset("faces_nm", "<f8")
    passport = np.array(plan["passport_faces_nm"])
    rounding = 8 * np.spacing(passport[-1])
    require(np.max(np.min(abs(faces[:, None] - passport), axis=0)) <= rounding, "Паспортные грани")
    require(np.all(np.diff(faces) > 0) and
            np.max(abs(faces[[0, -1]] - passport[[0, -1]])) <= rounding, "Края периода")
    modes, q = asset("W", "<c16"), asset("Q", "<c16")
    require(len(faces) == len(q) + 1, "Число граней")
    energy = asset("energy", "<f8")
    radius = asset("radial", "<f8")[plan["radial_index"] - 1] / grid["nm_per_scaled_length"]
    require(np.isclose(radius, plan["k_nm_inv"], rtol=8 * np.spacing(1.), atol=0), "Кольцо")
    h = asset("H", "<c16")[:, :, plan["radial_index"] - 1]
    with h5py.File(ring_path, "r") as ring:
        receipt = json.loads(ring["receipt"].asstr()[()])
        require(receipt["historical_plan_sha256"] == plan["historical_plan_sha256"], "План #5055")
        require(ring.attrs["seed_packed_sha256"] == plan["seed_packed_sha256"], "Packed SHA #5055")
        require(ring.attrs["anchor_sha256"] == plan["anchor_sha256"], "Anchor SHA #5055")
        require(receipt["packed_ring_index_1based"] == plan["radial_index"], "Адрес k #5055")
        require(np.array_equal(energy, ring["energy"][:]), "Архивная E953")
        packed = ring["packed"][:].astype("<f8", copy=False)
        complex_anchor = (ring["anchor/real"][:] + 1j * ring["anchor/imag"][:]).astype("<c16", copy=False)
        require(sha256(packed.tobytes()).hexdigest() == receipt["packed_ring_sha256"], "Packed третьего кольца")
        require(sha256(complex_anchor.tobytes()).hexdigest() == receipt["anchor_ring_sha256"], "Anchor третьего кольца")
        width = unpack_width(packed.sum(axis=(0, 2)))
        anchor = complex_anchor.sum(axis=0).T

    periods = len(modes) // len(q)
    offsets = np.arange(-(periods // 2), periods // 2 + 1)
    require(len(offsets) == periods, "Число периодов")
    chol = np.linalg.cholesky(modes.conj().T @ modes)
    whitening = np.linalg.solve(chol.conj().T, np.eye(len(h)))
    orthogonal_modes = modes @ whitening
    bases = [q.conj().T @ rows for rows in np.split(orthogonal_modes, periods)]
    static = whitening.conj().T @ h @ whitening + sum(b.conj().T @ anchor @ b for b in bases)
    require(np.linalg.norm(static - static.conj().T) <= 1e-12 * np.linalg.norm(static), "Статический якорь")

    support = np.r_[plan["support_scaled"][0], energy, plan["support_scaled"][1]]
    require(np.all(np.diff(support) > 0), "Причинная опора")
    voltage = grid["voltage_scaled"]
    span = max(abs(offsets)) * abs(voltage)
    band = (support[0] - span, support[-1] + span)
    x = plan["outer_limit_scaled"]
    windows = [-x, float(energy[0]), float(energy[-1]), x]
    require(np.all(np.diff(windows) > 0) and max(map(abs, band)) < x, "Внешнее окно")
    eta_values = np.array(plan["eta_values_scaled"])
    require(np.all(eta_values > 0), "Положительное η для верхнего контура")

    # The matrix norm is convex on every linear hat segment. The trapezoid
    # sum of norms therefore bounds the Cauchy mass even with signed roundoff.
    eigenvalues = np.linalg.eigvalsh(width)
    norm_width = np.max(abs(eigenvalues), axis=1)
    gram_norm = np.linalg.norm(sum(b.conj().T @ b for b in bases), ord=2)
    negative = max(0., -float(eigenvalues.min()))
    require(negative <= plan["positive_width_relative_tolerance"] * float(max(norm_width)), "Ширина Γ")
    require(negative * gram_norm < 2 * min(eta_values), "Причинность при выбранных η")
    mass_bound = np.sum((support[2:] - support[:-2]) * norm_width) / (4 * np.pi)
    mass_bound *= sum(np.linalg.norm(b, ord=2)**2 for b in bases)
    d = np.linalg.norm(static, ord=2) + mass_bound / (x - max(map(abs, band)))
    require(x > d, "Граница бесконечного хвоста")
    tail_fraction = 2 * eta_values / (np.pi * (x - d))

    estimates = {}
    for height in plan["contour_heights_scaled"]:
        require(height > max(eta_values), "Высота контура")
        for order in plan["contour_orders"]:
            estimates[height, order] = integrate_windows(
                windows, height, order, support, offsets, voltage, bases, static,
                width, eta_values, plan
            )
    height, order = list(estimates)[-1]
    best = estimates[height, order]
    rank = len(h)
    refinement = np.max([abs(value - best) for value in estimates.values()], axis=0) / rank
    norm_error = abs(best.sum(axis=0) - rank) / rank
    return {
        "idea_id": plan["idea_id"], "plan_sha256": sha(plan_path), "ring_hdf_sha256": ring_sha,
        "historical_plan_sha256": plan["historical_plan_sha256"],
        "window_edges_scaled": windows, "eta_values_scaled": eta_values.tolist(),
        "estimated_shifted_support_scaled": band, "width_min_eigenvalue_scaled": float(eigenvalues.min()),
        "expected_full_weight": rank, "last_contour_weights_by_window_eta": best.tolist(),
        "max_relative_contour_refinement_by_window_eta": refinement.tolist(),
        "absolute_sum_error_fraction_by_eta": norm_error.tolist(),
        "two_sided_tail_bound_fraction_by_eta": tail_fraction.tolist(),
        "all_contour_refinement_gates": bool(np.max(refinement) <= plan["quadrature_fraction_tolerance"]),
        "all_sum_gates": bool(np.max(norm_error) <= plan["sum_fraction_tolerance"]),
        "all_tail_gates": bool(np.max(tail_fraction) <= plan["tail_fraction_tolerance"]),
    }


def compare_panels(plan_path, contour_path, real_path, held_path):
    plan = tomllib.loads(plan_path.read_text())
    contour = json.loads(contour_path.read_text())
    require(sha(plan_path) == contour["plan_sha256"], "Отпечаток плана контура")
    require(sha(held_path) == plan["held_hdf_sha256"], "Отпечаток нативного узла")
    with h5py.File(held_path, "r") as held:
        native = matrix(held, "triplets_ref_green")[:, :, 0]
    with h5py.File(real_path, "r") as raw:
        for key, expected in {
            "schema": plan["schema"], "plan_sha256": contour["plan_sha256"],
            "ring_hdf_sha256": contour["ring_hdf_sha256"], "grid_sha256": plan["grid_sha256"],
        }.items():
            require(raw[key].asstr()[()] == expected, key)
        for key, expected in {
            "window_edges_scaled": contour["window_edges_scaled"],
            "eta_values_scaled": contour["eta_values_scaled"], "gl_orders": plan["gl_orders"],
        }.items():
            require(np.array_equal(raw[key][:], expected), key)
        require(list(raw["window_labels"].asstr()[:]) == ["left", "archive", "right"], "Окна")
        require(list(raw["identity_labels"].asstr()[:]) == ["jump", "full", "omitted"], "Руки")
        panel = raw["panel_integrals"][:]
        index = raw["panel_window_index"][:]
        require(set(index) == {1, 2, 3} and len(index) == len(panel), "Нумерация панелей")
        cuts = raw["panel_edges_scaled"][:]
        widths = np.diff(cuts)
        require(len(widths) == len(index) and np.all(widths > 0) and np.all(np.diff(index) >= 0),
                "Непересекающиеся панели")
        window_edges = np.r_[cuts[:-1][np.r_[True, np.diff(index) != 0]], cuts[-1]]
        require(np.array_equal(window_edges, contour["window_edges_scaled"]), "Фактические края панелей")
        require(np.allclose(raw["panel_weight_sums_scaled"][:], widths[:, None], rtol=1e-12, atol=0),
                "Мера вещественных панелей")
        require(np.isfinite(panel).all(), "Конечность интегралов")
        sums = np.stack([panel[index == i].sum(axis=0) for i in (1, 2, 3)])
        require(np.allclose(sums, raw["window_integrals"][:], rtol=1e-12, atol=1e-12), "Суммы панелей")
        points = raw["point_energies_scaled"][:]
        address = np.flatnonzero(points == plan["energy_scaled"])
        require(len(address) == 1 and raw["point_eta_values_scaled"][0] == 0, "Контроль E417")
        native_error = relative(matrix(raw, "point_retarded")[:, :, 0, address[0]], native)
        identity = raw["point_relative_residual"][:]
        require(np.isfinite(identity).all(), "Конечность точечных невязок")
        max_identity_error = float(max(np.max(identity[:, 1:, 0]), identity[address[0], 0, 0]))
        eta_omission = float(identity[address[0], 1, 1])

    rank = contour["expected_full_weight"]
    expected = np.asarray(contour["last_contour_weights_by_window_eta"])
    difference = abs(sums[:, -1, :, 0] - expected) / rank
    change = abs(sums[:, -1, :, 0] - sums[:, -2, :, 0]) / rank
    width_error = abs(sums[:, -1, :, 0] - sums[:, -1, :, 1]) / rank
    gates = {
        "reference_refinement": contour["all_contour_refinement_gates"],
        "reference_sum": contour["all_sum_gates"],
        "infinite_tail_bound": contour["all_tail_gates"],
        "native_address": native_error <= plan["relative_tolerance"],
        "point_identity": max_identity_error <= plan["relative_tolerance"],
        "point_eta_omission": eta_omission >= plan["omission_min_relative"],
        "real_vs_contour": bool(np.max(difference) <= plan["window_fraction_tolerance"]),
        "real_refinement": bool(np.max(change) <= plan["quadrature_fraction_tolerance"]),
        "integrated_identity": bool(np.max(width_error) <= plan["window_fraction_tolerance"]),
    }
    return {
        "idea_id": plan["idea_id"], "plan_sha256": contour["plan_sha256"],
        "real_artifact_sha256": sha(real_path), "contour_receipt_sha256": sha(contour_path),
        "relative_native_address_error": native_error, "max_point_identity_error": max_identity_error,
        "point_eta_omission": eta_omission, "absolute_difference_fraction_by_window_eta": difference.tolist(),
        "real_refinement_fraction_by_window_eta": change.tolist(),
        "integrated_identity_error_fraction_by_window_eta": width_error.tolist(),
        "gates": gates, "accepted_finite_eta_k3": all(gates.values()),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    stages = parser.add_subparsers(dest="stage", required=True)
    contour = stages.add_parser("contour")
    for name in ("plan", "grid", "ring", "receipt"):
        contour.add_argument(name, type=Path)
    contour.add_argument("ring_sha256")
    compare = stages.add_parser("compare")
    for name in ("plan", "contour", "real", "held", "receipt"):
        compare.add_argument(name, type=Path)
    args = parser.parse_args()
    if args.stage == "contour":
        verdict = contour_reference(args.plan, args.grid, args.ring, args.ring_sha256)
    else:
        verdict = compare_panels(args.plan, args.contour, args.real, args.held)
    with args.receipt.open("x") as stream:
        json.dump(verdict, stream, indent=2, allow_nan=False)
        stream.write("\n")


if __name__ == "__main__":
    main()
