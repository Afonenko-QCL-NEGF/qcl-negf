"""Спектр трёх ячеек известен точно. Все пять областей дают вклад в Σ."""

import json
import math
from copy import deepcopy

import numpy as np
import pytest
from qcl_negf_results import equilibrium_bdd_cutoffs as cutoff


def _inputs(mode, cells, periods):
    cfg = {
        "cells": [cells],
        "rank": 1,
        "rings": 2,
        "modes": 1,
        "periods": 3,
        "bdd_periods": periods,
        "angles": 8,
        "qz_nodes": 9,
        "matsubara_grid": "standard",
    }
    p = {
        "L0_m": 1e-9,
        "E0_eV": 0.1,
        "lo_meV": 100.0,
        "interfaces_nm": [0.0],
        "energy_meV": [-25.0, 25.0],
        "refinement": {},
        "faces_nm": list(range(cells + 1)),
        "lo_longitudinal": "axis",
        "acoustic": {"emission": [0.5, 1.0], "shifts": 1},
    }
    k = {"measure": "k_dk_over_2pi", "nodes": [0.0, 1.0], "weights": (np.array([0.25, 0.75]) / (4 * np.pi)).tolist()}
    p.update(k_nm_inv=k["nodes"], radial_weights=k["weights"])
    working = {"nodes": [-0.125, 0.125], "weights": [0.25, 0.25], "edges": [-0.25, 0.0, 0.25]}
    b = {"kT": 1.0, "omega": [1.0], "history": [{"mu": 0.0}], "indices": list(range(106))}
    src = {
        "configuration": cfg,
        "passport": p,
        "hartree_meV": [0.0] * cells,
        "mu_meV": 0.0,
        "matsubara": b,
        "bdd_layout": {"axes": {"k": k, "k_prime": k}},
        "bdd_applied": {"window": {"working": working}},
        "source_identity": {},
    }
    opts = {"max_bytes": 2**28}
    if mode == "basis":
        opts.update(frequency=1, ring=2)
    else:
        opts.update(
            frequencies=[1],
            k=[[math.sqrt(2.0), 2]],
            k_prime=[[math.sqrt(3.0), 4]],
            lower=[[-0.5, 2]],
            upper=[[1.25, 2]],
            max_nodes=10,
        )
    replay = {
        "control": opts,
        "mode": mode,
        "state": "prepared",
        "controls": [],
        "required_disk_bytes": 14 * 16 * 4 + 16 * cells + 2**20 + opts["max_bytes"],
        "required_memory_bytes": 1000 + opts["max_bytes"],
    }
    env = {
        "julia_threads": 2,
        "required_memory_bytes": 1000,
        "additional_safe_bytes": 2**30,
        "available_disk_bytes": 2**30,
    }
    return dict(deepcopy(src), replay=replay, environment=env, physical_validation="pending", mu=0.0), src


def _budget(t, limit):
    replay = t["replay"]
    control = replay["control"]
    for field in ("required_memory_bytes", "required_disk_bytes"):
        replay[field] += limit - control["max_bytes"]
    control["max_bytes"] = limit


