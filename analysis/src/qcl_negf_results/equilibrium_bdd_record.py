"""Привязка независимого чтения к одному полевому состоянию без повторного решения."""
from __future__ import annotations

import hashlib
import json
import math
import re
import tomllib
from pathlib import Path

import numpy as np

from .equilibrium import _bdd_basis_options, _measure, _read_modes, _require, _values, safe_path
from .equilibrium_bdd_checkpoint import _seal, check_mass_files, checkpoint_files, identical, mass_rule
from .equilibrium_bdd_field import _RULE, field_options
from .equilibrium_bdd_history import AMPS, BALANCE
from .equilibrium_bdd_replay import _CURRENT, _MATRIX, _NUMBER, _POWER


def _encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False,
                      separators=(",", ":"), default=lambda a: a.tolist()).encode()


def _hash(obj):
    return hashlib.sha256(_encode(obj)).hexdigest()


def _digest(s):
    _require(isinstance(s, str) and re.fullmatch("[0-9a-f]{64}", s), "BDD comparison SHA-256")
    return s


def _close(a, b, tol, label):
    x = _values(a)
    y = _values(b, x.shape)
    _require(np.max(abs(x-y)) <= tol, "BDD comparison "+label)


def comparison_ready(field):
    """Отбор измерений для диагностики, включая численно устойчивый unbalanced."""
    return (field.get("status") in ("stationary", "unbalanced")
            and field.get("checkpoint") is True
            and field.get("numerical_tail_passed") is True
            and field.get("zero_replay", {}).get("agrees") is True
            and field.get("last_free_step", {}).get("agrees") is True
            and field.get("last_free_step", {}).get("numerical_passed") is True
            and (field.get("resume") is False
                 or (field.get("resume") is True and field.get("restart_origin_checked") is True
                     and field.get("replay_row_compared") is True)))


def _identity(t):
    p, f = t["passport"], t["matsubara"]["continuation"]
    # Все неизвестные ключи сохраняются. Исключения — измеренные оси и результат SVD.
    axes = {"cells", "faces_nm", "error_nm", "tolerance_nm", "donor_cells_cm2", "donor_centroid_nm",
            "radial_method", "radial_weights", "k_nm_inv", "lo_steps", "width_meV", "energy_meV",
            "projection_loss", "longitudinal_quadrature", "lo_longitudinal", "impurity_radial",
            "acoustic", "bdd_coordinates", "bdd_contour_span"}
    la_axis = {"workers", "active", "step", "shifts", "emission", "absorption", "nangle", "order",
               "phase_limit"}
    physics = {k: v for k, v in p.items() if k not in axes}
    physics["acoustic"] = {k: v for k, v in p["acoustic"].items() if k not in la_axis}
    methods = {k: t[k] for k in ("channels", "energy_origin", "measure", "axis_convention",
                                 "mode_endian", "poisson_enabled",
                                 "execution_options", "discrete_residual_limit")}
    methods.update(axes=f["axes"], field_measure=f["measure"], flux_rule=f.get("flux_rule"),
                   window_rule=f.get("window_rule"), screen_rule=f.get("screen_rule"),
                   zero_rule=f.get("zero_rule"), optical_rule=f.get("optical_rule"),
                   mass_rule=f.get("mass_rule"),
                   **{"has_"+k: k in f for k in ("vertex", "vertex_power")})
    if "radial_order" in f:
        methods["radial_order"] = f["radial_order"]
    workers = {"julia_threads", "gc_threads"}
    tool = {k: v for k, v in t["toolchain"].items() if k not in workers}
    return dict(physics=_hash(physics), methods=_hash(methods), source=t["source_identity"],
                software=_hash(tool), study_sha256=p["study_sha256"], device_sha256=p["device_sha256"])


