"""Сверка планов БДД v1…v3 и построенных окон по карточке и паспорту."""
from __future__ import annotations

import hashlib
import math
import tomllib

import numpy as np

from .equilibrium import _E, _EPS, _HBAR, _KB, _M0, _bdd_basis_options, _card, _measure, _require, _same, _unit
from .equilibrium_bdd_checkpoint import identical, mass_guard, source_identity
from .equilibrium_bdd_identity import identities
from .equilibrium_bdd_mesh import resolve_cells
from .equilibrium_bdd_quadrature import verify_quadrature
from .equilibrium_contour import _grid, contour_dimensions
from .equilibrium_matsubara import _GRIDS, _bdd, _control_indices, _mesh
from .equilibrium_matsubara_sources import _interfaces

_SCHEMA = "qcl-negf-bdd-layout/v1"
_V2_SCHEMA = "qcl-negf-bdd-layout/v2"
_CURRENT_SCHEMA = "qcl-negf-bdd-layout/v3"


def _expect(value, reference, path):
    """Формы, обязательные поля, номера и метки точны. Оси допускают округление."""
    if isinstance(reference, dict):
        _require(isinstance(value, dict), path)
        _require(value.keys() == reference.keys(), path+" keys "+str(sorted(value.keys() ^ reference.keys())))
        for key, v in reference.items():
            _expect(value[key], v, path+"."+key)
    elif isinstance(reference, list) and reference and isinstance(reference[0], dict):
        _require(isinstance(value, list) and len(value) == len(reference), path)
        for i, (v, r) in enumerate(zip(value, reference, strict=True)):
            _expect(v, r, f"{path}[{i}]")
    elif isinstance(reference, (list, np.ndarray)):
        ref = np.asarray(reference)
        _require(isinstance(value, list) and len(value) == len(ref), path)
        if ref.dtype.kind in "iu":
            _require(identical(value, ref.tolist()), path)
        else:
            _require(all(type(x) in (float, int) for x in value), path)
            a = np.asarray(value)
            _require(a.shape == ref.shape, path)
            diff = ~np.isclose(a, ref, rtol=512*_EPS, atol=256*_EPS)
            if np.any(diff):
                raise ValueError(f"invalid equilibrium {path}[{np.flatnonzero(diff)[0]}]")
    elif isinstance(reference, (float, np.floating)):
        _require(type(value) in (float, int) and math.isfinite(value)
                 and math.isclose(value, reference, rel_tol=128*_EPS), path)
    else:
        _require(identical(value, reference), path)


def _trapezoid(n, h):
    weights = np.full(n, h)
    weights[[0, -1]] /= 2.
    return weights