@pytest.fixture
def basis(monkeypatch):
    t, src = _inputs("basis", 2, 5)
    frame = np.array([[0.8], [0.6]])
    diagonal = np.array([[0.0, 0.25], [1.0, 1.5]])
    u = np.zeros(2)
    geometry = (None, diagonal[:, 0], frame, u, diagonal, np.array([-0.3]), [-0.1, 0.0, 0.0])
    monkeypatch.setattr(cutoff, "_geometry", lambda _: geometry)

    def h(k, length):
        links = np.tile([-0.3, -0.1], length)[:-1]
        return np.diag(np.tile(diagonal[:, k], length)) + np.diag(links, 1) + np.diag(links, -1)

    def green(n):
        return np.linalg.inv(1j * np.eye(2 * n) - h(1, n))[n - 1 : n + 1, n - 1 : n + 1]

    modes = np.linalg.eigh(h(0, 3))[1][:, :3]
    modes = modes @ np.linalg.eigh(modes.T @ np.diag(np.arange(6)) @ modes)[1]
    projector = frame @ frame.T
    loss = np.kron(np.eye(3), np.eye(2) - projector) @ modes
    inverse = np.linalg.inv(1j * np.eye(3) - modes.T @ h(1, 3) @ modes)
    retained = modes[2:4] @ inverse @ modes[2:4].T
    projected = projector @ retained @ projector
    chain, window = green(5), green(3)
    blocks = {"full_chain": chain, "full_window": window, "retained": retained, "projected": projected}
    plan = {
        "cells": 2,
        "rank": 1,
        "ring": 2,
        "periods": 5,
        "window": 3,
        "modes_per_period": 1,
        "energy": {"real": 0.0, "imag": 1.0},
        "required_bytes": 16 * (160 + 120 + 108 + 54 + 96),
        "max_bytes": 2**28,
    }
    audit = {
        "status": "ok",
        "blocks": blocks,
        "plan": plan,
        "closure": 0.0,
        "residual": 0.0,
        "projection_loss": float(np.linalg.norm(loss) / math.sqrt(3)),
        "maximum_mode_loss": float(np.linalg.norm(loss, axis=0).max()),
    }
    for key, delta in zip(
        ("length_effect", "discarded", "projection", "total"),
        (chain - window, window - retained, retained - projected, chain - projected),
        strict=True,
    ):
        profile = -np.diag(delta.imag) / np.pi
        audit[key] = {
            "profile": profile.copy(),
            "signed": float(profile.sum()),
            "L1": float(abs(profile).sum()),
            "relative": float(np.linalg.norm(delta) / np.linalg.norm(chain)),
        }
    return t, src, audit


def test_window_modes_and_projection_are_separate(basis):
    out = cutoff.verify_cutoffs(*basis)
    assert out["status"] == "ok" and out["physical_validation"] == "pending"
    assert out["length_effect"]["relative"] > 0.0
    assert out["discarded"]["relative"] > 0.0
    assert out["projection"]["relative"] > 0.0
    net = sum(out[k]["signed"] for k in ("length_effect", "discarded", "projection"))
    assert net == pytest.approx(out["total"]["signed"], abs=1e-12)
    json.dumps(out, allow_nan=False)


@pytest.mark.parametrize(
    "section,key",
    [
        ("blocks", "full_chain"),
        ("blocks", "retained"),
        ("blocks", "projected"),
        ("projection", "profile"),
        ("discarded", "signed"),
        ("length_effect", "relative"),
        ("plan", "window"),
        ("plan", "required_bytes"),
    ],
)
def test_basis_corruption(basis, section, key):
    basis[2][section][key] *= -1
    with pytest.raises(ValueError):
        cutoff.verify_cutoffs(*basis)


def test_basis_budget_has_no_blocks(basis):
    t, src, audit = basis
    _budget(t, 0)
    partial = {"status": "budget", "plan": audit["plan"] | {"max_bytes": 0}}
    result = cutoff.verify_cutoffs(t, src, partial)
    assert result["status"] == "budget" and not result["complete"]
    with pytest.raises(ValueError, match="basis budget"):
        cutoff.verify_cutoffs(t, src, dict(partial, blocks=audit["blocks"]))


def _panel(axis, size, outer):
    x, w = np.polynomial.legendre.leggauss(size)
    area = outer**2 - 1
    return {
        "nodes": np.r_[axis["nodes"], np.sqrt(1 + (x + 1) * area / 2)],
        "weights": np.r_[axis["weights"], w * area / (8 * np.pi)],
        "inner": np.arange(1, len(axis["nodes"]) + 1),
        "bounds": [0.0, 1.0],
        "limits": [0.0, outer],
    }


def _energy():
    shift = math.sqrt(1 / 3)
    return {
        "nodes": np.r_[
            -0.375 - 0.125 * shift, -0.375 + 0.125 * shift, -0.125, 0.125, 0.75 - 0.5 * shift, 0.75 + 0.5 * shift
        ],
        "weights": np.array([0.125, 0.125, 0.25, 0.25, 0.5, 0.5]),
        "inner": np.array([3, 4]),
        "bounds": [-0.25, 0.25],
        "limits": [-0.5, 1.25],
    }