def mass_input_sha256(t):
    """Связываем расширение с последним used и его физическим потенциалом."""
    f = t["matsubara"]["continuation"]
    files = {k: v for k, v in t["mode_files"].items() if k.startswith(("bdd_mass_", "bdd_used_"))}
    return _hash(dict(checkpoint=f["checkpoint_sha256"], mass=f["mass"], files=files))


def _check_replay(t, cfg, a):
    f = t["matsubara"]["continuation"]
    _require(comparison_ready(a), "BDD comparison requires a checked numerical tail")
    _require(f.get("mass_rule") == a.get("mass_rule") and ("mass" in f) == ("mass" in a)
             and ("mass" in f) == ("mass_input_sha256" in a), "BDD comparison mass fields")
    if mass_rule(f) and "radial_order" not in f:
        _require(a["mass_input_sha256"] == mass_input_sha256(t), "BDD comparison mass input")
        m, report = f["mass"], a["mass"]
        if m["status"] == "unresolved":
            _require(identical(report, dict(status="unresolved", reason=m["reason"])), "BDD comparison mass reason")
        else:
            _require(report["source"] == "used" and len(report["rings"]) == cfg["rings"]
                     and report["scope"] == "upper_line_only", "BDD comparison mass scope")
            _close(report["minimum_psd"], m["minimum_psd"], _MATRIX, "mass PSD")
            _close([r["lower"]["raw_error"] for r in report["rings"]],
                   f["history"][-1]["check"]["spectral_error_by_ring"], 1e-9, "mass spectrum")
    for key in ("stride", "shift", "status", "resume", "checkpoint", "free_count", "checkpoint_sha256"):
        _require(identical(f[key], a[key]), "BDD comparison report "+key)
    _digest(f["checkpoint_sha256"])
    nfree = cfg["free_steps"]
    _require(a["steps"] == len(f["history"]) and a["numerical_free_count"] >= nfree
             and len(f["history"]) >= nfree >= 8
             and all(x["mode"] == "free" and x["amount"] == 0. for x in f["history"][-nfree:]),
             "BDD comparison free steps")
    if f["resume"]:
        _require(a["restart_sha256"] == _digest(t["restart_sha256"])
                 and a["repeated_free_steps"] >= nfree, "BDD comparison restart")
    r, saved = a["replay"], f["currents"]
    _require(r["checked_blocks"] == cfg["rings"]*f["rule"]["length"], "BDD comparison blocks")
    _close([a["voltage_mV"], r["voltage_mV"]], [f["voltage_mV"]]*2, 1e-12, "voltage")
    _close(r["current_A_cm2"], saved["current"][0], _CURRENT, "left current")
    for key in ("number", "thermal", "correction", "direct_number", "direct_difference"):
        _close(r["charge"][key], f["charge"][key], _NUMBER, key)
    for key in BALANCE:
        _close(r["balance"][key], saved["balance"][key], _CURRENT if key in AMPS else _POWER, key)
    for key in ("n", "p", "dispersion", "removed_current"):
        _close(r["boundary"][key], f["history"][-1]["boundary"][key],
               _CURRENT if key == "removed_current" else _MATRIX, key)
    _require(set(r["channels"]) == set(t["channels"]), "BDD comparison channels")
    _close(math.fsum(v["power_W_cm2"] for v in r["channels"].values()),
           r["balance"]["fresh"], _POWER, "power sum")
    _close(math.fsum(v["collision_A_cm2"] for v in r["channels"].values()),
           r["balance"]["collision_fresh"], _CURRENT, "collision sum")
    for group, key, tol in (("vertex", "current", _CURRENT), ("vertex_power", "flux", _POWER)):
        _require((group in f) == (group in a), "BDD comparison "+group)
        if group in f:
            _require(a[group]["independent_replay"] is True, "BDD independent "+group)
            _close(a[group][key], f[group][key], tol, group)


