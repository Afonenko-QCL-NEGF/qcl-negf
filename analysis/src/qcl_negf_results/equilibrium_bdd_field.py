"""Публичное продолжение БДД. От проверки параметров до независимой подстановки."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _bdd_contour_options, _gauss_panels, _require, _same, _values
from .equilibrium_bdd_chain import _complex_flux, _minimum, _ring
from .equilibrium_bdd_checkpoint import (
    checked_mass_shapes, checkpoint, identical, mass_guard, mass_rule, provenance,
)
from .equilibrium_bdd_free_zero import verify_free_zero, zero_rule
from .equilibrium_bdd_history import (
    BALANCE,
    GAUSS,
    check_bridge,
    field_history,
    last_free_step,
    lower_history,
)
from .equilibrium_bdd_mass import replay_mass
from .equilibrium_bdd_optical import optical_rule
from .equilibrium_bdd_replay import replay_field
from .equilibrium_bdd_screen import check_rule, verify_screen
from .equilibrium_bdd_start import start_keys, verify_start
from .equilibrium_bdd_vertex import verify_vertex
from .equilibrium_bdd_vertex_power import verify_power
from .equilibrium_bdd_vertex_window import verify_window, window_rule, window_support
from .equilibrium_bdd_zero import replay_zero
from .equilibrium_contour import contour_mesh
from .equilibrium_field import field_defaults

_RULE = ("first", "length", "pad", "step", "phase", "y", "cut", "tau")
_BASE = {"stride", "resume", "free_count", "checkpoint", "status", "physical_validation",
         "measure", "closure", "axes"}
_ACTIVE = ("budget", "drift", "unbalanced", "stationary")
_INTS = {"modes", "periods", "rank", "rings", "angles", "qz_nodes", "energy_lo_min", "energy_lo_max",
         "lo_steps", "max_dress", "free_steps", "poisson_steps", "bdd_periods", "interface_count",
         "field_steps", "field_stride", "field_audit_period"}
_REALS = {"donor_center_nm", "kmax_nm_inv", "qmax_nm_inv", "phase", "projection_limit", "eta_meV",
          "seed_meV", "mix", "tolerance", "poisson_mix", "poisson_tolerance", "la_cutoff_meV"}
_REQUIRED = {*_INTS, *_REALS, "schema", "study", "roughness", "cells", "fft", "dump_modes",
             "dump_sources", "acoustic_model", "matsubara_grid", "matsubara_contour", "field_kinetics"}
_OPTIONAL = {"gauss_edges", "gauss_orders", "impurity_radial", "angular_depth", "lo_longitudinal",
             "spectral_scatter", "packed_vertices", "packed_kinetics", "poisson_interval", "la_vertex",
             "la_nangle", "la_order", "la_phase_limit", "la_algorithm", "matsubara_compress",
             "bdd_refinement", "bdd_quadrature", "bdd_start", "bdd_radial_order", "bdd_coordinates",
             "bdd_interface", "bdd_kernel_groups", "bdd_kernel_reduced", "bdd_contour_span"}


def _card_options(cfg):
    """Для продолжения действует набор полей Runner БДД. Старые карточки читаются отдельно."""
    _require(_REQUIRED <= cfg.keys() <= _REQUIRED | _OPTIONAL, "BDD card fields")
    _bdd_contour_options(cfg)
    for key in _INTS | ({"angular_depth", "poisson_interval", "la_order", "la_nangle"} & cfg.keys()):
        _require(type(cfg[key]) is int and -(2**63) <= cfg[key] < 2**63, "BDD integer "+key)
    for key in _REALS | ({"la_phase_limit"} & cfg.keys()):
        _require(type(cfg[key]) in (int, float) and math.isfinite(cfg[key]), "BDD real "+key)
    _require(sum(cfg["cells"]) >= 3 and cfg["rings"] >= 2 and cfg["angles"] >= 4
             and cfg["qz_nodes"] >= 3 and cfg["energy_lo_max"]-cfg["energy_lo_min"] > 2
             and min(cfg["kmax_nm_inv"], cfg["qmax_nm_inv"], cfg["seed_meV"], cfg["la_cutoff_meV"],
                     cfg.get("angular_depth", 14), cfg.get("la_phase_limit", 8.)) > 0
             and 0 <= cfg["projection_limit"] < 1 and 0 < cfg["tolerance"] < 1
             and cfg["mix"] == .5 and cfg["poisson_mix"] == 1, "BDD grid or solver options")
    if "bdd_radial_order" in cfg:
        order = cfg["bdd_radial_order"]
        _require(type(order) is int and 1 <= order <= 128, "BDD radial integration order")
    _gauss_panels(cfg)
    _require(cfg.get("impurity_radial", "node") in ("node", "cell_pair"), "impurity radial rule")
    _require(cfg.get("bdd_start", "first-map-v2") == "first-map-v2", "BDD requested first map")
    field_defaults(cfg)


def field_options(t, cfg):
    f = t["matsubara"]["continuation"]
    _card_options(cfg)
    _require(("radial_order" in f) == ("bdd_radial_order" in cfg)
             and identical(f.get("radial_order"), cfg.get("bdd_radial_order")), "BDD applied radial order")
    if "radial_order" in f:
        _require("mass_rule" in f and not {"vertex", "vertex_power", "vertex_window", "mass"} & f.keys(),
                 "BDD nodal measurements on integrated field")
    _require(identical(t["configuration"], cfg), "BDD field options")
    _require(f["physical_validation"] == "pending" and f["closure"] == "paired_cauchy"
             and f["axes"] == "rank,rank,energy,ring"
             and f["measure"] == "g_s radial step/(2pi), densities per donor sheet, A/cm2, W/cm2",
             "BDD field measure or verdict")
    _require(type(f["stride"]) is int and f["stride"] == cfg["field_stride"]
             and type(f["free_count"]) is int and 0 <= f["free_count"] <= cfg["free_steps"]
             and type(f["resume"]) is bool and type(f["checkpoint"]) is bool
             and t["discrete_stationary"] is (f["status"] == "stationary"), "BDD field status")
    _require(all(set(entry) == {"element", "shape", "sha256"} for entry in t["mode_files"].values()),
             "BDD binary metadata")
    provenance(t)


def _storage(env, cfg, n, pad, nz, shift, field, *, detailed=False):
    """Пересчитываем добавку поля к ресурсам, включая подготовленное состояние."""
    k, r = cfg["rings"], cfg["rank"]
    reach = abs(shift)*(cfg["bdd_periods"]//2)
    full = n+2*pad
    band = min(k*n-1, (pad+reach+1)*k-1)
    pairs = nz*(nz+1)//2
    threads = env["julia_threads"]
    _require(type(threads) is int and threads > 0, "BDD worker count")
    matrices = 16*r*r*k*n
    factor = 16*(3*band+1)*n*k
    contacts = 16*(full+2*reach)*(r+2)**2*min(k, threads)
    work = 16*full*k*(4*pairs+72*r*r+8*nz)
    history = 8192*cfg["field_steps"]+1024*cfg["max_dress"]+128*(nz*k+n)
    if "zero_rule" in field:
        history += 6*(8192+128*nz*k)
    memory = factor+contacts+work+2*history+256*2**20
    disk = 13*matrices+24*nz+2*history
    poles = 106 if cfg["matsubara_grid"] == "standard" else 160
    vertex = 16*(7*full**2+4*full*poles+nz*r*(8*full+poles))
    # Добавка под вершины появилась одновременно с комплексным весом.
    # До публикации currents версию различает лишь сама заявка.
    options = (memory, memory+vertex)
    parts = {}
    window = 4*matrices+8*nz+16*12*r*k*full+8*24*k*full
    if "window_rule" in field:
        _require(field["window_rule"] == "vertex-window-v1", "BDD vertex window rule")
        options = (memory+vertex+window,)
    elif "currents" in field:
        options = (memory+vertex if _complex_flux(field) else memory,)
    if "mass_rule" in field:
        guard = mass_guard(reach, pad)
        span = full+2*guard
        extended = 16*(span+2*reach)*(r+2)**2*min(k, threads)
        extension = 16*(span+full)*k*(2*pairs+24*r*r+8*nz)+extended
        options = (max(options[0], extension+2*history+256*2**20),)
        disk += 16*r*r*k*(n+2*guard+1)
        if detailed or "single_matrix" in env["field_storage"]:
            parts = dict(single_matrix=matrices, factor=factor, thread_contacts=contacts,
                         work=work, vertex=vertex, window=window,
                         history=history, extension=extension, extended_contacts=extended)
    if "bdd_radial_order" in cfg:
        if "original_band" in env["field_storage"]:
            # У старых архивов полная полоса. У новой схемы проверяем
            # фактическое число элементов исходной матрицы и полосу LU.
            _require(parts and "mass_rule" in field, "BDD radial work layout")
            count = n*k
            original = 8*((2*band+1)*count-band*(band+1)+count)
            lu = 8*(3*band+1)*count
            rows = 8*(2*band+1)*min(count, threads)
            tile = min(n, max(256, 2*pad))+2*pad
            factor = original+lu+rows
            work = 16*k*(2*tile*pairs+full*(2*pairs+72*r*r+8*nz))
            kernel = env.get("la_storage", {}).get("kernel")
            unit = 8*nz*nz*(k*(k+1)//2)
            _require(type(kernel) is int and kernel > 0 and kernel % unit == 0, "BDD LA kernel storage")
            groups = kernel//unit+1
            mixed = 20*16*(n*k*(3*r*(r+1)//2+r*r)+nz)
            banks = 32*tile*k*pairs+16*pairs*k*k*groups
            response = (48*full*k*(pairs+nz+r*r)+8*(pairs+nz)*k*k*groups
                        +8*full*k*(3+2*(cfg["bdd_periods"]//2)))
            refresh = mixed+banks+response+12*16*full*k*r*r+13*matrices
            options = (factor+contacts+work+2*history+256*2**20,)
            parts.update(refresh=refresh, original_band=original, lu_band=lu, row_work=rows, tile_rows=tile,
                         factor=factor, work=work, vertex=0, window=0, extension=0, extended_contacts=0)
        extra = 16*full*k*(6*r*r+9*nz+2)+8*nz*k*cfg["bdd_radial_order"]
        options = tuple(value+extra for value in options)
        if "refresh" in parts:
            options = tuple(value+max(0, parts["refresh"]-work-extra) for value in options)
    if "bdd_start" in cfg:
        _require(field.get("start_rule") == cfg["bdd_start"] == "first-map-v2", "BDD required first map")
    if "start_rule" in field:
        start_work = 32*nz*n*k+128*nz*k+65536
        start_disk = 4*matrices+8*nz+start_work
        parts.update(start_work=start_work, start_disk=start_disk)
        options = tuple(value+start_work for value in options)
        disk += start_disk
    _require((not detailed or (parts and "window_rule" in field and "zero_rule" in field))
             and any(identical(env["field_storage"], dict(memory=value, disk=disk, **parts))
                     and value <= env["required_memory_bytes"] for value in options)
             and disk <= env["required_disk_bytes"],
             "BDD field storage")


def _reference(t, f, shift, mu, nz):
    b = t["matsubara"]
    expected = {key: b["contour"]["rules"][0][key] for key in _RULE}
    _require(identical(f["rule"], expected) and type(f["shift"]) is int and f["shift"] == shift
             and identical(f["mu"], mu), "BDD contour reference")
    scale = 1e3*t["passport"]["E0_eV"]
    _same(f["voltage"], shift*expected["step"], "BDD signed shift")
    _same(f["voltage_mV"], scale*f["voltage"], "BDD field mV")
    _same(t["hartree_meV"], scale*_values(f["potential"], (nz,)), "BDD thermal potential")


def field_shapes(t, cfg, measure):
    """На каждом пути допускаются только опубликованные состояния этого этапа."""
    b, nz = t["matsubara"], len(measure[1])
    f = b["continuation"]
    n, pad, s, _, _, mu, _ = contour_mesh(t, measure)
    shift = s*cfg["field_stride"]
    _require(0 < abs(shift) < n, "BDD field window")
    detailed = t.get("bdd_layout", {}).get("schema") in ("qcl-negf-bdd-layout/v2", "qcl-negf-bdd-layout/v3")
    _storage(t["environment"], cfg, n, pad, nz, shift, f, detailed=detailed)
    axes = (cfg["rank"], cfg["rank"], n, cfg["rings"])
    real, complex_shapes = {}, {}
    keys = _BASE.copy()
    if "bdd_radial_order" in cfg:
        keys.add("radial_order")
    if mass_rule(f):
        keys.add("mass_rule")
        if "mass" in f:
            keys.add("mass")
            complex_shapes.update(checked_mass_shapes(t, cfg))
    if optical_rule(f):
        keys.add("optical_rule")
    if zero_rule(f):
        keys.add("zero_rule")
    if check_rule(f):
        keys.update(("screen_rule", "screen"))
    if window_rule(f):
        keys.add("window_rule")
        if "vertex_window" in f:
            keys.add("vertex_window")
    status = f["status"]
    ready = b["status"] == "converged" and b["contour"]["passed"] is True
    _require(ready == (status != "blocked_zero"), "BDD thermal gate")
    if ready:
        keys.update(("mu", "potential", "rule", "shift", "voltage", "voltage_mV", "lower", "history"))
        _reference(t, f, shift, mu, nz)
        lower_history(f["lower"], cfg["max_dress"])
        complex_shapes["bdd_lower"] = axes
        if status == "causal_seed":
            # Выполнен только нижний контур. Старта поля, моста и входа
            # для повтора поля у такой опоры быть не может.
            _require(f["lower"]["passed"] and f["checkpoint"] is False and f["resume"] is False
                     and "mass_rule" in f and f.get("start_rule") == cfg.get("bdd_start")
                     and "diagnostic_sha256" in f, "BDD causal seed")
            keys.add("diagnostic_sha256")
        elif f["lower"]["passed"]:
            keys.add("bridge")
            check_bridge(f["bridge"])
            _require(status in _ACTIVE if f["bridge"]["passed"] else status == "inconsistent_zero",
                     "BDD bridge gate")
        else:
            _require(status == "zero_budget", "BDD lower gate")
    if status in _ACTIVE:
        keys.update(("gauss", "charge", "currents"))
        _require(f["history"] and (not f["resume"] or f["checkpoint"]), "BDD missing state")
        if _complex_flux(f):
            keys.add("flux_rule")
    if "vertex" in f:
        _require(status in ("stationary", "unbalanced"), "BDD premature vertex")
        keys.add("vertex")
    if "vertex_power" in f:
        _require("vertex" in f and _complex_flux(f), "BDD power needs vertex and complex flux")
        keys.add("vertex_power")
    if status not in _ACTIVE:
        _require(f.get("history", []) == [] and f["free_count"] == 0
                 and f["resume"] is f["checkpoint"] and (not f["resume"] or status == "inconsistent_zero"),
                 "BDD premature continuation")
    if f["checkpoint"]:
        keys.add("checkpoint_sha256")
    elif status == "budget" and "diagnostic_sha256" in f:
        keys.add("diagnostic_sha256")
    keys.update(start_keys(f, status in _ACTIVE))
    _require(set(f) == keys, "BDD continuation metadata")
    prefixes = ["used", "fresh"] if status in _ACTIVE else []
    if f["checkpoint"]:
        prefixes.append("prepared")
    for prefix in prefixes:
        real[f"bdd_{prefix}_U"] = (nz,)
        for key in "rnph":
            complex_shapes[f"bdd_{prefix}_{key}"] = axes
    return real, complex_shapes


def _prepared(files, cfg, f):
    state = {key: files["bdd_prepared_"+key] for key in "rnphU"}
    _values(state["U"])
    shape = (cfg["rank"], cfg["rank"], f["rule"]["length"], cfg["rings"])
    minimum = math.inf
    for k in range(cfg["rings"]):
        ring = _ring(state, k, shape)
        minimum = min(minimum, _minimum(ring["n"]), _minimum(ring["p"]))
    _require(minimum >= -1e-10, "BDD prepared positivity")
    if f["resume"] and len(f["history"]) == 1:
        for key, value in state.items():
            _require(np.array_equal(value, files["bdd_used_"+key]), "BDD replay input "+key)
    return minimum


def _observables(f, nz, nk):
    row = f["history"][-1]
    charge, currents, gauss = f["charge"], f["currents"], f["gauss"]
    _require(set(gauss) == set(GAUSS) and set(currents) == {"current", "direct", "flux", "seam",
             "collision", "balance"} and set(currents["balance"]) == set(BALANCE)
             and set(charge) == {"number", "by_ring", "profile", "thermal", "correction",
                                 "direct_number", "direct_difference"}, "BDD observables")
    n = f["rule"]["length"]
    for key in ("current", "direct", "flux"):
        _values(currents[key], (nz+1,))
    for key in ("seam", "collision"):
        _values(currents[key], (2, n))
    _same(_values(charge["by_ring"], (nk, nz)).sum(0), _values(charge["profile"], (nz,)),
          "BDD sum over rings", atol=1e-13)
    _same(charge["number"], math.fsum(charge["profile"]), "BDD sum over cells", atol=1e-13)
    _same(charge["number"], charge["thermal"]+charge["correction"], "BDD split charge", atol=1e-13)
    _require(currents["current"][0] == row["current"]
             and ("window_rule" not in f or currents["flux"][0] == row["flux"])
             and all(v == row[k] for k, v in (currents["balance"] | gauss).items())
             and all(charge[k] == row[k] for k in ("number", "direct_number", "direct_difference")),
             "BDD final history")


def field_report(root, t, cfg, measure, files, *, restart=None):
    """Проверяем историю и исходную точку до обращения больших матриц."""
    f = t["matsubara"]["continuation"]
    result = {key: f[key] for key in ("status", "stride", "resume", "free_count", "checkpoint")}
    result.update(numerical_free_count=0, numerical_tail_passed=False, steps=0,
                  physical_validation="pending")
    if "radial_order" in f:
        result["radial_order"] = f["radial_order"]
    if "mass_rule" in f:
        result["mass_rule"] = f["mass_rule"]
    if "optical_rule" in f:
        result["optical_rule"] = f["optical_rule"]
    if "window_rule" in f:
        result["window_rule"] = f["window_rule"]
    if "zero_rule" in f:
        result["zero_rule"] = f["zero_rule"]
        if "bridge" in f:
            result["free_zero"] = verify_free_zero(t, cfg)
    if f["status"] in _ACTIVE:
        if _complex_flux(f):
            result["flux_rule"] = f["flux_rule"]
        result.update(field_history(f, cfg, t["passport"]["E0_eV"]))
        _observables(f, len(measure[1]), cfg["rings"])
        if "vertex" in f:
            result["vertex"] = verify_vertex(f, len(measure[1]))
        if "vertex_power" in f:
            result["vertex_power"] = verify_power(f, t["passport"], files["bdd_used_U"])
        if "vertex_window" in f:
            result["vertex_window"] = verify_window(f, cfg["free_steps"], t["passport"]["E0_eV"],
                                                    files["bdd_used_U"])
            window_support(f, t["passport"]["faces_nm"], files, files["bdd_used_U"])
    result["screen"] = verify_screen(f)
    result.update(checkpoint(root, t, cfg, files, restart))
    if f["checkpoint"]:
        result["prepared_minimum_psd"] = _prepared(files, cfg, f)
    if "start_rule" in f and f["status"] in _ACTIVE:
        result["field_input"] = verify_start(root, t, cfg, measure, files)
    else:
        _require(not (root/"bdd_start.toml").exists() and not any(root.glob("bdd_start_*.bin")),
                 "BDD unexpected first input")
    return result


def field_replay(t, cfg, measure, files, result):
    """Тепловой статус сохраняется отдельно. Допуск физической точки здесь не выдаётся."""
    f = t["matsubara"]["continuation"]
    if f["status"] == "blocked_zero":
        return result
    result.update(shift=f["shift"], voltage_mV=f["voltage_mV"],
                  lower_steps=len(f["lower"]["history"]), lower_free_count=f["lower"]["free_count"])
    result["zero_replay"] = replay_zero(t, cfg, measure, files)
    if "bridge" in f:
        result["bridge"] = {k: v for k, v in f["bridge"].items() if k != "free_zero"}
        if "free_zero" in result:
            z = result["free_zero"]
            z["anchor_agrees"] = result["zero_replay"]["anchor_agrees"]
            if not (z["anchor_agrees"] and z["integral_agrees"] and result.get("repeated_zero_agrees", True)):
                z.update(status="unknown", passed=False, diagnostic_only=True)
    if f["status"] in _ACTIVE:
        if "free_chain" not in result:
            result["replay"] = replay_field(t, cfg, measure, files)
        if "mass" in f:
            from .equilibrium_bdd_record import mass_input_sha256

            result["mass"] = replay_mass(t, cfg, measure, files)
            result["mass_input_sha256"] = mass_input_sha256(t)
        if "vertex" in f:
            result["vertex"].update(result["replay"].pop("vertex"))
        if "vertex_power" in f:
            result["vertex_power"].update(result["vertex"].pop("vertex_power"))
        row = f["history"][-1]
        if row["mode"] == "free":
            result["last_free_step"] = last_free_step(row, result["replay"])
            if "free_chain" in result:
                _require(result["last_free_step"]["agrees"], "BDD free final decision")
                result["last_free_step"]["from_history"] = []
            if "vertex_window" in f:
                _require(result["last_free_step"]["numerical_passed"], "BDD window numerical replay")
    return result