def _pole(x, axis):
    # Две крайние моды несут по 1/2 веса, центральная имеет узел в средней ячейке.
    d = 0.5 * x * x
    energy = d + np.array([-1.0, 0.0, 1.0]) * math.sqrt(1 / 8)
    residue = np.array([0.5, 0.0, 0.5])
    f = 1 / (1 + np.exp(energy))
    regions = np.array(
        [4 if e < -0.5 else 2 if e < -0.25 else 1 if e <= 0.25 else 3 if e <= 1.25 else 5 for e in energy]
    )
    masks = np.arange(1, 6)[:, None] == regions
    exact, sampled = [], []
    for left, right in ((-0.25, 0.25), (-0.5, -0.25), (0.25, 1.25)):
        exact.append(residue @ (np.arctan(right - energy) - np.arctan(left - energy)) / np.pi)
        sampled.append(
            sum(
                w * (residue @ (1 / (1 + (z - energy) ** 2))) / np.pi
                for z, w in zip(axis["nodes"], axis["weights"], strict=True)
                if left < z < right
            )
        )
    rule = {
        "exact": np.array([[exact]]),
        "sampled": np.array([[sampled]]),
        "height": 1.0,
        "error": float(np.linalg.norm(np.subtract(exact, sampled))),
    }
    return {
        "energy": energy,
        "F": np.stack([f, 1 - f], axis=1).tolist(),
        "regions": regions,
        "Y": np.sqrt(residue)[None],
        "mass": (masks @ residue)[None, None],
        "occupied": (masks @ (residue * f))[None],
        "moments": [np.array([[v]]) for v in (1.0, d, d * d + 0.125)],
        "error": [0.0] * 3,
        "residual": 0.0,
        "dispersion": 0.0,
        "quadrature": rule,
    }


# Заданы ковариации одной ячейки, не зависящие от диагонализации.
def _vertices(p, cfg, measure, q, kt, stride, *, source):
    k, wk = np.array(p["k_nm_inv"]), measure[3]
    assert len(k) == len(wk)
    factor = (1 + k[:, None] + k) * wk
    shifts = [(m, None, v * factor[:, :, None, None]) for m, v in ((0, 0.3), (2, 0.1), (0, 0.02), (1, 0.03))]
    return shifts, (q, np.array([0.04]), factor), (q, np.array([0.05]), wk[None])


def _scattering(axes, source):
    coefficients = ((0, 1.0, 0.1), (1, 0.0, 0.02), (1, 0.5, 0.03), (2, 0.0, 0.3), (3, 0.0, 0.04), (4, 0.0, 0.05))
    radius = 2**22 * (1 + source[-1]["energy"][-1])
    terms = np.zeros((1, 1, 1, 2, 5, 5), complex)
    exact = np.zeros((1, 1, 2, 5))
    measured = np.zeros_like(exact)
    for i, current in enumerate((0.0, 1.0)):
        for j, state in enumerate(source):
            k = axes["k_prime"]["nodes"][j]
            for a, shift, v in coefficients:
                weight = v * axes["k_prime"]["weights"][j] * (1 if a == 4 else 1 + current + k)
                exact[0, 0, i, a] += weight
                for m in (0, 2):
                    pole = state["energy"][m]
                    region = state["regions"][m]
                    part = 4 if region in (4, 5) else 2 * int(k > 1) + int(region != 1)
                    factor = 0.5 + (state["F"][m][0] - 0.5) * math.tanh(0.5 * shift)
                    for x, frac in ((pole - shift, factor), (pole + shift, 1 - factor)):
                        terms[0, 0, 0, i, a, part] += 0.5 * weight * frac / (1j - x)
                        measured[0, 0, i, a] += 0.5 * weight * frac / (1 + (x / radius) ** 2)
    moment = {"frequency": radius, "coefficient": exact, "measured": measured, "error": 0.0}
    sigma = np.stack([terms[..., :n].sum(axis=(4, 5)) for n in (1, 4, 5)], axis=-1)
    # В каждом варианте обратная матрица центра равна (z²-2t²)/z.
    z = 1j - np.array([0.0, 0.5])[:, None] - sigma
    g = z / (z * z - 0.125)
    floor = float(min(np.min(-g.imag), np.min(-sigma.imag)))
    rebuild = {
        "sigma": sigma,
        "green": g,
        "delta_green": g[..., 1] - g[..., 0],
        "delta_real_sigma": (sigma[..., 1] - sigma[..., 0]).real,
        "min_psd": floor,
        "residual": 0.0,
        "reciprocity": 0.0,
    }
    return terms, moment, rebuild


