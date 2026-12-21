"""Открытая БДД при фиксированных U и μ. Сверка отсечек вне расчёта поля."""

from __future__ import annotations

import math

import numpy as np
from numpy.linalg import norm

from .equilibrium import _CHANNELS, _EPS, _measure, _require, _same, _values
from .equilibrium_annular import annular_faces
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_layout import _expect
from .equilibrium_bdd_quadrature import verify_quadrature
from .equilibrium_bdd_storage import operator_storage
from .equilibrium_contour import _vertices
from .equilibrium_matsubara import _bdd, _open_chain, _widths
from .equilibrium_matsubara_sources import _sites, operator_source

_REGIONS = ["inner", "lower", "upper", "below", "above"]
_PARTS = ["inner", "energy", "k_prime", "joint", "uncovered"]
_VARIANTS = ["inner", "extended", "all_energy"]


def _check(actual, expected, label, *, atol=3e-11):
    """Для бинарных полей обязательны форма и тип, без неявного broadcasting."""
    if isinstance(expected, np.ndarray):
        _require(
            isinstance(actual, np.ndarray)
            and actual.dtype.kind == expected.dtype.kind
            and actual.dtype.itemsize == expected.dtype.itemsize,
            "BDD cutoff type " + label,
        )
    _same(actual, expected, "BDD cutoff " + label, atol=atol, rtol=2e-10)


def _error_fields(row, errors, label):
    for key, value in errors.items():
        _require(type(row[key]) is float and row[key] >= 0.0, "BDD cutoff " + label + " " + key)
        _check(row[key], value, label + " " + key, atol=1e-11)


def _geometry(src):
    p, cfg, b = src["passport"], src["configuration"], src["matsubara"]
    files = src["_chain_files"]
    measure = _measure(cfg, p)
    base, diagonal, links, ends = _bdd(p, measure)
    nz, rank = len(base), cfg["rank"]
    q = _values(files["bdd_frame"], (nz, rank))
    _require(q.dtype.kind == "f" and norm(q.T @ q - np.eye(rank)) < 1e-10, "BDD cutoff frame")
    _same(files["bdd_diagonal"], diagonal, "BDD cutoff diagonal", atol=2e-12)
    _same(files["bdd_links"], links, "BDD cutoff links", atol=2e-12)
    boundary = [b[k] for k in ("hop", "left", "right")]
    _same(boundary, ends, "BDD cutoff ends", atol=2e-12)
    potential = _values(src["hartree_meV"], (nz,)) / (1000 * p["E0_eV"])
    return measure, base, q, potential, files["bdd_diagonal"], files["bdd_links"], boundary


