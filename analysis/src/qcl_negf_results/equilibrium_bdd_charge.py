"""Аудит профилей нулевого поля на опоре БДД и пяти свободных шагах."""
from __future__ import annotations

import hashlib
import math
from pathlib import Path
import tomllib

import numpy as np

from .commits import safe_path
from .equilibrium import _gauss_flux, _measure, _require, _same, _values
from .equilibrium_bdd_batch import _zero_pair
from .equilibrium_bdd_charge_measure import RULES, check_spectrum
from .equilibrium_bdd_checkpoint import _digest, identical, mass_guard, provenance
from .equilibrium_bdd_field import _reference
from .equilibrium_bdd_free_zero import verify_free_zero, zero_rule
from .equilibrium_bdd_history import _counts, _numbers, _vector
from .equilibrium_contour import _grid
from .equilibrium_matsubara import _poisson

# До bdd-charge-v1 два файла на шаг выпускал только этот вариант freecell19b.jl.
_FREECELL = "7d3cb31f69e4370100c6fabc212d3f49873ae522fc1e0d919bb0dadacd476e26"
_PROFILES = (*RULES, "T", "D", "I", "FA")


def _document(root, name):
    raw = safe_path(root, name).read_bytes()
    return tomllib.loads(raw.decode("utf-8")), hashlib.sha256(raw).hexdigest()


def _binary(root, name, digest, count):
    with safe_path(root, name).open("rb") as stream:
        _require(stream.seek(0, 2) == count*8, "BDD charge length "+name)
        stream.seek(0)
        data = stream.read()
    _require(hashlib.sha256(data).hexdigest() == digest, "BDD charge SHA-256 "+name)
    return _values(np.frombuffer(data, dtype="<f8"), (count,))


def _archive(root, report, summary, digest):
    receipt, key = _document(root, "receipt.toml")
    field, p = summary["matsubara"]["continuation"], summary["passport"]
    _require(report["script"] == _FREECELL and report["source"] == key
             and receipt["outputs"][report["role"]+"/summary.toml"] == digest
             and report["card"] == summary["input_sha256"], "BDD charge archive source")
    _require(report["n"] == field["rule"]["length"] and report["h"] == field["rule"]["step"]
             and report["kT"] == summary["matsubara"]["kT"], "BDD charge archive grid")
    _same(report["sheet"], p["sheet_cm2"]*1e4*p["L0_m"]**2, "BDD charge archive sheet")
    for value in (report["operator"], report["runner"], *report["hashes"].values()):
        _digest(value)


def _anchor(path, report, t, profiles):
    """Архив расширенной линии хранит hG,hA,hL,hP с энергией вдоль строк."""
    m, key = _document(path, "input.toml")
    p, b = t["passport"], t["matsubara"]
    f = b["continuation"]
    rule = f["rule"]
    nk, nz, n = report["nk"], report["nz"], report["n"]
    h = rule["step"]
    _require(m["kind"] == "zero" and m["field"] == 0 and m["tid"] == report["id"]
             and m["role"] == report["role"] and m["source"] == report["source"]
             and (m["nk"], m["nz"], m["n"]) == (nk, nz, n) and m["guard"] == report["journal"][0]["guard"]
             and m["step"] == h and m["first"] == rule["first"] and m["phase"] == rule["phase"]
             and m["height"] == rule["y"] and m["mu"] == f["mu"]/h and m["kT"] == b["kT"]/h
             and m["cut"] == rule["cut"]/h and m["tau"] == rule["tau"]/h,
             "BDD charge spectral anchor")
    size = nk*nz*n
    data = _binary(path, "traces.bin", m["blob"], 5*size+nk+2*nk*nz+nz)
    g = data[:2*size].view("<c16").reshape(nk, nz, n)
    a, l, v = data[2*size:5*size].reshape(3, nk, nz, n)
    weights = data[5*size:5*size+nk]
    ref, thermal = data[5*size+nk:-nz].reshape(2, nk, nz)
    _same(weights, np.asarray(p["radial_weights"])*p["spin"]/report["sheet"], "BDD anchor weights")
    _same(ref, profiles["H"], "BDD anchor profile", atol=1e-13)
    _same(thermal, profiles["T"], "BDD anchor thermal", atol=1e-13)
    _same(data[-nz:], f["potential"], "BDD anchor potential", rtol=0.)
    return dict(check_spectrum(t, (g/h, l/h, v/h, a/h), profiles), source_sha256=key)


