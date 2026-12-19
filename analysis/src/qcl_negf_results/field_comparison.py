"""Measure accumulated differences against one direct field trajectory."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import math
from pathlib import Path
import tomllib

import numpy as np

from qcl_negf_contracts.artifacts import digest_value

from .commits import safe_path
from .equilibrium import _CHANNELS, _require, verify_equilibrium
from .equilibrium_phase import _FILES as _PHASE_FILES
from .equilibrium_quadrature import RULES, fresh_name, spectrum_name
from .free_tail import _LIMITS, _RAW_SHEET_KINETIC_LIMIT


# Implementation agreement, distinct from the physical margins in free_tail.
# The matrix metric is the one used in the day-17 trajectory comparisons.
# The signed power gap follows Runner's field continuation integration test.
_GAPS = {"profile_L1_fraction": 1e-10, "charge_fraction": 1e-10, "max_current_A_cm2": 1e-6,
         "applied_balance_W_cm2": 5e-8, "fresh_balance_W_cm2": 5e-8}
_MATRIX_LIMIT = 2e-12
_SMALL = 1e-28
_MODES = ("field_R", "field_A", "field_L", "field_U")
_SOURCES = ("field_source_used", "field_source_fresh")
_MATRICES = (*_MODES, "field_previous", "field_occupation", *_SOURCES)
_PACKAGES = {"core": "25d1ffa8-5cfa-41e3-b02e-8fca5bf51027",
             "runner": "5a147728-d76f-4a23-a474-c91379216907"}


@dataclass(slots=True)
class _Run:
    root: Path
    raw: dict
    field: dict  # independently verified observables

    @property
    def digest(self):
        return self.field["free_tail"]["source_sha256"]


def _read(card, root):
    verified = verify_equilibrium(card, root)
    field = verified["field"]
    _require(field and field["last_matrices"] and "sources" in field["last_matrices"]
             and "last_source_replay" not in field["unverified"],
             "comparison requires field matrices and both source pairs")
    # The verifier already checked the chain, geometry, card, study and files.
    # Bind the full profiles below to that exact verification.
    data = safe_path(root, "summary.toml").read_bytes()
    _require(hashlib.sha256(data).hexdigest() == field["free_tail"]["source_sha256"],
             "field summary changed during comparison")
    raw = tomllib.loads(data.decode())
    _require(raw["configuration"]["dump_sources"] is True and raw["mode_order"] == "column-major",
             "source dump and column-major order required")
    for package, uuid in _PACKAGES.items():
        identity = raw["source_identity"][package]
        _require(identity["uuid"] == uuid and isinstance(identity["version"], str) and identity["version"],
                 "field comparison package " + package)
        digest_value(identity["source_tree_sha256"])
    tools = raw["toolchain"]
    _require(tools["schema"] == "qcl-negf-toolchain-provenance/v1", "field toolchain")
    for name in ("manifest", "project", "core_project", "runner_project", "runtime_binary"):
        digest_value(tools[name+"_sha256"])
    return _Run(root, raw, field)


def _same_input(a, b, path):
    """Identify the first different input, keeping true distinct from 1."""
    if type(a) is not type(b):
        raise ValueError(f"different field input type at {path}")
    if isinstance(a, dict):
        if a.keys() != b.keys():
            raise ValueError(f"different field input keys at {path}")
        for key in a:
            _same_input(a[key], b[key], f"{path}.{key}")
    elif isinstance(a, list):
        if len(a) != len(b):
            raise ValueError(f"different field input lengths at {path}")
        for i, (x, y) in enumerate(zip(a, b, strict=True)):
            _same_input(x, y, f"{path}[{i}]")
    elif a != b:
        raise ValueError(f"different field input at {path}")


def _identical_problem(direct, trial):
    a, b = direct.raw, trial.raw
    _require(direct.field["kinetics"] == "direct" and not direct.field["direct_fallback"]
             and all(r["method"] == "direct" and r["audited"] for r in direct.field["history"]),
             "direct field reference required")
    # Only the field execution method and its direct-control cadence may vary.
    def settings(t):
        return {k: v for k, v in t["configuration"].items() if k not in ("field_kinetics", "field_audit_period")}

    _same_input(settings(a), settings(b), "configuration")
    for key in ("source_identity", "toolchain", "passport", "measure", "energy_origin", "channels",
                "axis_convention", "mode_order", "mode_endian", "mode_iteration", "source_pair",
                "mode_files", "initial", "last_dressed", "mu_meV", "hartree_meV", "construction", "free"):
        _same_input(a[key], b[key], key)
    for key in ("initial_sha256", "measure", "steps", "stride", "geometry", "hartree", "hartree_meV",
                "voltage_V", "z0_nm"):
        _same_input(a["field"][key], b["field"][key], "field."+key)
    for key in ("field_H0", "field_hamiltonian"):
        _same_input(a["field"]["files"][key], b["field"]["files"][key], "field.files."+key)
    p = a["passport"]
    dose = p["sheet_cm2"]*p["L0_m"]**2*1e4
    _require(math.isfinite(dose) and dose > 0, "field comparison donor dose")
    return dose


def _decisions(row, values):
    # Include the producer's direct-control decisions even when an independent
    # reduction differs by one ULP at the physical boundary.
    result = {k: abs(v) <= _LIMITS[k] for k, v in values.items()}
    result["raw_sheet_kinetic"] = row["r_number"] <= _RAW_SHEET_KINETIC_LIMIT
    result["reported_charge"] = row["r_number"] <= _LIMITS["node_charge_fraction"]
    for name, key in (("used", "applied"), ("fresh", "fresh")):
        power = row["balance"][f"field_plus_{name}_W_cm2"]
        result[name+"_power"] = abs(power) <= _LIMITS[key+"_balance_W_cm2"]
        result[name+"_collision"] = max(map(abs, row[name]["collision_A_cm2"])) <= _LIMITS["max_collision_A_cm2"]
        # A shifted phase transports only the sum of the applied sources.
        values_by_channel = row[name]["collision_A_cm2"]
        if name == "used" and len(values_by_channel) == 1:
            continue
        for channel, value in zip(_CHANNELS, values_by_channel, strict=True):
            result[f"{name}_collision_{channel}"] = abs(value) <= _LIMITS["max_collision_A_cm2"]
    return result


def _metrics(a, b, va, vb, dose):
    _require(len(a["profile"]) == len(b["profile"]) and len(a["current_A_cm2"]) == len(b["current_A_cm2"]),
             "different field observable lengths")
    profile = np.subtract(a["profile"], b["profile"])
    current = abs(np.subtract(a["current_A_cm2"], b["current_A_cm2"]))
    _require(va.keys() == vb.keys() and profile.ndim == 1 and current.shape == (len(profile)+1,),
             "field comparison observable axes")
    gaps = {"profile_L1_fraction": math.fsum(abs(profile))/dose,
            "charge_fraction": abs(math.fsum(profile))/dose,
            "max_current_A_cm2": float(current.max())}
    for key, name in (("applied", "used"), ("fresh", "fresh")):
        power = "field_plus_"+name+"_W_cm2"
        gaps[key+"_balance_W_cm2"] = abs(a["balance"][power]-b["balance"][power])
    _require(all(math.isfinite(v) for v in gaps.values()), "field comparison gap")
    left, right = _decisions(a, va), _decisions(b, vb)
    changes = {k: {"direct": bool(v), "trial": bool(right[k])} for k, v in left.items() if v != right[k]}
    failed = [k for k, delta in gaps.items() if delta > _GAPS[k]]
    if changes:
        failed.append("decisions")
    return {"gaps": gaps, "max_current_face": int(current.argmax()), "decision_changes": changes,
            "violations": failed}


def _steps(direct, trial, dose):
    result = []
    histories = [run.raw["field"]["history"] for run in (direct, trial)]
    for i, (a, b, x, y) in enumerate(zip(*histories, direct.field["history"],
                                          trial.field["history"], strict=True), 1):
        _require(a["step"] == b["step"] == x["step"] == y["step"] == i, "field trajectory order")
        row = _metrics(a, b, x["values"], y["values"], dose)
        same_input = a["input_sha256"] == b["input_sha256"]
        same_output = a["output_sha256"] == b["output_sha256"]
        if i == 1 and not same_output:
            row["violations"].append("first_direct_output_sha256")
        result.append({"step": i, "trial_method": y["method"], "same_input": same_input,
                       "same_output": same_output, "direct_input_sha256": a["input_sha256"],
                       "trial_input_sha256": b["input_sha256"], "direct_output_sha256": a["output_sha256"],
                       "trial_output_sha256": b["output_sha256"], **row})
    _require(len(result) == direct.field["steps"] > 0, "incomplete field comparison")
    return result


def _node_errors(x, y, weights):
    """Frobenius errors for independent nodes, rescaled before squaring."""
    _require(np.isfinite(x).all() and np.isfinite(y).all(), "nonfinite trajectory matrix")
    sx, sy = np.max(abs(x), axis=1), np.max(abs(y), axis=1)
    scale = np.maximum(sx, sy)
    divisor = np.where(scale > 0, scale, 1.)[:, None]
    with np.errstate(over="ignore"):
        delta = (x-y)/divisor
    x, y = x/divisor, y/divisor
    # Subtract first to retain small differences. Fall back only if two
    # finite components of opposite signs overflowed during subtraction.
    if not np.isfinite(delta).all():
        delta = np.where(np.isfinite(delta), delta, x-y)

    def norm(a):
        return np.sqrt((abs(a)**2) @ weights)

    left, right, gap = norm(x), norm(y), norm(delta)
    # If scale >= 1, the larger rescaled norm is already at least one.
    small_scale = np.minimum(scale, 1.)
    scaled = gap*small_scale / np.maximum(1., np.maximum(left, right)*small_scale)
    with np.errstate(over="ignore", invalid="ignore"):
        relative = np.divide(gap, left, out=np.where(gap > 0, np.inf, 0.), where=left > 0)
    _require(np.isfinite(scaled).all(), "nonfinite trajectory matrix gap")
    return scaled, relative, sx, sy


@dataclass(slots=True)
class _Blocks:
    count: int = 0
    direct_zero: int = 0
    trial_zero: int = 0
    lost: int = 0
    gained: int = 0
    direct_small: int = 0
    trial_small: int = 0
    relative_exceeded: int = 0
    max_scaled: float = -1.
    max_relative: float = -1.
    peak: tuple = ()
    relative_peak: tuple = ()

    def update(self, x, y, weights, start, ring):
        scaled, relative, sx, sy = _node_errors(x, y, weights)
        self.count += len(x)
        self.direct_zero += int(np.count_nonzero(sx == 0))
        self.trial_zero += int(np.count_nonzero(sy == 0))
        self.lost += int(np.count_nonzero((sx > 0) & (sy == 0)))
        self.gained += int(np.count_nonzero((sx == 0) & (sy > 0)))
        self.direct_small += int(np.count_nonzero(sx < _SMALL))
        self.trial_small += int(np.count_nonzero(sy < _SMALL))
        self.relative_exceeded += int(np.count_nonzero(relative > _MATRIX_LIMIT))
        i, j = int(scaled.argmax()), int(relative.argmax())
        if scaled[i] > self.max_scaled:
            self.max_scaled = float(scaled[i])
            self.peak = (ring,) if start is None else (start+i, ring)
        if relative[j] > self.max_relative:
            self.max_relative = float(relative[j])
            self.relative_peak = (ring,) if start is None else (start+j, ring)

    def report(self, channel, side, same_input):
        # A channel or side cannot vanish behind the absolute floor. At
        # different arguments a single nodal zero can legitimately change.
        vanished = (self.direct_zero == self.count) != (self.trial_zero == self.count)
        failed = (vanished or self.max_scaled > _MATRIX_LIMIT or
                  (same_input and self.relative_exceeded > 0))
        return {"channel": channel, "side": side, "nodes": self.count,
                "max_scaled": self.max_scaled, "peak_indices": list(self.peak),
                "max_relative_to_direct": self.max_relative if math.isfinite(self.max_relative) else None,
                "relative_peak_indices": list(self.relative_peak),
                "above_relative_limit": self.relative_exceeded,
                "direct_small_including_zero": self.direct_small, "trial_small_including_zero": self.trial_small,
                "direct_zero": self.direct_zero, "trial_zero": self.trial_zero,
                "lost_nonzero": self.lost, "gained_nonzero": self.gained,
                "whole_side_zero_mismatch": vanished, "within_limits": not failed}


def _chunk(stream, digest, dtype, shape):
    size = math.prod(shape)*dtype.itemsize
    buf = stream.read(size)
    _require(len(buf) == size, "truncated field comparison matrix")
    digest.update(buf)
    # Raw Julia order has packed coordinates first and channels last.
    return np.frombuffer(buf, dtype=dtype).reshape(shape)


def _matrix(direct, trial, name, same_input, *, check=None, spectrum=False):
    """Read two byte streams in storage order, with bounded energy chunks."""
    t = direct.raw
    p, cfg = t["passport"], t["configuration"]
    ne, nk = len(p["energy_meV"]), len(p["k_nm_inv"])
    dense = name in _MODES or spectrum
    rank = cfg["periods"]*cfg["modes"] if name in _MODES else cfg["rank"]
    channels = t["channels"] if name in _SOURCES else ["total" if check else None]
    if spectrum:
        # Integrated spectral mass in the reduced basis, one matrix per ring.
        ne, sides, shape = 1, ["A"], [rank, rank, nk]
    elif dense:
        sides, shape = [name.removeprefix("field_")], [rank, rank, ne, nk]
    else:
        sides = ["Sn", "Sp"] if check or name in _SOURCES else ["L", "U"]
        shape = [rank**2, 2, ne, nk]
    if name in _SOURCES:
        shape.append(len(channels))
    # A Julia ComplexF64 is one adjacent pair of equally weighted reals.
    # Read those separately, avoiding complex reciprocal overflow near zero.
    dtype = np.dtype({"little": "<f8", "big": ">f8"}[t["mode_endian"]])
    coordinates = rank**2 * (2 if dense else 1)
    metadata = []
    for run in (direct, trial):
        field = run.raw["field"]
        info = (field[check] if check else field)["files"][name]
        _require(info["shape"] == shape and info["element"] == ("ComplexF64" if dense else "Float64"),
                 "field comparison layout " + name)
        metadata.append(info["sha256"])
    weights = np.ones(coordinates)
    if not dense:
        weights[rank:] = 2.
    size = min(256, max(1, (2**20)//(dtype.itemsize*len(sides)*coordinates)))
    ha, hb = hashlib.sha256(), hashlib.sha256()
    groups = []
    with (safe_path(direct.root, name+".bin").open("rb") as a,
          safe_path(trial.root, name+".bin").open("rb") as b):
        for channel in channels:
            stats = [_Blocks() for _ in sides]
            for k in range(nk):
                for start in range(0, ne, size):
                    block = (min(size, ne-start), len(sides), coordinates)
                    x, y = _chunk(a, ha, dtype, block), _chunk(b, hb, dtype, block)
                    for j, state in enumerate(stats):
                        state.update(x[:, j], y[:, j], weights, None if spectrum else start, k)
            groups.extend(s.report(channel, side, same_input) for s, side in zip(stats, sides, strict=True))
        _require(not a.read(1) and not b.read(1) and [ha.hexdigest(), hb.hexdigest()] == metadata,
                 "field comparison length or SHA-256 " + name)
    return {"direct_sha256": metadata[0], "trial_sha256": metadata[1],
            "same_sha256": metadata[0] == metadata[1], "same_input": same_input, "groups": groups,
            "max_scaled": max(g["max_scaled"] for g in groups),
            "within_limits": all(g["within_limits"] for g in groups)}


def _phase_values(row):
    values = {**row["balance"], "node_charge_fraction": row["signed_charge_fraction"],
              "spectral_defect": max(row["spectral_error_by_ring"]), "r_P": row["r_P"]}
    values.update(zip(("r_Sn", "r_Sp", "r_Gamma"), row["r_source_n_p_gamma"], strict=True))
    return values


def _integral_values(rule):
    # compare_integrals covers the resolution margins. Keep the Poisson
    # and continuity decisions of the full field check as well.
    return {**rule["values"], "r_P": rule["r_P"],
            "continuity_A_cm2": rule["balance"]["continuity_A_cm2"],
            "seam_L1_A_cm2": rule["balance"]["seam_L1_A_cm2"]}


def _samples(direct, trial, dose, raw, verified, *, order=None):
    """Compare unweighted observables and the total fresh pair at each phase."""
    check = "phase_check" if order is None else "quadrature_check"
    same_input = direct.field[check]["input_sha256"] == trial.field[check]["input_sha256"]
    samples = [data["samples"] for data in (*raw, *verified)]
    count = 2 if order is None else 2*order
    _require(all(len(seq) == count for seq in samples), "incomplete field phase set " + check)
    result = []
    for j, (a, b, u, v) in enumerate(zip(*samples, strict=True), 1):
        phase = a["phase"]
        _require(phase == b["phase"] == u["phase"] == v["phase"], "different field phase order")
        _require(a["status"] == b["status"] == u["status"] == v["status"] == "ok",
                 f"incomplete field phase {check} sample {j}")
        if order is None:
            name, extra = _PHASE_FILES[phase], {}
        else:
            _require(a["weight"] == b["weight"] == u["weight"] == v["weight"],
                     f"different quadrature weight GL{order} sample {j}")
            name, extra = fresh_name(order, j), {"j": j, "weight": a["weight"]}
        row = _metrics(a, b, _phase_values(u), _phase_values(v), dose)
        matrix = _matrix(direct, trial, name, same_input, check=check)
        if not matrix["within_limits"]:
            row["violations"].append("total_fresh")
        result.append({"phase": phase, **extra, **row, "total_fresh": matrix})
    return result


def _phases(direct, trial, dose):
    if not direct.raw["configuration"].get("field_phase_check", False):
        return []
    x, y = direct.field["phase_check"], trial.field["phase_check"]
    for key in ("measure", "rule", "transport", "kT"):
        _require(x[key] == y[key], "different field phase "+key)
    raw = [run.raw["field"]["phase_check"] for run in (direct, trial)]
    return _samples(direct, trial, dose, raw, (x, y))


def _quadrature(direct, trial, dose):
    cfg = direct.raw["configuration"]
    if "field_quadrature" not in cfg:
        return None
    _require(cfg["field_quadrature"] == "paired" and cfg.get("field_phase_check") is True,
             "paired field quadrature requires field_phase_check")
    x, y = direct.field["quadrature_check"], trial.field["quadrature_check"]
    for key in ("measure", "transport", "kT"):
        _require(x[key] == y[key], "different field quadrature "+key)
    same_input = x["input_sha256"] == y["input_sha256"]
    raw = [run.raw["field"]["quadrature_check"]["rules"] for run in (direct, trial)]
    pairs = tuple(zip(RULES, *raw, x["rules"], y["rules"], strict=True))
    for (order, power), a, b, u, v in pairs:
        for side, rule in (("direct", a), ("trial", b), ("direct", u), ("trial", v)):
            _require((rule["order"], rule["power"]) == (order, power), "different field quadrature rule")
            _require(rule["status"] == "ok",
                     f"unresolved {side} field quadrature GL{order} sample {rule.get('j')}: {rule.get('reason')}")
    rules = []
    for (order, power), a, b, u, v in pairs:
        row = _metrics(a["report"], b["report"], _integral_values(u), _integral_values(v), dose)
        samples = _samples(direct, trial, dose, (a, b), (u, v), order=order)
        spectrum = _matrix(direct, trial, spectrum_name(order), same_input,
                           check="quadrature_check", spectrum=True)
        if not spectrum["within_limits"]:
            row["violations"].append("spectrum")
        row["violations"].extend(f"sample_{r['j']}" for r in samples if r["violations"])
        rules.append({"order": order, "power": power, **row, "samples": samples, "spectrum": spectrum})

    # Even a sub-threshold perturbation can alter the decision to refine
    # the rule. Compare the independent two-rule test for each trajectory.
    _require(x["comparison"] and y["comparison"], "incomplete field quadrature comparison")
    left, right = (data["comparison"]["observations"] for data in (x, y))
    _require(left and left.keys() == right.keys() == x["rules"][0]["values"].keys(),
             "field quadrature decisions")
    changes = {k: {"direct": v["signal"], "trial": right[k]["signal"]}
               for k, v in left.items() if v["signal"] != right[k]["signal"]}
    for key in ("profile_gap_signal", "profile_gap_exceeds_limit"):
        if x[key] != y[key]:
            changes[key] = {"direct": x[key], "trial": y[key]}
    return {"rules": rules, "decision_changes": changes}


def _compare(direct, trial):
    dose = _identical_problem(direct, trial)
    steps = _steps(direct, trial, dose)
    final = steps[-1]
    matrices = {}
    for name in _MATRICES:
        same_input = final["same_input"]
        if name == "field_previous":
            same_input = len(steps) == 1 or steps[-2]["same_input"]
        matrices[name] = m = _matrix(direct, trial, name, same_input)
        if not m["within_limits"]:
            final["violations"].append(name)
    phases = _phases(direct, trial, dose)
    for row in phases:
        if row["violations"]:
            final["violations"].append(f"phase_{row['phase']:+g}")
    probes = phases.copy()
    witnesses = [*matrices.values(), *(r["total_fresh"] for r in phases)]
    quadrature = _quadrature(direct, trial, dose)
    if quadrature:
        for rule in quadrature["rules"]:
            probes.extend([rule, *rule["samples"]])
            witnesses.extend([rule["spectrum"], *(r["total_fresh"] for r in rule["samples"])])
            if rule["violations"]:
                final["violations"].append(f"quadrature_gl{rule['order']}")
        if quadrature["decision_changes"]:
            final["violations"].append("quadrature_decisions")

    def first(predicate, at_final=False):
        return next((r["step"] for r in steps if predicate(r)), final["step"] if at_final else None)

    def gap(row):
        return any(row["gaps"].values())

    observed = first(gap, any(map(gap, probes)))
    decision = first(lambda r: r["decision_changes"], any(r["decision_changes"] for r in probes)
                     or (quadrature and quadrature["decision_changes"]))
    digest = first(lambda r: not r["same_input"] or not r["same_output"],
                   any(not m["same_sha256"] for m in witnesses))
    first_difference = min((i for i in (observed, decision, digest) if i is not None), default=None)
    first_violation = first(lambda r: r["violations"])
    provenance = direct.raw["source_identity"]
    return {
        "status": "within_limits" if first_violation is None else "diverged",
        "scope": "accepted_field_steps_and_final_matrices",
        "physical_validation": "pending", "acceleration_authorized": False,
        "direct_free_tail_status": direct.field["free_tail"]["status"],
        "trial_free_tail_status": trial.field["free_tail"]["status"],
        "direct_summary_sha256": direct.digest, "trial_summary_sha256": trial.digest,
        "source_tree_sha256": {k: provenance[k]["source_tree_sha256"] for k in _PACKAGES},
        "manifest_sha256": direct.raw["toolchain"]["manifest_sha256"],
        "initial_sha256": direct.field["initial_sha256"], "voltage_V": direct.field["voltage_V"],
        "measure": direct.field["measure"], "lattice_K": direct.raw["passport"]["lattice_K"],
        "sheet_cm2": direct.raw["passport"]["sheet_cm2"],
        "trial_kinetics": trial.field["kinetics"], "direct_fallback": trial.field["direct_fallback"],
        "replay": trial.field["replay"], "accelerated_steps": sum(s["trial_method"] != "direct" for s in steps),
        "limits": {**_GAPS, "matrix": _MATRIX_LIMIT, "small_block_scale": _SMALL},
        "first_difference": first_difference, "first_violation": first_violation,
        "first_input_difference": first(lambda r: not r["same_input"]),
        "first_output_difference": first(lambda r: not r["same_output"]),
        "first_observable_difference": observed,
        "first_decision_difference": decision,
        "max_gaps": {k: max(r["gaps"][k] for r in steps) for k in _GAPS},
        "max_matrix_scaled": max(m["max_scaled"] for m in matrices.values()),
        "steps": steps, "matrices": matrices, "phase_checks": phases,
        **({"quadrature_checks": quadrature} if quadrature else {}),
    }


def compare_field_trajectories(direct_card: Path, direct_result: Path,
                               trial_card: Path, trial_result: Path) -> dict:
    """Compare verified field reports from an identical thermal start.

    Missing witnesses or mismatched tasks are errors. Numerical divergence
    is returned with its first observed step. Indices of faces and (energy,
    ring) pairs are zero based. Integrated spectra have only a ring index.
    Trajectory steps and quadrature sample numbers are one based. Only
    the last step has full matrix witnesses.
    """
    try:
        direct = _read(direct_card, direct_result)
        trial = _read(trial_card, trial_result)
        return _compare(direct, trial)
    except (KeyError, IndexError, TypeError, AttributeError, ArithmeticError) as error:
        raise ValueError(f"incomplete field trajectory comparison: {error}") from error
