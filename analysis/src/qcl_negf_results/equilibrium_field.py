"""Audit the optional, uncorrected field continuation of one thermal report."""
from __future__ import annotations

import hashlib
import math
from pathlib import Path
import re

import numpy as np

from . import equilibrium as eq
from .commits import safe_path
from .equilibrium_pv import check_retarded_residuals, hat_pv
from .equilibrium_sources import (_pack, _unpack, check_source_moments, check_source_residuals, source_moments)
from .source_residuals import source_residuals
from .free_tail import _LIMITS, audit_free_tail
from .resolution import field_power_residuals


_FIELD_KEYS = {"field_steps", "field_stride", "field_kinetics", "field_audit_period", "field_phase_check",
               "field_quadrature"}
_METHODS = ("direct", "packed", "guarded_local_fft")
_MODES = {"field_H0", "field_hamiltonian", "field_R", "field_L", "field_U", "field_A"}
_SOURCES = {"field_source_used", "field_source_fresh", "field_occupation", "field_previous"}
_CELL_TERMS = ("divergence", "collision", "redistribution", "transport",
               "split_error", "residual", "numerical", "unexplained")


def field_defaults(cfg: dict) -> dict:
    """Validate all field options together, preserving the original zero-only schema."""
    supplied = {key for key in cfg if key.startswith("field_")}
    if not supplied:
        return {}
    eq._require({"field_steps", "field_stride"} <= supplied <= _FIELD_KEYS, "field options")
    steps, stride = cfg["field_steps"], cfg["field_stride"]
    audit = cfg.get("field_audit_period", 1 if "matsubara_grid" in cfg else 24)
    method = cfg.get("field_kinetics", "direct")
    ne = 1 + (cfg["energy_lo_max"] - cfg["energy_lo_min"]) * cfg["lo_steps"]
    eq._require(all(type(x) is int for x in (steps, stride, audit)) and steps > 0
                and 0 < abs(stride) < ne and 1 <= audit <= 24, "field steps, stride or audit period")
    eq._require(type(cfg["eta_meV"]) in (int, float) and cfg["eta_meV"] == 0, "field requires zero eta")
    if "matsubara_grid" in cfg:
        eq._require(cfg.get("matsubara_contour") is True and method == "direct" and audit == 1
                    and not supplied.intersection({"field_phase_check", "field_quadrature"}),
                    "BDD field requires both contours and direct scattering on every step")
    phase = cfg.get("field_phase_check", False)
    modes = cfg.get("dump_modes", False)
    eq._require(type(phase) is bool and (not phase or
                (modes is True and cfg.get("dump_sources", modes) is True)), "field phase sources")
    eq._require("field_quadrature" not in cfg or (phase and cfg["field_quadrature"] == "paired"),
                "field quadrature option")
    eq._require(method in _METHODS and (method != "guarded_local_fft" or
                (cfg.get("acoustic_model") == "inelastic" and cfg["rank"] >= 2)), "field kinetics")
    return {"field_kinetics": method, "field_audit_period": audit}


def _digest(value):
    eq._require(isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value), "field source SHA-256")
    return value


def _positive(x, name, shape=()):
    result = eq._values(x, shape)
    eq._require(np.all(result >= 0), "negative field " + name)
    return result


def _moments(row, channels=5):
    c = eq._values(row["collision_A_cm2"], (channels,))
    p = eq._values(row["power_to_electrons_W_cm2"], (channels,))
    rel = _positive(row["collision_relative"], "collision residual", (channels,))
    eq._require(np.all(rel <= 1 + 128*eq._EPS), "field collision residual")
    for x, key in ((c, "absolute_collision_integral_A_cm2"), (p, "absolute_power_integral_W_cm2")):
        absolute = _positive(row[key], key, (channels,))
        eq._require(np.all(abs(x) <= (1 + 1e-12)*absolute), "field " + key)
    return c, math.fsum(p)


def _channel_screen(history, recorded=None):
    """Keep the signs of individual collisions even when the sum passes."""
    limit = _LIMITS["max_collision_A_cm2"]
    check = {"limit_A_cm2": limit}
    for key in ("used", "fresh"):
        counts = dict.fromkeys(eq._CHANNELS, 0)
        first = first_masked = failed = 0
        peak = None
        for row in history:
            step = row["step"]
            values = eq._values(row[key]["collision_A_cm2"], (len(eq._CHANNELS),))
            for name, value in zip(eq._CHANNELS, values, strict=True):
                counts[name] += int(abs(value) > limit)
                if peak is None or abs(value) > abs(peak["signed_peak_A_cm2"]):
                    peak = dict(channel=name, step=step, signed_peak_A_cm2=float(value))
            if max(abs(values)) > limit:
                first = first or step
                failed += 1
                if abs(math.fsum(values)) <= limit:
                    first_masked = first_masked or step
        check[key] = dict(**peak, first_violation=first, violating_steps=failed,
                          violations_by_channel=counts, first_masked_by_sum=first_masked)
    if recorded is not None:
        eq._require(isinstance(recorded, dict) and recorded.keys() == check.keys()
                    and recorded["limit_A_cm2"] == limit, "field channel screen limit")
        for key in ("used", "fresh"):
            item = recorded[key]
            eq._require(isinstance(item, dict) and set(item) == {
                "channel", "step", "signed_peak_A_cm2", "first_violation", "violating_steps"
            }, "field channel screen keys")
            for name, value in item.items():
                expected = check[key][name]
                eq._require(type(value) is type(expected) and value == expected, "field channel screen " + name)
    return check


