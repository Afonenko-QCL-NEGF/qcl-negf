"""Два прямых полевых шага БДД и смена только пары или только потенциала."""
from __future__ import annotations

import hashlib
import math
from pathlib import Path

import numpy as np

from .equilibrium import _current_profile, _measure, _require
from .equilibrium_bdd_causal import _arrays, _boundary, _header, _verify
from .equilibrium_bdd_causal_direct import causal_direct
from .equilibrium_bdd_charge import _document
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_history import AMPS, POWER
from .equilibrium_bdd_measurement import _array

# Каждый столбец указывает на свежий выход соответствующей подстановки.
_INPUTS = {"A0": ("Z", "Z"), "A": ("Z", "Z"), "R": ("Z", "Z"),
           "B": ("A", "Z"), "C": ("A", "A"), "D": ("Z", "A")}
_MIXED = {"B": "pair", "D": "potential"}
_EFFECTS = {"pair": ("B", "-A"), "potential": ("D", "-A"), "combined": ("C", "-A"),
            "interaction": ("C", "-B", "-D", "+A"), "field": ("A", "-A0")}


def _links(rows, hashes):
    """Проверить происхождение до обращения цепи. Сами файлы сверяются в _arrays."""
    zero, first = rows["Z"], rows["A"]
    free = zero["causal"]
    _require(set(free) == {"subdivisions", "interpolation", "limiter", "mode", "area_order", "area_rule",
                           "area_stencil", "area_format", "verify_transfer"} and free["mode"] == "free"
             and free["verify_transfer"] is True, "BDD probe zero controls")
    driven = first["causal"]
    _require(_boundary(driven) == "shared_paired", "BDD probe requires shared paired boundary")
    shift = {"drive_shift", "voltage", "drive_boundary"}
    _require(identical({k: v for k, v in driven.items() if k not in shift}, dict(free, mode="driven")),
             "BDD probe changed method or prepared input")
    markers = {role: dict(role=kind, zero_sha256=hashes["Z"], first_sha256=hashes["A"])
               for role, kind in _MIXED.items()}
    for role, t in rows.items():
        base = zero if role in ("Z", "A0") else first
        _require(t["schema"] == "qcl-bdd-causal/v2" and identical(t["causal"], base["causal"])
                 and "currents" in t and "transfer" in t
                 and identical(t["energy_groups"], base["energy_groups"]), "BDD probe controls "+role)
        for key in ("versions", "toolchain", "rule", "nodes", "radial", "discrete_residual_limit"):
            _require(identical(t.get(key), zero.get(key)), "BDD probe changed "+key+" "+role)
        _require(identical(t.get("field_probe"), markers.get(role)), "BDD probe marker "+role)
        if role == "Z":
            continue
        pair, potential = _INPUTS[role]
        previous = "A" if role in ("B", "C", "D") else "Z"
        _require(t["previous_sha256"] == hashes[previous] and identical(t["used_mu"], zero["fresh_mu"]),
                 "BDD probe predecessor or mu "+role)
        for key, parent in (("n", pair), ("p", pair), ("U", potential)):
            _require(identical(t["mode_files"]["bdd_used_"+key], rows[parent]["mode_files"]["bdd_fresh_"+key]),
                     "BDD probe input "+role+" "+key)
    for key in ("mode_files", "metrics", "currents", "transfer", "causal_sha256"):
        _require(identical(rows["R"][key], first[key]), "BDD probe replay "+key)
    return markers


def _failures(metrics, flow, transfer, *, zero):
    """Проверяются абсолютные величины каждого состояния до любых разностей."""
    m = metrics
    checks = [("direct_number", abs(m["I"]-1.), 1e-10), ("agreement", abs(m["H"]-m["I"]), 1e-10),
              ("profile", m["L1"], 1e-10), ("poisson", abs(m["rP"]), 1e-9), ("mean", abs(m["mean"]), 1e-10),
              ("dU", abs(m["dU"]), 1e-7), ("psd", -m["psd"], 1e-10)]
    if zero:
        checks.extend((("kms", m["kms"], 1e-10), ("maximum_current", flow["maximum_current"], .05)))
    checks.extend((k, m[k], 1e-8) for k in ("wn", "wp", "width", "jump"))
    checks.extend((k, abs(flow["balance"][k]), .05) for k in AMPS)
    checks.extend((k, abs(flow["balance"][k]), 5e-5) for k in POWER)
    failed = [] if transfer["passed"] else ["transfer"]
    return failed+[k for k, value, limit in checks if value > limit]


