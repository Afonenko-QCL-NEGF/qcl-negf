"""Read a Runner equilibrium report. Integrity and physical acceptance stay separate."""
from __future__ import annotations

import hashlib
import math
import tomllib
from pathlib import Path

import numpy as np

from .commits import safe_path
from .transport import thermal_occupation

_EPS = np.finfo(float).eps
_E, _KB, _HBAR, _M0 = 1.602176634e-19, 1.380649e-23, 1.054571817e-34, 9.1093837139e-31
_EPS0 = 8.8541878128e-12
_CHANNELS = ["LO", "acoustic", "impurity", "IFR", "alloy"]


def _require(condition, label):
    if not condition:
        raise ValueError(f"invalid equilibrium {label}")


def _values(x, shape=None):
    v = np.asarray(x)
    _require(v.dtype.kind in "fiuc" and (shape is None or v.shape == shape) and np.isfinite(v).all(),
             "numeric array or shape")
    return v


def _same(x, y, label, *, atol=0., rtol=128*_EPS):
    v = _values(x)
    w = _values(y, v.shape)
    _require(np.all(abs(v-w) <= atol + rtol*abs(w)), label)


def _unit(text, unit):
    value, symbol = text.split()
    _require(symbol == unit and math.isfinite(float(value)), f"units, expected {unit}")
    return float(value)


def _gauss_panels(cfg):
    """A missing partner must not silently switch a Gauss card to annuli."""
    if "gauss_edges" not in cfg and "gauss_orders" not in cfg:
        return None
    edges, orders = cfg.get("gauss_edges"), cfg.get("gauss_orders")
    _require(isinstance(edges, (list, tuple)) and isinstance(orders, (list, tuple))
             and len(edges) == len(orders)+1 and len(orders) > 0
             and all(type(v) in (int, float) and math.isfinite(v) for v in edges)
             and edges[0] == 0 and edges[-1] == 1
             and all(a < b for a, b in zip(edges[:-1], edges[1:], strict=True))
             and all(type(v) is int and v >= 2 for v in orders)
             and sum(orders) == cfg["rings"], "Gauss panels")
    return edges, orders


def _impurity_mode(cfg, p):
    """Only explicit Matsubara options have a corresponding passport field."""
    key = "impurity_radial"
    if key not in cfg and key not in p:
        return "node"
    _require("matsubara_grid" in cfg and key in cfg and cfg[key] in ("node", "cell_pair")
             and p.get(key) == cfg[key], "impurity radial rule")
    return cfg[key]


def _periodic_screening(p):
    """Вернуть период в м и λ в м⁻¹ из физики входа независимо от экранов II и LO."""
    if "impurity_model" not in p and "impurity_debye_nm_inv" not in p:
        return None
    value = p.get("impurity_debye_nm_inv")
    _require(p.get("impurity_model") == "periodic_debye" and type(value) is float
             and math.isfinite(value) and value > 0, "BDD impurity passport")
    raw = p["resolved_physics"]["physical"]
    lengths = [_unit(layer["thickness"], "m") for layer in raw["layers"]]
    fraction = raw["ionization_fraction"]
    dielectric = raw["static_relative_permittivity"]
    temperature = _unit(raw["lattice_temperature"], "K")
    density = _unit(raw["donor_sheet_density"], "m^-2")
    _require(type(fraction) in (float, int) and 0 < fraction <= 1
             and type(dielectric) in (float, int) and math.isfinite(dielectric) and dielectric > 0
             and lengths and min(lengths) > 0 and temperature > 0 and density > 0,
             "BDD impurity Debye inputs")
    period = math.fsum(lengths)
    screening = math.sqrt(_E**2*(density*fraction/period)/(_EPS0*dielectric*_KB*temperature))
    _same(value, screening*1e-9, "BDD impurity Debye screening")
    return period, screening


def _impurity_model(cfg, p):
    """В карточке задаётся только модель. Значение λ появляется в паспорте."""
    _require("impurity_debye_nm_inv" not in cfg, "BDD impurity screening override")
    if _periodic_screening(p) is None:
        _require("impurity_model" not in cfg, "BDD impurity model without passport")
        return {}
    _require("matsubara_grid" in cfg and cfg.get("impurity_model") == "periodic_debye",
             "BDD impurity model card")
    return {k: p[k] for k in ("impurity_model", "impurity_debye_nm_inv")}


def _impurity_witness(record, fields, label, *, axis=False):
    """Метки одной сборки переносятся без повторного округления λ."""
    names = (("model", "debye_nm_inv") if axis else ("impurity_model", "impurity_debye_nm_inv"))
    for key, name in zip(("impurity_model", "impurity_debye_nm_inv"), names, strict=True):
        _require((name in record) == (key in fields)
                 and (key not in fields or (type(record[name]) is type(fields[key]) and record[name] == fields[key])),
                 "BDD impurity "+label+"."+name)


def _ifr_vertex(cfg, p):
    """Старые карточки и паспорта хранят амплитудный вариант без ключа."""
    if "ifr_vertex" not in cfg and "ifr_vertex" not in p:
        return "amplitude"
    _require("matsubara_grid" in cfg and cfg.get("ifr_vertex") == p.get("ifr_vertex") == "local_product",
             "BDD IFR vertex")
    return cfg["ifr_vertex"]


def _donor_profile(cfg, p):
    if "donor_profile" not in cfg and "donor_profile" not in p:
        return "sheet"
    mode = cfg.get("donor_profile")
    _require("matsubara_grid" in cfg and mode in ("layer", "sheet") and p.get("donor_profile") == mode,
             "BDD donor profile")
    return mode


def _donor_measure(cfg, p, faces, edges, tol):
    """Проверить и меру легирования, и её нулевой и первый моменты."""
    mode = _donor_profile(cfg, p)
    if "donor_profile" not in cfg and not ({"donor_cells_cm2", "donor_centroid_nm"} & p.keys()):
        return
    _require({"donor_cells_cm2", "donor_centroid_nm"} <= p.keys(), "donor measure")
    dose = _values(p["donor_cells_cm2"], (len(faces)-1,))
    centres = (faces[1:]+faces[:-1])/2
    active = np.array([row["doped"] for row in p["resolved_physics"]["physical"]["layers"]])
    _require(active.dtype.kind == "b", "donor layer flags")
    doped = np.repeat(active, cfg["cells"])
    occupied = np.flatnonzero(dose)
    _require(np.all(dose >= 0) and np.all(doped[occupied]) and occupied.size > 0, "donor support")
    _same(math.fsum(dose), p["sheet_cm2"], "donor dose")
    _same(centres @ dose/p["sheet_cm2"], p["donor_centroid_nm"], "donor centroid", atol=tol)
    _same(p["donor_centroid_nm"], cfg["donor_center_nm"], "declared donor centre", atol=tol)
    if mode == "sheet":
        _require(occupied[-1]-occupied[0] <= 1, "donor support")
        return
    # Считаем длины пересечений по границам из физического паспорта.
    # Равные дозы по ячейкам неверны на неравномерной сетке.
    overlap = np.zeros_like(centres)
    for left, right in zip(edges[:-1][active], edges[1:][active], strict=True):
        overlap += np.maximum(0., np.minimum(faces[1:], right)-np.maximum(faces[:-1], left))
    width = math.fsum(np.diff(edges)[active])
    _require(width > 0 and np.all(dose[doped] > 0), "doped layer coverage")
    _same(dose/p["sheet_cm2"], overlap/width, "donor layer distribution", atol=2*tol/width)