def _cells(cells, j, f, used):
    """Check all algebraic closures. A nonzero projected continuity residual is a measurement."""
    n = len(j) - 1
    for units, profile in (("A_cm2", j), ("W_cm2", f)):
        terms = [eq._values(cells[key]["signed_" + units], (n,)) for key in _CELL_TERMS]
        norms = [_positive(cells[key]["L1_" + units], "cell norm", (n,)) for key in _CELL_TERMS]
        for x, norm in zip(terms, norms, strict=True):
            eq._require(np.all(abs(x) <= norm*(1 + 1e-12)), "field cell L1 bound")
        dj, collision, redistribution, transport, split, residual, numerical, unexplained = terms
        # The producer accumulates every term separately before subtraction.
        scale = np.maximum(1., np.sum(norms, axis=0) + abs(profile[1:]) + abs(profile[:-1]))
        for x, y, label in ((dj, np.diff(profile), "divergence"),
                            (split, transport - collision - redistribution, "split"),
                            (residual, dj - transport, "residual"),
                            (unexplained, residual - numerical, "unexplained")):
            eq._same(x, y, "field cell " + label, atol=1e-10*scale)
        if units == "A_cm2":
            pos = cells["max_unexplained_cell"]
            eq._require(type(pos) is int and pos == int(np.argmax(norms[-1])) + 1, "field residual cell")
            for name, value in (("collision_trace_error_L1_A_cm2", math.fsum(collision)-math.fsum(used)),
                                ("redistribution_trace_L1_A_cm2", math.fsum(redistribution))):
                limit = float(_positive(cells[name], name))
                eq._require(abs(value) <= limit + 1e-10*math.fsum(scale), "field " + name)


def _balance(row, p, voltage, stride, *, phase=False):
    """Reindex the *union* of shifted seams, including unmatched ends."""
    j = eq._values(row["current_A_cm2"], (len(p["faces_nm"]),))
    f = eq._values(row["energy_flux_W_cm2"], j.shape)
    energy = eq._values(p["energy_meV"])*1e-3
    seam = eq._values(row["seam_bins_A_cm2"], (2, len(energy)))
    left, right = seam
    eq._same(seam.sum(axis=1), j[[0, -1]], "field seam current",
             atol=1e-11*np.maximum(1., np.abs(seam).sum(axis=1)))
    eq._same(seam @ energy, f[[0, -1]], "field seam flux",
             atol=1e-11*np.maximum(1., np.abs(seam) @ abs(energy)))
    # At bias m h, compare J_R(E) with J_L(E + m h).
    a, b = max(stride, 0), max(-stride, 0)
    defect = np.pad(right, (a, b)) - np.pad(left, (b, a))
    m = abs(stride)
    unpaired = math.fsum(abs(defect[:m])) + math.fsum(abs(defect[-m:]))
    used, applied = _moments(row["used"], channels=1 if phase else 5)
    fresh, renewed = _moments(row["fresh"])
    power = field_power_residuals(period_mV=voltage*1e3, entry_current_A_cm2=float(j[0]),
                                  entry_flux_W_cm2=float(f[0]), exit_flux_W_cm2=float(f[-1]),
                                  applied_W_cm2=applied, fresh_W_cm2=renewed)
    continuity = float(j[-1] - j[0]) - math.fsum(used)
    l1 = math.fsum(abs(defect))
    checks = {"current_spread_A_cm2": np.ptp(j), "seam_L1_A_cm2": l1,
              "seam_unpaired_L1_A_cm2": unpaired, "continuity_A_cm2": continuity,
              "field_W_cm2": voltage*j[0], "field_plus_used_W_cm2": power["applied_balance_W_cm2"],
              "field_plus_fresh_W_cm2": power["fresh_balance_W_cm2"],
              "energy_continuity_W_cm2": power["energy_continuity_W_cm2"],
              "seam_energy_defect_W_cm2": power["seam_energy_defect_W_cm2"]}
    scale = 1 + np.sum(abs(used)) + np.sum(abs(j[[0, -1]]))
    # Bound rounding of the five-channel sums before cancellation. The
    # independent physical test below still uses the signed sum in W/cm².
    pscale = 1 + abs(voltage*j[0]) + np.sum(abs(f[[0, -1]]))
    pscale += math.fsum(abs(x) for key in ("used", "fresh") for x in row[key]["power_to_electrons_W_cm2"])
    for name, value in checks.items():
        tol = 32*eq._EPS*(pscale if name.endswith("_W_cm2") else scale)
        if name in ("seam_L1_A_cm2", "seam_unpaired_L1_A_cm2"):
            tol += len(defect)*eq._EPS*value
        eq._same(row["balance"][name], value, "field " + name, atol=tol)
    if not phase:
        _cells(row["cell_balance"], j, f, used)
    return {**power, "current_span_A_cm2": float(np.ptp(j)), "continuity_A_cm2": continuity,
            "seam_L1_A_cm2": l1, "max_collision_A_cm2": float(max(max(abs(used)), max(abs(fresh))))}