def _profiles(path, row, shape, legacy):
    n = math.prod(shape)
    name = str(row["step"])+".bin"
    if legacy:
        cells = _binary(path, name, row["blob"], 2*n)
        source = _binary(path, "used"+name, row["used"], 4*n)
        data = np.concatenate((cells, source))
        _vector(row["potential"], shape[1], "BDD charge potential")
        potential = np.asarray([row["potential"]])
    else:
        count = (3 if row["applied"] else 1)*shape[1]
        data = _binary(path, name, row["sha256"], 6*n+count)
        potential = data[6*n:].reshape(-1, shape[1])
    q = dict(zip(_PROFILES, data[:6*n].reshape(6, *shape), strict=True))
    q["H"] = q["T"]+q["D"]
    return q, potential


def _spectrum(path, row, t, q):
    n = t["matsubara"]["continuation"]["rule"]["length"]
    nk, nz = q["I"].shape
    size = nk*nz*n
    data = _binary(path, f"spectral-{row['step']}.bin", row["spectral_sha256"], 5*size)
    g = data[:2*size].view("<c16").reshape(nk, n, nz)
    l, v, a = data[2*size:].reshape(3, nk, n, nz)
    return check_spectrum(t, [x.swapaxes(1, 2) for x in (g, l, v, a)], q)


def _norm(x):
    return math.fsum(abs(x).ravel())


def _gauss(p, u, by_ring, reference, observed=None):
    profile = by_ring.sum(0)
    change, before = _poisson(p, u, profile)
    next_u = u+change
    # В периодическом решении нулевая мода исключена. Невязку измеряем
    # по исходному заряду и после обновления, в том числе для I ≠ N₀.
    dose = p["sheet_cm2"]*1e4*p["L0_m"]**2
    target = next_u if observed is None else observed
    after = _gauss_flux(p, target*(p["E0_eV"]*1e3), profile*dose)
    difference = by_ring-reference
    k, z = np.unravel_index(abs(difference).argmax(), by_ring.shape)
    number = math.fsum(by_ring.ravel())
    keys = ("r_P", "neutrality", "mean", "delta_U", "r_P_charge_floor", "r_P_roundoff_bound")
    out = dict(number=number, error_N0=number-1, profile_L1=_norm(difference),
               signed_by_ring=difference.sum(1).tolist(), L1_by_ring=abs(difference).sum(1).tolist(),
               worst=dict(ring=int(k+1), cell=int(z+1), signed=float(difference[k, z])),
               r_P_after=after["r_P"], observed_update=observed is not None, minimum=float(by_ring.min()),
               **{k: before[k] for k in keys})
    return out, next_u


def _control(saved, values, key, legacy):
    if not legacy:
        _counts(saved, "order")
        _numbers(saved, ("sigma", "phase"))
        _require((saved["sigma"], saved["order"], saved["phase"]) == RULES[key], "BDD charge rule")
    for name in ("number", "profile_L1", "mean", "neutrality", "r_P", "delta_U"):
        if name == "delta_U" and saved.get(name, -1) == -1 and values["neutrality"] > 1e-10:
            continue
        allowance = values["r_P_roundoff_bound"] if name == "r_P" else 0.
        _same(saved[name], values[name], "BDD charge "+key+" "+name, atol=allowance+1e-13)
    _numbers(saved, ("least", "lost", "negative", "sum_error", "cubic_L1", "linear_L1", "reduced"))
    _vector(saved["smooth"], 3, "BDD charge thermal probes")
    _require(min(saved["lost"], saved["negative"], saved["sum_error"], *saved["smooth"],
                 saved["cubic_L1"], saved["linear_L1"], saved["reduced"]) >= 0, "BDD charge moment defects")
    failures = (("moments", -saved["least"]), ("negative", saved["negative"]),
                ("missing", saved["lost"]), ("weights", saved["sum_error"]))
    reason = next((name for name, defect in failures if defect > 1e-10), "ok")
    _require(saved["reason"] == reason and saved["status"] == ("conditional" if reason == "ok" else "unresolved"),
             "BDD charge moment status")
    values["reported_moments"] = {k: saved[k] for k in (
        "least", "lost", "negative", "sum_error", "smooth", "cubic_L1", "linear_L1", "reduced")}
    return reason == "ok" and max(*saved["smooth"], saved["cubic_L1"]) <= 1e-10