def _record(t, cfg, measure, files, field, summary_sha256):
    from .equilibrium_contour import _grid

    field_options(t, cfg)
    _check_replay(t, cfg, field)
    p, f, r = t["passport"], t["matsubara"]["continuation"], field["replay"]
    faces, _, step, wk = measure
    nz, nk = len(faces)-1, cfg["rings"]
    _require(t["process"] == "completed" and t["physical_validation"] == "pending"
             and field["physical_validation"] == "pending" and cfg["field_stride"] != 0,
             "BDD comparison completion")
    _close(faces, p["faces_nm"], p["tolerance_nm"], "faces")
    _close(wk, p["radial_weights"], 1e-13, "radial weights")
    rule, c, j = f["rule"], f["charge"], f["currents"]
    _, subdivision, mu, _ = _grid(t, measure)
    contour = t["matsubara"]["contour"]["rules"][0]
    _require(identical(rule, {k: contour[k] for k in _RULE})
             and f["shift"] == cfg["field_stride"]*subdivision
             and f["voltage_mV"] != 0., "BDD comparison bias")
    _close(f["mu"], mu, _NUMBER, "reference mu")
    _close([step*cfg["field_stride"], rule["step"]*f["shift"]],
           [f["voltage_mV"]/(1e3*p["E0_eV"])]*2, 1e-13, "physical voltage")
    profile = _values(c["profile"], (nz,))
    _close(np.sum(_values(c["by_ring"], (nk, nz)), axis=0), profile, _NUMBER, "profile")
    _close(math.fsum(profile), r["charge"]["number"], _NUMBER, "sheet")
    u = _values(files["bdd_used_U"], (nz,))*p["E0_eV"]*1e3
    q = _values(files["bdd_frame"], (nz, cfg["rank"]))
    _bdd_basis_options(cfg, p, q)
    _require(q.dtype.kind == "f" and np.linalg.norm(q.T@q-np.eye(cfg["rank"])) <= 1e-10,
             "BDD comparison orthonormal frame")
    currents = {k: _values(j[k], (nz+1,)).tolist() for k in ("current", "direct")}
    if "vertex" in field:
        currents["vertex"] = _values(field["vertex"]["current"], (nz+1,)).tolist()
    if "vertex_power" in field:
        currents["energy"] = _values(field["vertex_power"]["flux"], (nz+1,)).tolist()
    if "flux_rule" in f:
        currents["bdd_energy"] = _values(j["flux"], (nz+1,)).tolist()
    seam = _values(j["seam"], (2, rule["length"]))
    _close([math.fsum(row) for row in seam], [j["current"][0], j["current"][-1]], _CURRENT, "seams")
    files_sha = {k: _digest(meta["sha256"]) for k, meta in t["mode_files"].items()}
    axes = dict(faces_nm=p["faces_nm"], tolerance_nm=p["tolerance_nm"], dose=p["donor_cells_cm2"],
                frame=q.tolist(),
                radial=p["radial_method"], k=p["k_nm_inv"], wk=p["radial_weights"],
                qz=_hash(p["longitudinal_quadrature"]), aperture=p["lo_longitudinal"],
                impurity=p.get("impurity_radial", "node"),
                rule=rule, closure=f["closure"], lo_meV=p["lo_meV"], E0_eV=p["E0_eV"],
                matsubara=_hash(t["matsubara"]["omega"]), sheet_cm2=p["sheet_cm2"])
    state = _hash({k: files_sha["bdd_used_"+k] for k in "rnph"})
    # Контрольная точка подготовлена уже после начала решения. Только при
    # старте с опоры X восстанавливается из сохранённых данных без новой SCBA.
    initial = None
    zero = field.get("free_zero", {})
    if (not f["resume"] and zero.get("field_start") == "anchor"
            and zero.get("anchor_agrees") and zero.get("integral_agrees")):
        initial = _hash([files_sha["bdd_lower"], files_sha["contour_1_used"],
                         f["potential"], f["mu"], rule, t["matsubara"]["kT"]])
    result = dict(schema="bdd-comparison/v1", summary_sha256=_digest(summary_sha256),
                  reading_sha256=_hash(field), anchor_sha256=initial, frame_sha256=files_sha["bdd_frame"],
                  input_sha256=t["input_sha256"], checkpoint_sha256=f["checkpoint_sha256"],
                  restart_sha256=t.get("restart_sha256"), state_sha256=state,
                  physical_validation="pending", identity=_identity(t), cfg=cfg, axes=axes,
                  status=f["status"], voltage_mV=f["voltage_mV"], steps=field["steps"],
                  observation=dict(mu_meV=f["mu"]*p["E0_eV"]*1e3, potential_meV=u.tolist(),
                                   profile=profile.tolist(), current=currents, charge=r["charge"],
                                   boundary=r["boundary"], power=r["balance"], channels=r["channels"]))
    if "start_rule" in f:
        s = field["field_input"]
        _require(s["rule"] == f["start_rule"] and s["index_sha256"] == f["start_sha256"]
                 and s["origin_sha256"] == f["start_origin_sha256"]
                 and s["source"] == ("prepared" if f["resume"] else zero["field_start"]),
                 "BDD initial reading")
        result["field_input"] = s
    # Отдельная копия без ссылок в результат чтения, с защитой от случайной подмены полей.
    return dict(json.loads(_encode(result)), record_sha256=_hash(result))