def _row(row, p, field):
    eq._require(type(row["voltage_cells"]) is int and row["voltage_cells"] == field["stride"]
                and type(row["lo_cells"]) is int and row["lo_cells"] == p["lo_steps"], "field energy shifts")
    profile = eq._values(row["profile"], (len(p["faces_nm"])-1,))
    sheet = math.fsum(profile)/(p["L0_m"]**2*1e4)
    signed = sheet/p["sheet_cm2"] - 1
    eq._same(row["raw_sheet_cm2"], sheet, "field sheet", rtol=16*len(profile)*eq._EPS)
    eq._same(row["r_number"], abs(signed), "field charge", atol=16*len(profile)*eq._EPS)
    sigma = _positive(row["r_sigma_R_L_U"], "source residuals", (5, 3))
    spectral = _positive(row["spectral_error_by_ring"], "spectrum", (len(p["k_nm_inv"]),))
    change = _positive(row["change_L_U"], "occupation change", (2,))
    for key in ("r_K", "r_identity", "r_dyson"):
        _positive(row[key], key)
    eq._values(row["projected_sheet_cm2"], ())
    eq._values(row["min_psd_relative_L_U_A"], (3,))
    for key in ("plus_lesser_greater_cm2", "minus_lesser_greater_cm2"):
        eq._values(row["edge"][key], (2,))
    if p.get("acoustic", {}).get("model") == "inelastic":
        la = row["la"]
        eq._same(la["stationary_lattice_K"], p["lattice_K"], "field LA bath")
        eq._same(la["cutoff_meV"], p["acoustic"]["cutoff_meV"], "field LA cutoff")
        eq._require(la["max_shift"] == p["acoustic"]["shifts"], "field LA support")
        for key in ("lower_L_U_cm2", "upper_L_U_cm2"):
            eq._values(la[key], (2,))
    else:
        eq._require("la" not in row, "unexpected field LA report")
    # These are all node measurements. Never populate a continuous integral
    # or an off-grid residual with the corresponding nodal value.
    values = {**_balance(row, p, field["voltage_V"], field["stride"]),
              "node_charge_fraction": signed, "spectral_defect": float(max(spectral)),
              "r_Sigma": float(sigma.max()), "r_K": row["r_K"],
              "change_L": float(change[0]), "change_U": float(change[1])}
    gauss = eq._gauss_flux(p, field["hartree_meV"], profile)
    values["r_P"] = gauss["r_P"]
    return {"step": row["step"], "method": row["method"], "audited": row["audited"], "fallback": row["fallback"],
            "input_sha256": row["input_sha256"], "output_sha256": row["output_sha256"],
            "raw_sheet_cm2": sheet, "entry_current_A_cm2": row["current_A_cm2"][0],
            "mean_current_A_cm2": eq._current_profile(row, p["faces_nm"])["mean_current_A_cm2"],
            "applied_W_cm2": math.fsum(row["used"]["power_to_electrons_W_cm2"]),
            "fresh_W_cm2": math.fsum(row["fresh"]["power_to_electrons_W_cm2"]),
            "gauss_roundoff": gauss["r_P_roundoff_bound"], "values": values}


def _comparison(row):
    """Audit the numerical agreement record separately from the physical margins."""
    data = row["comparison"]
    relative = _positive(data["relative"], "comparison blocks", (5, 2))
    eq._same(data["source_relative"], relative.max(), "field comparison source maximum")
    zero, small = [eq._values(data[key], (5, 2)) for key in ("count_zero", "count_small")]
    nodes = len(row["spectral_error_by_ring"])*len(row["seam_bins_A_cm2"][0])
    eq._require(zero.dtype.kind in "iu" and small.dtype.kind in "iu"
                and np.all((0 <= zero) & (zero <= small) & (small <= nodes)), "field comparison counts")
    error = float(_positive(data["report_error"], "comparison error"))
    for kind, unit in (("collision", "A_cm2"), ("power", "W_cm2")):
        scale = _positive(data[f"{kind}_scale_{unit}"], "comparison scale", (5,))
        gap = _positive(data[f"{kind}_gap_{unit}"], "comparison gap", (5,))
        # A trace difference is bounded by the sum of absolute gain and
        # loss. Their cancellation need not be resolved relative to zero.
        lhs = row["fresh"][f"absolute_{kind}_integral_{unit}"]
        eq._require(np.all(lhs <= (1+1e-10)*scale)
                    and np.all(gap/np.maximum(np.finfo(float).tiny, scale) <= error*(1+128*eq._EPS)),
                    "field comparison moment scale or gap")
    eq._require(type(data["same_occupation"]) is bool and type(data["same_decisions"]) is bool,
                "field comparison decisions")
    agree = data["same_occupation"] and data["same_decisions"] and max(error, data["source_relative"]) <= 2e-12
    eq._require(data["agreement"] is agree, "field comparison agreement")
    return agree


def _accelerated(field):
    return field["kinetics"] != "direct" and field["audit_period"] > 1 and field["steps"] >= 11


def _guard_error(value, *, checked):
    # A nonzero source divided by an exactly zero reference has infinite
    # relative error. Core always audits the trial in this case.
    eq._require(type(value) in (float, int) and value >= 0 and
                (math.isfinite(value) or checked), "field LA guard discrepancy")
    return value