def _axes(cfg, p, measure):
    _, _, step, wk = measure
    a = p["acoustic"]
    if "bdd_quadrature" in cfg:
        a = dict(a, nangle=cfg.get("la_nangle", 32), order=cfg.get("la_order", 16),
                 phase_limit=cfg.get("la_phase_limit", 8.))
    scale = p["L0_m"]*1e9
    quantum = p["lo_meV"]/(1e3*p["E0_eV"])
    kt = _KB*p["lattice_K"]/(_E*p["E0_eV"])
    ne, na, lo = len(p["energy_meV"]), cfg["angles"], cfg["lo_steps"]
    radial = dict(nodes=np.asarray(p["k_nm_inv"])*scale, weights=wk, measure="k_dk_over_2pi")
    if 1 in cfg.get("gauss_orders", ()):
        radial.update(panel_edges_t=np.asarray(cfg["gauss_edges"])*(cfg["kmax_nm_inv"]*scale)**2,
                      orders=cfg["gauss_orders"], faces_t=4*math.pi*np.r_[0., np.cumsum(wk)])
    if "bdd_radial_order" in cfg:
        radial["faces_t"] = 4*math.pi*np.r_[0., np.cumsum(wk)]
    qz = dict(method=cfg.get("lo_longitudinal", "axis"))
    if qz["method"] == "axis":
        n, q = cfg["qz_nodes"], cfg["qmax_nm_inv"]*scale
        qz.update(nodes=np.linspace(-q, q, n), weights=_trapezoid(n, 2*q/(n-1)))
    speed = _unit(p["resolved_physics"]["physical"]["sound_velocity"], "m/s")
    hv = _HBAR*speed/(p["L0_m"]*_E*p["E0_eV"])
    count = a["nangle"]
    nodes, weights = np.polynomial.legendre.leggauss(a["order"])
    la = dict(vertex=a["vertex"], order=a["order"], nangle=count, phase_limit=a["phase_limit"],
              cap=a["cutoff"], qmax=a["cutoff"]/hv, hv=hv, step=step, shifts=np.arange(a["shifts"]+1),
              gauss=dict(nodes=nodes, weights=weights), angle_start=math.pi/(2*count),
              angle_step=math.pi/count, angle_weight=1./count, zero_radius_angles=1, sides=2,
              panels="hat_phase_and_bend")
    grid = cfg["matsubara_grid"]
    indices = _mesh(*_GRIDS[grid][:2])
    imaginary = dict(grid=grid, indices=indices, omega=math.pi*kt*(2*indices+1),
                     control_indices=_control_indices(indices), weights="moment")
    contour = contour_dimensions(quantum, lo, kt, span=cfg.get("bdd_contour_span"))
    shift = cfg.get("field_stride", 0)*contour["stride"]
    _require(abs(shift) < contour["length"], "BDD window overlap")
    impurity = dict(method=cfg.get("impurity_radial", "node"))
    if impurity["method"] == "cell_pair":
        impurity.update(order=24)
    return dict(origin="E_ref", energy_unit="E0", wavenumber_unit="inverse_L0",
                energy=dict(nodes=np.asarray(p["energy_meV"])/(1e3*p["E0_eV"]),
                            grid_weights=_trapezoid(ne, step), cell_weights=np.full(ne, step),
                            lo_steps=lo, phonon_energy=quantum), k=radial, k_prime=radial,
                angular=dict(nodes=2*np.pi*np.arange(na)/na, weights=np.full(na, 1./na)), qz=qz,
                la=la, impurity=impurity, imaginary=imaginary, kT=kt, contour=contour,
                periods=cfg["bdd_periods"], shift=shift, voltage=shift*contour["step"],
                boundary="paired_collisions", anchor="floor_mu_over_phonon")


def _settings(cfg, given, axes):
    settings = {}

    def add(key, requested, derived, applied, unit, stage, reason, source="card"):
        settings[key] = dict(requested=requested, derived=derived, applied=applied, unit=unit,
                             stage=stage, reason=reason, source=source)

    counts = dict(cells="geometry", rings="radial", angles="scattering", rank="projection",
                  interface_count="projection", periods="window", modes="window", bdd_periods="chain",
                  lo_steps="energy", la_nangle="LA", la_order="LA")
    for key, stage in counts.items():
        v = axes["la"][key[3:]] if key.startswith("la_") else cfg[key]
        add(key, v, v, v, "count", stage, "direct", "card" if key in given else "default")
    if "bdd_refinement" in cfg:
        settings["cells"].update(requested=given["cells"], reason="nested_bisection")
    ne = len(axes["energy"]["nodes"])
    add("energy_nodes", [cfg["energy_lo_min"], cfg["energy_lo_max"]], ne, ne, "nodes", "input",
        "inclusive_LO_bounds")
    active = cfg.get("matsubara_contour", False)
    c = axes["contour"]
    add("working_nodes", ne, c["length"], c["length"] if active else 0, "nodes", "contour",
        "thermal_span_and_LO_stride" if active else "disabled", "Solver")
    add("pad", cfg["lo_steps"], c["pad"], c["pad"] if active else 0, "nodes_per_side", "contour",
        "one_LO" if active else "disabled", "Solver")
    add("field_stride", cfg.get("field_stride", 0), c["stride"], axes["shift"], "steps", "field",
        "preserve_voltage")
    finite = axes["qz"]["method"] == "axis"
    for key, unit in (("qz_nodes", "nodes"), ("qmax_nm_inv", "1/nm")):
        value = float(cfg[key]) if key == "qmax_nm_inv" else cfg[key]
        add(key, cfg[key], value, value if finite else "unused", unit, "LO",
            "finite_axis" if finite else "analytic_continuum")
    if "bdd_quadrature" in cfg:
        for key in ("angles", "la_order", "la_nangle", "qz_nodes"):
            if key != "qz_nodes" or finite:
                settings[key].update(applied="pending", reason="adaptive_verification")
    return settings