def _gauss_measure(k, weights, upper, scale):
    """Check strict interior nodes before applying any floating-point tolerance."""
    _require(0 < k[0] < k[-1] < upper and np.all(np.diff(k) > 0)
             and np.all(weights > 0)
             and math.isclose(math.fsum(weights), (upper*scale)**2/(4*np.pi), rel_tol=64*_EPS),
             "Gauss radial measure")


def _radial(cfg):
    """k in nm⁻¹ and k dk / (2π) in nm⁻², with Gauss panels in (k/kmax)²."""
    n, upper = cfg["rings"], cfg["kmax_nm_inv"]
    panels = _gauss_panels(cfg)
    if panels is None:
        k = np.linspace(0, upper, n)
        faces = np.r_[0., (k[1:]+k[:-1])/2, upper]
        return k, np.diff(faces**2)/(4*np.pi)
    edges, orders = panels
    nodes, weights = [], []
    for a, b, order in zip(edges[:-1], edges[1:], orders, strict=True):
        x, w = np.polynomial.legendre.leggauss(order)
        nodes.extend(a + (b-a)*.5*(1+x))
        weights.extend((b-a)*.5*w)
    k, wk = upper*np.sqrt(nodes), np.asarray(weights)*upper**2/(4*np.pi)
    _gauss_measure(k, wk, upper, 1.)
    return k, wk


def _screening(p, raw, models, period_nm):
    pair = [p["q_s_nm_inv"], p["q_lo_nm_inv"]]
    _same(pair, [_unit(raw[name+"_screening_wavenumber"], "nm^-1") for name in ("impurity", "lo")],
          "screening lengths")
    if p["screening_model"] == "density_temperature":
        density = p["sheet_cm2"]*1e4
        kt = _KB*p["lattice_K"]
        dos = p["spin"]*models["screening_mass_ratio"]*_M0/(2*np.pi*_HBAR**2)
        coulomb = _E**2/(_EPS0*raw["static_relative_permittivity"])
        q2 = -.5*coulomb*dos*math.expm1(-density/(dos*kt))
        q3 = math.sqrt(coulomb*density/(period_nm*1e-9*kt))
        _same(pair, [q2*1e-9, q3*1e-9], "thermal screening")


def _acoustic(cfg, p, *, planned=False):
    model = cfg.get("acoustic_model", "elastic")
    acoustic = p.get("acoustic")
    if model == "elastic":
        _require(not any(k.startswith("la_") for k in cfg), "elastic LA overrides")
        if acoustic is not None or "acoustic_model" in cfg:
            _require(acoustic == {"model": model, "elastic": True}, "elastic LA passport")
        return
    _require(model == "inelastic" and acoustic["model"] == model and acoustic["elastic"] is False,
             "acoustic model")
    _require(acoustic["algorithm"] in ("direct", "guarded_local_fft") and acoustic["vertex"] in ("cell", "point")
             and acoustic["nangle"] > 0 and 2 <= acoustic["order"] <= 128 and acoustic["phase_limit"] > 0,
             "LA integration rule")
    for key, default in (("algorithm", "direct"), ("vertex", "cell"), ("nangle", 32),
                         ("order", 16), ("phase_limit", 8.)):
        if "bdd_quadrature" in cfg and not planned and key in ("nangle", "order", "phase_limit"):
            # Фактический порядок связан с последней строкой адаптации в verify_layout.
            continue
        _require(acoustic[key] == cfg.get("la_"+key, default), "LA "+key)
    step, cutoff, kt = (acoustic[k] for k in ("step", "cutoff", "kT"))
    _same([step, cutoff, kt], [p["width_meV"]*1e-3/p["E0_eV"], cfg["la_cutoff_meV"]*1e-3/p["E0_eV"],
                              _KB*p["lattice_K"]/(_E*p["E0_eV"])], "LA energy scales")
    _same([acoustic["cutoff_meV"], acoustic["temperature_K"]], [cfg["la_cutoff_meV"], p["lattice_K"]],
          "LA cutoff or temperature")
    shifts = acoustic["shifts"]
    _require(type(shifts) is int and 0 < cutoff/step <= len(p["energy_meV"])-1 and shifts == math.ceil(cutoff/step),
             "LA shift count")
    if planned:
        _require(not {"emission", "absorption", "active"} & acoustic.keys(), "LA plan before construction")
        return
    _require(len(acoustic["emission"]) == shifts+1, "LA shift count")
    # The zero-transfer term is shared by the two signs.
    x = np.arange(1, shifts+1)*(step/kt)
    emission = np.r_[.5, -.5*x/np.expm1(-x)]
    absorption = np.r_[.5, emission[1:]*np.exp(-x)]
    _same(acoustic["emission"], emission, "LA emission")
    _same(acoustic["absorption"], absorption, "LA absorption")
    active = acoustic["active"]
    _require(1 in active and active == sorted(set(active)) and all(type(m) is int and 0 <= m <= shifts for m in active),
             "LA active shifts")