def _method(field, row, prior, fallback, audits):
    """Match the direct controls, permanent fallback and change-of-decision rule."""
    n, step = field["steps"], row["step"]
    kinetics, period = field["kinetics"], field["audit_period"]
    trial = _accelerated(field) and step <= n-8 and not fallback
    direct = row["method"] == "direct"
    scheduled = step == 1 or step % period == 0 or step == n-8
    decisions = (row["r_K"] <= 1e-8, np.max(row["r_sigma_R_L_U"]) <= 1e-8,
                 abs(row["balance"]["field_plus_fresh_W_cm2"]) <= 5e-5,
                 max(map(abs, row["fresh"]["collision_A_cm2"])) <= .05)
    if "channel_screen" in field:
        decisions += tuple(abs(v) <= _LIMITS["max_collision_A_cm2"] for key in ("used", "fresh")
                           for v in row[key]["collision_A_cm2"])
    eq._require(row["audited"] is direct and
                (direct or (trial and row["method"] == kinetics and not scheduled and decisions == prior)),
                "field direct control")
    eq._require(("comparison" in row) == (trial and direct), "field comparison")
    if "comparison" in row:
        eq._require(row["comparison"]["final_check"] is (step == n-8), "field final direct control")
        fallback |= not _comparison(row)
    eq._require(("la_guard" in row) == (trial and kinetics == "guarded_local_fft"), "field LA guard")
    if "la_guard" in row:
        guard = row["la_guard"]
        last = guard["last"]
        mode = last["mode"]
        eq._require(mode in ("freeze", "audit", "fft") and (mode == "freeze") == scheduled,
                    "field LA guard mode")
        audits += int(mode != "fft")
        eq._require(type(guard["calls"]) is int and guard["calls"] == step
                    and type(guard["audits"]) is int and guard["audits"] == audits
                    and type(guard["disabled"]) is bool, "field LA guard counts")
        nodes = len(row["spectral_error_by_ring"])*len(row["seam_bins_A_cm2"][0])
        eq._require(type(last["suspect"]) is int and type(last["repaired"]) is int and
                    0 <= last["suspect"] <= last["repaired"] <= nodes, "field LA guard replacements")
        _guard_error(last["raw"], checked=mode != "fft" and last["suspect"] > 0)
        score = _guard_error(last["audit"], checked=mode != "fft" and guard["disabled"])
        eq._require(_guard_error(guard["audit"], checked=guard["disabled"]) == score, "field LA guard audit")
        eq._require(guard["final_check"] is (step == n-8) and (mode != "fft" or score == 0)
                    and guard["disabled"] == (score > 2e-12),
                    "field LA guard disable")
        fallback |= guard["disabled"]
    eq._require(row["fallback"] is fallback and (not fallback or direct), "field fallback")
    return decisions, fallback, audits


def _storage(root, t, files):
    """Verify that the selected acceleration and exported bytes were admitted."""
    budget = t["environment"]["field_storage"]
    field = t["field"]
    fast = _accelerated(field)
    guarded = fast and field["kinetics"] == "guarded_local_fft"
    for key in ("vertices", "guard", "history", "dump", "memory", "disk", "checkpoint", "rejection"):
        eq._require(type(budget[key]) is int and budget[key] >= 0, "field storage " + key)
    size = sum(safe_path(root, key+".bin").stat().st_size for key in files)
    p = t["passport"]
    occupation = 16*t["configuration"]["rank"]**2*len(p["energy_meV"])*len(p["k_nm_inv"]) if fast else 0
    eq._require((budget["vertices"] > 0) == fast and (budget["guard"] > 0) == guarded
                and budget["checkpoint"] == 6*occupation and budget["rejection"] == 5*occupation
                and budget["dump"] == size and
                budget["disk"] >= size + budget["history"] + budget["rejection"] + budget.get("phase_dump", 0)
                and budget["memory"] >= budget["vertices"] + budget["guard"] + budget["history"] +
                budget["checkpoint"] + budget.get("phase_memory", 0) > 0,
                "field storage or accelerated plan")


def _timing(field):
    """Keep the cost of rejected work and direct controls visible without estimating a speedup."""
    history = field["history"]
    discarded = field.get("replay", {}).get("discarded", [])
    keys = ("trial_seconds", "direct_seconds", "comparison_seconds", "hash_seconds")
    if not ({"plan_seconds", "initial_hash_seconds"} & field.keys() or
            any(set(keys) & row.keys() for rows in (history, discarded) for row in rows)):
        return None

    def totals(rows):
        trial = direct = controls = 0
        for row in rows:
            compared = "comparison" in row
            audited = row["audited"]
            trial += int(compared or not audited)
            direct += int(audited)
            controls += int(compared)
            active = (compared or not audited, audited, compared, True)
            for key, used in zip(keys, active, strict=True):
                eq._require(key in row and (float(_positive(row[key], key)) == 0 or used),
                            "field timing " + key)
        return {"trial_calls": trial, "direct_calls": direct, "comparisons": controls,
                **{key: math.fsum(row[key] for row in rows) for key in keys}}

    result = {"accepted": totals(history), "discarded": totals(discarded)}
    for key in ("seconds", "plan_seconds", "initial_hash_seconds"):
        eq._require(key in field, "field timing " + key)
        result[key] = float(_positive(field[key], key))
    return result


def _handover(row, step, digest):
    eq._require(type(row["step"]) is int and row["step"] == step and row["free"] is True,
                "field free sequence")
    eq._require(_digest(row["input_sha256"]) == digest, "field source handover")
    return _digest(row["output_sha256"])