@pytest.fixture
def tails(monkeypatch):
    t, src = _inputs("tails", 1, 3)
    measure = (None, None, 0.5, None)
    geometry = (measure, None, np.ones((1, 1)), np.zeros(1), np.array([[0.0, 0.5]]), np.empty(0), [-0.25, 0.0, 0.0])
    monkeypatch.setattr(cutoff, "_geometry", lambda _: geometry)
    monkeypatch.setattr(cutoff, "_vertices", _vertices)
    k = src["bdd_layout"]["axes"]["k"]
    axes = {
        "energy": _energy(),
        "k": _panel(k, 2, math.sqrt(2.0)),
        "k_prime": _panel(k, 4, math.sqrt(3.0)),
        "indices": np.array([1, 2]),
    }
    t["replay"]["nodes"] = {"energy": 6, "k": 4, "k_prime": 6}
    target = [_pole(x, axes["energy"]) for x in axes["k"]["nodes"]]
    source = [_pole(x, axes["energy"]) for x in axes["k_prime"]["nodes"]]
    profile = np.zeros((1, 5, 2))
    for j, state in enumerate(target):
        profile[:, :, int(j >= 2)] += axes["k"]["weights"][j] * state["occupied"]
    terms, moment, rebuild = _scattering(axes, source)
    check = {
        "moments": 0.0,
        "sigma_moment": 0.0,
        "dispersion": 0.0,
        "eigen_residual": 0.0,
        "min_psd": rebuild["min_psd"],
        "reciprocity": 0.0,
        "residual": 0.0,
    }
    audit = {
        "status": "conditional",
        "axes": axes,
        "operator_bytes": 27739248,
        "physical_validation": "pending",
        "budget": {"required_bytes": 9248, "max_bytes": 2**28 - 27739248},
        "check": check,
        "probes": np.array([1j]),
        "target": target,
        "source": source,
        "profile": profile,
        "terms": terms,
        "sigma_moment": moment,
        "rebuild": rebuild,
        "regions": ["inner", "lower", "upper", "below", "above"],
        "channels": ["LO", "acoustic", "impurity", "IFR", "alloy"],
        "contributions": ["inner", "energy", "k_prime", "joint", "uncovered"],
        "variants": ["inner", "extended", "all_energy"],
    }
    return t, src, audit


def test_tail_projection_and_all_sigma_contributions(tails):
    out = cutoff.verify_cutoffs(*tails)
    assert out["status"] == "conditional" and out["physical_validation"] == "pending"
    assert out["nodes"] == {"energy": 6, "k": 4, "k_prime": 6}
    assert out["poles"]["source"]["above"] > 0
    assert min(out["contribution_norms"].values()) > 0
    assert out["panel_mass_error"] > 0 and out["uncovered_green_norm"] > 0
    assert out["max_term_error"] < 1e-14
    json.dumps(out, allow_nan=False)


@pytest.fixture
def nested(tails):
    # k=(0,1), k′=(0,1/2,1) плюс четыре внешних узла. Результат на k=1
    # должен брать третью строку ковариаций, а не вторую.
    t, src, audit = tails
    for data in (t, src):
        data["passport"]["radial_method"] = "annular"
    op = t["replay"]
    op["control"]["k_prime_subdivisions"] = 2
    op["nodes"]["k_prime"] = 7
    reserved = 128 * (7 + 1 + 2 + 8 + 9)
    op["k_prime_grid"] = {
        "source": "Solver.build_grids",
        "method": "annular",
        "inner_nodes": 3,
        "reserved_bytes": reserved,
    }
    axes = audit["axes"]
    k = {"nodes": [0.0, 0.5, 1.0], "weights": np.array([1.0, 8.0, 7.0]) / (64 * np.pi)}
    axes.update(k_prime=_panel(k, 4, math.sqrt(3.0)), indices=np.array([1, 3]))
    source = [_pole(x, axes["energy"]) for x in axes["k_prime"]["nodes"]]
    terms, moment, rebuild = _scattering(axes, source)
    cost = cutoff._operator_bytes(t, src, 7)
    audit.update(source=source, terms=terms, sigma_moment=moment, rebuild=rebuild, operator_bytes=cost)
    audit["check"]["min_psd"] = rebuild["min_psd"]
    audit["budget"] = {
        "required_bytes": cutoff._tail_bytes(src, op["nodes"], 1),
        "max_bytes": 2**28 - reserved - cost,
    }
    return tails