def _system(d, links, ends, periods):
    start = len(d) * (periods // 2)
    return _open_chain(d, links, ends, periods), slice(start, start + len(d))


def _solve(a, rhs):
    x = np.linalg.solve(a, rhs)
    return x, float(norm(a @ x - rhs) / norm(rhs))


def _block(d, links, ends, periods, z, sigma=None):
    """Исключение от обеих стен к центру. Невязку считаем по полной цепи."""
    hop, left, right = ends
    nz, mid = len(d), periods // 2
    eye = np.eye(nz)
    a = z * eye - np.diag(d) - np.diag(links, 1) - np.diag(links, -1)
    if sigma is not None:
        a -= sigma
    centre, sides = a.copy(), []
    for outside, inside, wall, step in ((0, -1, left, -1), (-1, 0, right, 1)):
        columns = []
        for _ in range(mid):
            layer = a.copy()
            layer[outside, outside] -= wall
            column = np.linalg.solve(layer, hop * eye[:, inside])
            columns.append(column)
            wall = hop * column[inside]
        centre[outside, outside] -= wall
        sides.append((outside, step, columns))
    x = np.empty((periods, nz, nz), complex)
    x[mid] = np.linalg.solve(centre, eye)
    for outside, step, columns in sides:
        j = mid
        for column in reversed(columns):
            x[j + step] = column[:, None] * x[j, outside]
            j += step
    residual = a @ x
    residual[mid] -= eye
    residual[0, 0] -= left * x[0, 0]
    residual[-1, -1] -= right * x[-1, -1]
    residual[1:, 0] -= hop * x[:-1, -1]
    residual[:-1, -1] -= hop * x[1:, 0]
    return x[mid], float(norm(residual) / math.sqrt(nz))


def _loss(delta, scale, saved, label):
    # Координаты уже умножены на корень ширины. Нет дополнительного веса или спина.
    profile = -np.diag(delta).imag / math.pi
    _check(saved["profile"], profile, label + " profile")
    result = {"relative": float(norm(delta) / scale), "signed": float(profile.sum()), "L1": float(abs(profile).sum())}
    for key, value in result.items():
        _check(saved[key], value, label + " " + key)
    return result


def _basis(src, options, audit, z):
    cfg = src["configuration"]
    nz, ranks, ring = sum(cfg["cells"]), cfg["rank"], options["ring"]
    length, window, per = cfg["bdd_periods"], cfg["periods"], cfg["modes"]
    extent, modes = nz * max(length, window), per * window
    needed = 16 * (16 * extent + 6 * extent * nz + 6 * nz * window * modes + 6 * modes**2 + 24 * nz**2)
    plan = {
        "cells": nz,
        "rank": ranks,
        "periods": length,
        "window": window,
        "modes_per_period": per,
        "ring": ring,
        "energy": {"real": z.real, "imag": z.imag},
        "required_bytes": needed,
        "max_bytes": options["max_bytes"],
    }
    _expect(audit["plan"], plan, "BDD cutoff basis plan")
    if needed > options["max_bytes"]:
        _require(audit.keys() == {"plan", "status"} and audit["status"] == "budget", "BDD basis budget")
        return {"status": "budget", "required_bytes": needed, "unverified": ["basis_blocks"]}
    fields = {
        "status",
        "plan",
        "blocks",
        "residual",
        "closure",
        "maximum_mode_loss",
        "projection_loss",
        "length_effect",
        "discarded",
        "projection",
        "total",
    }
    _require(set(audit) == fields, "BDD cutoff basis fields")
    _, base, q, potential, diagonal, links, ends = _geometry(src)
    # Моды от H(k=0, U=0). Для паспортных потерь локализуем их диагонализацией PzP.
    h0, rows = _system(base, links, ends, window)
    basis = np.linalg.eigh(h0)[1][:, :modes]
    widths = np.tile(_widths(src["passport"]), window)
    centres = np.cumsum(widths) - 0.5 * widths
    localized = basis @ np.linalg.eigh(basis.T @ (centres[:, None] * basis))[1]
    pieces = localized.reshape(window, nz, modes)
    losses = pieces - q @ (q.T @ pieces)
    projection_loss = float(norm(losses) / norm(pieces))
    maximum = float(norm(losses, axis=(0, 1)).max())
    _check(audit["projection_loss"], projection_loss, "projection_loss", atol=1e-10)
    _check(audit["maximum_mode_loss"], maximum, "maximum_mode_loss", atol=1e-10)
    d = diagonal[:, ring - 1] + potential
    h, _ = _system(d, links, ends, window)
    full_window, rw = _block(d, links, ends, window, z)
    full_chain, rc = (full_window, rw) if length == window else _block(d, links, ends, length, z)
    restricted = basis[rows]
    x, rm = _solve(z * np.eye(modes) - basis.T @ h @ basis, restricted.T)
    retained = restricted @ x
    projected = q @ (q.T @ retained @ q) @ q.T
    states = {"full_chain": full_chain, "full_window": full_window, "retained": retained, "projected": projected}
    _require(audit["blocks"].keys() == states.keys(), "BDD cutoff basis blocks")
    scale = norm(full_chain)
    for name, block in states.items():
        _check(audit["blocks"][name], block, "basis " + name)
    delta = {
        "length_effect": full_chain - full_window,
        "discarded": full_window - retained,
        "projection": retained - projected,
        "total": full_chain - projected,
    }
    closure = float(norm(delta["total"] - delta["length_effect"] - delta["discarded"] - delta["projection"]) / scale)
    residual = max(rc, rw, rm)
    _error_fields(audit, {"closure": closure, "residual": residual}, "basis")
    status = "ok" if residual <= 1e-10 and closure <= 1e-12 else "unresolved"
    saved_ok = audit["residual"] <= 1e-10 and audit["closure"] <= 1e-12
    _require(audit["status"] == status and saved_ok == (status == "ok"), "BDD cutoff basis status")
    return dict(
        status=status,
        ring=ring,
        frequency=options["frequency"],
        residual=residual,
        closure=closure,
        projection_loss=projection_loss,
        maximum_mode_loss=maximum,
        required_bytes=needed,
        **{k: _loss(v, scale, audit[k], k) for k, v in delta.items()},
    )


def _axis(axis, nodes, weights, bounds, lower, upper, limit, radial):
    """Численные меры dE и d(κ²)/(4π) на внешних панелях Гаусса."""
    a, b = bounds
    _require(len(nodes) <= limit and a < b, "BDD cutoff axis limits")

    def panels(rows, edge, sign):
        out = []
        size = 0
        for other, order in rows:
            _require(
                type(order) is int
                and 2 <= order <= 128
                and type(other) is float
                and math.isfinite(other)
                and sign * (other - edge) > 0,
                "BDD cutoff panel",
            )
            size += order
            _require(size + len(nodes) <= limit, "BDD cutoff node budget")
            x, w = np.polynomial.legendre.leggauss(order)
            lo, hi = sorted((edge, other))
            if radial:
                area = (hi - lo) * (hi + lo)
                out.append((np.sqrt(lo**2 + area * (x + 1) / 2), area * w / (8 * math.pi)))
            else:
                out.append((lo + (hi - lo) * (x + 1) / 2, (hi - lo) * w / 2))
            edge = other
        return out, edge, size

    left, start, offset = panels(lower, a, -1)
    right, stop, extra = panels(upper, b, 1)
    inner = np.arange(offset, offset + len(nodes))
    _require(offset + len(nodes) + extra <= limit, "BDD cutoff node budget")
    _same(axis["bounds"], bounds, "BDD cutoff inner bounds", atol=2e-14)
    _same(axis["limits"], [start, stop], "BDD cutoff limits", atol=2e-14)
    _check(axis["inner"], inner + 1, "inner indices")
    parts = [*reversed(left), (nodes, weights), *right]
    for i, key in enumerate(("nodes", "weights")):
        v = axis[key]
        ref = np.concatenate([p[i] for p in parts])
        _require(
            isinstance(v, np.ndarray)
            and v.dtype.kind == "f"
            and v.shape == ref.shape
            and np.array_equal(v[inner], parts[len(left)][i]),
            "BDD cutoff inner " + key,
        )
        _same(v, ref, "BDD cutoff " + key, atol=5e-14, rtol=2e-12)
    _require(np.all(np.diff(axis["nodes"]) > 0.0) and np.all(axis["weights"] > 0.0), "BDD cutoff measure")
    expected = (stop**2 - start**2) / (4 * math.pi) if radial else stop - start
    _same(axis["weights"].sum(), expected, "BDD cutoff total measure", rtol=512 * _EPS)
    return len(axis["nodes"])


def _source_axis(src, replay, axes, base):
    """Вложенные узлы по радиусу и площади колец до добавления внешних панелей."""
    opts = replay["control"]
    factor = opts.get("k_prime_subdivisions", 1)
    _require(type(factor) is int and factor >= 1, "BDD cutoff k_prime_subdivisions")
    if factor == 1:
        _require("k_prime_grid" not in replay, "BDD cutoff unexpected k_prime_grid")
        return base["nodes"], base["weights"]
    p, cfg = src["passport"], src["configuration"]
    _require(p["radial_method"] == "annular" and "gauss_edges" not in cfg, "BDD cutoff annular k_prime")
    inner = 1 + (len(base["nodes"]) - 1) * factor
    axis = axes["k_prime"]
    count = len(axis["nodes"])
    _require(inner <= count <= opts["max_nodes"], "BDD cutoff k_prime node budget")
    reserved = 128 * (count + sum(cfg["cells"]) + len(p["energy_meV"]) + cfg["angles"] + cfg["qz_nodes"])
    recipe = {"source": "Solver.build_grids", "method": "annular", "inner_nodes": inner, "reserved_bytes": reserved}
    _require(identical(replay["k_prime_grid"], recipe) and reserved <= opts["max_bytes"], "BDD cutoff k_prime_grid")
    # Julia range и numpy.linspace могут различаться на единицы последнего разряда.
    # Грани вычисляем по фактическим узлам. Веса проверяем побитово в _axis.
    nodes = axis["nodes"][:inner]
    stop = base["nodes"][-1]
    _same(nodes, np.linspace(0.0, stop, inner), "BDD cutoff k_prime nodes", rtol=16 * _EPS)
    _same(nodes[::factor], base["nodes"], "BDD cutoff nested k_prime", rtol=16 * _EPS)
    faces = np.r_[0.0, (nodes[1:] + nodes[:-1]) / 2, stop]
    weights = np.diff(faces * faces) / (4 * math.pi)
    return nodes, weights


def _axes(src, replay, axes):
    opts = replay["control"]
    limit = opts["max_nodes"]
    _require(type(limit) is int and limit > 0, "BDD cutoff max_nodes")
    base = src["bdd_layout"]["axes"]
    w = src["bdd_applied"]["window"]["working"]
    widths = [w["edges"][0], w["edges"][-1]]
    sizes = {
        "energy": _axis(axes["energy"], w["nodes"], w["weights"], widths, opts["lower"], opts["upper"], limit, False)
    }
    for key in ("k", "k_prime"):
        a = base[key]
        _require(a["measure"] == "k_dk_over_2pi", "BDD cutoff radial measure")
        nodes, weights = _source_axis(src, replay, axes, a) if key == "k_prime" else (a["nodes"], a["weights"])
        end = float(annular_faces(nodes, weights)[-1])
        sizes[key] = _axis(axes[key], nodes, weights, [0.0, end], [], opts[key], limit, True)
    _require(
        identical(sizes, replay["nodes"]) and identical(base["k"], base["k_prime"]), "BDD cutoff original source grid"
    )
    indices = 1 + opts.get("k_prime_subdivisions", 1) * np.arange(len(base["k"]["nodes"]))
    _check(axes["indices"], indices, "source mapping")
    return sizes


def _operator_bytes(t, src, nk):
    cfg, p = src["configuration"], src["passport"]
    if nk == cfg["rings"]:
        return 0
    z, r, groups = sum(cfg["cells"]), cfg["rank"], len(p["acoustic"]["emission"])
    ne, interfaces = len(p["energy_meV"]), len(p["interfaces_nm"])
    if "bdd_quadrature" in cfg:
        rules = src["bdd_layout"]["quadrature"]["controls"]
        qz = rules["lo_qz"]["maximum"]
        angle = max(v["maximum"] for k, v in rules.items() if k != "lo_qz")
    else:
        qz = 0 if p["lo_longitudinal"] == "continuum" else cfg["qz_nodes"]
        angle = max(24, cfg["angles"], cfg.get("la_nangle", 32), cfg.get("la_order", 16))
    workers = min(t["environment"]["julia_threads"], nk)
    _require(type(workers) is int and workers > 0, "BDD cutoff operator threads")
    _, estimate = operator_storage(
        z, r, nk, ne, groups, workers, interfaces, qz, angle, len(src["matsubara"]["indices"]), cfg["matsubara_grid"],
        local_product=cfg.get("ifr_vertex") == "local_product",
        periodic_debye=cfg.get("impurity_model") == "periodic_debye"
    )
    return estimate["required_bytes"]


def _tail_bytes(src, sizes, count):
    cfg, p = src["configuration"], src["passport"]
    z, r = sum(cfg["cells"]), cfg["rank"]
    m = z * cfg["bdd_periods"]
    ns, nt = sizes["k_prime"], sizes["k"]
    groups, interfaces = len(p["acoustic"]["emission"]), len(p["interfaces_nm"])
    solve = 16 * (6 * m * m + 12 * m * z)
    states = 8 * (ns + nt) * ((r + 6) * m + 16 * r * r + 5 * z)
    covariance = 8 * z * z * (groups + 2) * (ns * (ns + 1) // 2)
    buffers = 16 * (ns * (z * z + 24 * r * r + interfaces) + 8 * z * z)
    result = 16 * r * r * cfg["rings"] * count * 36
    return solve + states + covariance + buffers + result


def _operator(t, src, axis):
    """Пересобрать вершины с мерой k′, даже когда число внешних k и k′ совпало."""
    cfg = src["configuration"] | {"rings": len(axis["nodes"])}
    p = src["passport"]
    p = p | {"k_nm_inv": (axis["nodes"] / (p["L0_m"] * 1e9)).tolist(), "radial_weights": axis["weights"].tolist()}
    separate = "bdd_quadrature" in cfg and cfg["rings"] != src["configuration"]["rings"]
    _require(("source_quadrature" in t) == separate, "BDD cutoff source quadrature")
    if not separate:
        return p, operator_source(src)
    q = t["source_quadrature"]
    _require(type(q["accepted"]) is bool, "BDD cutoff source acceptance")
    orders = q["applied"]
    a = p["acoustic"] | {
        "workers": min(cfg["rings"], t["environment"]["julia_threads"]),
        "order": orders["la_qz"],
        "nangle": orders["la_angle"],
        "phase_limit": orders["phase_limit"],
    }
    p = p | {"acoustic": a, "longitudinal_quadrature": q["axes"]["lo_longitudinal"]}
    layout = src["bdd_layout"]
    k = layout["axes"]["k"] | {"nodes": axis["nodes"].tolist(), "weights": axis["weights"].tolist()}
    extended = layout | {"axes": layout["axes"] | {"k": k, "k_prime": k}, "quadrature": q["plan"]}
    status = src["matsubara"]["status"] if q["accepted"] else "quadrature_unresolved"
    trial = src | {
        "passport": p,
        "configuration": cfg,
        "bdd_layout": extended,
        "matsubara": src["matsubara"] | {"status": status},
        "bdd_applied": {"quadrature": q},
    }
    verify_quadrature(trial, planned=False, expect=_expect)
    _require(q["plan"]["required_bytes"] == _operator_bytes(t, src, cfg["rings"]), "BDD cutoff operator size")
    return p, operator_source(trial) if q["accepted"] else None


def _regions(points, axis):
    a, b = axis["bounds"]
    lo, hi = axis["limits"]
    return np.select([points < lo, points < a, points <= b, points <= hi], [4, 2, 1, 3], 5)


def _quadrature(axis, energy, y, height, saved):
    """Точный интеграл ядра Пуассона и его выборка одной и той же мерой dE."""
    a, b = axis["bounds"]
    lo, hi = axis["limits"]
    region = _regions(axis["nodes"], axis)
    exact, sampled = [], []
    for j, (left, right) in enumerate(((a, b), (lo, a), (b, hi)), 1):
        mass = np.arctan2(height * (right - left), height**2 + (left - energy) * (right - energy)) / math.pi
        mask = region == j
        x, w = axis["nodes"][mask], axis["weights"][mask]
        rule = np.zeros_like(energy)
        for start in range(0, len(x), 256):
            section = slice(start, start + 256)
            kernel = height / (math.pi * (height**2 + (x[section, None] - energy) ** 2))
            rule += w[section] @ kernel
        exact.append((y * mass) @ y.T)
        sampled.append((y * rule) @ y.T)
    exact, sampled = np.stack(exact, axis=-1), np.stack(sampled, axis=-1)
    deviation = float(norm(sampled - exact))
    _check(saved["height"], height, "probe height")
    _check(saved["exact"], exact, "Poisson mass")
    _check(saved["sampled"], sampled, "Poisson rule")
    _check(saved["error"], deviation, "Poisson error")
    return deviation


def _spectrum(h, rows, frame, axis, probes, kt, record):
    energy, states = np.linalg.eigh(h)
    y = frame.T @ states[rows]
    _check(record["energy"], energy, "poles")
    # Столбцы вещественных собственных векторов определены с точностью до знака.
    actual = _values(record["Y"], y.shape)
    sign = np.where(np.sum(actual * y, axis=0) < 0, -1.0, 1.0)
    # Ошибка отдельного столбца обратно пропорциональна зазору. Даже для
    # близких полюсов требуем совпадения матричных моментов и резольвенты.
    gaps = np.diff(energy)
    nearest = np.minimum(np.r_[np.inf, gaps], np.r_[gaps, np.inf])
    uncertainty = 32 * _EPS * max(1.0, abs(energy).max())
    _require(
        actual.dtype.kind == "f"
        and np.all(norm(actual - sign * y, axis=0) <= 1e-10 + uncertainty / np.maximum(nearest, uncertainty)),
        "BDD cutoff projected residues",
    )
    residual = float(np.max(abs(h @ states - states * energy)))
    region = _regions(energy, axis)
    _check(record["regions"], region, "pole regions")
    x = (energy - probes[0].real) / kt
    exp = np.exp(-abs(x))
    # Оба множителя считаем напрямую и на экспоненциально малых хвостах.
    f = np.where(x > 0, exp, 1.0) / (1 + exp)
    empty = np.where(x > 0, 1.0, exp) / (1 + exp)
    _same(record["F"], np.stack([f, empty], axis=1), "BDD cutoff Fermi", rtol=2e-10, atol=1e-300)
    occupied, mass = [], []
    for j in range(1, 6):
        mask = region == j
        occupied.append(states[rows, mask] ** 2 @ f[mask])
        mass.append(y[:, mask] @ y[:, mask].T)
    occupied, mass = np.stack(occupied, axis=-1), np.stack(mass, axis=-1)
    _check(record["mass"], mass, "region mass")
    _check(record["occupied"], occupied, "region occupied")
    support = np.zeros((len(h), frame.shape[1]))
    support[rows] = frame
    hp = h @ support
    direct = [np.eye(frame.shape[1]), support.T @ hp, hp.T @ hp]
    errors = []
    for j, (saved, value) in enumerate(zip(record["moments"], direct, strict=True)):
        moment = (y * energy**j) @ y.T
        _check(saved, moment, f"moment {j}")
        _check((actual * record["energy"] ** j) @ actual.T, moment, f"residue moment {j}")
        errors.append(float(norm(moment - value) / max(1.0, norm(value))))
    _check(record["error"], errors, "moment errors", atol=1e-11)
    _require(min(record["error"]) >= 0.0, "BDD cutoff moment error sign")
    dispersion = 0.0
    for z in probes:
        resolved = support.T @ np.linalg.solve(z * np.eye(len(h)) - h, support)
        spectral = (y / (z - energy)) @ y.T
        _check((actual / (z - record["energy"])) @ actual.T, resolved, "residue dispersion")
        dispersion = max(dispersion, float(norm(spectral - resolved) / max(1.0, norm(resolved))))
    _error_fields(record, {"dispersion": dispersion, "residual": residual}, "poles")
    quadrature = _quadrature(axis, energy, y, probes[0].imag, record["quadrature"])
    return {
        "energy": energy,
        "y": y,
        "f": f,
        "empty": empty,
        "region": region,
        "occupied": occupied,
        "quadrature": quadrature,
        "dispersion": dispersion,
        "eigen_residual": residual,
        "moments": max(errors),
    }


def _spectra(src, axes, probes, audit, geometry):
    _, _, frame, u, diagonal, links, ends = geometry
    cfg, kt = src["configuration"], src["matsubara"]["kT"]
    inner = axes["k"]["nodes"][: cfg["rings"]]
    _require(len(inner) >= 2, "BDD cutoff radial support")
    slope = (diagonal[:, -1] - diagonal[:, 0]) / (inner[-1] ** 2 - inner[0] ** 2)
    _require(np.all(slope > 0.0), "BDD cutoff transverse mass")

    def read(label):
        nodes = axes[label]["nodes"]
        tag = "target" if label == "k" else "source"
        positions = range(len(inner)) if label == "k" else axes["indices"] - 1
        shared = {index: i for i, index in enumerate(positions)}
        states = []
        for j, (k, row) in enumerate(zip(nodes, audit[tag], strict=True)):
            d = diagonal[:, 0] + (k**2 - inner[0] ** 2) * slope
            if j in shared:
                _same(d, diagonal[:, shared[j]], "BDD cutoff transverse diagonal", atol=1e-12)
                d = diagonal[:, shared[j]]
            h, rows = _system(d + u, links, ends, cfg["bdd_periods"])
            states.append(_spectrum(h, rows, frame, axes["energy"], probes, kt, row))
        return states

    target, source = read("k"), read("k_prime")
    profile = np.zeros((len(frame), 5, 2))
    for j, s in enumerate(target):
        profile[:, :, int(j >= len(inner))] += axes["k"]["weights"][j] * s["occupied"]
    _check(audit["profile"], profile, "occupied radial profile")
    return target, source, profile


def _response(state, probes, shift, kt, inner, frequency):
    """Матрица на единице, на iR и в каждой из пяти областей источника."""
    energy, y = state["energy"], state["y"]
    f, b = state["f"], state["empty"]
    decay = math.exp(-shift / kt)
    z = np.r_[1j * frequency, probes][:, None] - energy
    w = ((f + decay * b) / (z + shift) + (b + decay * f) / (z - shift)) / (1 + decay)
    region = state["region"]
    group = np.where(region >= 4, 4, (region != 1).astype(int) + (0 if inner else 2))
    parts = w[1:, None, :] * (group == np.arange(5)[:, None])
    out = np.empty((2 + len(probes) * 5, y.shape[0], y.shape[0]), dtype=complex)
    out[0] = np.eye(len(y))
    out[1] = (y * w[0]) @ y.T
    out[2:] = (y * parts.reshape(-1, 1, len(energy))) @ y.T
    return out


def _terms(src, operator, geometry, axis, source, probes, audit):
    measure, _, q, *_ = geometry
    p, descriptor = operator
    r, n = q.shape[1], src["configuration"]["rings"]
    kt, step = src["matsubara"]["kT"], measure[2]
    omega = p["lo_meV"] / (1e3 * p["E0_eV"])
    radius = max(max(abs(row["energy"])) for row in source) + max(omega, step * p["acoustic"]["shifts"])
    frequency = math.ldexp(max(1.0, radius), 22)
    incoming = (*measure[:3], np.asarray(axis["weights"]))
    shifts, rough, alloy = _vertices(p, src["configuration"], incoming, q, kt, 1, source=descriptor)
    inner = len(axis["inner"])
    # Вложенные узлы идут с постоянным шагом. Срез не копирует матрицу
    # ковариаций по всем парам радиусов при каждой смене канала.
    stride = int(audit["axes"]["indices"][1] - 1)
    shared = slice(0, inner, stride)
    result = np.zeros((n, 2 + 5 * len(probes), r, r, 5), complex)
    for i, (m, _, kernel) in enumerate(shifts):
        # Действие II, затем LO и все ненулевые группы LA, включая m=0.
        channel = 2 if i == 0 else 0 if i == 1 else 1
        shift = omega if channel == 0 else m * step
        x = np.stack([_response(s, probes, shift, kt, j < inner, frequency) for j, s in enumerate(source)])
        lifted = q @ x @ q.T
        # Входящая мера уже умножена на ковариацию. Выходы только для старых k.
        value = np.einsum("ijab,jeab->ieab", kernel[shared], lifted)
        result[..., channel] += q.T @ value @ q
        if i == 0:
            result[..., 3] = _sites(x, *rough)[shared]
            result[..., 4] = _sites(x, *alloy)
    # Отдельный высокочастотный контроль 1/z по каждому каналу и кольцу.
    coefficient = result[:, 0].real.transpose(1, 2, 0, 3)
    measured = -frequency * result[:, 1].imag.transpose(1, 2, 0, 3)
    error = float(np.max(norm(measured - coefficient, axis=(0, 1)) / np.maximum(1.0, norm(coefficient, axis=(0, 1)))))
    moment = audit["sigma_moment"]
    _check(moment["coefficient"], coefficient, "sigma moment coefficient")
    _check(moment["measured"], measured, "sigma moment measured")
    _same(moment["frequency"], frequency, "BDD cutoff sigma moment frequency")
    _error_fields(moment, {"error": error}, "sigma moment")
    terms = result[:, 2:].reshape(n, len(probes), 5, r, r, 5).transpose(3, 4, 1, 0, 5, 2)
    _check(audit["terms"], terms, "scattering terms")
    return terms, error


def _causality(matrix):
    reciprocal = float(abs(matrix - matrix.T).max() / max(1.0, abs(matrix).max()))
    floor = float(np.linalg.eigvalsh(0.5j * (matrix - matrix.conj().T))[0])
    _require(reciprocal <= 1e-10 and floor >= -1e-10, "BDD cutoff reciprocity or causality")
    return reciprocal, floor


def _rebuild(geometry, periods, probes, terms, saved):
    _, _, q, u, diagonal, links, ends = geometry
    # Меняем Σ на всех периодах. Повторно обращаем полную цепь при исходной U.
    sums = np.cumsum(terms.sum(axis=4), axis=4)
    sigma = sums[..., [0, 3, 4]]
    _check(saved["sigma"], sigma, "rebuild sigma")
    green = np.empty_like(sigma)
    residual = reciprocity = 0.0
    floor = math.inf
    for ring, d in enumerate(diagonal.T):
        for e, z in enumerate(probes):
            for variant in range(3):
                key = (slice(None), slice(None), e, ring, variant)
                a = sigma[key]
                block, error = _block(d + u, links, ends, periods, z, q @ a @ q.T)
                g = green[key] = q.T @ block @ q
                residual = max(residual, error)
                for matrix in (a, g):
                    gap, low = _causality(matrix)
                    reciprocity = max(reciprocity, gap)
                    floor = min(floor, low)
    _check(saved["green"], green, "rebuild Green")
    delta_sigma = (sigma[..., 1] - sigma[..., 0]).real
    delta_green = green[..., 1] - green[..., 0]
    _check(saved["delta_real_sigma"], delta_sigma, "signed delta Re Sigma")
    _check(saved["delta_green"], delta_green, "signed delta Green")
    _check(saved["min_psd"], floor, "rebuild min_psd")
    _error_fields(saved, {"residual": residual, "reciprocity": reciprocity}, "rebuild")
    return {"residual": residual, "reciprocity": reciprocity, "min_psd": floor}, {
        "delta_real_sigma_min": float(delta_sigma.min()),
        "delta_real_sigma_max": float(delta_sigma.max()),
        "delta_green_norm": float(norm(delta_green)),
        "uncovered_green_norm": float(norm(green[..., 2] - green[..., 1])),
    }


def _tails(t, src, audit, probes):
    replay, axes = t["replay"], audit["axes"]
    sizes = _axes(src, replay, axes)
    cost = _operator_bytes(t, src, sizes["k_prime"])
    _require(identical(audit["operator_bytes"], cost), "BDD cutoff operator budget")
    grid = replay.get("k_prime_grid", {})
    reserved = grid.get("reserved_bytes", 0)
    remaining = replay["control"]["max_bytes"] - cost - reserved
    extensions = {key: bool(replay["control"][key]) for key in ("lower", "upper", "k", "k_prime")}
    out = {
        "nodes": sizes,
        "operator_bytes": cost,
        "frequencies": replay["control"]["frequencies"],
        "extensions": extensions,
    }
    if grid:
        out["k_prime_grid"] = grid | {"subdivisions": replay["control"]["k_prime_subdivisions"]}
    base = {"axes", "status", "operator_bytes"}
    if remaining < 0:
        _require(
            set(audit) == base and audit["status"] == "budget" and "source_quadrature" not in t,
            "BDD cutoff missing source operator",
        )
        return dict(out, status="budget", unverified=["source_operator", "pole_spectrum", "rebuild"])
    operator = _operator(t, src, axes["k_prime"])
    if operator[1] is None:
        _require(set(audit) == base and audit["status"] == "unresolved", "BDD cutoff source unresolved")
        return dict(out, status="unresolved", unverified=["source_quadrature", "pole_spectrum", "rebuild"])
    needed = _tail_bytes(src, sizes, len(probes))
    out["required_bytes"] = reserved + cost + needed
    _require(
        identical(audit["budget"], {"required_bytes": needed, "max_bytes": remaining})
        and audit["physical_validation"] == "pending",
        "BDD cutoff tail budget",
    )
    base.update(("physical_validation", "budget"))
    if remaining < needed:
        _require(set(audit) == base and audit["status"] == "budget", "BDD cutoff tail budget status")
        return dict(out, status="budget", unverified=["pole_spectrum", "rebuild"])
    fields = {
        "regions",
        "channels",
        "contributions",
        "variants",
        "check",
        "probes",
        "target",
        "source",
        "profile",
        "terms",
        "sigma_moment",
        "rebuild",
    }
    _require(
        set(audit) == base | fields
        and audit["regions"] == _REGIONS
        and audit["contributions"] == _PARTS
        and audit["channels"] == _CHANNELS
        and audit["variants"] == _VARIANTS,
        "BDD cutoff labels",
    )
    _check(audit["probes"], probes, "thermal probes")
    lo, hi = axes["energy"]["bounds"]
    _require(lo <= probes[0].real <= hi, "BDD cutoff probe outside working window")
    geometry = _geometry(src)
    target, source, profile = _spectra(src, axes, probes, audit, geometry)
    terms, moment = _terms(src, operator, geometry, axes["k_prime"], source, probes, audit)
    checks, changes = _rebuild(geometry, src["configuration"]["bdd_periods"], probes, terms, audit["rebuild"])
    checks["sigma_moment"] = moment
    for name in ("moments", "dispersion", "eigen_residual"):
        checks[name] = max(s[name] for s in target + source)
    _check(audit["check"]["min_psd"], checks["min_psd"], "minimum PSD")
    errors = {k: v for k, v in checks.items() if k != "min_psd"}
    _error_fields(audit["check"], errors, "tails")
    _require(
        set(audit["check"]) == checks.keys()
        and audit["check"]["min_psd"] >= -1e-10
        and audit["check"]["reciprocity"] <= 1e-10,
        "BDD cutoff causality",
    )
    status = "conditional" if max(errors.values()) <= 1e-10 else "unresolved"
    saved_ok = max(audit["check"][k] for k in errors) <= 1e-10
    _require(audit["status"] == status and saved_ok == (status == "conditional"), "BDD cutoff tail status")
    # Ошибка квадратуры пробы и оставшееся покрытие полосы не входят в статус Solver.
    counts = {
        name: {
            region: int(sum(np.count_nonzero(s["region"] == j) for s in rows)) for j, region in enumerate(_REGIONS, 1)
        }
        for name, rows in (("target", target), ("source", source))
    }
    if "source_quadrature" in t:
        out["independent_adaptation_bounds"] = False
    return dict(
        out,
        status=status,
        check=checks,
        **changes,
        poles=counts,
        panel_mass_error=max(s["quadrature"] for s in target + source),
        occupied_by_region={key: profile[:, j].sum(axis=0).tolist() for j, key in enumerate(_REGIONS)},
        occupation_axes=["inner_k", "outer_k"],
        contribution_norms={key: float(norm(terms[..., j])) for j, key in enumerate(_PARTS)},
        max_term_error=float(abs(audit["terms"] - terms).max()),
    )


def _controls(t, src):
    replay, env = t["replay"], t["environment"]
    mode, cfg, opts = replay["mode"], src["configuration"], replay["control"]
    _require(
        mode in ("basis", "tails")
        and replay["state"] == "prepared"
        and replay["controls"] == []
        and "step" not in replay
        and t["physical_validation"] == "pending",
        "BDD cutoff request",
    )
    for key in ("configuration", "hartree_meV", "mu_meV", "bdd_layout", "bdd_applied"):
        _require(identical(t[key], src[key]), "BDD cutoff input " + key)
    for key in ("E0_eV", "L0_m", "lo_meV", "faces_nm", "interfaces_nm", "k_nm_inv", "radial_weights"):
        _require(identical(t["passport"][key], src["passport"][key]), "BDD cutoff passport " + key)
    nz, r, nk = sum(cfg["cells"]), cfg["rank"], cfg["rings"]
    length = len(src["bdd_applied"]["window"]["working"]["nodes"])
    limit = opts["max_bytes"]
    disk = 14 * 16 * r * r * length * nk + 16 * nz + 2**20 + limit
    memory = env["required_memory_bytes"] + limit
    _require(
        type(limit) is int
        and limit >= 0
        and replay["required_disk_bytes"] == disk <= env["available_disk_bytes"]
        and replay["required_memory_bytes"] == memory <= env["additional_safe_bytes"],
        "BDD cutoff resources",
    )
    if mode == "basis":
        _require(
            set(opts) == {"max_bytes", "ring", "frequency"} and type(opts["ring"]) is int and 1 <= opts["ring"] <= nk,
            "BDD cutoff ring",
        )
        indices = [opts["frequency"]]
    else:
        _require(
            set(opts) - {"k_prime_subdivisions"}
            == {"max_bytes", "max_nodes", "lower", "upper", "k", "k_prime", "frequencies"},
            "BDD cutoff panels",
        )
        indices = opts["frequencies"]
    b = src["matsubara"]
    omega, mu = b["omega"], b["history"][-1]["mu"]
    _require(
        t["mu"] == mu
        and isinstance(indices, list)
        and indices
        and all(type(i) is int and 1 <= i <= len(omega) and omega[i - 1] > 0.0 for i in indices)
        and len(set(indices)) == len(indices),
        "BDD cutoff thermal frequencies",
    )
    return mode, opts, np.asarray([complex(mu, omega[i - 1]) for i in indices])


def verify_cutoffs(t, src, audit) -> dict:
    """Сверить численный контроль представления при фиксированной тепловой опоре."""
    try:
        mode, options, probes = _controls(t, src)
        if mode == "basis":
            out = _basis(src, options, audit, complex(probes[0]))
            scope = "open_chain_at_fixed_potential"
        else:
            out = _tails(t, src, audit, probes)
            scope = "single_thermal_update_at_fixed_potential"
        return dict(
            out,
            scope=scope,
            physical_validation="pending",
            complete=out["status"] in ("ok", "conditional"),
            limitations=["finite_chain", "selected_frequencies", "no_grid_convergence"],
        )
    except (KeyError, TypeError, IndexError, AttributeError, ArithmeticError, np.linalg.LinAlgError) as error:
        raise ValueError(f"malformed BDD cutoff measurement: {error}") from error