def _replay(root, t, checkpoint, prior, audits, digest):
    """Follow the rejected branch without admitting any of its rows to the free tail."""
    field, p, cfg = t["field"], t["passport"], t["configuration"]
    replay = field["replay"]
    rejected = replay["discarded"]
    detected = replay["detected_step"]
    eq._require(_accelerated(field) and type(detected) is int and
                checkpoint < detected <= field["steps"]-8 and isinstance(rejected, list)
                and len(rejected) == detected-checkpoint, "field discarded interval")
    for step, row in enumerate(rejected, checkpoint+1):
        digest = _handover(row, step, digest)
        _row(row, p, field)
        prior, failed, audits = _method(field, row, prior, False, audits)
        eq._require(failed is (step == detected) and row["audited"] is failed, "field rejected control")
    src = replay["source_file"]
    eq._require(replay["input_sha256"] == rejected[-1]["input_sha256"] == src["sha256"],
                "field rejected source handover")
    _digest(replay["trial_output_sha256"])
    meta = {"mode_endian": src["endian"], "mode_files": {"field_rejected_source": src}}
    shape = (cfg["rank"]**2, 2, len(p["energy_meV"]), len(p["k_nm_inv"]), 5)
    matrix = eq._read_modes(root, meta, "field_rejected_source", shape, real=True)
    for k in range(shape[3]):
        for j in range(shape[4]):
            eq._values(matrix[:, :, :, k, j])
    return {"checkpoint_step": checkpoint, "detected_step": detected, "discarded_steps": len(rejected),
            "input_sha256": src["sha256"], "trial_output_sha256": replay["trial_output_sha256"]}


def verify_equilibrium_field(root: Path, t: dict, measure: tuple) -> dict | None:
    """Validate the entire requested field trajectory, including a failed physical screen."""
    cfg = t["configuration"]
    expected = field_defaults(cfg)
    actual_files = {f.stem for f in root.glob("field_*.bin")}
    eq._require(not any(k.startswith("field_") for k in t.get("mode_files", {})), "field files in thermal step")
    if not expected:
        eq._require("field" not in t and "field_storage" not in t.get("environment", {}) and not actual_files,
                    "unexpected field data")
        return None
    eq._require("field" in t, "missing field trajectory")
    field, p = t["field"], t["passport"]
    for key in ("steps", "stride", "audit_period", "kinetics"):
        val = cfg["field_" + key]
        eq._require(type(field[key]) is type(val) and field[key] == val, "field " + key)
    eq._require(field["geometry"] == "fixed_equilibrium_modes" and field["hartree"] == "held"
                and field["trajectory_verified"] is False
                and field["physical_validation"] == "pending" and field["measure"] == t["measure"],
                "field geometry, Hartree mode, verdict or measure")
    eq._same(field["voltage_V"], field["stride"]*p["width_meV"]*1e-3, "field voltage")
    eq._same(field["hartree_meV"], t["hartree_meV"], "held field Hartree")
    origin = eq._unit(p["resolved_physics"]["physical"]["position_origin"], "m")
    eq._same(field["z0_nm"], origin*1e9, "field position origin")
    history = field["history"]
    eq._require(isinstance(history, list) and len(history) == field["steps"], "field history length")
    checked = ["field_measure", "held_hartree", "source_hash_chain", "direct_controls",
               "seam_translation", "cell_closure", "channel_balances", "nodal_gauss"]
    unverified = ["off_grid_equations", "continuous_charge_and_profile", "grid_convergence",
                  "self_consistent_hartree", "fresh_collision_kernel_replay", "physical_acceptance"]
    prior, fallback, audits = None, False, 0
    checkpoint = replay = None
    eq._require(field["direct_fallback"] is ("replay" in field), "field replay status")
    if "replay" in field:
        checkpoint = field["replay"]["checkpoint_step"]
        eq._require(type(checkpoint) is int and 0 <= checkpoint < field["steps"]-8
                    and (checkpoint == 0 or history[checkpoint-1]["audited"] is True),
                    "field replay checkpoint")
        eq._require("field_rejected_source" in actual_files, "field rejected source")
        actual_files.remove("field_rejected_source")
    previous = _digest(field["initial_sha256"])
    if cfg["dump_sources"]:
        eq._require(previous == t["mode_files"]["source_fresh"]["sha256"], "field initial source handover")
        checked.append("initial_equilibrium_source_hash")
    else:
        unverified.append("initial_equilibrium_source_file")
    details, tail = [], []
    with safe_path(root, "summary.toml").open("rb") as stream:
        origin_hash = hashlib.file_digest(stream, "sha256").hexdigest()
    for step, row in enumerate(history, 1):
        if step-1 == checkpoint:
            replay = _replay(root, t, checkpoint, prior, audits, previous)
            checked.append("rejected_branch_and_checkpoint_replay")
            fallback = True
        previous = _handover(row, step, previous)
        data = _row(row, p, field)
        prior, fallback, audits = _method(field, row, prior, fallback, audits)
        eq._require(fallback is (replay is not None), "field unreplayed fallback")
        if "comparison" in row:
            data["comparison"] = {key: row["comparison"][key] for key in
                                  ("source_relative", "report_error", "same_occupation", "same_decisions",
                                   "agreement", "final_check")}
        if "la_guard" in row:
            guard = row["la_guard"]
            data["la_guard"] = {key: guard["last"][key] for key in ("mode", "suspect", "repaired", "audit")}
        details.append(data)
        tail.append({"source_sha256": origin_hash, "step": step, "free": True, "values": data["values"]})
    eq._require(field["direct_fallback"] is fallback, "field final fallback")
    screen = audit_free_tail(tail, first_step=1, expected_steps=field["steps"])
    channels = _channel_screen(history, field.get("channel_screen"))
    if "channel_screen" in field:
        eq._require(field["channel_screen"] is not None, "field channel screen")
        checked.append("per_channel_decisions")
    matrices = phase = quadrature = None
    from .equilibrium_phase import phase_files
    from .equilibrium_quadrature import quadrature_files
    actual_phase = phase_files(t) | quadrature_files(t)
    eq._require(actual_phase <= actual_files, "field phase files")
    actual_files -= actual_phase
    files = (_MODES if cfg["dump_modes"] else set()) | (_SOURCES if cfg["dump_sources"] else set())
    eq._require(("files" in field) == bool(files) and set(field.get("files", {})) == files == actual_files,
                "field binary witnesses")
    _storage(root, t, files)
    checked.append("field_storage_and_plan")
    if cfg["dump_modes"]:
        matrices = _matrices(root, t, measure)
        phase = matrices.pop("phase_check", None)
        quadrature = matrices.pop("quadrature_check", None)
        if quadrature is not None:
            checked.append("quadrature_inputs_and_weights")
            if quadrature["comparison"] is None:
                unverified.append("unresolved_quadrature")
            else:
                checked.append("paired_field_integrals")
        if phase is not None:
            checked.append("quarter_step_inputs")
            if all(row["status"] == "ok" for row in phase["samples"]):
                checked.append("both_quarter_step_observables")
            else:
                unverified.append("unresolved_quarter_steps")
        checked.extend(["last_voltage_tilt", "last_matrix_charge", "last_cut_currents_and_flux",
                        "last_metric_spectral_integral", "last_local_identity"])
        if cfg["dump_sources"]:
            checked.extend(["last_source_hashes", "last_source_moments", "last_source_residuals",
                            "last_occupation_change", "last_translated_kinetics", "last_dyson_replay"])
        else:
            unverified.append("last_source_replay")
        if field["steps"] > 1:
            unverified.append("earlier_field_matrix_steps")
    else:
        unverified.append("all_field_matrix_observables")
    return {"stride": field["stride"], "voltage_V": field["voltage_V"], "kinetics": field["kinetics"],
            "steps": field["steps"], "audit_period": field["audit_period"], "measure": field["measure"],
            "initial_sha256": field["initial_sha256"], "direct_steps": sum(s["audited"] for s in details),
            "replay": replay, "trajectory_verified": False, "timing": _timing(field),
            "geometry": field["geometry"], "hartree": field["hartree"], "direct_fallback": fallback,
            "history": details, "free_tail": screen, "channel_screen": channels, "last_matrices": matrices,
            "phase_check": phase, "quadrature_check": quadrature,
            "checked": checked, "unverified": unverified, "physical_validation": "pending"}