def _extended_settings(layout, cfg, given, p, *, schema=_V2_SCHEMA):
    s, axes = layout["settings"], layout["axes"]
    for key, value, unit, stage in (
            ("kmax_nm_inv", math.sqrt(4*math.pi*sum(axes["k"]["weights"]))/(p["L0_m"]*1e9), "1/nm", "radial"),
            ("donor_center_nm", p["donor_centroid_nm"], "nm", "geometry"),
            ("la_cutoff_meV", axes["la"]["cap"]*p["E0_eV"]*1e3, "meV", "LA"),
            ("la_phase_limit", axes["la"]["phase_limit"], "rad", "LA"),
            ("la_vertex", axes["la"]["vertex"], "model", "LA"),
            ("matsubara_grid", axes["imaginary"]["grid"], "grid", "thermal"),
            ("impurity_radial", axes["impurity"]["method"], "rule", "impurity"),
            ("lo_longitudinal", axes["qz"]["method"], "rule", "LO")):
        s[key] = dict(requested=cfg.get(key, value), derived=value, applied=value, unit=unit,
                      source="card" if key in given else "default", stage=stage, reason="resolved")
    for key, unit, stage in (("tolerance", "relative", "thermal"), ("poisson_tolerance", "relative", "Poisson"),
                             ("projection_limit", "relative", "projection"), ("max_dress", "steps", "thermal"),
                             ("free_steps", "steps", "verification"), ("poisson_steps", "steps", "Poisson"),
                             ("field_steps", "steps", "field"), ("bdd_radial_order", "nodes", "field"),
                             ("bdd_coordinates", "bool", "projection"), ("bdd_interface", "model", "IFR"),
                             ("bdd_kernel_groups", "count", "scattering"),
                             ("bdd_kernel_reduced", "bool", "scattering"),
                             ("bdd_contour_span", "LO", "energy"),
                             ("seed_meV", "meV", "thermal"),
                             ("eta_meV", "meV", "thermal"), ("phase", "step", "energy")):
        if key in cfg:
            s[key] = dict(requested=cfg[key], derived=cfg[key], applied=cfg[key], unit=unit,
                          source="card" if key in given else "default", stage=stage, reason="direct")
    if "bdd_quadrature" in cfg:
        s["la_phase_limit"].update(applied="pending", reason="adaptive_verification")
        if axes["impurity"]["method"] == "node":
            layout["channels"]["impurity"]["angular"] = "gauss_squared"
    # В v2 хранятся входные допуски. Начиная с v3 сверяем пределы
    # по тем же условиям, что и при разборе истории Мацубары.
    if schema == _CURRENT_SCHEMA:
        for key, limit in (("tolerance", 1e-12), ("poisson_tolerance", 1e-7)):
            applied = min(cfg[key], limit)
            s[key].update(derived=applied, applied=applied, reason="solver_limit" if cfg[key] > limit else "direct")
        s["poisson_tolerance"]["unit"] = "E0"
        field = "field_steps" in cfg
        s["seed_meV"].update(stage="lower", applied=cfg["seed_meV"] if field else "unused",
                             reason="lower_initialization" if field else "field_disabled")
        _require(cfg["eta_meV"] == 0, "BDD zero eta")
        s["eta_meV"].update(derived=0., applied=0., reason="required_zero")
    layout["schema"] = schema


def _layout(cfg, given, p, measure, dim):
    axes = _axes(cfg, p, measure)
    method, radial = axes["impurity"]["method"], p["radial_method"]
    channels = dict(LO=dict(angular="uniform", radial=radial, longitudinal=axes["qz"]["method"]),
                    LA=dict(angular="midpoint_half_circle", radial=radial, longitudinal="positive_gauss"),
                    impurity=dict(angular="uniform" if method == "node" else "pair_transfer",
                                  radial=radial, method=method),
                    IFR=dict(angular="uniform", radial=radial), alloy=dict(angular="local", radial=radial))
    return dict(schema=_SCHEMA, axes=axes, channels=channels, settings=_settings(cfg, given, axes),
                contour_enabled=cfg.get("matsubara_contour", False), field_enabled="field_steps" in cfg,
                faces_nm=p["faces_nm"], interfaces_nm=p["interfaces_nm"], required_faces_nm=p["required_faces_nm"],
                tolerance_nm=p["tolerance_nm"], window_modes=dim["window_modes"], retained_modes=dim["retained_modes"])