def test_nested_five_channel_rebuild(nested):
    t, src, audit = nested
    out = cutoff.verify_cutoffs(t, src, audit)
    assert out["nodes"] == {"energy": 6, "k": 4, "k_prime": 7}
    assert out["k_prime_grid"]["subdivisions"] == 2 and out["k_prime_grid"]["inner_nodes"] == 3
    assert out["required_bytes"] == 3456 + audit["operator_bytes"] + audit["budget"]["required_bytes"]
    assert out["status"] == "conditional" and out["max_term_error"] < 1e-14
    json.dumps(out, allow_nan=False)


@pytest.mark.parametrize("factor", [True, 0, 1, -1, 2.0, 3, 2**62])
def test_wrong_nested_subdivisions(nested, factor):
    nested[0]["replay"]["control"]["k_prime_subdivisions"] = factor
    with pytest.raises(ValueError):
        cutoff.verify_cutoffs(*nested)


@pytest.mark.parametrize("key", ["indices", "inner", "nodes", "weights", "method", "reserved_bytes", "budget", "grid"])
def test_wrong_nested_grid(nested, key):
    t, src, audit = nested
    axes = audit["axes"]
    if key == "indices":
        axes["indices"][1] = 2
    elif key in ("inner", "nodes", "weights"):
        axes["k_prime"][key][1] += 1 if key == "inner" else 1e-10
    elif key == "method":
        src["passport"]["radial_method"] = "gauss_k_squared"
    elif key == "reserved_bytes":
        t["replay"]["k_prime_grid"]["reserved_bytes"] += 1
    elif key == "budget":
        audit["budget"]["max_bytes"] += 3456
    else:
        del t["replay"]["k_prime_grid"]
    with pytest.raises(ValueError):
        cutoff.verify_cutoffs(t, src, audit)


def test_nested_grid_budget_and_missing_operator(nested):
    t, src, audit = nested
    reserved = t["replay"]["k_prime_grid"]["reserved_bytes"]
    partial = {"status": "budget", "axes": audit["axes"], "operator_bytes": audit["operator_bytes"]}
    _budget(t, reserved + audit["operator_bytes"] - 1)
    out = cutoff.verify_cutoffs(t, src, partial)
    assert "source_operator" in out["unverified"] and not out["complete"]
    _budget(t, reserved - 1)
    with pytest.raises(ValueError, match="k_prime_grid"):
        cutoff.verify_cutoffs(t, src, partial)


@pytest.mark.parametrize(
    "fields",
    [
        ("operator_bytes",),
        ("budget", "required_bytes"),
        ("budget", "max_bytes"),
        ("probes",),
        ("axes", "indices"),
        ("axes", "k", "nodes"),
        ("axes", "k_prime", "weights"),
        ("axes", "energy", "weights"),
        ("target", 0, "mass"),
        ("target", 0, "occupied"),
        ("target", 0, "moments", 2),
        ("target", 1, "energy"),
        ("target", 1, "regions"),
        ("source", 1, "F", 1, 0),
        ("source", 5, "Y"),
        ("source", 5, "quadrature", "exact"),
        ("source", 0, "quadrature", "sampled"),
        ("sigma_moment", "coefficient"),
        ("sigma_moment", "frequency"),
        ("sigma_moment", "measured"),
        ("terms",),
        ("profile",),
        ("rebuild", "sigma"),
        ("rebuild", "green"),
        ("rebuild", "delta_real_sigma"),
        ("rebuild", "delta_green"),
        ("rebuild", "min_psd"),
        ("check", "reciprocity"),
    ],
)
def test_changed_tail_array_or_number(tails, fields):
    obj = tails[2]
    for key in fields[:-1]:
        obj = obj[key]
    obj[fields[-1]] += 1
    with pytest.raises(ValueError):
        cutoff.verify_cutoffs(*tails)


@pytest.mark.parametrize("key", ["delta_real_sigma", "delta_green"])
def test_signed_rebuild(tails, key):
    tails[2]["rebuild"][key] *= -1
    with pytest.raises(ValueError, match="signed delta"):
        cutoff.verify_cutoffs(*tails)


@pytest.mark.parametrize("key", ["regions", "channels", "contributions", "variants"])
def test_relabelled_tails(tails, key):
    tails[2][key].reverse()
    with pytest.raises(ValueError, match="labels"):
        cutoff.verify_cutoffs(*tails)


