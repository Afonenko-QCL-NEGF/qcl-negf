"""Чтение полевых интегралов. Замыкание спектра относится лишь к отдельной опорной цепи."""
import math

import numpy as np

from .commits import safe_path
from .equilibrium import _require
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_measurement import _array
from .equilibrium_bdd_replay import _MATRIX
from .modular_field_mass_near import EXTREMA, NEAR, check_near_records, near_layout
from .modular_field_mass_plan import field_plan, validate_field_input
from .modular_green import _geometry
from .modular_mass import _check
from .modular_observables import projector

_MASSES = ("node", "inner", "reference_inner", "reference_left", "reference_right")
_PROJECTORS = ("projector", "reference_projector")
_SHARED = ("dyson", "mismatch", "sigma_error", "piece_error", "node_inner", "window", "minimum_psd")
_FIXED = ("radius", "dyson", "window", "closure", "inner_difference", "minimum_psd")


def _compare(saved, measured, label):
    _require(isinstance(saved, dict) and saved.keys() == measured.keys(), "modular field mass "+label)
    for key, value in measured.items():
        name = label+" "+key
        if isinstance(value, dict):
            _compare(saved[key], value, name)
        elif type(value) is float:
            _check(saved[key], value, name)
        else:
            _require(identical(saved[key], value), "modular field mass "+name)


def _spectrum(a, key):
    scale = np.linalg.norm(a)
    _require(math.isfinite(scale) and np.linalg.norm(a-a.conj().T) <= 1.e-12*max(1., scale),
             "modular field mass Hermitian "+key)
    return np.linalg.eigvalsh(a, UPLO="U")


def _read(root, name, t, primary):
    folder = safe_path(root, "mass/"+name)
    saved = t["mass"][name]
    _require(isinstance(saved, dict) and saved.keys() == {"by_ring", "bands", "metrics", "fileset"},
             "modular field mass level "+name)
    records = saved["fileset"]
    nz, nk = t["axes"]["nz"], t["axes"]["nk"]
    extra = NEAR if "mass_near" in t["request"] else ()
    _require(isinstance(records, dict) and records.keys() == {*_MASSES, *_PROJECTORS, *extra}
             and folder.is_dir() and {p.name for p in folder.iterdir()} == {k+".bin" for k in records}
             and type(saved["by_ring"]) is list and len(saved["by_ring"]) == nk,
             "modular field mass files or rings "+name)
    check_near_records(t, saved)
    arrays = {}
    for key, meta in records.items():
        dims = [nz, nz] if key in _PROJECTORS else [nz, nz, nk]
        _require(isinstance(meta, dict) and meta.keys() == {"sha256", "shape", "element"}
                 and (folder/(key+".bin")).is_file() and identical(meta["shape"], dims)
                 and meta["element"] == "ComplexF64", "modular field mass shape or type "+key)
        arrays[key] = _array(folder, key, meta, "little")
    for key in _PROJECTORS:
        eigenvalues = _spectrum(arrays[key], key)
        _require(eigenvalues[0] >= -_MATRIX and eigenvalues[-1] <= 1+_MATRIX and eigenvalues.sum() > _MATRIX,
                 "modular field mass projector spectrum "+key)
    scale = np.linalg.norm(primary)
    error = float(np.linalg.norm(arrays["projector"]-primary)/scale)
    _require(error <= _MATRIX, "modular field mass projector")
    if t["plan"]["modes"] == 0 or t["plan"]["lengths"][0] == 1:
        _require(np.linalg.norm(arrays["reference_projector"]-primary) <= _MATRIX*scale,
                 "modular field mass fixed projector")
    return arrays, {"projector_error": error, "node_error": 0., "by_ring": []}


def _hamiltonian_norm(diagonal, links, ends, h, voltage):
    """На внутренних периодах сумма модулей строки выпукла по m. Крайние периоды имеют стенки."""
    hop, left, right = ends
    bonds = abs(np.r_[hop, links, hop])
    bound = 0.
    for m in {-h, 1-h, h-1, h}:
        d = diagonal-m*voltage
        adjacent = bonds[1:]+bonds[:-1]
        if m == -h:
            d[0] += left
            adjacent[0] = abs(links[0])
        if m == h:
            d[-1] += right
            adjacent[-1] = abs(links[-1])
        bound = max(bound, float(np.max(abs(d)+adjacent)))
    return bound


