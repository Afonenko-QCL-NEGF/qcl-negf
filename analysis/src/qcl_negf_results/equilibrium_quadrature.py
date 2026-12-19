"""Verify two graded Gauss–Legendre rules on the final applied field input."""
from __future__ import annotations

import math

import numpy as np

from . import equilibrium as eq
from .field_source_locations import SourceLocations
from .resolution import LIMITS, compare_integrals, field_power_residuals


RULES = ((12, 4), (18, 3))


def fresh_name(order, j):
    """The sample number j starts at one within its order."""
    return f"field_gl{order}_{j:02d}_fresh"


def spectrum_name(order):
    return f"field_gl{order}_spectrum"


def phase_rule(order, power):
    """Map [-1,1] onto the two graded halves of one energy cell."""
    raw, weights = np.polynomial.legendre.leggauss(order)
    x = (raw+1.)/2.
    return tuple((float(sign*.5*q**power), float(w*power*q**(power-1)/4))
                 for sign in (-1, 1) for q, w in zip(x, weights, strict=True))


def quadrature_files(t):
    """Require the prescribed phases, including both tails and any failed sample."""
    from .equilibrium_phase import check_sample

    field, cfg, p = t["field"], t["configuration"], t["passport"]
    if "field_quadrature" not in cfg:
        eq._require("quadrature_check" not in field, "unexpected field quadrature")
        return set()
    eq._require(cfg["field_quadrature"] == "paired" and cfg["field_phase_check"] is True
                and "quadrature_check" in field, "missing field quadrature")
    data = field["quadrature_check"]
    eq._require(data["input_sha256"] == field["history"][-1]["input_sha256"],
                "field quadrature applied input SHA-256")
    eq._require(data["physical_validation"] == "pending" and data["measure"] == field["measure"] and
                data["transport"] == "cubic_fermi", "field quadrature measure or model")
    eq._same(data["kT"], field["phase_check"]["kT"], "field quadrature kT")
    rules = data["rules"]
    eq._require(isinstance(rules, list) and len(rules) == len(RULES), "field quadrature rules")
    files = set()
    for rule, (order, power) in zip(rules, RULES, strict=True):
        samples = rule["samples"]
        eq._require(type(rule["order"]) is int and rule["order"] == order and
                    type(rule["power"]) is int and rule["power"] == power and
                    isinstance(samples, list) and 0 < len(samples) <= 2*order, "field quadrature rule")
        expected = phase_rule(order, power)
        for j, row in enumerate(samples, 1):
            phase, weight = expected[j-1]
            # The Julia Jacobi eigensolver and NumPy's polynomial roots differ
            # most at the first tiny abscissa on each side of the origin.
            eq._same(row["phase"], phase, "field quadrature phase", rtol=2e-12)
            eq._same(row["weight"], weight, "field quadrature weight", rtol=3e-12)
            if check_sample(row, p, weighted=True):
                files.add(fresh_name(order, j))
            else:
                eq._require(j == len(samples) and rule["status"] == "unresolved", "field quadrature failure")
        if rule["status"] == "ok":
            eq._require(len(samples) == 2*order and isinstance(rule.get("report"), dict),
                        "incomplete field quadrature")
            files.add(spectrum_name(order))
        else:
            eq._require(rule["status"] == samples[-1]["status"] == "unresolved" and
                        "report" not in rule and type(rule["j"]) is int and rule["j"] == len(samples) and
                        type(rule["ring"]) is int and type(rule["index"]) is int and
                        all(rule[k] == samples[-1][k] for k in ("reason", "ring", "index", "phase", "weight")),
                        "field quadrature failure location")
    eq._require(isinstance(data.get("files"), dict) and set(data["files"]) == files, "field quadrature files")
    return files


class _Integral:
    """Keep A itself and the scaled weighted squares, never the individual Green functions."""

    def __init__(self, ne, nk, rank):
        self.spectrum = np.zeros((nk, rank, rank), complex)
        self.squares = np.zeros((3, 3))
        self.scale = np.zeros(3)
        self.locations = SourceLocations(ne, nk)

    def add_sources(self, weight, squares, scale):
        peak = np.maximum(self.scale, scale)
        safe = np.where(peak > 0, peak, 1.)
        self.squares *= (self.scale/safe)[:, None]**2
        self.squares += weight*squares*(scale/safe)[:, None]**2
        self.scale = peak

    def residuals(self):
        diff, used, fresh = self.squares.T
        den = np.maximum(used, fresh)
        return np.sqrt(np.divide(diff, den, out=np.zeros_like(diff), where=den > 0))