@pytest.mark.parametrize("room", [-1, 0, 9247])
def test_incomplete_tail_budget(tails, room):
    t, src, audit = tails
    _budget(t, audit["operator_bytes"] + room)
    partial = {"status": "budget", "axes": audit["axes"], "operator_bytes": audit["operator_bytes"]}
    if room >= 0:
        partial.update(physical_validation="pending", budget={"max_bytes": room, "required_bytes": 9248})
    out = cutoff.verify_cutoffs(t, src, partial)
    assert not out["complete"] and "rebuild" in out["unverified"]
    with pytest.raises(ValueError):
        cutoff.verify_cutoffs(t, src, dict(partial, status="conditional"))


def test_incomplete_tail_measurement(tails):
    t, src, audit = tails
    del audit["source"][0]["moments"]
    with pytest.raises(ValueError, match="moments"):
        cutoff.verify_cutoffs(t, src, audit)


def test_wrong_grid_for_external_source(tails):
    t, src, audit = tails
    t["replay"]["control"]["k_prime"] = t["replay"]["control"]["k"]
    with pytest.raises(ValueError, match="cutoff"):
        cutoff.verify_cutoffs(t, src, audit)


def test_repeated_complex_self_energy_with_two_outer_walls():
    # Независимая плотная матрица на пяти периодах с неодинаковыми торцами.
    sigma = np.array([[0.15 - 0.2j, 0.03 - 0.04j], [0.03 - 0.04j, -0.07 - 0.3j]])
    d, links = np.array([-0.3, 0.64]), np.array([-0.46])
    hop, left, right = -0.51, 0.1, -0.02
    block, error = cutoff._block(d, links, (hop, left, right), 5, 0.15 + 0.4j, sigma)
    bond = np.tile([-0.46, -0.51], 5)[:-1]
    h = np.diag(np.tile(d, 5)) + np.diag(bond, 1) + np.diag(bond, -1)
    h[0, 0] += left
    h[-1, -1] += right
    full = np.linalg.inv((0.15 + 0.4j) * np.eye(10) - h - np.kron(np.eye(5), sigma))
    np.testing.assert_allclose(block, full[4:6, 4:6], rtol=2e-15, atol=2e-15)
    assert error <= 1e-14


def test_poles_on_edges_belong_to_only_one_region():
    energy = np.array([-1.0, -0.5, -0.25, 0.25, 1.25, 1.5])
    np.testing.assert_array_equal(cutoff._regions(energy, _energy()), [4, 2, 1, 1, 3, 5])


def test_eigenvector_sign_is_not_an_observable(tails):
    tails[2]["source"][1]["Y"][:, 0] *= -1
    assert cutoff.verify_cutoffs(*tails)["status"] == "conditional"


def test_reject_axis_change_below_measure_tolerance(tails):
    # Внутренние узлы обязаны совпадать побитово даже при ничтожной суммарной ошибке.
    weights = tails[2]["axes"]["energy"]["weights"]
    weights[2] = np.nextafter(weights[2], np.inf)
    with pytest.raises(ValueError, match="inner weights"):
        cutoff.verify_cutoffs(*tails)


def test_wrong_source_energy_units(tails):
    tails[0]["passport"]["E0_eV"] *= 1000
    with pytest.raises(ValueError, match="passport"):
        cutoff.verify_cutoffs(*tails)


def test_false_full_acceptance(tails):
    tails[2]["status"] = "ok"
    with pytest.raises(ValueError, match="status"):
        cutoff.verify_cutoffs(*tails)


def test_rejected_non_thermal_selector(tails):
    tails[0]["replay"]["state"] = "used"
    with pytest.raises(ValueError, match="request"):
        cutoff.verify_cutoffs(*tails)


def test_unresolved_incoming_operator_has_no_poles_or_rebuild(monkeypatch, tails):
    t, src, audit = tails
    monkeypatch.setattr(cutoff, "_operator", lambda *args: (src["passport"], None))
    partial = {"status": "unresolved", "axes": audit["axes"], "operator_bytes": audit["operator_bytes"]}
    result = cutoff.verify_cutoffs(t, src, partial)
    assert not result["complete"] and "source_quadrature" in result["unverified"]
    with pytest.raises(ValueError, match="source unresolved"):
        cutoff.verify_cutoffs(t, src, dict(partial, rebuild=audit["rebuild"]))