def _measure(cfg, p, *, planned=False, unresolved=False):
    _impurity_mode(cfg, p)
    _impurity_model(cfg, p)
    _ifr_vertex(cfg, p)
    physics = p["resolved_physics"]
    raw, scales = physics["physical"], physics["scales"]
    models, scattering = physics["physical_models"], physics["scattering"]
    cells = cfg["cells"]
    layers = raw["layers"]
    _require(p["cells"] == cells and len(layers) == len(cells) and min(cells) > 0, "layer cell counts")
    widths = np.array([_unit(row["thickness"], "m")*1e9 for row in layers])
    energies = np.array([_unit(row["conduction_band_edge"], "eV") for row in layers])
    edges = np.r_[0., np.cumsum(widths)]
    tol = 16*_EPS*edges[-1]
    _require(sum(cells)+1 == len(p["faces_nm"]) and all(type(n) is int for n in cells), "cell count")
    jumps = edges[:-1][energies != np.roll(energies, 1)]
    if "bdd_refinement" in cfg:
        from .equilibrium_bdd_mesh import refined_faces

        faces = refined_faces(cfg, p, edges, jumps, tol)
    else:
        faces = np.r_[np.concatenate([np.linspace(a, b, n, endpoint=False)
                                      for a, b, n in zip(edges[:-1], edges[1:], cells, strict=True)]), edges[-1]]
    _require(np.min(np.diff(faces)) > 2*tol and 0 <= p["error_nm"] <= tol*(1+16*_EPS), "mesh spacing")
    for name, reference in (("faces_nm", faces), ("required_faces_nm", edges), ("interfaces_nm", jumps)):
        _same(p[name], reference, name, atol=tol, rtol=0.)
    _same([_unit(x, "m")*1e9 for x in raw["interfaces"]], jumps, "layer jumps", atol=tol, rtol=0.)
    _same(p["tolerance_nm"], tol, "mesh tolerance")
    temperature = _unit(raw["lattice_temperature"], "K")
    quantum = _unit(raw["lo_phonon_energy"], "eV")
    _require(all(scattering[key] is True for key in ("acoustic_phonon", "alloy_disorder", "interface_roughness",
                                                      "ionized_impurity", "lo_phonon")), "scattering channels")
    _require(models["screening_temperature_K"] == temperature and models["screening"] == p["screening_model"]
             and models["lo_population"] == "thermal"
             and ("projection_loss" not in p if planned else 0 <= p["projection_loss"] <= cfg["projection_limit"]),
             "screening, thermal bath or projection loss")
    _require(p["lattice_K"] == p["lo_K"] == temperature == _unit(raw["lo_temperature"], "K")
             and p["voltage_per_period_V"] == _unit(raw["voltage_per_period"], "V") == 0
             and p["spin"] == raw["spin_degeneracy"] > 0 and p["roughness"] == cfg["roughness"]
             and p["donor_center_nm"] == cfg["donor_center_nm"] and p["causal_anchor"] == "zero",
             "physical point")
    for key, value in (("E0_eV", _unit(scales["energy"], "eV")), ("L0_m", _unit(scales["length"], "m")),
                       ("Eref_eV", _unit(raw["reference_energy"], "eV")), ("lo_meV", quantum*1e3),
                       ("bose", thermal_occupation(quantum, temperature)),
                       ("sheet_cm2", _unit(raw["donor_sheet_density"], "m^-2")*raw["ionization_fraction"]/1e4)):
        _same(p[key], value, key)
    _donor_measure(cfg, p, faces, edges, tol)
    if "gauss_edges" in cfg or any(key in p for key in ("radial_method", "angular_method", "lo_longitudinal")):
        _require(p.get("radial_method") == ("gauss_k_squared" if "gauss_edges" in cfg else "annular")
                 and p.get("angular_method") == ("adaptive" if "angular_tolerance" in cfg else "uniform")
                 and p.get("lo_longitudinal") == cfg.get("lo_longitudinal", "axis"), "quadrature method")
    stride, low, high = cfg["lo_steps"], cfg["energy_lo_min"], cfg["energy_lo_max"]
    _require(stride == p["lo_steps"] > 0 and low < 0 < high and p["E0_eV"] > 0 and p["L0_m"] > 0,
             "scales or LO stride")
    ne = 1 + (high-low)*stride
    _require(len(p["energy_meV"]) == ne and len(p["k_nm_inv"]) == cfg["rings"], "grid sizes")
    energy = quantum*1e3*(low+(np.arange(ne)+cfg["phase"])/stride)
    _same(p["energy_meV"], energy, "LO nodes", atol=32*_EPS*max(abs(energy)))
    _same(p["width_meV"], quantum*1e3/stride, "energy width")
    _screening(p, raw, models, edges[-1])
    _acoustic(cfg, p, planned=planned or unresolved)
    k, wk = _radial(cfg)
    scale = 1e9*p["L0_m"]
    wk *= scale**2
    if "gauss_edges" in cfg:
        _gauss_measure(_values(p["k_nm_inv"], k.shape), _values(p["radial_weights"], wk.shape),
                       cfg["kmax_nm_inv"], scale)
    _same(p["k_nm_inv"], k, "radial nodes", atol=64*_EPS*cfg["kmax_nm_inv"])
    _same(p["radial_weights"], wk, "radial weights", rtol=32*len(k)*_EPS)
    mass = np.repeat(_values([row["longitudinal_relative_mass"] for row in layers]), cells)
    _require(np.all(mass > 0), "longitudinal mass")
    return faces, mass, quantum/(stride*p["E0_eV"]), wk


def _read_modes(root, t, name, shape, *, real=False):
    data = t["mode_files"][name]
    dtype = np.dtype({"little": "<", "big": ">"}[t["mode_endian"]] + ("f8" if real else "c16"))
    _require(data["shape"] == list(shape) and data["element"] == ("Float64" if real else "ComplexF64"),
             name + " binary metadata")
    with safe_path(root, name + ".bin").open("rb") as stream:
        _require(stream.seek(0, 2) == math.prod(shape)*dtype.itemsize, name + " binary length")
        stream.seek(0)
        _require(hashlib.file_digest(stream, "sha256").hexdigest() == data["sha256"], name + " SHA-256")
        return np.memmap(stream, dtype=dtype, shape=shape, mode="r", order="F")


def _energy_contrast(ne):
    """Twice the difference from the original rule on complete two-step panels."""
    _require(ne >= 3, "energy split length")
    weights = np.zeros(ne)
    starts = np.arange(0, ne-2, 2)
    weights[starts] += 1
    weights[starts+1] -= 2
    weights[starts+2] += 1
    return weights


def _resolution(t, matrices):
    """Verify the final thermal sampling warning. Agreement cannot rule out missing peaks."""
    reported = t.get("resolution")
    if "resolution_bytes" in t.get("environment", {}):
        _require(isinstance(reported, dict), "missing resolution")
    if reported is None and matrices is None:
        return None  # Older runs without a matrix witness.
    calc = None if matrices is None else matrices["energy_split"]
    row = calc if reported is None else reported
    nk = len(t["passport"]["k_nm_inv"])
    reasons = []
    for key, shape, reason, limit in (
            ("number_fraction", (), "charge_split", 1e-10),
            ("profile_L1_fraction", (), "profile_split", 1e-10),
            ("max_current_A_cm2", (), "current_split", .05),
            ("spectral_by_ring", (nk,), "spectral_split", 1e-3)):
        value = _values(row[key], shape)
        _require(value.dtype.kind in "fiu" and np.all(value >= 0), "resolution magnitude")
        if calc is not None and reported is not None:
            tol = matrices["split_roundoff_A_cm2"] if reason == "current_split" else matrices["split_roundoff"]
            _same(value, calc[key], "resolution " + key, atol=tol, rtol=tol if reason != "current_split" else 0.)
        if value.max() > limit:
            reasons.append(reason)
    _require(row["number_fraction"] <= row["profile_L1_fraction"]*(1+64*_EPS*sum(t["passport"]["cells"])),
             "resolution charge bound")
    if max(t["free"][-1]["spectral_error_by_ring"]) > 1e-3:
        reasons.append("spectral_window")
    flags = {"method": "energy_split_v1", "status": "refine" if reasons else "inconclusive",
             "reasons": reasons, "off_grid": "unverified"}
    if reported is not None:
        _require(all(reported[k] == v for k, v in flags.items()), "resolution decision")
    return {**row, **flags, "matrix_replay": calc is not None}