def _sources(root, meta, t, weights, wk, scale):
    cfg, p = t["configuration"], t["passport"]
    shape = (cfg["rank"]**2, 2, len(weights), len(wk))
    row = t["field"]["history"][-1]
    for key, digest in (("field_source_used", "input_sha256"), ("field_source_fresh", "output_sha256")):
        eq._require(meta["mode_files"][key]["sha256"] == row[digest], "field source file handover")
    pair = [eq._read_modes(root, meta, key, (*shape, len(t["channels"])), real=True)
            for key in ("field_source_used", "field_source_fresh")]
    occ, previous = [eq._read_modes(root, meta, key, shape, real=True)
                     for key in ("field_occupation", "field_previous")]
    kw = dict(energy_meV=p["energy_meV"], k_nm_inv=p["k_nm_inv"],
              energy_weights=weights, radial_weights=wk)
    change = source_residuals(previous, occ, **kw)
    ratios = [v.norm/max(v.fresh_norm, math.sqrt(np.finfo(float).tiny)) for v in change.values()]
    eq._same(ratios, row["change_L_U"], "field occupation change", atol=1e-14, rtol=2e-10)
    sigma = row["r_sigma_R_L_U"]
    result = {"residuals": check_source_residuals(*pair, **kw, labels=t["channels"], reported=sigma),
              "r_retarded": check_retarded_residuals(*pair, energy_weights=weights,
                                                     radial_weights=wk, reported=sigma),
              "change_L_U": ratios}
    for key, array in zip(("used", "fresh"), pair, strict=True):
        moments = source_moments(array, occ, weights=weights[:, None]*wk,
                                 energy_e0=np.asarray(p["energy_meV"])*1e-3/p["E0_eV"],
                                 current_scale=scale, energy_scale_eV=p["E0_eV"])
        check_source_moments(moments, row[key])
        result[key] = moments
    # LO deficits are missing *input* rows of the two reciprocal shifts.
    # For plus[j,j+n]=1 the unmatched inputs are at the low edge.
    trace = occ[:cfg["rank"]].sum(axis=0)
    density = (trace @ wk)*weights/(p["L0_m"]**2*1e4)
    lo = p["lo_steps"]
    for key, edge in (("plus_lesser_greater_cm2", slice(None, lo)),
                      ("minus_lesser_greater_cm2", slice(-lo, None))):
        eq._same(density[:, edge].sum(axis=1), row["edge"][key], "field LO edge", rtol=2e-10)
    if "la" in row:
        la = row["la"]["max_shift"]
        for key, edge in (("lower_L_U_cm2", slice(None, la)), ("upper_L_U_cm2", slice(-la, None))):
            eq._same(density[:, edge].sum(axis=1), row["la"][key], "field LA edge", rtol=2e-10)
    return pair, occ, previous, result