def _sum(samples, key, *, group=None, report=None):
    """Check a producer reduction against the separately verified input rows."""
    def get(row):
        return (row if group is None else row[group])[key]

    total = np.zeros_like(get(samples[0]), dtype=float)
    gross = np.zeros_like(total)
    for row in samples:
        term = np.asarray(get(row))*row["weight"]
        total += term
        gross += abs(term)
    if report is not None:
        eq._same(get(report), total, "field quadrature "+key, atol=16*eq._EPS*len(samples)*gross)
    return float(total) if total.ndim == 0 else total


def _balances(voltage, j, flux, used_collision, applied, fresh, seam, unpaired):
    # Each phase has its own energy offset. An integrated seam histogram
    # multiplied by the unshifted energies would give the wrong first moment.
    power = field_power_residuals(period_mV=voltage*1e3, entry_current_A_cm2=float(j[0]),
                                  entry_flux_W_cm2=float(flux[0]), exit_flux_W_cm2=float(flux[-1]),
                                  applied_W_cm2=applied, fresh_W_cm2=fresh)
    return {**power, "current_span_A_cm2": float(np.ptp(j)), "field_W_cm2": float(voltage*j[0]),
            "continuity_A_cm2": float(j[-1]-j[0])-used_collision,
            "seam_L1_A_cm2": seam, "seam_unpaired_L1_A_cm2": unpaired}


def _check_report(rule, p, field):
    """Reassemble the linear moments first. Take current extrema only afterwards."""
    rows, report = rule["samples"], rule["report"]
    for key, value in (("order", rule["order"]), ("power", rule["power"]), ("count", len(rows)),
                       ("voltage_cells", field["stride"]), ("lo_cells", p["lo_steps"])):
        eq._require(type(report[key]) is int and report[key] == value, "field quadrature "+key)
    eq._same(report["weight_sum"], math.fsum(x["weight"] for x in rows), "field quadrature weight sum")
    eq._same(report["weight_sum"], 1., "field quadrature normalization", atol=1e-12)
    profile = _sum(rows, "profile", report=report)
    current = _sum(rows, "current_A_cm2", report=report)
    flux = _sum(rows, "energy_flux_W_cm2", report=report)
    for key in ("projected_sheet_cm2", "seam_bins_A_cm2", "used_trace_n_p_gamma", "fresh_trace_n_p_gamma"):
        _sum(rows, key, report=report)
    sheet = math.fsum(profile)/(p["L0_m"]**2*1e4)
    tol = 32*eq._EPS*(len(rows)+len(profile))
    eq._same(report["raw_sheet_cm2"], sheet, "field quadrature sheet", rtol=tol)
    eq._same(report["r_number"], abs(sheet/p["sheet_cm2"]-1), "field quadrature charge", atol=tol, rtol=tol)
    for key, source, op in (("max_r_identity", "r_identity", max), ("max_r_dyson", "r_dyson", max),
                            ("min_gamma_ratio", "min_gamma_ratio", min), ("max_gamma_error", "max_gamma_error", max)):
        eq._same(report[key], op(x[source] for x in rows), "field quadrature "+key)
    eq._same(report["min_psd_relative_L_U_A"], np.min([x["min_psd_relative_L_U_A"] for x in rows], axis=0),
             "field quadrature PSD")
    # The five fresh channels are verified as a reduction of the reports.
    # Only the total pair has an independent binary witness for each phase.
    for group in ("used", "fresh"):
        for key in ("collision_A_cm2", "power_to_electrons_W_cm2", "absolute_collision_integral_A_cm2",
                    "absolute_power_integral_W_cm2"):
            _sum(rows, key, group=group, report=report)
    seam = _sum(rows, "seam_L1_A_cm2", group="balance", report=report)
    unpaired = _sum(rows, "seam_unpaired_L1_A_cm2", group="balance", report=report)
    applied, fresh = [math.fsum(report[key]["power_to_electrons_W_cm2"]) for key in ("used", "fresh")]
    balance = _balances(field["voltage_V"], current, flux, math.fsum(report["used"]["collision_A_cm2"]),
                        applied, fresh, seam, unpaired)
    aliases = {"current_span_A_cm2": "current_spread_A_cm2", "applied_balance_W_cm2": "field_plus_used_W_cm2",
               "fresh_balance_W_cm2": "field_plus_fresh_W_cm2"}
    pscale = (1 + abs(balance["field_W_cm2"]) + abs(flux[0]) + abs(flux[-1]) + abs(applied)
              + math.fsum(abs(x) for x in report["fresh"]["power_to_electrons_W_cm2"]))
    for key, value in balance.items():
        scale = pscale if key.endswith("W_cm2") else 1 + max(abs(current)) + seam
        eq._same(report["balance"][aliases.get(key, key)], value, "field quadrature "+key, atol=tol*scale)
    return seam, unpaired