def _check_source(x):
    # Для причинной ширины Solver проверяет обе инжекции по отдельности.
    block = np.moveaxis(x, 2, 0)
    defect = np.max(abs(block-block.conj().swapaxes(1, 2)), axis=(1, 2))
    _require(np.all(defect <= _MATRIX*np.max(abs(block), axis=(1, 2))), "modular field mass source Hermitian")
    spectrum = np.linalg.eigvalsh(block, UPLO="U")
    scale = np.maximum(np.max(abs(spectrum), axis=1), np.finfo(float).tiny)
    _require(np.all(spectrum[:, 0] >= -_MATRIX*scale), "modular field mass source PSD")


def _nodes(t, files, lo, hi):
    """Вычислить по исходному шагу внутреннюю сумму центров и радиус фиксированной цепи."""
    a, voltage = t["axes"], t["voltage"]
    nz, ne, step = a["nz"], a["ne"], a["step"]
    diagonal, links, ends = _geometry(t, files)
    h = t["operator"]["periods"]//2
    extent = max(abs(lo), abs(hi))+h*abs(voltage)
    block = max(1, 2**16//(nz*nz))
    for k in range(a["nk"]):
        energy = _hamiltonian_norm(diagonal[:, k], links, ends, h, voltage)
        node = np.zeros((nz, nz), complex)
        weight = np.zeros_like(node)
        for start in range(0, ne, block):
            part = np.s_[:, :, start:min(ne, start+block), k]
            g, n, p = (files[name][part] for name in ("G", "used_n", "used_p"))
            _check_source(n)
            _check_source(p)
            node += (1j*step/(2*np.pi)*(g-g.conj().swapaxes(0, 1))).sum(axis=2)
            w = n+p
            weight += (.5*(w+w.conj().swapaxes(0, 1))).sum(axis=2)
        radius = max(energy, extent)+math.sqrt(np.linalg.norm(weight, np.inf)*step/(2*np.pi))
        _require(np.isfinite(node).all() and math.isfinite(radius), "modular field mass centre or radius")
        yield k, node, float(radius)


def _reported(saved, key):
    # В файле сохранены только максимумы ошибок отдельных обращений.
    value = saved[key]
    _require(type(value) is float and 0 <= value < math.inf, "modular field mass "+key)
    return value


def _row(saved, k, matrices, centre, radius):
    primary, fixed = (matrices[key] for key in _PROJECTORS)
    n, inner, ref, left, right = (matrices[key][:, :, k] for key in _MASSES)
    scale, fixed_scale = np.linalg.norm(primary), np.linalg.norm(fixed)

    def norm(a, divisor=scale):
        return float(np.linalg.norm(a)/divisor)

    error = norm(n-centre)
    _require(error <= _MATRIX, "modular field mass node from G")
    low = [float(_spectrum(matrices[key][:, :, k], key)[0]) for key in _MASSES]
    inner_error = norm(n-inner)
    piece = _reported(saved, "piece_error")
    _require(piece+1.e-12*max(1., inner_error) >= inner_error, "modular field mass piece_error")
    # Хвосты обоих направлений замыкаются только со своим внутренним интегралом и своим Π.
    reference = {"enabled": True, "radius": radius, "dyson": _reported(saved["reference"], "dyson"),
                 "window": norm(ref-fixed, fixed_scale), "closure": norm(ref+left+right-fixed, fixed_scale),
                 "inner_difference": norm(inner-ref), "minimum_psd": min(low[2:]),
                 "inner_trace": float(ref.trace().real), "left_trace": float(left.trace().real),
                 "right_trace": float(right.trace().real)}
    row = {"k": k+1, "dyson": _reported(saved, "dyson"), "mismatch": _reported(saved, "mismatch"),
           "sigma_error": _reported(saved, "sigma_error"), "piece_error": piece, "node_inner": inner_error,
           "window": norm(n-primary), "minimum_psd": min(low[:2]), "node_trace": float(n.trace().real),
           "inner_trace": float(inner.trace().real), "reference": reference}
    if "near" in saved:
        # У внешних полос та же цепь и тот же проектор, что у inner.
        lband, rband = (matrices[key][:, :, k] for key in NEAR)
        minimum = min(float(_spectrum(matrices[key][:, :, k], key)[0]) for key in NEAR)
        row["near"] = dict(left_trace=float(lband.trace().real), right_trace=float(rband.trace().real),
                           left_norm=norm(lband), right_norm=norm(rband), minimum_psd=minimum,
                           extended_window=norm(inner+lband+rband-primary))
    _compare(saved, row, "ring")
    return row, error


def _extrema(rows, fields):
    worst, result = {}, {}
    for key in fields:
        extreme = min if key == "minimum_psd" else max
        index = extreme(range(len(rows)), key=lambda i: rows[i][key])
        result[key] = rows[index][key]
        worst[key] = index+1
    return result, worst


def _summary(t, name, arrays, report, order, lo, hi):
    saved = t["mass"][name]
    metrics = saved["metrics"]
    primary, fixed = (arrays[key] for key in _PROJECTORS)
    rows = report["by_ring"]
    actual, worst = _extrema(rows, _SHARED)
    ref, worst_ref = _extrema([r["reference"] for r in rows], _FIXED)
    bound = metrics["reference"]["bound"]
    _check(bound, 2*ref["radius"], "field external bound")
    _require(bound > ref["radius"] and identical(bound, 2*metrics["reference"]["radius"])
             and identical(bound, t["mass"]["low"]["metrics"]["reference"]["bound"]),
             "modular field mass common bound")
    bands, plan, ref_plan = field_plan(t, order, bound)
    _require(identical(saved["bands"], bands), "modular field mass bands")
    ref.update(ref_plan, enabled=True, bound=bound, projector_trace=float(fixed.trace().real),
               projector_gap=float(np.linalg.norm(fixed-primary)/np.linalg.norm(primary)))
    variation = _reported(metrics, "variation")
    if t["plan"]["modes"] == 0:
        _check(variation, 0., "field coordinate variation")
    _check(t["window"]["variation"], variation, "field projector variation")
    actual.update(plan, lo=lo, hi=hi, projector_trace=float(primary.trace().real), variation=variation, reference=ref)
    if "near" in metrics:
        strips, worst["near"] = _extrema([r["near"] for r in rows], EXTREMA)
        actual["near"] = dict(**near_layout(t, metrics, bands), **strips)
    _compare(metrics, actual, "summary")
    _check(t["metrics"]["window"], actual["window"], "field window aggregate")
    _check(t["window"]["trace"], actual["projector_trace"], "field projector trace")
    worst["reference"] = worst_ref
    report.update(metrics=actual, bands=bands, worst_ring=worst)


def _difference(k, low, high, coarse, fine):
    a, b = coarse["by_ring"][k], fine["by_ring"][k]
    _check(a["mismatch"], b["mismatch"], "field mismatch between orders")
    delta = {}
    for key in _MASSES+(NEAR if "near" in a else ()):
        divisor = high["reference_projector" if key.startswith("reference_") else "projector"]
        delta[key] = float(np.linalg.norm(low[key][:, :, k]-high[key][:, :, k])/np.linalg.norm(divisor))
    _require(delta["node"] <= _MATRIX, "modular field mass node between orders")
    change = sum(delta[key] for key in ("reference_inner", "reference_left", "reference_right"))
    near = {}
    if "near" in a:
        # Сначала берём нормы отдельных разностей. Приращения левой и
        # правой полос могут компенсироваться в суммарной матрице.
        shift = delta["inner"]+delta["near_left"]+delta["near_right"]
        near = dict(near_minimum_psd=min(a["near"]["minimum_psd"], b["near"]["minimum_psd"]),
                    extended_window_plus_change=b["near"]["extended_window"]+shift)
    return dict(k=k+1, **delta, **near, quadrature=max(delta.values()),
                minimum_psd=min(a["minimum_psd"], b["minimum_psd"]),
                reference_minimum_psd=min(a["reference"]["minimum_psd"], b["reference"]["minimum_psd"]),
                node_inner_plus_change=b["node_inner"]+delta["inner"],
                reference_closure_plus_change=b["reference"]["closure"]+change)


def _result(t, coarse, fine, differences):
    rows = [coarse["metrics"], fine["metrics"]]
    extreme, worst = _extrema(differences, ("node_inner_plus_change", "reference_closure_plus_change", "quadrature"))
    minimum = min(d["minimum_psd"] for d in differences)
    ref_min = min(d["reference_minimum_psd"] for d in differences)
    failures = [name for name, failed in (
        ("field_mass_mismatch", max(m["mismatch"] for m in rows) > 1.e-10),
        ("field_mass_sigma", max(m["sigma_error"] for m in rows) > 1.e-10),
        ("field_mass_dyson", max(m["dyson"] for m in rows) > 1.e-8),
        ("field_mass_reference_dyson", max(m["reference"]["dyson"] for m in rows) > 1.e-8),
        ("field_mass_psd", minimum < -1.e-10), ("field_mass_reference_psd", ref_min < -1.e-10),
        ("field_mass_node_inner", extreme["node_inner_plus_change"] > 1.e-3),
        ("field_mass_reference_closure", extreme["reference_closure_plus_change"] > 1.e-3)) if failed]
    missing = ["shared_inner_integration", "reference_contour_integration", "field_mass_dyson",
               "field_mass_samples", "field_mass_piece_error"]
    count = len(_MASSES)+len(_PROJECTORS)
    if "near" in rows[0]:
        _check(rows[0]["near"]["variation"], rows[1]["near"]["variation"], "field near variation between orders")
        extra, indices = _extrema(differences, (*NEAR, "extended_window_plus_change"))
        extreme.update(extra, near_minimum_psd=min(r["near_minimum_psd"] for r in differences))
        worst.update(indices, near_minimum_psd=min(differences, key=lambda r: r["near_minimum_psd"])["k"])
        if extreme["near_minimum_psd"] < -1.e-10:
            failures.append("field_mass_near_psd")
        missing.append("shared_near_integration")
        if t["plan"]["modes"]:
            missing.append("near_projector_variation")
        count += len(NEAR)
    if t["plan"]["modes"]:
        missing.extend(("reference_projector_construction", "shared_projector_variation"))
    return dict(status="checked", scope="saved_matrices_and_centres", domain="shared_inner",
                full_sum_rule=False, index_base=1, checked_arrays=2*count,
                inner_contour_recomputed=False, external_rays_recomputed=False,
                low=coarse, high=fine, by_ring=differences, worst_ring=worst,
                minimum_psd=minimum, reference_minimum_psd=ref_min, **extreme,
                diagnostic_failures=failures, unverified=missing)


def verify_field_mass(root, t, files):
    """Проверить все матрицы двух порядков и сопоставить их с центрами из Gᴿ и границей из H, Γ."""
    order, lo, hi = validate_field_input(t, files)
    folder = safe_path(root, "mass")
    _require(isinstance(t["mass"], dict) and folder.is_dir()
             and t["mass"].keys() == {p.name for p in folder.iterdir()} == {"low", "high"},
             "modular field mass levels")
    primary = projector(t)
    _require(primary is not None, "modular field mass projector missing")
    low, coarse = _read(root, "low", t, primary)
    high, fine = _read(root, "high", t, primary)
    for key in _PROJECTORS:
        _require(np.linalg.norm(high[key]-low[key]) <= _MATRIX*np.linalg.norm(high[key]),
                 "modular field mass projector between orders")
    differences = []
    for k, node, radius in _nodes(t, files, lo, hi):
        for name, arrays, report in (("low", low, coarse), ("high", high, fine)):
            row, error = _row(t["mass"][name]["by_ring"][k], k, arrays, node, radius)
            _check(t["window"]["by_ring"][k], row["window"], "field window ring")
            report["by_ring"].append(row)
            report["node_error"] = max(report["node_error"], error)
        differences.append(_difference(k, low, high, coarse, fine))
    _summary(t, "low", low, coarse, order, lo, hi)
    _summary(t, "high", high, fine, 2*order, lo, hi)
    return _result(t, coarse, fine, differences)