def _ring(pair, k, pad):
    """Build the shifted lookup table for one ring, keeping real PV tails outside the window."""
    applied, fresh = pair
    count, _, ne = applied.shape[:3]
    table = np.zeros((count, 4, ne + 2*pad))
    for start in range(0, count, 32):
        sl = slice(start, start+32)
        central = table[sl, :, pad:pad+ne]
        central[:, :2] = applied[sl, :, :, k, :].sum(axis=-1)
        central[:, 2] = fresh[sl, 0, :, k, :].sum(axis=-1)
        table[sl, 3] = hat_pv(table[sl, :2].sum(axis=1))
    return table


def _fold(table, bases, stride, start, stop):
    """Fold four translated Hermitian matrices into the common mode frame."""
    rank = bases.shape[1]
    radius = len(bases)//2
    result = np.zeros((stop-start, 4, bases.shape[-1], bases.shape[-1]), complex)
    for offset, basis in enumerate(bases, -radius):
        shift = abs(stride)*radius + offset*stride
        packed = table[:, :, start+shift:stop+shift].transpose(2, 1, 0)
        result += basis.conj().T @ _unpack(packed, rank) @ basis
    return result.transpose(1, 0, 2, 3)


def _matrices(root, t, measure):
    """One energy block at a time. Coordinate observables use all mode components."""
    field, cfg, p = t["field"], t["configuration"], t["passport"]
    row, stride = field["history"][-1], field["stride"]
    meta = {"mode_files": field["files"], "mode_endian": t["mode_endian"]}
    faces, mass, de, wk = measure
    ne, nk, nz = len(p["energy_meV"]), len(wk), len(mass)
    periods, rank = cfg["periods"], cfg["rank"]
    nm, mid = cfg["modes"]*periods, periods//2
    e0, length = p["E0_eV"], p["L0_m"]
    energy = np.asarray(p["energy_meV"])*1e-3
    scale = eq._E**2*e0/(eq._HBAR*length**2*1e4)
    weights = np.full(ne, p["spin"]*de/(2*np.pi))
    modes = eq._read_modes(root, t, "modes", (periods*nz, nm))
    q = eq._read_modes(root, t, "Q", (nz, rank))
    hops = eq._read_modes(root, t, "hops", (nz+1, nk), real=True)
    overlap = modes.conj().T @ modes
    bases = q.conj().T @ modes.reshape(periods, nz, nm)
    center = bases[mid]
    metric = center @ np.linalg.solve(overlap, center.conj().T)
    phi = modes[mid*nz-1:mid*nz+nz+1]
    h0, h = [eq._read_modes(root, meta, key, (nm, nm, nk)) for key in ("field_H0", "field_hamiltonian")]
    x = ((faces[1:]+faces[:-1])/2 - field["z0_nm"])/faces[-1]
    positions = (np.arange(-mid, mid+1)[:, None]+x).ravel()
    tilt = -(field["voltage_V"]/e0)*(modes.conj().T @ (positions[:, None]*modes))
    tol = 64*eq._EPS*(periods*nz+nm)
    eq._same(h-h0, np.broadcast_to(tilt[..., None], h.shape), "field tilt",
             atol=tol*max(1., float(np.max(abs(h0)))))
    u = np.tile(np.asarray(field["hartree_meV"])*1e-3/e0, periods)
    hartree = modes.conj().T @ (u[:, None]*modes)
    shape = (nm, nm, ne, nk)
    mats = [eq._read_modes(root, meta, "field_"+key, shape) for key in ("R", "L", "U", "A")]
    zero = []
    source = None
    if cfg["dump_sources"]:
        pair, occ, previous, source = _sources(root, meta, t, weights, wk, scale)
        if field["steps"] == 1:
            zero = [eq._read_modes(root, t, key, shape) for key in ("L", "U")]
    profile = np.zeros(nz)
    seam = np.zeros((2, ne))
    current = np.zeros(nz+1)
    flux = np.zeros(nz+1)
    current_scale = np.zeros(nz+1)
    flux_scale = np.zeros(nz+1)
    projected = 0.
    spectral = []
    floor = np.full(3, np.inf)
    identity = np.zeros(2)
    kinetic = np.zeros((3, 2))
    dyson = bound = 0.
    for k in range(nk):
        a_integral = np.zeros_like(metric)
        if source is not None:
            table = _ring(pair, k, abs(stride)*mid)
        for start in range(0, ne, 32):
            stop = min(ne, start+32)
            sl = slice(start, stop)
            r, ell, hole, a = [eq._values(m[:, :, sl, k]).transpose(2, 0, 1) for m in mats]
            w = weights[start]*wk[k]
            # L = −iG<. The sign is fixed by the actual z+1,z bond.
            left_product = phi @ ell
            profile += w*np.einsum("eij,ij->i", left_product[:, 1:-1], phi[1:-1].conj()).real
            bonds = np.einsum("eij,ij->ei", left_product[:, 1:], phi[:-1].conj()).imag
            j = (-2*w*scale*hops[:, k])*bonds
            current += j.sum(axis=0)
            flux += energy[sl] @ j
            seam[:, sl] += j[:, [0, -1]].T
            absolute = np.einsum("eij,ij->ei", abs(phi[1:]) @ abs(ell), abs(phi[:-1]))
            absolute *= 2*w*scale*abs(hops[:, k])
            current_scale += absolute.sum(axis=0)
            flux_scale += abs(energy[sl]) @ absolute
            local_l, local_u, local_a = [center @ v @ center.conj().T for v in (ell, hole, a)]
            for side, local in enumerate((local_l, local_u, local_a)):
                eig = np.linalg.eigvalsh(local, UPLO="U")
                radius = np.max(abs(eig), axis=1)
                relative = np.divide(eig[:, 0], radius, out=np.zeros_like(radius), where=radius > 0)
                floor[side] = min(floor[side], float(np.min(relative)))
            projected += w*np.trace(local_l, axis1=-2, axis2=-1).real.sum()
            a_integral += local_a.sum(axis=0)*de/(2*np.pi)
            jump = center @ (1j*(r-r.conj().transpose(0, 2, 1))) @ center.conj().T
            identity += w*np.array([np.sum(abs(local_l+local_u-jump)**2), np.sum(abs(jump)**2)])
            eq._same(ell + hole, a, "field A versus L+U", atol=tol*max(1., np.max(abs(a))), rtol=tol)
            if source is None:
                continue
            for side, v in enumerate((local_l, local_u)):
                eq._same(occ[:, side, sl, k].T, _pack(v), "field packed occupation",
                         atol=tol*max(1., np.max(abs(v))), rtol=tol)
                if zero:
                    v0 = center @ zero[side][:, :, sl, k].transpose(2, 0, 1) @ center.conj().T
                    eq._same(previous[:, side, sl, k].T, _pack(v0), "field previous equilibrium occupation",
                             atol=tol*max(1., np.max(abs(v0))), rtol=tol)
            sn, sp, fresh, pv = _fold(table, bases, stride, start, stop)
            operator = (energy[sl, None, None]/e0)*overlap - (h[:, :, k]+hartree) - pv + .5j*(sn+sp)
            residual = np.linalg.matrix_norm(operator @ r - np.eye(nm))/math.sqrt(nm)
            dyson = max(dyson, float(max(residual)))
            # The dense nodal PV in Core and the uniform convolution use
            # different arithmetic. Scale by conditioning at each node.
            scale_d = np.linalg.matrix_norm(operator) + np.linalg.matrix_norm(pv) + 1
            bound = max(bound, float(np.max(scale_d*np.linalg.matrix_norm(r))))
            for i, (src, actual) in enumerate(((sn, ell), (sp, hole), (fresh, local_l))):
                response = r @ src @ r.conj().transpose(0, 2, 1)
                if i == 2:
                    response = center @ response @ center.conj().T
                kinetic[i] += w*np.array([np.sum(abs(response-actual)**2), np.sum(abs(actual)**2)])
        spectral.append(float(np.linalg.norm(a_integral-metric)/np.linalg.norm(metric)))
    tol = 64*eq._EPS*(ne*nk + nm + 1)
    r_identity = math.sqrt(identity[0]/max(identity[1], np.finfo(float).tiny))
    eq._same(profile, row["profile"], "field matrix profile", atol=tol*max(abs(profile)))
    eq._same(projected/(length**2*1e4), row["projected_sheet_cm2"], "field projected sheet", rtol=tol)
    eq._same(current, row["current_A_cm2"], "field matrix currents", atol=tol*current_scale)
    eq._same(flux, row["energy_flux_W_cm2"], "field matrix flux", atol=tol*flux_scale)
    eq._same(seam, row["seam_bins_A_cm2"], "field matrix seam", atol=tol*current_scale[[0, -1], None])
    eq._same(spectral, row["spectral_error_by_ring"], "field matrix spectrum", atol=tol, rtol=tol)
    eq._same(floor, row["min_psd_relative_L_U_A"], "field matrix PSD", atol=max(tol, 128*rank*eq._EPS))
    eq._same(r_identity, row["r_identity"], "field spectral identity", atol=tol, rtol=tol)
    phase = quadrature = None
    if source is not None:
        del table
        ratios = np.sqrt(kinetic[:, 0]/np.maximum(kinetic[:, 1], np.finfo(float).tiny))
        eq._require(max(ratios[:2]) <= 1e-9, "field applied sources")
        eq._same(ratios[2], row["r_K"], "field fresh kinetic residual", atol=1e-10, rtol=1e-10)
        dyson_tol = 64*eq._EPS*(ne+nm+rank*periods)*bound
        eq._same(dyson, row["r_dyson"], "field Dyson residual", atol=dyson_tol)
        source.update(applied_relative=ratios[:2].tolist(), r_K=float(ratios[2]),
                      r_dyson=dyson, dyson_replay_tolerance=dyson_tol)
        from .field_probe import probe_field_spectrum
        source["spectral_probe"] = probe_field_spectrum(
            state_sha256=row["input_sha256"], energies_meV=p["energy_meV"], k_nm_inv=p["k_nm_inv"],
            e0_eV=e0, stride=stride, overlap=overlap, bases=bases, hamiltonian=h, hartree=hartree,
            applied=pair[0], saved_r=mats[0], spectral_errors=spectral)
        if cfg.get("field_phase_check"):
            from .equilibrium_phase import verify_phase_check
            geometry = dict(de=de, wk=wk, overlap=overlap, bases=bases, phi=phi, hops=hops,
                            h=h, hartree=hartree, scale=scale)
            phase = verify_phase_check(root, t, pair[0], **geometry)
            if "field_quadrature" in cfg:
                from .equilibrium_quadrature import verify_quadrature
                quadrature = verify_quadrature(root, t, pair[0], **geometry)
    return {"raw_sheet_cm2": float(profile.sum()/(length**2*1e4)),
            "current_A_cm2": current.tolist(), "energy_flux_W_cm2": flux.tolist(),
            "spectral_error_by_ring": spectral, "min_psd_relative_L_U_A": floor.tolist(),
            "r_identity": r_identity, "sources": source, "phase_check": phase, "quadrature_check": quadrature}
