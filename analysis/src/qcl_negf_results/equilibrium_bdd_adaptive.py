"""Аудит сегментов адаптивного нуля. Повтор входа не образует второй старт."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

import numpy as np

from .equilibrium import _E, _KB, _card, _measure, _read_modes, _require
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_layout import verify_bdd_plan, verify_layout
from .equilibrium_bdd_storage import verify_plan_storage
from .equilibrium_bdd_zero_arrays import SCHEMA, boundary, digest, record, states
from .equilibrium_bdd_zero_metrics import audit_row, finite
from .equilibrium_bdd_zero_plan import limits
from .equilibrium_contour import contour_dimensions


def _measurements(values):
    for name in ("spin", "cells", "rank", "lo_steps"):
        _require(type(values[name]) is int and values[name] > 0, "adaptive zero "+name)
    for name in ("sheet_cm2", "L0_m", "E0_eV", "lo_meV", "lattice_K", "kmax_nm_inv"):
        _require(finite(values[name]) > 0, "adaptive zero "+name)
    _require(values["rank"] <= values["cells"], "adaptive zero frame rank")
    grid = contour_dimensions(values["lo_meV"]/(1e3*values["E0_eV"]), values["lo_steps"],
                              _KB*values["lattice_K"]/(_E*values["E0_eV"]))
    return dict(values, **grid, cutoff=values["kmax_nm_inv"]*values["L0_m"]*1e9,
                sheet_L0=values["sheet_cm2"]*1e4*values["L0_m"]**2)


def _source(pins, card, plan, device):
    if card is None:
        _require(plan is None and device is None and "reference" in pins and "plan_sha256" not in pins,
                 "adaptive zero missing reference input")
        return _measurements(pins["reference"]), limits(pins["limits"]), None
    _require(not card.is_symlink() and plan is not None and device is not None
             and not {"reference", "limits"} & pins.keys(),
             "adaptive zero card needs plan and device")
    frozen, _ = record(plan, pins["plan_sha256"])
    _require(frozen["environment"].get("source") == "planned_slot"
             and identical(frozen["versions"], pins["versions"]), "adaptive zero pinned plan versions")
    check = verify_bdd_plan(card, plan)
    _require("zero_storage" in check["storage"], "adaptive zero frozen storage")
    cfg, p = frozen["configuration"], frozen["passport"]
    _require(not device.is_symlink() and device.is_file() and device.name == p["author_inputs"][-1]["name"],
             "adaptive zero source device")
    with device.open("rb") as stream:
        _require(hashlib.file_digest(stream, "sha256").hexdigest() == p["device_sha256"],
                 "adaptive zero changed device")
    values = {k: p[k] for k in ("spin", "sheet_cm2", "L0_m", "E0_eV", "lo_meV", "lattice_K")}
    values.update(cells=sum(cfg["cells"]), rank=cfg["rank"], lo_steps=cfg["lo_steps"],
                  kmax_nm_inv=cfg["kmax_nm_inv"])
    q = cfg["zero_quadrature"].copy()
    q.pop("method")
    return _measurements(values), limits(q), frozen


def _fixed(t, frozen):
    for key in ("configuration", "versions", "source_identity", "input_sha256", "identities", "dimensions",
                "bdd_layout", "measure", "execution_options", "channels", "axis_convention",
                "discrete_residual_limit", "poisson_enabled", "energy_origin"):
        _require(identical(t[key], frozen[key]), "adaptive zero changed "+key)
    for key in ("project_sha256", "manifest_sha256"):
        _require(t["toolchain"][key] == frozen["toolchain"][key], "adaptive zero toolchain")
    for key, value in frozen["passport"].items():
        if key == "acoustic":
            _require(all(identical(t["passport"][key][k], v) for k, v in value.items()), "adaptive zero acoustic")
        else:
            _require(identical(t["passport"][key], value), "adaptive zero passport "+key)
    for key in ("zero_storage", "matsubara_storage", "la_storage", "required_memory_bytes", "required_disk_bytes",
                "julia_threads", "blas_threads", "fftw_threads"):
        _require(identical(t["environment"][key], frozen["environment"][key]), "adaptive zero resource "+key)
    _require(t["physical_validation"] == "pending" and t["discrete_stationary"] is False
             and t["mode_endian"] == "little" and t["construction_converged"] is True
             and t["matsubara"]["status"] == "converged" and t["matsubara"]["contour"]["passed"] is True,
             "adaptive zero thermal preparation")


def _frame(root, t, frozen, card, measure):
    _fixed(t, frozen)
    cfg = t["configuration"]
    z, r, e, k = measure["cells"], measure["rank"], measure["length"], cfg["rings"]
    poles = len(t["bdd_layout"]["axes"]["imaginary"]["indices"])
    specs = dict(bdd_diagonal=(z, k), bdd_frame=(z, r), bdd_links=(z-1,), matsubara_moment=(poles,))
    real = set(specs)
    for key in ("G", "used", "fresh", "previous_G"):
        shape = (r, r, poles, k)
        specs["matsubara_"+key] = shape if key.endswith("G") else (*shape, 5)
    for i in (1, 2):
        for key in ("used", "fresh", "previous"):
            specs[f"contour_{i}_{key}"] = (r, r, e, k)
    _require(t["mode_files"].keys() == specs.keys(), "adaptive zero mode inventory")
    keep = {}
    for key, shape in specs.items():
        _require(not (root/(key+".bin")).is_symlink(), "adaptive zero mode link")
        a = _read_modes(root, t, key, shape, real=key in real)
        _require(np.isfinite(a).all(), "adaptive zero finite anchor")
        if key in ("bdd_frame", "matsubara_moment"):
            keep[key] = a
    frame = keep["bdd_frame"]
    _require(np.allclose(frame.T @ frame, np.eye(r), atol=1e-12, rtol=0), "adaptive zero frame")
    raw, given, _ = _card(card)
    _require(hashlib.sha256(raw).hexdigest() == t["input_sha256"], "adaptive zero card digest")
    layout = verify_layout(t, given, _measure(cfg, t["passport"]), keep)
    verify_plan_storage(t, layout)
    return frame


def _snapshot(path, sha, first, frozen):
    _require(frozen is not None and not path.is_symlink(), "adaptive zero snapshot needs public input")
    t, _ = record(path/"summary.toml", sha)
    _require(t["process"] in ("started", "cancelled", "failed") and "adaptive_zero" not in t["matsubara"],
             "adaptive zero expected incomplete boundary")
    _fixed(t, frozen)
    _require(identical(t["zero_boundary"], first["zero_boundary"]), "adaptive zero snapshot origin")
    point = path/"zero-restart"
    _require(not point.is_symlink(), "adaptive zero snapshot link")
    receipt, _ = record(point/"receipt.toml", t["zero_boundary"]["checkpoint_sha256"])
    record(point/"index.toml", receipt["index_sha256"])
    return dict(process=t["process"], summary_sha256=sha, completed=False,
                checkpoint_sha256=t["zero_boundary"]["checkpoint_sha256"])


def _read(root, expected, pins, measure, q, card, frozen):
    _require(root.is_dir() and not root.is_symlink(), "adaptive zero segment directory")
    t, sha = record(root/"summary.toml", expected)
    if frozen is None:
        _require(set(t) == {"matsubara"} and set(t["matsubara"]) == {"adaptive_zero"},
                 "adaptive zero historical input")
        frame = None
    else:
        _require(t["process"] == "completed", "incomplete adaptive zero segment")
        frame = _frame(root, t, frozen, card, measure)
    result = t["matsubara"]["adaptive_zero"]
    _require(result["schema"] == SCHEMA and result["method"] == "adaptive"
             and result["physical_validation"] == "pending" and identical(result["limits"], q)
             and identical(result["workers"], pins["workers"]) and result["history"],
             "adaptive zero method, limits or history")
    if frozen is not None:
        _require(result["workers"] == t["environment"]["julia_threads"], "adaptive zero workers")
        if result["checkpoint_sha256"]:
            _require(identical(t["zero_boundary"], {k: result[k] for k in ("checkpoint_sha256", "parent_sha256")}),
                     "adaptive zero published boundary")
        else:
            _require("zero_boundary" not in t, "adaptive zero spurious boundary")
    digest(result["proof"])
    seed = boundary(root, result, measure, pins["versions"])
    inventory = {key+".bin" for key in result["state_files"].keys() | t.get("mode_files", {}).keys()}
    _require(inventory | {"summary.toml"} | ({"zero-restart"} if seed else set()) ==
             {p.name for p in root.iterdir()}, "adaptive zero root inventory")
    return t, result, sha, seed, frame


def _chronology(d, m, q, seed, parent, prior):
    history = d["history"]
    _require(all(type(d[k]) is int and d[k] >= 0 for k in ("carried", "repeated", "executed"))
             and 1 <= len(history) <= 6*q["max_rounds"], "adaptive zero counts")
    if parent is None:
        _require(d["parent_sha256"] == "", "adaptive zero missing parent segment")
        turn, round_no, carried, repeated = "energy", 1, 0, 0
        edges, nodes = [0., 1.], [i/8 for i in range(8)]
    else:
        _require(prior is not None and d["parent_sha256"] == parent["checkpoint_sha256"] != "",
                 "adaptive zero parent receipt")
        meta = prior[0]
        turn, round_no = meta["turn"], meta["round"]
        carried, repeated = meta["carried"], meta["step"]+1
        edges, nodes = meta["edges"], meta["nodes"]
        start = carried-parent["carried"]
        _require(0 <= start and start+repeated <= len(parent["history"]), "adaptive zero replay range")
        for i in range(repeated):
            _require(identical(dict(parent["history"][start+i], replay=True), history[i]),
                     "adaptive zero replayed row differs")
    _require((carried, repeated, len(history)-repeated) == (d["carried"], d["repeated"], d["executed"]),
             "adaptive zero repeated or carried rows")
    turns, rows = [], []
    step = 0
    for i, row in enumerate(history):
        turns.append(turn)
        _require(row["replay"] is (i < repeated) and identical(row["round"], round_no)
                 and identical(row["step"], step) and step <= 5 and round_no <= q["max_rounds"]
                 and identical(row["edges"], edges) and identical(row["energy"]["nodes"], nodes),
                 "adaptive zero chronology, edges or phase order")
        values, edges, nodes, turn = audit_row(row, m, q, turn)
        rows.append(values)
        if row["reason"] == "consistent":
            step += 1
        else:
            _require(row["reason"] != "equations" or i == len(history)-1, "adaptive zero after equations")
            round_no, step = round_no+1, 0
    boundaries = [i for i, r in enumerate(history)
                  if not r["replay"] and r["reason"] in ("offgrid", "energy", "radial")]
    _require(bool(boundaries) == (seed is not None), "adaptive zero checkpoint presence")
    if seed is not None:
        meta, _ = seed
        i = boundaries[0]
        row = history[i]
        _require((meta["round"], meta["step"], meta["turn"]) == (row["round"], row["step"], turns[i])
                 and identical(meta["edges"], row["edges"]) and identical(meta["nodes"], row["energy"]["nodes"])
                 and meta["carried"] == carried+i-row["step"], "adaptive zero checkpoint chronology")
        if i == len(history)-1:
            _require(meta["proof"] == d["proof"], "adaptive zero boundary proof")
        if prior is not None:
            _require(meta["key"] == prior[0]["key"] and meta["prefix"] == prior[0]["proof"],
                     "adaptive zero proof prefix")
            if meta["edges"] == prior[0]["edges"]:
                _require(meta["operators"] == prior[0]["operators"], "adaptive zero changed operators")
    last, reason = history[-1], d["reason"]
    status = {"paused": "paused", "measured": "measured", "equations": "unresolved",
              "resolution": "unresolved", "no_rule": "unresolved", "no_stable_centre": "unresolved"}
    _require(d["status"] == status.get(reason, "budget") and reason in
             (*status, "rings", "rounds", "memory", "phase_limit", "shifts", "lower", "steps", "fits", "rules"),
             "adaptive zero outcome")
    if reason == "paused":
        _require(seed is not None and boundaries[0] == len(history)-1, "adaptive zero pause")
        edges, nodes = last["edges"], last["energy"]["nodes"]
    if reason == "rounds":
        _require(last["round"] == q["max_rounds"], "adaptive zero round limit")
    if reason == "rings":
        _require(4*(len(edges)-1) > q["max_rings"], "adaptive zero radial limit")
    if reason == "measured":
        _require(last["step"] == 5 and last["reason"] == "consistent", "adaptive zero final step")
    _require(identical(d["next_edges"], edges) and identical(d["next_nodes"], nodes), "adaptive zero next axes")
    return rows


def _compare_states(left, right):
    _require(left["proof"] == right["proof"] and identical(left["state_files"], right["state_files"])
             and identical(left["next_nodes"], right["next_nodes"]) and identical(left["next_edges"], right["next_edges"])
             and (left["status"], left["reason"]) == (right["status"], right["reason"]),
             "adaptive zero repeated final matrices or proposal")
    return len(left["state_files"])


def _segment(root, expected, pins, measure, q, card, frozen, parent, prior):
    t, d, sha, seed, frame = _read(root, expected, pins, measure, q, card, frozen)
    rows = _chronology(d, measure, q, seed, parent, prior)
    checked = states(root, d, measure, seed, frame)
    end = {k: d[k] for k in ("status", "reason", "parent_sha256", "checkpoint_sha256", "proof",
                              "carried", "repeated", "executed", "next_edges", "next_nodes")}
    out = dict(summary_sha256=sha, state_files=len(d["state_files"]), rows=rows,
               last_state=checked, support_files=len(seed[1]) if seed else 0, **end)
    if seed is not None:
        out["boundary"] = seed[0]
    return t, d, seed, out


def _audit(original, manifest, restarts, whole, card, plan, device, snapshot):
    pins, pin_sha = record(manifest)
    _require(pins["schema"] == "qcl-bdd-zero-audit/v1" and pins["versions"]["tree_verified"] is True
             and type(pins["workers"]) is int and pins["workers"] > 0
             and len(pins["summaries"]) == len(restarts)+1
             and ("whole_sha256" in pins) == (whole is not None)
             and ("snapshot_sha256" in pins) == (snapshot is not None), "adaptive zero manifest")
    v = pins["versions"]
    for sha in (v["core_revision"], v["core_git_tree_sha1"], v["runner"]["commit"]):
        _require(re.fullmatch("[0-9a-f]{40}", sha), "adaptive zero revision")
    measure, q, frozen = _source(pins, card, plan, device)
    unique, finals, segments = {}, {}, []
    initial, parent, prior = None, None, None
    for root, expected in zip([original, *restarts], pins["summaries"], strict=True):
        t, d, seed, out = _segment(root, expected, pins, measure, q, card, frozen, parent, prior)
        if initial is None:
            initial = t
        else:
            _require(identical(initial.get("mode_files"), t.get("mode_files")), "adaptive zero changed thermal inputs")
        for row in d["history"]:
            key = row["round"], row["step"]
            if key in unique:
                _require(identical(unique[key], dict(row, replay=False)), "adaptive zero repeated trajectory")
            else:
                _require(not row["replay"], "adaptive zero replay without original row")
                unique[key] = row
        if key in finals:
            out["identical_state_files"] = _compare_states(finals[key], d)
        finals[key] = d
        segments.append(out)
        parent, prior = d, seed
    result = dict(schema="qcl-bdd-zero-diagnostic/v1", kind="bdd_adaptive_zero", diagnostic_only=True,
                  manifest_sha256=pin_sha, measure=measure, field_stride=0,
                  method="adaptive", limits=q, versions=pins["versions"], workers=pins["workers"],
                  source="runner_card" if frozen else "external_reference", segments=segments,
                  distinct_measurements=len(unique), free_updates=max(step for _, step in unique),
                  trajectories=1, physical_validation="pending", accepted=False,
                  missing=["independent_start", "outside_spectrum", "integral_error_bounds",
                           "offgrid_matrix_inputs", "trial_kinetics", "full_row_hash_inputs",
                           "phase_search_inputs", "field_steps", "grid_error_B6"])
    if frozen is None:
        result["missing"].extend(["runner_card", "frame"])
    if whole is not None:
        t, d, _, out = _segment(whole, pins["whole_sha256"], pins, measure, q, card, frozen, None, None)
        _require(identical(d["history"], list(unique.values())) and
                 d["checkpoint_sha256"] == segments[0]["checkpoint_sha256"]
                 and identical(t.get("mode_files"), initial.get("mode_files")), "adaptive zero uninterrupted history")
        out["identical_state_files"] = _compare_states(d, parent)
        result["uninterrupted"] = out
    if snapshot is not None:
        result["snapshot"] = _snapshot(snapshot, pins["snapshot_sha256"], initial, frozen)
    if frozen:
        result["input_sha256"] = frozen["input_sha256"]
        result["plan_sha256"] = frozen["plan_sha256"]
    first = next((r for r in unique.values() if r["reason"] != "consistent"), None)
    if first is not None:
        bad = first["diagnostics"]["fine"]["failures"]
        result["first_violation"] = dict(round=first["round"], step=first["step"],
                                         criterion=bad[0] if bad else first["reason"])
    result["decision"] = "rejected" if first is not None else "unknown"
    return result


def audit_bdd_zero(original: Path, manifest: Path, *, restarts=(), whole=None, card=None, plan=None,
                   device=None, snapshot=None):
    """Проверить цепочку от первичного сегмента до последнего рестарта, без физической приёмки."""
    try:
        return _audit(original, manifest, restarts, whole, card, plan, device, snapshot)
    except (OSError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError, np.linalg.LinAlgError) as e:
        raise ValueError(f"invalid adaptive zero archive: {e}") from e