def _profile(a):
    """Модуль берётся до свёртки по ячейкам и кольцам. Номера начинаются с единицы."""
    i, k = np.unravel_index(abs(a).argmax(), a.shape)
    return dict(signed_N0=float(a.sum()), L1_N0=float(abs(a).sum()),
                peak=dict(cell=int(i)+1, ring=int(k)+1, signed_N0=float(a[i, k])),
                cells_N0=a.sum(1).tolist(), rings_N0=a.sum(0).tolist())


def _sample(terms, flow, used, fresh, result, faces, voltage):
    th, corr, direct, fa = terms
    current, real = (np.asarray(flow[k]) for k in ("current", "direct"))
    mean, plain = (_current_profile({"current_A_cm2": j}, faces)["mean_current_A_cm2"]
                   for j in (current, real))
    return dict(charge=dict(I=direct, H=th+corr, H_minus_I=th+corr-direct,
                            T_minus_FA=th-fa, D_plus_FA_minus_I=corr+fa-direct),
                vectors=dict(current_A_cm2=current, direct_current_A_cm2=real, flux_W_cm2=flow["flux"],
                             source_A_cm2=flow["source"], used_U_E0=used, fresh_U_E0=fresh, delta_U_E0=fresh-used),
                scalars=dict(direct_residual_N0=float(direct.sum()-1.), mean_current_A_cm2=mean,
                             direct_mean_current_A_cm2=plain,
                             field_minus_mean_JV_W_cm2=result["currents"]["balance"]["field"]-mean*voltage),
                metrics=result["metrics"], balance=result["currents"]["balance"])


def _report(sample):
    out = {k: v.tolist() for k, v in sample["vectors"].items()}
    charge = {k: _profile(v) for k, v in sample["charge"].items()}
    for key in ("T_minus_FA", "D_plus_FA_minus_I"):
        charge[key]["by_cell_ring_N0"] = sample["charge"][key].tolist()
    return dict(out, **sample["scalars"], metrics=sample["metrics"], balance=sample["balance"],
                charge=charge)


def _comparison(effect, gaps):
    """Сумма модулей расхождений двух мер не оценивает ошибку относительно прибора."""
    size, total = float(abs(effect)), math.fsum(gaps)
    return dict(magnitude=size, sum_of_gaps=total, exceeds_gaps=size > total)


def _effects(samples):
    effects = {}
    for name, parts in _EFFECTS.items():
        if name == "field" and "A0" not in samples:
            effects[name] = None
            continue
        terms = [(-1 if p.startswith("-") else 1, samples[p.lstrip("+-")]) for p in parts]
        changes = {group: {k: sum(sign*x[group][k] for sign, x in terms) for k in keys}
                   for group, keys in samples["A"].items()}
        direct = changes["charge"]["I"]
        differences = [x["charge"]["H_minus_I"] for sign, x in terms]
        currents = [x["scalars"] for sign, x in terms]
        face_gaps = [abs(v["current_A_cm2"]-v["direct_current_A_cm2"])
                     for v in (x["vectors"] for sign, x in terms)]
        comparison = dict(
            number_N0=_comparison(direct.sum(), [abs(d.sum()) for d in differences]),
            profile_N0=_comparison(abs(direct).sum(), [abs(d).sum() for d in differences]),
            current_Linf_A_cm2=_comparison(max(abs(changes["vectors"]["current_A_cm2"])),
                                           [max(d) for d in face_gaps]),
            mean_current_A_cm2=_comparison(changes["scalars"]["mean_current_A_cm2"],
                                           [abs(x["mean_current_A_cm2"]-x["direct_mean_current_A_cm2"])
                                            for x in currents]))
        effects[name] = dict(_report(changes), formula="".join(parts), comparison=comparison,
                             unresolved=[k for k, check in comparison.items() if not check["exceeds_gaps"]])
    return effects


def _first_failure(stages, route):
    for role in route:
        if stages[role]["failures"]:
            return dict(stage=role, criterion=stages[role]["failures"][0])
    return None