def _audit_step(p, q, potentials, row, legacy):
    u = potentials[0]
    applied = not legacy and row["applied"]
    actual = {"H": potentials[1], "first": potentials[2]} if applied else {}
    values, updated = {}, {}
    for key in ("I", "H", *RULES):
        values[key], updated[key] = _gauss(p, u, q[key], q["H"], actual.get(key))
    errors = []
    for key, v in values.items():
        name = "direct" if key == "I" else key
        for label, fail in (("number", abs(v["error_N0"]) > 1e-10),
                            ("profile", v["profile_L1"] > 1e-10),
                            ("neutrality", v["neutrality"] > 1e-10),
                            ("poisson", max(v["r_P"], v["r_P_after"]) > 1e-9),
                            ("gauge", abs(v["mean"]) > 1e-10),
                            ("delta_U", v["delta_U"] > 1e-7),
                            ("negative", v["minimum"] < -1e-10)):
            if fail:
                errors.append(name+"_"+label)
        if key in RULES and not _control(row[key], v, key, legacy):
            errors.append(key+"_reported_moments")
    cross = _norm(q["first"]-q["second"])
    closure = _norm(q["D"]-(q["I"]-q["FA"]))
    if cross > 1e-10:
        errors.append("rule_difference")
    if closure > 1e-10:
        errors.append("closure")
    if row["minimum_psd"] < -1e-10 or row["jump_error"] > 1e-10:
        errors.append("reported_extension")
    if legacy:
        _same(row["direct"], values["I"]["number"], "BDD charge direct number", atol=1e-13)
        _same(row["change"], cross, "BDD charge method change", atol=1e-13)
    elif applied:
        _vector(row["poisson_profile"], len(u), "BDD charge Poisson argument")
        _same(row["poisson_profile"], q["first"].sum(0), "BDD charge Poisson argument",
              rtol=2*len(q["first"])*np.finfo(float).eps)
        _same(potentials[1], updated["H"], "BDD charge original update", atol=1e-13)
        _same(potentials[2], updated["first"], "BDD charge applied update", atol=1e-13)
    out = dict(step=row["step"], applied=applied, reason=row["reason"], profiles=values, closure_L1=closure,
               cross_L1=cross, feedback_delta_E0=float(max(abs(updated["first"]-updated["H"]))),
               failures=errors)
    if applied:
        out["observed_feedback_delta_E0"] = float(max(abs(potentials[2]-potentials[1])))
    return out, (potentials[2] if applied else updated["H"])


def _journal(report, legacy, guard):
    rows = report["journal"]
    _require(isinstance(rows, list) and len(rows) <= 6, "BDD charge length")
    for i, row in enumerate(rows):
        _counts(row, "step", "guard")
        _numbers(row, ("minimum_psd", "jump_error"))
        _require(row["step"] == i and row["guard"] == guard and row["jump_error"] >= 0
                 and isinstance(row["reason"], str) and row["reason"], "BDD charge step order or extension")
        if not legacy:
            _numbers(row, ("amount",))
            _require(row["amount"] == 0 and type(row["applied"]) is bool and
                     row["applied"] == (row["reason"] == "ok") and
                     (row["applied"] or (i+1 == len(rows) and "poisson_profile" not in row)),
                     "BDD charge transfer or continuation")
    interrupted = report["reason"] == "interrupted"
    complete = len(rows) == 6 and (legacy or (rows[-1]["applied"] and not interrupted))
    _require(isinstance(report["reason"], str) and report["reason"]
             and report["status"] in ("conditional", "unresolved")
             and (report["status"] == "conditional") == (report["reason"] == "ok")
             and (complete if legacy else complete == (report["status"] == "conditional"))
             and (legacy or interrupted or not rows or rows[-1]["applied"] or rows[-1]["reason"] == report["reason"]),
             "BDD charge completeness")
    return rows, complete


