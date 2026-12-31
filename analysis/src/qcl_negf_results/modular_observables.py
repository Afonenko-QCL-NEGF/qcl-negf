"""Независимые прямые измерения по матрицам одного периода в физических координатах."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _current_profile, _require, _same
from .equilibrium_bdd_causal_direct import _defect
from .equilibrium_bdd_chain import _collision, _fermi, _moments
from .equilibrium_bdd_history import AMPS, POWER
from .equilibrium_bdd_replay import _CURRENT, _MATRIX, _NUMBER, _POWER, _gap
from .equilibrium_matsubara import _poisson

_REQUIRED = {"I", "wn", "wp", "width", "rP", "mean", "dU", *AMPS, "field", "used", "fresh",
             "field_plus_used", "field_plus_fresh"}
_OPTIONAL = {"energy_continuity", "seam_power", "jump", "psd", "psd_relative", "kms", "current_mean", "window"}


def metric_header(saved):
    """Проверить и родителя, на котором повторный пересчёт не требуется."""
    _require(isinstance(saved, dict) and _REQUIRED <= saved.keys(), "modular metrics")
    for key in _REQUIRED | (_OPTIONAL & saved.keys()):
        _require(type(saved[key]) in (int, float) and math.isfinite(saved[key]), "modular metric "+key)


def _minimum(x, key):
    """Минимум и относительный минимум. До выбора треугольника проверяются обе половины."""
    axes = (1, 2)
    skew = np.linalg.norm(x-x.conj().swapaxes(*axes), axis=axes)
    _require(np.all(skew <= _MATRIX*np.maximum(1., np.linalg.norm(x, axis=axes))),
             "modular Hermitian "+key)
    values = np.linalg.eigvalsh(x, UPLO="U")
    scale = np.maximum(abs(values).max(1), np.finfo(float).tiny)
    return float(values.min()), float((values[:, 0]/scale).min())


def _change(norms, used, fresh, weight):
    for i, key in enumerate(("n", "p", "width")):
        x, y = ((v["n"]+v["p"] if key == "width" else v[key]) for v in (used, fresh))
        norms[i] += weight*np.array([np.vdot(a, a).real for a in (x-y, x, y)])


def projector(t):
    """Локальный блок полного проектора является положительным сжатием."""
    nz = t["axes"]["nz"]
    coord = t["model"]["representation"] == "bdd_coordinates"
    _require(("projector_re" in t) == ("projector_im" in t), "modular projector pair")
    if "projector_re" not in t:
        return np.eye(nz) if coord else None
    parts = [t[k] for k in ("projector_re", "projector_im")]
    _require(all(type(a) is list and len(a) == nz*nz and all(type(x) is float and math.isfinite(x) for x in a)
                 for a in parts), "modular projector shape or type")
    matrix = (np.asarray(parts[0])+1j*np.asarray(parts[1])).reshape((nz, nz), order="F")
    _require(np.linalg.norm(matrix-matrix.conj().T) <= _MATRIX, "modular projector Hermitian")
    spectrum = np.linalg.eigvalsh(matrix)
    _require(spectrum[0] >= -_MATRIX and spectrum[-1] <= 1.+_MATRIX and spectrum.sum() > _MATRIX,
             "modular projector spectrum")
    if coord:
        _gap(matrix.real, np.eye(nz), "modular coordinate projector", _MATRIX)
        _gap(matrix.imag, np.zeros_like(matrix.real), "modular coordinate projector", _MATRIX)
    return matrix


def _integrals(t, files, reference):
    a = t["axes"]
    nz, ne, nk = a["nz"], a["ne"], a["nk"]
    links, en = np.asarray(a["links"]), np.asarray(a["en"])
    profile, current, collision = np.zeros(nz), np.zeros((ne, nz+1)), np.zeros((ne, 2))
    norms = np.zeros((3, 3))
    jump, kms, psd, relative = 0., 0., math.inf, math.inf
    norm = np.linalg.norm(reference) if reference is not None else None
    window = []
    zero = t["shift"] == 0
    if zero:
        x = (en-t["mu"])/a["kT"]
        f, fb = _fermi(x), _fermi(-x)

    # Читаем одно кольцо частями. Внутри части оси (энергия, ячейка, ячейка).
    block = max(1, 2**18//nz**2)
    for k in range(nk):
        wk = a["wk"][k]
        weight = a["spin"]*wk*a["step"]/(2*np.pi)
        amps = weight*a["current_scale"]
        if reference is not None:
            mass = np.zeros((nz, nz), complex)
        for start in range(0, ne, block):
            sl = slice(start, min(start+block, ne))

            def read(name):
                return files[name][:, :, sl, k].transpose(2, 0, 1)

            used = {key: read("used_"+key) for key in ("n", "p")}
            fresh = {key: read("fresh_"+key) for key in ("n", "p")}
            g, l, p = (read(key) for key in ("G", "L", "P"))
            for key, matrix in (("L", l), ("P", p), ("used_n", used["n"]), ("used_p", used["p"]),
                                ("fresh_n", fresh["n"]), ("fresh_p", fresh["p"])):
                low, ratio = _minimum(matrix, key)
                psd, relative = min(psd, low), min(relative, ratio)
            spectral = 1j*(g-g.conj().swapaxes(1, 2))
            if reference is not None:
                mass += (a["step"]/(2*np.pi))*spectral.sum(0)
            if zero:
                kin, defect = _defect(l, p, f[sl], fb[sl], spectral)
                kms = max(kms, kin, *(_defect(v["n"], v["p"], f[sl], fb[sl])[0] for v in (used, fresh)))
            else:
                den = np.maximum(1., np.linalg.norm(spectral, axis=(1, 2)))
                defect = float(max(np.linalg.norm(l+p-spectral, axis=(1, 2))/den))
            jump = max(jump, defect)
            _change(norms, used, fresh, wk)

            profile += (weight/a["target_dimless"])*l.diagonal(axis1=1, axis2=2).real.sum(0)
            face = files["face_current"][:, sl, k].T
            # Solver сначала округляет произведение на связи. В субнормальном хвосте порядок существенен.
            internal = 2*(links*l.diagonal(offset=1, axis1=1, axis2=2).imag)
            _same(face[:, 1:-1], internal, "modular internal current")
            current[sl] += amps*face
            collision[sl] += amps*_collision({"L": l, "P": p}, used, fresh)
        if reference is not None:
            window.append(float(np.linalg.norm(mass-reference)/norm))

    residuals = {key: math.sqrt(d/max(x, y, np.finfo(float).tiny))
                 for key, (d, x, y) in zip(("wn", "wp", "width"), norms, strict=True)}
    if zero:
        residuals["kms"] = kms
    if reference is not None:
        residuals["window"] = max(window)
    ev, voltage = a["energy_scale_eV"], t["voltage"]
    flow = _moments(current, current.sum(0), collision, (en-.5*voltage)*ev, t["shift"], voltage*ev)
    metrics = dict(flow["balance"], **residuals, jump=jump, psd=psd, psd_relative=relative, I=float(profile.sum()))
    return profile, flow, metrics, window


def _window(t, values, reference):
    """В координатах проектор единичный. У усечённого базиса его нужно знать отдельно."""
    a = t["axes"]
    _require(("window" in t) == ("window" in t["metrics"]), "modular window presence")
    if "window" in t:
        saved = t["window"]
        _require(isinstance(saved["by_ring"], list) and len(saved["by_ring"]) == a["nk"]
                 and all(type(x) in (float, int) and math.isfinite(x) and x >= 0
                         for x in (*saved["by_ring"], saved["variation"], saved["trace"])),
                 "modular window values")
        _gap(t["metrics"]["window"], max(saved["by_ring"]), "modular window maximum", _MATRIX)
    if not values:
        return dict(independent=False, reason="wannier_projector_unavailable")
    result = dict(by_ring=values, trace=float(np.trace(reference).real))
    if t["model"]["representation"] == "bdd_coordinates":
        result["variation"] = 0.
    if "window" in t:
        for key, value in result.items():
            _gap(t["window"][key], value, "modular window "+key, _MATRIX)
    return dict(result, independent=True, variation_checked="variation" in result)


def _check(saved, metrics, bound):
    errors = {}
    for key, value in metrics.items():
        if key in _OPTIONAL and key not in saved:
            continue
        if key in AMPS or key in ("current_mean", "maximum_current"):
            limit = _CURRENT
        elif key in POWER or key in ("field", "used", "fresh"):
            limit = _POWER
        else:
            limit = (_NUMBER if key == "I" else _MATRIX)+(bound if key == "rP" else 0.)
        errors[key] = _gap(saved[key], value, "modular "+key, limit)
    return errors


def step_checks(m, shift, *, from_saved_matrices=False):
    """Действующие критерии свободного шага в порядке исходных проверок."""
    checks = [("direct_number", abs(m["I"]-1.), 1e-10), ("poisson", m["rP"], 1e-9),
              ("mean", abs(m["mean"]), 1e-10), ("dU", m["dU"], 1e-7)]
    checks.extend((key, m[key], 1e-8) for key in ("wn", "wp", "width"))
    if not from_saved_matrices:
        checks.append(("dyson", m["dyson"], 1e-8))
    checks.extend((("psd", -m["psd_relative"], 1e-10), ("jump", m["jump"], 1e-10)))
    if not shift:
        checks.append(("kms", m["kms"], 1e-10))
        if "maximum_current" in m:  # Прежние журналы не запрашивали этот критерий.
            checks.append(("maximum_current", m["maximum_current"], .05))
    checks.extend((key, abs(m[key]), .05)
                  for key in ("spread", "seam_L1", "continuity_L1", "collision_used", "collision_fresh"))
    if not from_saved_matrices:
        checks.append(("continuity_max", abs(m["continuity_max"]), .05))
    checks.extend((key, abs(m[key]), 5e-5)
                  for key in ("field_plus_used", "field_plus_fresh", "energy_continuity", "seam_power"))
    if not from_saved_matrices or "window" in m:
        checks.append(("window", m["window"], 1e-3))
    return checks


def _failures(m, maximum):
    zero = "kms" in m
    if zero:
        m = dict(m, maximum_current=maximum)
    checks = step_checks(m, 0 if zero else 1, from_saved_matrices=True)
    return [k for k, value, limit in checks if value > limit]


def replay(t, files, *, final=True):
    """Проверить лист, немешаный шаг Пуассона, токи, столкновения и мощность."""
    reference = projector(t)
    profile, flow, metrics, window = _integrals(t, files, reference)
    errors = dict(profile_L1_N0=_gap(files["profile"], profile, "modular profile", _NUMBER, summed=True),
                  current_A_cm2=_gap(files["current"], flow["current"], "modular current", _CURRENT))
    delta, gauss = _poisson(t["passport"], files["used_U"], profile)
    errors["fresh_U_E0"] = _gap(files["fresh_U"], files["used_U"]+delta, "modular fresh U", _MATRIX)
    a = t["axes"]
    currents = _current_profile({"current_A_cm2": flow["current"]}, a["faces_nm"])
    mean = currents["mean_current_A_cm2"]
    metrics.update(rP=gauss["r_P"], mean=gauss["mean"], dU=gauss["delta_U"], current_mean=mean)
    if not t["shift"] and "maximum_current" in t["metrics"]:
        metrics["maximum_current"] = currents["max_abs_current_A_cm2"]
    errors["metrics"] = _check(t["metrics"], metrics, gauss["r_P_roundoff_bound"])
    failures = _failures(metrics, currents["max_abs_current_A_cm2"])
    # Последующие диагностики дополняют список отказов, сохраняя исходный порядок измерений.
    result = dict(metrics=metrics, replay_errors=errors, diagnostic_failures=failures, direct_failures=failures.copy(),
                  unverified_metrics=sorted(t["metrics"].keys()-errors["metrics"].keys()))
    unverified = ["retarded_resolvent", "fresh_injections", "outer_face_matrix_elements",
                  "external_spectral_mass", "free_tail", "grid_refinement"]
    if t["model"]["representation"] != "bdd_coordinates":
        unverified.extend(("wannier_projector_construction", "window_variation"))
    if not final:
        # История содержит максимум по кольцам, только у последнего шага есть весь вектор.
        # Для независимого сравнения мощностей радиальных опор нужны
        # именно пересчитанные величины данного шага.
        return result
    return dict(result, gauss=gauss, window=_window(t, window, reference),
                profile_N0=profile.tolist(), sheet_cm2=t["passport"]["sheet_cm2"], faces_nm=a["faces_nm"],
                current_A_cm2=flow["current"], mean_current_A_cm2=mean, current_profile=currents,
                field_minus_mean_JV_W_cm2=metrics["field"]-mean*t["voltage"]*a["energy_scale_eV"],
                energy_flux_W_cm2=flow["flux"], collision_by_energy_A_cm2=dict(
                    used=flow["collision"][0], fresh=flow["collision"][1]),
                unverified=unverified)