def _matrices(root, t, measure):
    """Form density in mode space first. Memory use is independent of energy count."""
    p, cfg, record = t["passport"], t["configuration"], t["free"][-1]
    _require(t["mode_iteration"] == len(t["free"]) and t["mode_order"] == "column-major", "matrix step or order")
    faces, mass, de, wk = measure
    ne, nk, nz = len(p["energy_meV"]), len(wk), len(mass)
    periods = cfg["periods"]
    nm = periods*cfg["modes"]
    _require(periods >= 3 and periods % 2 and cfg["modes"] <= cfg["rank"] <= nz, "mode dimensions")
    modes = _values(_read_modes(root, t, "modes", (periods*nz, nm)))
    q = _values(_read_modes(root, t, "Q", (nz, cfg["rank"])))
    _same(_read_modes(root, t, "we", (ne,), real=True), np.full(ne, de), "energy weights")
    _same(_read_modes(root, t, "wk", (nk,), real=True), wk, "radial weights", rtol=32*nk*_EPS)
    length, energy = p["L0_m"], p["E0_eV"]
    w = np.diff(faces)*1e-9/length
    mw = mass*w
    kinetic = _HBAR**2/(2*_M0*_E*energy*length**2)
    hop = -2*kinetic/(np.sqrt(w*np.roll(w, 1))*(mw+np.roll(mw, 1)))
    hop = np.r_[hop, hop[0]]
    _same(_read_modes(root, t, "hops", (nz+1, nk), real=True), np.broadcast_to(hop[:, None], (nz+1, nk)),
          "BDD couplings", rtol=16*nz*_EPS)
    start = (periods//2)*nz
    phi = modes[start-1:start+nz+1]
    b = q.conj().T @ phi[1:-1]
    overlap = modes.conj().T @ modes
    _same(q.conj().T @ q, np.eye(q.shape[1]), "local frame", atol=64*nz*_EPS)
    metric = b @ np.linalg.solve(overlap, b.conj().T)
    fields = [_read_modes(root, t, key, (nm, nm, ne, nk)) for key in ("L", "U", "A", "R")]
    rho = np.zeros((nm, nm), complex)
    contrast = _energy_contrast(ne)
    delta_rho = np.zeros_like(rho)
    delta_spectrum = []
    real_sum, imag_sum = np.zeros((2, nm, nm))
    errors = []
    x = (np.asarray(p["energy_meV"])-t["mu_meV"])*1e-3*_E/(_KB*p["lattice_K"])
    occupied, vacant = (np.exp(-np.logaddexp(0., y))[:, None, None] for y in (x, -x))
    norms = np.zeros((3, 2))
    backward = 0.
    for i, weight in enumerate(wk):
        sums = np.zeros((4, nm, nm), complex)
        delta_a = np.zeros_like(rho)
        for start_e in range(0, ne, 32):
            chunk = slice(start_e, start_e+32)
            blocks = [_values(field[:, :, chunk, i]) for field in fields]
            delta_rho += weight*(blocks[0] @ contrast[chunk])
            delta_a += blocks[2] @ contrast[chunk]
            for j, block in enumerate(blocks):
                sums[j] += block.sum(axis=-1)
            real_sum += weight*np.abs(blocks[0].real).sum(axis=-1)
            imag_sum += weight*np.abs(blocks[0].imag).sum(axis=-1)
            l, u, a, r = (block.transpose(2, 0, 1) for block in blocks)
            jump = 1j*(r-r.conj().swapaxes(1, 2))
            scale = np.linalg.matrix_norm(r)
            _require(np.all(scale > 0) and np.isfinite(scale).all(), "retarded norm")
            backward = max(backward, float(np.max(np.linalg.matrix_norm(jump-a)/scale)))
            l, u, jump = (b @ v @ b.conj().T for v in (l, u, jump))
            # FDT is a diagnostic only. Both signs are compared against
            # the retarded jump without replacing either exported matrix.
            for j, (actual, expected) in enumerate(((l, occupied[chunk]*jump),
                                                     (u, vacant[chunk]*jump), (l+u, jump))):
                norms[j] += weight*np.array([np.sum(abs(actual-expected)**2), np.sum(abs(expected)**2)])
        l, u, a, r = sums
        rho += weight*l
        delta_spectrum.append(float(np.linalg.norm(b @ delta_a @ b.conj().T) * de/(2*np.pi*np.linalg.norm(metric))))
        errors.append([np.linalg.norm(b @ x @ b.conj().T * (de/(2*np.pi)) - metric)/np.linalg.norm(metric)
                       for x in (a, l+u, 1j*(r-r.conj().T))])
    _same(np.asarray(errors)[:, 0], record["spectral_error_by_ring"], "spectral integral",
          atol=16*_EPS*(ne+nm+1), rtol=16*_EPS*(ne+nm+1))
    _same(backward, record["jump_backward"], "retarded jump", atol=16*nm*_EPS)
    residuals = np.sqrt(norms[:, 0]/np.maximum(norms[:, 1], np.finfo(float).tiny))
    fdt = dict(zip(("r_lesser", "r_greater", "r_identity"), residuals.tolist()))
    for key, value in fdt.items():
        _same(value, record[key], key, atol=32*_EPS*(ne*nk+nm), rtol=32*_EPS*(ne*nk+nm))
    factor = p["spin"]*de/(2*np.pi)
    cell = np.einsum("ia,ab,ib->i", phi[1:-1], rho, phi[1:-1].conj()).real*factor
    _same(cell, record["profile"], "free cell density", atol=64*_EPS*(ne*nk+nm)*max(abs(cell)))
    raw = cell.sum()/(length**2*1e4)
    _same(raw, record["raw_sheet_cm2"], "matrix sheet", rtol=64*_EPS*(ne*nk+nm))
    # L=-iG<, so positive electron motion toward +z gives -2 t Im(L[z+1,z]).
    coeff = -2*hop*factor*(_E**2*energy)/(_HBAR*length**2*1e4)
    current = coeff*np.einsum("ia,ab,ib->i", phi[1:], rho, phi[:-1].conj()).imag
    depth = ne*nk + 16*nm + 32
    # Only products contributing to the imaginary part enter this bound.
    # Using |L| would hide the sign of a very small equilibrium current.
    re, im = abs(phi.real), abs(phi.imag)
    absolute = ((re[1:] @ real_sum + im[1:] @ imag_sum)*im[:-1]
                + (re[1:] @ imag_sum + im[1:] @ real_sum)*re[:-1]).sum(axis=1)
    bound = abs(coeff)*absolute*(2*depth*_EPS/(1-depth*_EPS))
    difference = abs(current-_values(record["current_A_cm2"], current.shape))
    _require(np.all(difference <= bound), "bond current")
    target = p["sheet_cm2"]*length**2*1e4
    delta = phi @ delta_rho @ phi.conj().T
    dn = delta.diagonal().real[1:-1]*factor/target
    dj = coeff*delta.diagonal(-1).imag
    split = {"number_fraction": abs(math.fsum(dn)), "profile_L1_fraction": math.fsum(abs(dn)),
             "max_current_A_cm2": float(max(abs(dj))), "spectral_by_ring": delta_spectrum}
    sources = None
    if cfg.get("dump_sources", False):
        from .equilibrium_sources import replay_sources

        shape = (cfg["rank"]**2, 2, ne, nk, len(_CHANNELS))
        used, fresh = (_read_modes(root, t, name, shape, real=True)
                       for name in ("source_used", "source_fresh"))
        if "field_steps" in cfg:
            meta = {"mode_files": t["field"]["files"], "mode_endian": t["mode_endian"]}
            h0 = _read_modes(root, meta, "field_H0", (nm, nm, nk))
        else:
            h0 = _read_modes(root, t, "H0", (nm, nm, nk))
        sources = replay_sources(used, fresh, fields=fields, modes=modes, q=q, report=t, h0=h0,
                                 weights_e=np.full(ne, factor), weights_k=wk,
                                 occupied=occupied, vacant=vacant,
                                 current_scale=(_E**2*energy)/(_HBAR*length**2*1e4))
    return {"raw_sheet_cm2": float(raw), "current_A_cm2": current.tolist(), "FDT": fdt, "jump_backward": backward,
            "sources": sources, "energy_split": split, "split_roundoff": 16*_EPS*depth,
            "split_roundoff_A_cm2": float(4*bound.max()),
            "max_current_difference_A_cm2": float(difference.max()),
            "max_roundoff_bound_A_cm2": float(bound.max()),
            "spectral_error_by_ring": dict(zip(("A", "L_plus_U", "retarded_jump"), np.asarray(errors).T.tolist()))}


def verify_equilibrium(card: Path, root: Path, *, restart: Path | None = None, free: Path | None = None) -> dict:
    """Check all free-step summaries and the last exported matrix step if requested."""
    try:
        return _verify_equilibrium(card, root, restart=restart, free=free)
    except (KeyError, IndexError, TypeError, AttributeError, ArithmeticError, np.linalg.LinAlgError) as error:
        raise ValueError(f"malformed equilibrium record: {error}") from error


def _gauss_passed(row):
    return 0 <= row["r_P"] <= 1e-9 and 0 <= row["neutrality"] <= 1e-10 and abs(row["mean"]) <= 1e-10


def _gauss_flux(p, potential_meV, profile, reported=None):
    """Compare every periodic displacement jump to its actual cell sheet.

    U is the electron potential energy in E0 (minus the electrostatic potential
    expressed in V, divided by E0 in eV). The dielectric
    resistance across a link consists of two half cells in series.
    """
    length, energy = p["L0_m"], p["E0_eV"]
    material = p["resolved_physics"]["physical"]["layers"]
    epsilon = np.repeat(_values([layer["relative_permittivity"] for layer in material]), p["cells"])
    # Faces were checked in _measure. Recover the exact layer subdivision
    # without subtracting two almost equal coordinates near the right seam.
    widths = [_unit(layer["thickness"], "m") for layer in material]
    w = (np.diff(p["faces_nm"])/(1e9*length) if "refinement" in p else
         np.repeat(np.asarray(widths)/length/p["cells"], p["cells"]))
    _require(np.all(w > 0) and np.all(epsilon > 0), "Poisson dielectric or grid")
    donors = _values(p["donor_cells_cm2"], w.shape)*(length**2*1e4)
    electrons = _values(profile, w.shape)
    u = _values(potential_meV, w.shape)/(energy*1e3)
    coupling = _E/(_EPS0*energy*length)
    resistance = (w/epsilon + np.roll(w/epsilon, 1))/2
    flux = (u-np.roll(u, 1))/resistance
    # First element is the seam. The seam at z = period is the very same face.
    jump = np.roll(flux, -1)-flux
    charge = coupling*(donors-electrons)
    residual = (jump-charge)/w
    denominator = np.linalg.norm(charge/w)+coupling*1e-14
    relative = np.linalg.norm(residual)/denominator
    # Periodic jumps telescope. The component of the volume residual
    # along the cell widths is fixed for any U at this electron density.
    charge_floor = abs(math.fsum(charge))/(np.linalg.norm(w)*denominator)
    mean = math.fsum(w*u)/math.fsum(w)
    neutrality = abs(math.fsum(donors-electrons))/math.fsum(donors)
    # Bound cancellation in the producer's matrix product by the absolute
    # stencil. 32 operations cover unit conversions and the two half links.
    abs_flux = (abs(u)+np.roll(abs(u), 1))/resistance
    scale = abs_flux + np.roll(abs_flux, -1) + coupling*(abs(donors)+abs(electrons))
    roundoff = 32*_EPS*np.linalg.norm(scale/w)/denominator
    if reported is not None:
        _same(relative, reported["r_P"], "Poisson Gauss residual", atol=roundoff)
        _same(neutrality, reported["neutrality"], "Poisson neutrality", atol=16*len(w)*_EPS)
        _same(mean, reported["mean"], "Poisson gauge", atol=16*len(w)*_EPS*max(abs(u)))
    factor = _EPS0*energy/length
    return {"r_P": float(relative), "mean": mean, "neutrality": neutrality,
            "r_P_charge_floor": float(charge_floor),
            "r_P_roundoff_bound": float(roundoff),
            "displacement_C_m2": (np.r_[flux, flux[0]]*factor).tolist(),
            "cell_imbalance_C_m2": ((jump-charge)*factor).tolist(),
            "max_cell_imbalance_C_m2": float(max(abs(jump-charge))*factor)}


def _gauss_audit(t):
    p, potential = t["passport"], t["hartree_meV"]
    outer = t["outer"][-1] if t["construction_converged"] else None
    dressed = _gauss_flux(p, potential, t["last_dressed"]["profile"], outer)
    rows = [_gauss_flux(p, potential, step["profile"], step["gauss"]) for step in t["free"][-3:]]
    passed = len(rows) == 3 and all(_gauss_passed(row) for row in [dressed, *rows])
    return {"faces_nm": p["faces_nm"], "last_dressed": dressed, "last_free": rows, "residuals_passed": passed}


def _current_profile(row, faces):
    """Signed +z bond currents. Compare cuts within one free step only."""
    z = _values(faces)
    _require(z.ndim == 1 and len(z) >= 2 and np.all(np.diff(z) > 0), "current cuts")
    current = _values(row["current_A_cm2"], z.shape).astype(float)
    lo, hi = int(np.argmin(current)), int(np.argmax(current))
    jump = np.diff(current)
    i = int(np.argmax(abs(jump)))
    seam = float(current[-1]-current[0])
    mean = math.fsum(.5*(current[:-1]+current[1:])*np.diff(z))/(z[-1]-z[0])
    result = {
        "max_abs_current_A_cm2": float(max(abs(current))),
        "max_abs_current_face_nm": float(z[np.argmax(abs(current))]),
        "min_current_A_cm2": float(current[lo]), "min_current_face_nm": float(z[lo]),
        "max_current_A_cm2": float(current[hi]), "max_current_face_nm": float(z[hi]),
        "mean_current_A_cm2": float(mean), "current_span_A_cm2": float(current[hi]-current[lo]),
        "seam_right_minus_left_A_cm2": seam, "abs_seam_difference_A_cm2": abs(seam),
        "max_abs_cell_jump_A_cm2": float(abs(jump[i])),
        "max_jump_cell_faces_nm": [float(z[i]), float(z[i+1])],
    }
    keys = {"fdt_current_A_cm2", "spectral_current_A_cm2", "kms_current_A_cm2", "closure_A_cm2"}
    if not keys.intersection(row):
        return result
    _require(keys.issubset(row), "incomplete current decomposition")
    terms = np.vstack((_values(row["fdt_current_A_cm2"], z.shape),
                       _values(row["spectral_current_A_cm2"], z.shape),
                       _values(row["kms_current_A_cm2"], (len(_CHANNELS), len(z))))).astype(float)
    # Julia sums seven terms per cut. A scale based on |J| alone would
    # reject accurate profiles when the individual terms nearly cancel.
    defect = max(abs(float(j)-math.fsum(t)) for j, t in zip(current, terms.T, strict=True))
    scale = float(np.max(abs(current)+np.sum(abs(terms), axis=0)))
    reported = float(_values(row["closure_A_cm2"], ()))
    _require(reported >= 0 and abs(reported-defect) <= 16*_EPS*scale, "current closure")
    result["current_closure_A_cm2"] = defect
    return result


def _observations(row, p):
    """Numerical observations only. Channel powers exclude any eta reservoir."""
    psd = _values(row["min_psd_relative_L_U_A"], (3,))
    spectrum = _values(row["spectral_error_by_ring"], (len(p["k_nm_inv"]),))
    _require(np.all(spectrum >= 0), "negative spectral defect")
    _require(np.all((psd >= -1) & (psd <= 0)), "PSD minimum")
    result = {**_current_profile(row, p["faces_nm"]),
              "max_spectral_error": float(max(spectrum)),
              "max_spectral_error_k_nm_inv": p["k_nm_inv"][np.argmax(spectrum)],
              "min_psd_relative_L_U_A": psd.tolist(), "psd_defect": float(max(0., -min(psd)))}
    for key in ("used", "fresh"):
        source = row[key]
        kms = _values(source["kms_relative"], (5,))
        weighted = _values(source["kms_weighted"], (5,))
        power = _values(source["power_to_electrons_W_cm2"], (5,))
        _require(min(kms) >= 0 and min(weighted) >= 0, "negative KMS norm")
        if "absolute_power_integral_W_cm2" in source:
            absolute = _values(source["absolute_power_integral_W_cm2"], (5,))
            _require(np.all(abs(power) <= absolute*(1+32*_EPS)), "power integral bound")
        result[key] = {"kms_relative": kms.tolist(), "kms_weighted": weighted.tolist(),
                       "power_to_electrons_W_cm2": power.tolist(),
                       "power_L1_W_cm2": math.fsum(abs(power)), "sum_power_W_cm2": math.fsum(power)}
    result["max_kms_relative"] = max(max(result[side]["kms_relative"]) for side in ("used", "fresh"))
    result["max_power_L1_W_cm2"] = max(result[side]["power_L1_W_cm2"] for side in ("used", "fresh"))
    return result


def _execution(cfg, t):
    reported = t.get("execution_options", {})
    options = {k: cfg.get(k, default) for k, default in
               (("poisson_interval", 0), ("spectral_scatter", False), ("packed_vertices", False))}
    _require(not options["packed_vertices"] or options["spectral_scatter"] is True,
             "packed vertices without spectral scattering")
    methods = [step.get("collision_method") for step in t["free"]]
    if ("packed_kinetics" in cfg or "packed_kinetics" in reported
            or any("collision_method" in step for step in t["free"])):
        packed = options["packed_kinetics"] = cfg.get("packed_kinetics", False)
        _require(type(packed) is bool and (not packed or options["packed_vertices"] is True),
                 "packed kinetics compatibility")
        expected = ["packed_pair" if packed else "coordinate"]*(len(methods)-1) + ["coordinate"]
        _require(methods == expected, "free collision methods")
    if "execution_options" in t or options.keys() & cfg.keys():
        _require(reported == options and all(type(reported[k]) is type(v) for k, v in options.items()),
                 "execution options")
    return methods if "packed_kinetics" in options else None


def _la_guard(cfg, t):
    """Check declared LA audits, memory and the switch to direct shifts."""
    history, env = t["history"], t.get("environment", {})
    if cfg.get("la_algorithm", "direct") != "guarded_local_fft":
        _require("la_guard" not in t and "la_guard_storage" not in env
                 and not any("la_check" in row for row in history), "unexpected LA guard")
        return False
    _require(cfg.get("spectral_scatter") is True and cfg.get("acoustic_model") == "inelastic",
             "guarded LA without spectral scattering")
    la, g, budget = t["passport"]["acoustic"], t["la_guard"], env["la_guard_storage"]
    ne = len(t["passport"]["energy_meV"])
    width = g["nfft"] - 2*la["shifts"]
    _require(all(type(n) is int and n > 0 for n in budget.values())
             and all(type(g[k]) is int and g[k] == budget[k] for k in ("nfft", "width", "blocks"))
             and g["width"] == width > 0 and width % 2 == 0
             and g["blocks"] == (ne + width//2 + width - 1)//width
             and g["workers"] == min(ne, la["workers"])
             and g["peak_bytes"] == budget["peak"] == budget["kernel"] + budget["repair"]
             + max(budget["build"], budget["fft"] + budget["check"]) > 0
             and env["required_memory_bytes"] >= budget["peak"] + env["la_storage"]["peak"],
             "LA guard geometry or storage")
    checks = [row["la_check"] for row in history]
    modes = [row["mode"] for row in checks]
    _require(g["last"] == checks[-1] and g["calls"] == len(history) and g["audit_period"] == 24
             and g["direct"] == len(history) - modes.count("fft")
             and g["audits"] == modes.count("audit") + modes.count("freeze")
             and all(g[k] == sum(row[k] for row in checks) for k in ("suspect", "repaired")),
             "LA guard history")
    direct = shutdown = False
    for i, (row, step) in enumerate(zip(checks, history, strict=True), 1):
        mode = row["mode"]
        _require(mode in ("audit", "freeze", "direct", "fft") and (mode == "direct") == direct
                 and (direct or (i != 1 and i % 24 != 0) or mode == "audit")
                 and (mode != "fft" or step["r_sigma"] > cfg["tolerance"]), "LA guard audit sequence")
        _require(all(type(row[k]) is int for k in ("suspect", "repaired", "unresolved"))
                 and 0 <= row["suspect"] <= row["repaired"] <= ne*cfg["rings"]
                 and 0 <= row["unresolved"] <= ne*cfg["rings"]
                 and ("weighted" in row or row["unresolved"] > 0), "LA guard replacements")
        # На шаге FFT измеряется расхождение двух разбиений до исправления.
        if mode in ("audit", "freeze"):
            shutdown |= (row["unresolved"] > 0 or row["relative"] > 2e-12
                         or max(row["kms"], row.get("weighted", 0.)) > 1e-10)
        else:
            _require(row["unresolved"] == 0, "missing exact LA audit")
        direct |= shutdown or mode == "freeze" or step["r_sigma"] <= cfg["tolerance"]
    for k in ("relative", "kms", "weighted"):
        values = _values([row.get(k, 0.) for row in checks])
        exact = [row.get(k, 0.) for row in checks if row["mode"] in ("audit", "freeze")]
        _require(min(values) >= 0 and g["max_"+k] == max(exact), "LA guard maximum "+k)
    _require(g["direct_only"] is direct and g["shutdown"] is shutdown, "LA guard fallback")
    return True


def _card(card):
    from .equilibrium_field import field_defaults

    data = card.read_bytes()
    given = tomllib.loads(data.decode())
    cfg = {"fft": False, "dump_modes": False, "poisson_mix": .5, "poisson_tolerance": 1e-7,
           **field_defaults(given), **given}
    return data, given, cfg


def _verify_equilibrium(card, root, *, restart=None, free=None):
    from .equilibrium_bdd_mesh import resolve_cells
    from .equilibrium_field import verify_equilibrium_field

    data, given, cfg = _card(card)
    _require(restart is None or {"matsubara_grid", "field_steps"} <= cfg.keys(),
             "restart needs a BDD field card")
    _require(free is None or {"matsubara_grid", "field_steps"} <= cfg.keys(),
             "free evidence needs a BDD field card")
    summary = safe_path(root, "summary.toml").read_bytes()
    t = tomllib.loads(summary.decode("utf-8"))
    summary_sha256 = hashlib.sha256(summary).hexdigest()
    del summary
    # Older v1 records exported the Green functions without kinetic sources.
    env = t.get("environment", {})
    if "source_dump_bytes" in env:
        cfg.setdefault("dump_sources", cfg["dump_modes"])
    saved = cfg.get("dump_sources", False)
    _require(type(cfg["dump_modes"]) is bool and type(saved) is bool
             and (not saved or cfg["dump_modes"]), "source or mode option")
    _require(t["process"] == "completed" and t["physical_validation"] == "pending", "process or verdict")
    p = t["passport"]
    cfg = resolve_cells(cfg, t)
    _require(cfg["schema"] == "qcl-negf-equilibrium/v1" and t["configuration"] == cfg
             and t["input_sha256"] == hashlib.sha256(data).hexdigest(), "input card or SHA-256")
    _require(p["device_sha256"] == p["author_inputs"][-1]["sha256"], "declared device SHA-256")
    with (card.parent/cfg["study"]).open("rb") as stream:
        _require(hashlib.file_digest(stream, "sha256").hexdigest() == p["study_sha256"], "study SHA-256")
    imag_keys = {"matsubara_grid", "matsubara_compress", "matsubara_contour", "matsubara_annular_order",
                 "bdd_periods", "interface_count"}
    if imag_keys & cfg.keys() or "matsubara" in t:
        from .equilibrium_matsubara import verify_matsubara

        _require("matsubara_grid" in cfg and "matsubara" in t and env.get("matsubara_storage")
                 and "free" not in t and "outer" not in t and "history" not in t
                 and "la_guard" not in t and "la_guard_storage" not in env, "Matsubara route")
        _require(t["axis_convention"] == "rank,rank,frequency,ring,channel"
                 and t["energy_origin"] == "energy_meV and mu_meV relative to Eref_eV, history in E0_eV"
                 and t["measure"] == "g_s times radial k dk/(2π), Matsubara moment, dimensionless E/E0 and k L0"
                 and t["discrete_residual_limit"] == 1e-8, "Matsubara axes")
        expected = dict(spectral_scatter=False, packed_vertices=False, packed_kinetics=False, poisson_interval=0)
        _require(t["execution_options"] == expected
                 and all(type(t["execution_options"][k]) is type(v) for k, v in expected.items())
                 and cfg["mix"] == .5 and type(cfg["poisson_mix"]) in (int, float)
                 and cfg["poisson_mix"] == 1, "Matsubara execution options")
        if t["matsubara"]["status"] == "quadrature_unresolved":
            from .equilibrium_bdd_layout import quadrature_stop

            _require(restart is None and free is None, "BDD unresolved quadrature has no states")
            return quadrature_stop(root, t, given, _measure(cfg, p, unresolved=True), summary_sha256)
        return verify_matsubara(root, t, cfg, _measure(cfg, p), requested=given, restart=restart, free=free,
                                summary_sha256=summary_sha256)
    methods = _execution(cfg, t)
    _require(t["channels"] == _CHANNELS and t["axis_convention"] == "r_sigma_R_L_U and kms_current_A_cm2 are channel-major"
             and t["energy_origin"] == "energy_meV and mu_meV relative to Eref_eV, history in E0_eV"
             and t["measure"] == "g_s ΔE/(2π) times radial k dk/(2π), dimensionless E/E0 and k L0", "axes")
    measure = _measure(cfg, p)
    nz = len(measure[1])
    history, free = t["history"], t["free"]
    _require(history and len(free) == cfg["free_steps"] > 0 and t["discrete_residual_limit"] == 1e-8, "step count")
    _same(t["mu_meV"], history[-1]["μ"]*p["E0_eV"]*1e3, "chemical potential")
    _same(t["mu_absolute_meV"], t["mu_meV"] + 1e3*p["Eref_eV"], "absolute chemical potential")
    for stage in ("initial", "last_dressed"):
        trial = t[stage]
        _same(math.fsum(_values(trial["profile"], (nz,))), trial["number"], stage + " profile", rtol=16*nz*_EPS)
    for key in ("μ", "number", "projected"):
        _same(t["last_dressed"][key], history[-1][key], "last history " + key)
    residuals = [float(_values(row["r_sigma"], ())) for row in history[-3:] if row["cycle"] == history[-1]["cycle"]]
    _require(min(residuals) >= 0, "negative dressing residual")
    dressed = len(residuals) == 3 and max(residuals) <= cfg["tolerance"]
    _require(t["construction_converged"] is dressed and t["poisson_enabled"] is (cfg["poisson_steps"] > 0),
             "construction status")
    potential = _values(t["hartree_meV"], (nz,))
    if not t["poisson_enabled"]:
        _require(not t["outer"] and not np.any(potential) and not t["poisson_converged"], "fixed Hartree")
    if t["poisson_enabled"] and dressed:
        outer = t["outer"][-1]
        _require(not outer.get("early", False) and outer["cycle"] == history[-1]["cycle"], "final Poisson cycle")
        converged = (0 <= outer["change"] <= cfg["poisson_tolerance"] and _gauss_passed(outer)
                     and 0 <= outer.get("linear_residual", 0.) <= 1e-9)
        if "early" in outer or any("gauss" in row for row in free):
            for row in free:
                _require(0 <= float(_values(row["gauss"]["change"], ())), "free Poisson change")
                converged &= _gauss_passed(row["gauss"])
        _require(t["poisson_converged"] is converged, "Poisson status")
    elif not dressed:
        _require(not t["poisson_converged"], "unfinished Poisson cycle")
    _require(bool(cfg["dump_modes"]) == ("mode_files" in t), "missing or unrequested matrix witness")
    if "dump_sources" in cfg:
        expected = 16*cfg["rank"]**2*2*len(p["energy_meV"])*len(p["k_nm_inv"])*len(_CHANNELS) if saved else 0
        _require(type(env.get("source_dump_bytes")) is int and env["source_dump_bytes"] == expected,
                 "source dump bytes")
        separate_h0 = saved and "field_steps" not in cfg
        h0_bytes = 16*(cfg["periods"]*cfg["modes"])**2*len(p["k_nm_inv"]) if separate_h0 else 0
        _require(("H0" in t.get("mode_files", {})) == separate_h0
                 and env.get("thermal_hamiltonian_bytes", 0) == h0_bytes, "thermal Hamiltonian budget")
    _require(("source_pair" in t) == saved and all((key in t.get("mode_files", {})) == saved
             for key in ("source_used", "source_fresh")), "missing or unrequested source pair")
    if saved:
        _require(t["source_pair"] == {"iteration": len(free),
                   "axes": ["packed_hermitian", "kinetic_component", "energy", "ring", "channel"],
                   "components": ["Sn", "Sp"], "unit": "E0", "packing": "diagonal_then_upper_column_re_im"},
                 "source pair axes or iteration")
    details = []
    previous = t["construction"]
    for row in free:
        sheet = math.fsum(_values(row["profile"], (nz,)))/(p["L0_m"]**2*1e4)
        number = abs(sheet/p["sheet_cm2"]-1)
        _same(row["raw_sheet_cm2"], sheet, "free sheet", rtol=8*nz*_EPS)
        _same(row["r_number"], number, "free charge residual", atol=8*nz*_EPS)
        for key in ("kms_relative", "kms_weighted"):
            _same(_values(row["used"][key], (5,)), previous[key], "source handover " + key)
        previous = row["fresh"]
        sigma = _values(row["r_sigma_R_L_U"], (5, 3))
        residual = _values([row["r_lesser"], row["r_K"], number])
        _require(np.all(sigma >= 0) and np.all(residual >= 0), "negative residual")
        details.append({"raw_sheet_cm2": sheet, "r_number": number, "r_sigma": float(sigma.max()),
                        "r_lesser": row["r_lesser"], "r_K": row["r_K"],
                        "max_residual": float(max(sigma.max(), residual.max())),
                        **_observations(row, p)})
    stationary = bool(dressed and max(residuals) <= 1e-8 and (not t["poisson_enabled"] or t["poisson_converged"])
                      and len(free) >= 3 and all(x["max_residual"] <= 1e-8 for x in details[-3:]))
    _require(stationary is t["discrete_stationary"], "discrete stationarity status")
    checked = ["card_and_study_hashes", "declared_layers_and_faces", "thermal_LO_and_measure", "screening",
               "free_current_profiles",
               "fitted_profile_sums",
               "free_profile_sums", "KMS_norm_handover", "reported_residual_status"]
    unverified = ["device_sources_and_build", "Dyson_and_collision_operators", "KMS_and_PSD_from_sources",
                  "power_from_sources", "grid_convergence", "physical_acceptance"]
    closure = ["current_closure_A_cm2" in step for step in details]
    _require(all(closure) or not any(closure), "inconsistent current decomposition")
    (checked if all(closure) else unverified).append("free_current_decomposition_closure")
    gauss = None
    if t["poisson_enabled"]:
        gauss = _gauss_audit(t)
        checked.append("Gauss_dressed_and_last_three_free")
    else:
        unverified.append("Poisson_equation")
    matrices = None
    (checked if "acoustic" in p else unverified).append("acoustic_passport")
    if cfg.get("acoustic_model") == "inelastic":
        la, env = p["acoustic"], t["environment"]
        budget = env["la_storage"]
        nk = cfg["rings"]
        kernel = 8*nz**2*(1+la["shifts"])*(nk*(nk+1)//2)
        _require(la["workers"] == min(nk, env["julia_threads"]) > 0
                 and budget["kernel"] == kernel and budget["workspace"] > 0
                 and budget["peak"] >= kernel+budget["workspace"], "LA workers or storage")
        checked.append("LA_kernel_bytes_and_workers")
        checked.append("LA_thermal_factors")
        unverified.append("LA_covariance_support")
    if _la_guard(cfg, t):
        checked.append("LA_guard_history_and_storage")
        unverified.append("LA_guard_numerical_replay")
    (checked if "execution_options" in t else unverified).append("execution_options")
    (checked if methods is not None else unverified).append("free_collision_methods")
    (checked if "donor_cells_cm2" in p else unverified).append("donor_dose_and_centroid")
    (checked if "radial_method" in p else unverified).append("quadrature_method_labels")
    if cfg["dump_modes"]:
        matrices = _matrices(root, t, measure)
        checked.extend(["last_mode_hashes", "last_matrix_charge", "last_BDD_currents", "last_metric_spectral_integral"])
        checked.extend(["last_local_FDT_norms", "last_retarded_jump"])
        if saved:
            checked.extend(["last_channel_powers", "last_kinetic_replay", "last_source_residuals",
                            "last_dyson_replay"])
            unverified.remove("Dyson_and_collision_operators")
            unverified.append("fresh_collision_kernel_replay")
            if not cfg["eta_meV"]:
                checked.append("last_local_spectral_probe_attempt")
            unverified.remove("power_from_sources")
            if len(free) > 1:
                unverified.append("earlier_power_from_sources")
        if len(free) > 1:
            unverified.append("earlier_free_matrix_steps")
    else:
        unverified.append("all_matrix_observables")
    resolution = _resolution(t, matrices)
    field = verify_equilibrium_field(root, t, measure)
    (checked if matrices is not None else unverified).append("last_energy_split")
    unverified.append("off_grid_equations")
    peak = {key: max(row[key] for row in details[-3:]) for key in
            ("r_number", "r_sigma", "r_lesser", "r_K", "max_spectral_error", "max_abs_current_A_cm2",
             "current_span_A_cm2", "abs_seam_difference_A_cm2", "max_abs_cell_jump_A_cm2",
             "max_kms_relative", "psd_defect", "max_power_L1_W_cm2")}
    return {"process": t["process"], "discrete_stationary": stationary, "physical_validation": "pending",
            "stationary_including_gauss": stationary and (gauss is None or gauss["residuals_passed"]),
            "poisson_enabled": t["poisson_enabled"], "gauss": gauss, "channels": t["channels"],
            "free_collision_methods": methods, "resolution": resolution, "field": field,
            "last_free_count": min(len(details), 3), "last_free_maxima": peak,
            "checked": checked, "unverified": unverified, "free": details, "last_matrices": matrices}