def _line(rule):
    i, n, h, phase, pad = (rule[k] for k in ("first", "length", "step", "phase", "pad"))
    return dict(rule=rule, nodes=(np.arange(i, i+n)+phase)*h, height=rule["y"]*h,
                edges=(np.arange(i, i+n+1)+phase-.5)*h, weights=np.full(n, h),
                left=(np.arange(i-pad, i)+phase)*h, right=(np.arange(i+n, i+n+pad)+phase)*h)


def _window(t, measure, axes):
    _, _, mu, _ = _grid(t, measure)
    rules = [{k: row[k] for k in ("first", "length", "step", "phase", "pad", "y", "cut", "tau")}
             for row in t["matsubara"]["contour"]["rules"]]
    r = rules[0]
    guard = mass_guard((axes["periods"]//2)*abs(axes["shift"]), r["pad"])
    mass = dict(r, first=r["first"]-guard, length=r["length"]+2*guard)
    return dict(mu=mu, shift=axes["shift"], working=_line(dict(r, y=0.)), lines=list(map(_line, rules)),
                mass=_line(mass), guard=guard)


def verify_layout(t, given, measure, files=None):
    """В плане нет измеренных осей. Старая выгрузка читается без реконструкции нового формата."""
    planned = files is None
    keys = {"bdd_layout", "identities", "bdd_applied"} & t.keys()
    if not keys and not planned:
        _require(1 not in given.get("gauss_orders", ()), "BDD midpoint layout missing")
        _require("bdd_radial_order" not in given, "BDD integrated layout missing")
        _require("bdd_contour_span" not in given, "BDD contour layout missing")
        _require(not {"bdd_coordinates", "bdd_interface", "bdd_kernel_groups", "bdd_kernel_reduced"} & given.keys(), "BDD coordinate layout missing")
        return None
    expected = {"bdd_layout", "identities"} if planned else {"bdd_layout", "identities", "bdd_applied"}
    _require(keys == expected, "BDD layout fields "+str(sorted(keys ^ expected)))
    cfg, p = t["configuration"], t["passport"]
    _bdd_basis_options(cfg, p)
    source_identity(t)
    _expect(t["identities"], identities(t), "identities")
    saved = t["bdd_layout"]
    _require(saved["schema"] in (_SCHEMA, _V2_SCHEMA, _CURRENT_SCHEMA), "bdd_layout.schema")
    if {"bdd_radial_order", "bdd_coordinates", "bdd_interface", "bdd_kernel_groups",
        "bdd_kernel_reduced", "bdd_contour_span"} & given.keys():
        _require(saved["schema"] == _CURRENT_SCHEMA, "BDD integrated layout version")
    _require(len(saved["axes"]["angular"]["nodes"]) == cfg["angles"] > 0, "bdd_layout.axes.angular.nodes")
    if p["lo_longitudinal"] == "axis":
        _require(len(saved["axes"]["qz"]["nodes"]) == cfg["qz_nodes"] >= 3, "bdd_layout.axes.qz.nodes")
    for key in ("faces_nm", "interfaces_nm", "required_faces_nm", "tolerance_nm"):
        _require(identical(saved[key], p[key]), "bdd_layout."+key)
    nz = sum(cfg["cells"])
    dim = dict(cells=nz, energy_nodes=len(p["energy_meV"]), rings=cfg["rings"], window_cells=nz*cfg["periods"],
               window_modes=cfg["modes"]*cfg["periods"], chain_cells=nz*cfg["bdd_periods"], rank=cfg["rank"],
               retained_modes=cfg["rank"]-cfg["interface_count"], interface_count=cfg["interface_count"])
    _expect(t["dimensions"], dim, "dimensions")
    _require(dim["interface_count"] in (0, len(p["interfaces_nm"]))
             and 0 < cfg["modes"] <= dim["retained_modes"] <= dim["rank"] <= nz
             and all(cfg[k] >= 3 and cfg[k] % 2 for k in ("periods", "bdd_periods")), "BDD dimensions")
    layout = _layout(cfg, given, p, measure, dim)
    if saved["schema"] in (_V2_SCHEMA, _CURRENT_SCHEMA):
        _require("centres_L0" in saved and "widths_L0" in saved, "bdd_layout.spatial_axes")
        _extended_settings(layout, cfg, given, p, schema=saved["schema"])
    if "bdd_refinement" in cfg:
        layout["refinement"] = p["refinement"]
    # У первых выгрузок v1 переданы только грани в нм. Остальные содержат
    # исходные x и Δx в L₀, необходимые для проверки побайтных хешей.
    if "centres_L0" in saved or "widths_L0" in saved:
        z = measure[0]/(p["L0_m"]*1e9)
        layout.update(centres_L0=.5*(z[1:]+z[:-1]), widths_L0=np.diff(z))
    adaptive = "bdd_quadrature" in cfg
    _require(adaptive == ("quadrature" in saved), "BDD quadrature plan presence")
    _expect({k: v for k, v in saved.items() if k != "quadrature"}, layout, "bdd_layout")
    axes = layout["axes"]
    out = dict(schema=saved["schema"], identities=t["identities"], dimensions=dim, planned=planned,
               working_nodes=layout["settings"]["working_nodes"]["applied"],
               pad=layout["settings"]["pad"]["applied"], shift=axes["shift"])
    for key in ("bdd_coordinates", "bdd_interface", "bdd_kernel_groups", "bdd_kernel_reduced", "bdd_contour_span"):
        if key in cfg:
            out[key] = cfg[key]
    if adaptive:
        out["quadrature"] = verify_quadrature(t, planned=planned, expect=_expect)
    if planned:
        return out
    actual = t["bdd_applied"]
    _require(adaptive == ("quadrature" in actual), "BDD quadrature result presence")
    if t["matsubara"]["status"] == "quadrature_unresolved":
        _require(set(actual) == {"quadrature"}, "BDD unresolved quadrature operators")
        return out
    a = p["acoustic"]
    applied = dict(rank=cfg["rank"], periods=cfg["bdd_periods"], maximum_mode_loss=p["projection_loss"],
                   nangle=a["nangle"], order=a["order"], la_groups=len(a["emission"]),
                   active_la=a["active"], moment=files["matsubara_moment"])
    applied.update({k: cfg[k] for k in ("bdd_coordinates", "bdd_interface", "bdd_kernel_groups", "bdd_kernel_reduced") if k in cfg})
    if cfg.get("bdd_coordinates"):
        _require("bdd_frame" in files, "BDD coordinate frame missing")
        _bdd_basis_options(cfg, p, files["bdd_frame"])
    if cfg.get("bdd_interface") == "local_product":
        # Восстанавливаем силу и интерполяцию по материалам и реальным граням.
        # Массив Julia передан столбцами, нули вне пар должны остаться точными.
        faces = measure[0]/(p["L0_m"]*1e9)
        _, covariance, _ = _interfaces(p, p["resolved_physics"]["physical"],
                                       (faces[1:]+faces[:-1])/2, np.diff(faces), np.eye(nz))
        saved_columns = actual.get("interface_covariance")
        _require(isinstance(saved_columns, list) and len(saved_columns) == nz
                 and all(isinstance(v, list) and len(v) == nz and all(type(x) is float for x in v)
                         for v in saved_columns), "bdd_applied.interface_covariance columns")
        _same(saved_columns, covariance.T, "bdd_applied.interface_covariance", rtol=512*_EPS)
        actual = {k: v for k, v in actual.items() if k != "interface_covariance"}
    if "faces_t" in axes["k"]:
        base, _, _, _ = _bdd(p, measure)
        layers = p["resolved_physics"]["physical"]["layers"]
        mass = np.repeat([row["transverse_relative_mass"] for row in layers], p["cells"])
        slope = _HBAR**2/(2*_M0*_E*p["E0_eV"]*p["L0_m"]**2*mass)
        k = axes["k"]
        applied["radial"] = dict(base=base, slope=slope, faces=k["faces_t"],
                                 nodes=k["nodes"], weights=k["weights"])
    if "contour" in t["matsubara"]:
        applied["window"] = _window(t, measure, axes)
        w = applied["window"]
        out.update(first=w["working"]["rule"]["first"], mass_guard=w["guard"], mu=w["mu"])
    _expect({k: v for k, v in actual.items() if k != "quadrature"}, applied, "bdd_applied")
    _require(identical(t["bdd_applied"]["moment"], files["matsubara_moment"].tolist()), "BDD moment bytes")
    return out


def verify_bdd_plan(card, check):
    """Независимая сверка check.toml до решения и появления μ."""
    try:
        raw, given, cfg = _card(card)
        cfg.setdefault("dump_sources", cfg["dump_modes"])
        t = tomllib.loads(check.read_text(encoding="utf-8"))
        p = t["passport"]
        cfg = resolve_cells(cfg, t)
        if "field_steps" in cfg:
            from .equilibrium_bdd_field import _card_options

            _card_options(cfg)
        _require(t["process"] == "checked" and cfg["schema"] == "qcl-negf-equilibrium/v1"
                 and t["physical_validation"] == "pending" and not {"matsubara", "mode_files"} & t.keys()
                 and identical(cfg, t["configuration"]) and t["input_sha256"] == hashlib.sha256(raw).hexdigest(),
                 "BDD plan input card or SHA-256")
        _require(p["device_sha256"] == p["author_inputs"][-1]["sha256"], "declared device SHA-256")
        with (card.parent/cfg["study"]).open("rb") as stream:
            _require(hashlib.file_digest(stream, "sha256").hexdigest() == p["study_sha256"], "study SHA-256")
        layout = verify_layout(t, given, _measure(cfg, p, planned=True))
        out = dict(kind="bdd_plan", physical_validation="pending", bdd_layout=layout)
        if "zero" in t:
            _require(layout["schema"] in (_V2_SCHEMA, _CURRENT_SCHEMA), "BDD zero plan layout")
        if layout["schema"] in (_V2_SCHEMA, _CURRENT_SCHEMA):
            from .equilibrium_bdd_storage import verify_plan_storage

            out["storage"] = verify_plan_storage(t, layout)
        return out
    except (KeyError, IndexError, TypeError, AttributeError, ArithmeticError, np.linalg.LinAlgError) as error:
        raise ValueError(f"malformed BDD plan: {error}") from error


def quadrature_stop(root, t, given, measure, summary_sha256):
    """Исчерпание ресурсов контроля до первой итерации оставляет только диагностику."""
    from .equilibrium_bdd_decision import decide_field
    from .equilibrium_bdd_screen import verify_screen

    cfg, b = t["configuration"], t["matsubara"]
    _require("bdd_quadrature" in cfg and b["history"] == [] and b["free_count"] == 0
             and t["construction_converged"] is False and t["discrete_stationary"] is False
             and not {"mode_files", "mu_meV", "hartree_meV", "restart_sha256"} & t.keys()
             and not any(root.glob("*.bin")) and not (root/"bdd_checkpoint.toml").exists(),
             "BDD unresolved quadrature states")
    layout = verify_layout(t, given, measure, {})
    out = dict(kind="matsubara", status=b["status"], bdd_layout=layout, steps=0, free_count=0,
               construction_converged=False, discrete_stationary=False, physical_validation="pending",
               open_checks=["quadrature", "matsubara", "real_axis", "field", "grid_refinement"],
               input_sha256=t["input_sha256"], summary_sha256=summary_sha256, free_target=cfg["free_steps"])
    if "field_steps" in cfg:
        f = b["continuation"]
        _require(f["status"] == "blocked_quadrature" and f["checkpoint"] is False and f["resume"] is False
                 and f["free_count"] == 0 and f["stride"] == cfg["field_stride"] and "history" not in f
                 and f["physical_validation"] == "pending", "BDD unresolved quadrature field")
        field = dict(status=f["status"], checkpoint=False, resume=False, steps=0, free_count=0,
                     numerical_free_count=0, screen=verify_screen(f))
        out.update(continuation=field, physical_decision=decide_field(field))
    return out