def _spectrum(root, t, rule, integral, metric, tol):
    """Check every complex component as well as the per-ring norm of the integrated operator."""
    files = t["field"]["quadrature_check"]["files"]
    key = spectrum_name(rule["order"])
    meta = {"mode_files": files, "mode_endian": t["mode_endian"]}
    nk, rank, _ = integral.spectrum.shape
    saved = eq._read_modes(root, meta, key, (rank, rank, nk)).transpose(2, 0, 1)
    norm = float(np.linalg.norm(metric))
    expected = integral.spectrum
    gap = np.linalg.matrix_norm(saved-expected)
    eq._require(np.all(gap <= tol*np.maximum(norm, np.linalg.matrix_norm(expected))), "field quadrature A matrix")
    error = np.linalg.matrix_norm(expected-metric)/norm
    recorded = np.linalg.matrix_norm(saved-metric)/norm
    eq._same(rule["report"]["spectral_error_by_ring"], recorded, "field quadrature spectrum",
             rtol=tol, atol=tol)
    return error, files[key]["sha256"]


def _assemble(root, t, rule, samples, integral, metric):
    from .equilibrium_phase import _contrast

    p, field = t["passport"], t["field"]
    report = rule["report"]
    seam, unpaired = _check_report(rule, p, field)
    tol = max(row["replay_tolerance"] for row in samples)
    residuals = integral.residuals()
    eq._same(report["r_source_n_p_gamma"], residuals, "field quadrature source residual", atol=tol)
    errors, digest = _spectrum(root, t, rule, integral, metric, tol)
    profile = _sum(samples, "profile")
    current = _sum(samples, "current_A_cm2")
    flux = _sum(samples, "energy_flux_W_cm2")
    raw_sheet = math.fsum(profile)/(p["L0_m"]**2*1e4)
    signed = raw_sheet/p["sheet_cm2"]-1
    gauss = eq._gauss_flux(p, field["hartree_meV"], profile)
    used, fresh = _sum(samples, "used_W_cm2"), _sum(samples, "fresh_W_cm2")
    balance = _balances(field["voltage_V"], current, flux, _sum(samples, "used_A_cm2"),
                        used, fresh, seam, unpaired)
    comparison = _contrast(p, field["history"][-1], profile, current, signed, balance)
    values = {"charge_fraction": signed,
              "profile_L1_fraction": comparison["delta_from_node"]["profile_L1_fraction"],
              "current_span_A_cm2": balance["current_span_A_cm2"],
              "spectral_defect": float(max(errors)),
              **{key: float(x) for key, x in zip(("r_Sn", "r_Sp", "r_Gamma"), residuals, strict=True)},
              **{key: balance[key] for key in ("applied_balance_W_cm2", "fresh_balance_W_cm2",
                                              "energy_continuity_W_cm2", "seam_energy_defect_W_cm2")}}
    return {"values": values, "balance": balance, "profile": profile.tolist(), "raw_sheet_cm2": raw_sheet,
            "projected_sheet_cm2": _sum(samples, "projected_sheet_cm2"), "r_number": abs(signed),
            "r_P": gauss["r_P"], "r_P_charge_floor": gauss["r_P_charge_floor"],
            "current_A_cm2": current.tolist(),
            "energy_flux_W_cm2": flux.tolist(), "used_W_cm2": used, "fresh_W_cm2": fresh,
            "spectral_error_by_ring": errors.tolist(), "spectrum_sha256": digest,
            "r_source_n_p_gamma": residuals.tolist(),
            "source_localization": integral.locations.report(p, integral.squares, integral.scale),
            "used_trace_n_p_gamma": _sum(samples, "used_trace_n_p_gamma").tolist(),
            "fresh_trace_n_p_gamma": _sum(samples, "fresh_trace_n_p_gamma").tolist(),
            "max_sample_source_residual": max(max(row["r_source_n_p_gamma"]) for row in samples),
            **comparison}