def make_bdd_record(t, cfg, measure, files, field, *, summary_sha256):
    """Вызов внутри verify_matsubara сразу после независимого field_replay."""
    try:
        return _record(t, cfg, measure, files, field, summary_sha256)
    except (TypeError, KeyError, ArithmeticError, IndexError, AttributeError) as exc:
        raise ValueError(f"invalid BDD comparison record: {exc}") from exc


def bind_bdd_report(root: Path, report: dict, *, expected_summary_sha256: str):
    """Привязать прежнее независимое чтение к сводке, SHA которой известна из квитанции."""
    raw = safe_path(root, "summary.toml").read_bytes()
    _require(hashlib.sha256(raw).hexdigest() == _digest(expected_summary_sha256),
             "BDD comparison summary SHA-256")
    t = tomllib.loads(raw.decode())
    try:
        cfg, p = t["configuration"], t["passport"]
        _require(report["kind"] == "matsubara" and report["physical_validation"] == "pending"
                 and identical(report["mu_meV"], t["mu_meV"]), "BDD comparison legacy report")
        measure = _measure(cfg, p)
        _seal(root, t, checkpoint_files(t["mode_files"]))
        check_mass_files(root, t, cfg)
        nz = len(measure[0])-1
        files = {"bdd_used_U": _read_modes(root, t, "bdd_used_U", (nz,), real=True),
                 "bdd_frame": _read_modes(root, t, "bdd_frame", (nz, cfg["rank"]), real=True)}
        f = t["matsubara"]["continuation"]
        if "start_rule" in f:
            from .equilibrium_bdd_start import start_keys, verify_start

            start_keys(f, True)
            shape = cfg["rank"], cfg["rank"], f["rule"]["length"], cfg["rings"]
            for key, dims in (("bdd_links", (nz-1,)), ("bdd_diagonal", (nz, cfg["rings"])),
                              ("bdd_lower", shape), ("contour_1_used", shape)):
                files[key] = _read_modes(root, t, key, dims, real=len(dims) < 4)
            checked = verify_start(root, t, cfg, measure, files)
            _require(identical(checked, report["continuation"].get("field_input")), "BDD changed start")
        record = make_bdd_record(t, cfg, measure, files, report["continuation"],
                                 summary_sha256=expected_summary_sha256)
        if "comparison_record" in report or "mass_rule" in t["matsubara"]["continuation"]:
            _require(identical(record, report.get("comparison_record")), "BDD comparison stale record")
        return record
    except (TypeError, KeyError, ArithmeticError, IndexError, AttributeError) as exc:
        raise ValueError(f"invalid BDD comparison archive: {exc}") from exc