def _audit(root, path, role, anchor, *, single=False):
    report, stamp = _document(path, "report.toml")
    if single:
        _require(role in ("primary", "replay") and report.get("schema") == "bdd-charge-v1",
                 "BDD charge standalone source requires bdd-charge-v1")
    t, digest = _document(root, "summary.toml" if single else role+"/summary.toml")
    provenance(t)
    p, cfg, b = t["passport"], t["configuration"], t["matsubara"]
    f = b["continuation"]
    measure = _measure(cfg, p)
    _, stride, mu, _ = _grid(t, measure)
    _reference(t, f, stride*cfg["field_stride"], mu, len(measure[1]))
    _counts(report, "nk", "nz")
    shape = report["nk"], report["nz"]
    _require(shape == (cfg["rings"], sum(cfg["cells"])) and report["mu"] == mu
             and report["role"] == role and f["resume"] is (role == "replay")
             and zero_rule(f), "BDD charge input")
    legacy = "schema" not in report
    if legacy:
        _archive(root, report, t, digest)
    else:
        _require(report["schema"] == "bdd-charge-v1" and report["source"] == digest and anchor is None,
                 "BDD charge schema or source")
        provenance(dict(t, source_identity=report["implementation"]))
    zero = verify_free_zero(t, cfg)
    _require(zero["integral_agrees"], "BDD charge uncertain source")
    ref = f["bridge"]["free_zero"]
    reference = [ref["initial"], *ref["history"]]
    journal, complete = _journal(report, legacy, mass_guard(0, f["rule"]["pad"]))
    if legacy:
        _require(len(reference) == 6, "BDD charge archived steps")
    rows, arrays = [], []
    expected = f["potential"]
    for i, row in enumerate(journal):
        q, potentials = _profiles(path, row, shape, legacy)
        # В архиве продолжался H. В новой траектории после опоры меняется U.
        _same(potentials[0], expected, "BDD charge propagated potential",
              atol=1e-13 if i and legacy else 0., rtol=0.)
        if legacy or not i:
            for k in ("T", "D", "I", "FA"):
                recorded = np.asarray(reference[i]["integrals"][k]).reshape(shape)
                _require(_norm(recorded-q[k]) <= 1e-10, "BDD charge source "+k)
        checked, expected = _audit_step(p, q, potentials, row, legacy)
        if not legacy:
            checked["spectrum"] = _spectrum(path, row, t, q)
        elif not i and anchor is not None:
            checked["spectrum"] = _anchor(anchor, report, t, q)
        if "spectrum" in checked:
            checked["failures"].extend(checked["spectrum"]["failures"])
        rows.append(checked)
        arrays.append((q, potentials))
    first = next((dict(step=r["step"], reason=r["failures"][0]) for r in rows if r["failures"]), None)
    if not complete and first is None:
        first = dict(step=min(5, sum(r["applied"] for r in rows)), reason=report["reason"])
    missing = dict(spectrum=[i for i in range(6) if i >= len(rows) or "spectrum" not in rows[i]],
                   feedback=[i for i in range(6) if i >= len(rows) or not rows[i]["applied"]])
    output = dict(role=role, schema=report.get("schema", "freecell19b"), summary_sha256=digest,
                  report_sha256=stamp, source=report["source"], input_sha256=t["input_sha256"],
                  measurement_implementation=report.get("implementation") if not legacy else report["hashes"],
                  same_implementation=None if legacy else identical(t["source_identity"], report["implementation"]),
                  source_identity=t["source_identity"], mu_E0=mu, E0_eV=p["E0_eV"], sheet_cm2=p["sheet_cm2"],
                  status=report["status"], reason=report["reason"], complete=complete,
                  source_spectral_window_passed=zero["spectral_window_passed"],
                  source_first_failure=zero["first_failure"], first_failure=first,
                  feedback_steps=sum(r["applied"] for r in rows), spectral_steps=sum("spectrum" in r for r in rows),
                  missing_steps=missing, rows=rows)
    return output, t, arrays, report


def audit_bdd_charge(result: Path, report: Path, *, restart: Path | None = None,
                     anchor: Path | None = None, restart_anchor: Path | None = None) -> dict:
    """Сверить два измерения заряда и исходную прямую сумму. Физическая приёмка отдельно."""
    try:
        _require(restart is not None or restart_anchor is None, "BDD charge missing restart")
        single = not safe_path(result, "primary").exists() and safe_path(result, "summary.toml").is_file()
        _require(not single or restart is None, "BDD charge standalone source has no restart")
        primary, source, before, a = _audit(result, report, "primary", anchor, single=single)
        out = dict(primary=primary, physical_validation="pending", diagnostic_only=True)
        if restart is None:
            return out
        replay, target, after, b = _audit(result, restart, "replay", restart_anchor)
        _require(primary["schema"] == replay["schema"] and
                 all(identical(a.get(k), b.get(k)) for k in (
                     "implementation", "operator", "script", "hashes", "runner", "id"))
                 and _zero_pair(source, target, primary["summary_sha256"]) is not None,
                 "BDD charge restart identity")
        _require(len(before) == len(after) and primary["reason"] == replay["reason"],
                 "BDD charge restart length or stop")
        differences = []
        for i, ((q, u), (v, w)) in enumerate(zip(before, after, strict=True)):
            _require(u.shape == w.shape, "BDD charge restart application")
            gap = max(_norm(q[k]-v[k]) for k in q)
            du = float(np.max(abs(u-w)))
            _require(gap <= 1e-10 and du <= 1e-10, "BDD charge restart disagreement")
            differences.append(dict(step=i, max_profile_L1=gap, max_potential_E0=du))
        return dict(out, replay=replay, restart_differences=differences)
    except (KeyError, IndexError, TypeError, AttributeError, ArithmeticError, np.linalg.LinAlgError) as error:
        raise ValueError(f"malformed BDD charge record: {error}") from error