def _compare(data, p, rules, spectra, metric):
    if any(rule["status"] != "ok" for rule in rules):
        return {key: None for key in ("comparison", "profile_gap_L1_fraction", "profile_gap_signal",
                                      "profile_gap_exceeds_limit", "max_abs_current_gap_A_cm2",
                                      "fresh_balance_gap_W_cm2", "spectral_gap_by_ring")}
    records = [{"state_sha256": data["input_sha256"], "measure": data["measure"],
                "rule": f"GL{rule['order']}p{rule['power']}", "values": rule["values"]} for rule in rules]
    comparison = compare_integrals(*records)
    # Equal L1 distances to the nodal reference need not imply equal
    # profiles. Compare the vectors as well as the two reported norms.
    a, b = rules
    dose = p["sheet_cm2"]*p["L0_m"]**2*1e4
    gap = math.fsum(abs(np.subtract(a["profile"], b["profile"])))/dose
    observation = comparison["observations"]["profile_L1_fraction"]
    signal = "refine" if gap >= observation["margin"] else observation["signal"]
    return {"comparison": comparison, "profile_gap_L1_fraction": gap, "profile_gap_signal": signal,
            "profile_gap_exceeds_limit": gap > LIMITS["profile_L1_fraction"],
            "max_abs_current_gap_A_cm2": float(np.max(abs(np.subtract(a["current_A_cm2"], b["current_A_cm2"])))),
            "fresh_balance_gap_W_cm2": comparison["observations"]["fresh_balance_W_cm2"]["gap"],
            "spectral_gap_by_ring": (np.linalg.matrix_norm(spectra[0]-spectra[1])/np.linalg.norm(metric)).tolist()}


def verify_quadrature(root, t, applied, **geometry):
    """Use a single applied state for both rules and discard incomplete reductions."""
    from .equilibrium_phase import source_screen, verify_sample

    data = t["field"]["quadrature_check"]
    bases = geometry["bases"]
    center = bases[len(bases)//2]
    metric = center @ np.linalg.solve(geometry["overlap"], center.conj().T)
    rules, spectra = [], []
    for raw in data["rules"]:
        order, power = raw["order"], raw["power"]
        integral = _Integral(len(t["passport"]["energy_meV"]), applied.shape[3], len(center))
        samples = []
        for j, row in enumerate(raw["samples"], 1):
            probe = verify_sample(root, t, data, row, fresh_name(order, j), applied, geometry, integral=integral)
            samples.append({**probe, "weight": row["weight"]})
        rule = {"order": order, "power": power, "samples": samples, "status": raw["status"]}
        if raw["status"] == "ok":
            rule.update(_assemble(root, t, raw, samples, integral, metric))
            spectra.append(integral.spectrum)
        else:
            rule.update({key: raw[key] for key in ("reason", "ring", "index", "j", "phase", "weight")})
        rules.append(rule)
    return {"input_sha256": data["input_sha256"], "measure": data["measure"], "kT": data["kT"],
            "transport": data["transport"], "rules": rules, "physical_validation": "pending",
            "unverified": ["individual_fresh_channel_operators", "fresh_collision_kernel_replay",
                           "off_grid_kinetic_closure", "local_integration_error_bounds", "energy_window_tails",
                           "grid_convergence", "self_consistent_hartree"],
            **source_screen(rules), **_compare(data, t["passport"], rules, spectra, metric)}