def _read(card, source, paths, restart):
    roots = (source, restart, *paths.values())
    _require(all(root.is_dir() and not root.is_symlink() for root in roots)
             and len({root.resolve() for root in roots}) == len(roots), "BDD probe distinct directories")
    src, digest = _document(source, "summary.toml")
    rows, hashes = {}, {}
    for role, root in paths.items():
        rows[role], hashes[role] = _document(root, "summary.toml")
        _header(rows[role], src, digest, plan=False)
    markers = _links(rows, hashes)
    p = src["passport"]
    states, samples, stages = {}, {}, {}

    def observe(terms, flow, used, fresh):
        # Оставляем только малые профили. Для смешанных входов нужны ещё
        # проверенные отображения файлов свежих n,p,U двух родителей.
        if role in ("Z", "A"):
            states[role] = fresh
        observed.update(terms=terms, flow=flow, used=np.array(used["U"]), fresh=np.array(fresh["U"]))

    for role, t in rows.items():
        observed = {}
        if role == "Z":
            checked = _verify(card, source, paths[role], restart, observer=observe)
            _require(checked["summary_sha256"] == hashes[role] and checked["source_sha256"] == digest,
                     "BDD probe zero changed")
            result = checked["result"]
            measure = _measure(src["configuration"], p)
            files = {k: _array(source, k, src["mode_files"][k], src["mode_endian"])
                     for k in ("bdd_frame", "bdd_diagonal", "bdd_links")}
        else:
            pair, potential = _INPUTS[role]
            earlier = dict(states[pair], U=states[potential]["U"], mu=rows["Z"]["fresh_mu"])
            used, fresh, data = _arrays(paths[role], t, field_probe=markers.get(role))
            result = causal_direct(src, t, measure, files, earlier, used, fresh, data, observer=observe)
        voltage = t["causal"].get("voltage", 0.)*p["E0_eV"]
        sample = _sample(**observed, result=result, faces=p["faces_nm"], voltage=voltage)
        samples[role] = sample
        zero = role in ("Z", "A0")
        failures = _failures(result["metrics"], result["currents"], t["transfer"], zero=zero)
        reported = _failures(t["metrics"], t["currents"], t["transfer"], zero=zero)
        stages[role] = dict(_report(sample), failures=failures, reported_failures=reported,
                            transfer_passed=t["transfer"]["passed"], current_check=result["currents"],
                            measure_errors=result["measure_errors"], injection=result["injection"],
                            potential_error_E0=result["potential_error_E0"], inverse=result["inverse"])
    _require(hashlib.sha256(card.read_bytes()).hexdigest() == src["input_sha256"]
             and _document(source, "summary.toml")[1] == digest
             and _document(restart, "summary.toml")[1] == rows["Z"]["previous_sha256"]
             and all(_document(root, "summary.toml")[1] == hashes[k] for k, root in paths.items()),
             "BDD probe sources changed")
    op = rows["A"]["causal"]
    first = _first_failure(stages, ("Z", "A", "C"))
    field = _first_failure(stages, ("A", "C"))
    agrees = all(s["failures"] == s["reported_failures"] for s in stages.values())
    return dict(kind="bdd_field_probe", diagnostic_only=True, physical_validation="pending",
                source_sha256=digest, previous_sha256=rows["Z"]["previous_sha256"], summaries=hashes,
                input_sha256=src["input_sha256"], versions=rows["Z"]["versions"], controls=op,
                rule=rows["A"]["rule"], nodes=rows["A"]["nodes"], radial=rows["A"].get("radial"),
                drive_shift=op["drive_shift"], drive_boundary=_boundary(op), bias_mV=op["voltage"]*p["E0_eV"]*1e3,
                E0_eV=p["E0_eV"], sheet_cm2=p["sheet_cm2"], faces_nm=p["faces_nm"],
                inputs={k: dict(pair=a, potential=b) for k, (a, b) in _INPUTS.items() if k in rows},
                replayed=True, field_steps=2, independent_steps=len(stages), stages=stages, effects=_effects(samples),
                first_failure=first, first_field_failure=field, failure_agrees=agrees,
                diagnosis=dict(sequence=["Z", "A", "C"], status="failure" if first else "pending",
                               same_input_zero="A0" if "A0" in rows else None),
                unverified=["free_field_tail", "external_spectral_mass", "off_grid_sources", "grid_refinement",
                            "independent_transfer_experiment"])


def verify_field_probe(card: Path, source: Path, zero: Path, first: Path, repeat: Path, pair: Path,
                       second: Path, potential: Path, *, restart: Path, baseline: Path | None = None) -> dict:
    """Сверить Z, A, R, B, C, D и при наличии нулевой шаг A0 на том же входе, что A."""
    paths = dict(Z=zero)
    if baseline is not None:
        paths["A0"] = baseline
    paths.update(A=first, R=repeat, B=pair, C=second, D=potential)
    try:
        return _read(card, source, paths, restart)
    except (KeyError, IndexError, TypeError, AttributeError, ArithmeticError, np.linalg.LinAlgError) as exc:
        raise ValueError(f"invalid BDD field probe {exc}") from exc
