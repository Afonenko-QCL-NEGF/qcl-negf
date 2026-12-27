"""Независимый повтор измерения теплового заряда на фиксированном входе БДД.

Исходный шаг проверяется со своим рестартом. Прямая инжекция остаётся
самостоятельным наблюдением даже при выполнении KMS. Обе квадратуры
интегрируют только заданную полосу, без довеска внешней массы.
"""
from __future__ import annotations

import hashlib
import math
from pathlib import Path

import numpy as np

from .equilibrium import _EPS, _measure, _require, _same
from .equilibrium_bdd_area import _basis, _derivatives, _kernel, _line, area_nodes
from .equilibrium_bdd_causal import _arrays, verify_causal_step
from .equilibrium_bdd_chain import _adj, _central, _fermi, _geometry, _occupied
from .equilibrium_bdd_charge import _document
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_contour_charge import _radial
from .equilibrium_bdd_measurement import _array
from .equilibrium_bdd_replay import _MATRIX, _NUMBER, _gap
from .equilibrium_bdd_series import _Evidence
from .equilibrium_contour import _grid
from .equilibrium_matsubara import _poisson, _relative

_SCHEMA = "qcl-negf-bdd-thermal-observable-v1"
_MEASURES = ("direct", "node", "coarse", "fine")
_SPECTRA = _MEASURES[1:]


def _rule(q, kind, order, panels):
    """Фазы относительно центра ячейки. Швы сплайна проходят через прежние узлы."""
    _require(type(order) is int and type(panels) is int and panels > 0, "BDD observable panels")
    if kind == "midpoint":
        _require(order == 1 and panels == q, "BDD observable midpoint")
    else:
        _require(kind in ("uniform", "split") and 2 <= order <= 128 and order % 2 == 0,
                 "BDD observable Gauss order")
    if kind == "split":
        _require(panels % (q+1) == 0, "BDD observable spline panels")
        knots = np.r_[0., (np.arange(q)+.5)/q, 1.]
        edges = np.interp(np.arange(panels+1)/(panels//(q+1)), np.arange(q+2), knots)
    else:
        edges = np.arange(panels+1)/panels
    x, w = np.polynomial.legendre.leggauss(order)
    width = np.diff(edges)[:, None]
    phase = (edges[:-1, None]+width*((1.+x)/2.)-.5).ravel()
    weight = (width*(w/2.)).ravel()
    _require(np.all(np.diff(phase) > 0) and -.5 < phase[0] and phase[-1] < .5
             and weight.min() > 0 and abs(weight.sum()-1.) <= 64*_EPS, "BDD observable quadrature")
    return dict(order=order, panels=panels, kind=kind, edges=edges.tolist(),
                nodes=[dict(phase=float(v), weight=float(a)) for v, a in zip(phase, weight, strict=True)])


def _rules(q, coarse, fine):
    result = dict(node=_rule(q, "midpoint", 1, q), coarse=_rule(q, "uniform", *coarse),
                  fine=_rule(q, "split", *fine))
    _require(len(result["fine"]["nodes"]) > len(result["coarse"]["nodes"]),
             "BDD observable refinement")
    return result


def _sample_width(parts, n, q, phase):
    """Γ между узлами в единицах старого шага, с нулевыми центрами за обоими краями."""
    out = np.zeros((n, len(phase), *parts[0].shape[2:]), complex)
    for j, v in enumerate(phase):
        position = (v+.5)*q-.5
        i = math.floor(position)
        x = position-i
        left, right = _basis(np.array([x, 1.-x]))
        ids = np.arange(n)*q+i
        lo, hi = ids >= 0, ids+1 < n*q
        for d, part in enumerate(parts):
            out[lo, j] += left[d]*part[ids[lo], 0]
            out[hi, j] += (-1)**d*right[d]*part[ids[hi]+1, 0]
    return out


def _off_grid(parts, n, q, nodes):
    """Пересчитать главные значения по всем источникам до ограничения окна наблюдения."""
    r = parts[0].shape[-1]
    # В ядре Коши единица длины равна ячейке. Производные заданы на шаге 1/q.
    grouped = tuple(a.reshape(n, q, r, r) * q**i if i else a.reshape(n, q, r, r)
                    for i, a in enumerate(parts))
    old = (np.arange(q)+.5)/q-.5
    batch = max(1, 2**22//(n*r*r))
    for start in range(0, len(nodes), batch):
        block = nodes[start:start+batch]
        phase = np.array([a["phase"] for a in block])
        dispersion = _line(grouped, _kernel(n, old, phase, 0.))
        width = _sample_width(parts, n, q, phase)
        yield block, dispersion.reshape(-1, r, r), width.reshape(-1, r, r)


def _grid_values(rule, nodes):
    cells = rule["first"]+np.arange(rule["length"])+.5
    phase, weights = (np.array([a[key] for a in nodes]) for key in ("phase", "weight"))
    energy = ((cells[:, None]+phase)*rule["step"]).ravel()
    return energy, np.tile(weights, len(cells))*(rule["step"]/(2*np.pi))


def _integrate(rule, nodes, dispersion, width, frame, ends, radius, radial, mu, kt, scale, *, rates=None):
    """Два контакта на каждой энергии, с исходными инжекциями только на прежних узлах."""
    energy, weights = _grid_values(rule, nodes)
    f = _fermi((energy-mu)/kt)
    sigma = dispersion-.5j*width
    nz, rank = frame.shape
    profile, direct = np.zeros(nz), np.zeros(nz)
    matrix = np.zeros((rank, rank), complex)
    error = 0.
    for a, h in radial:
        for sl, g, feeds, _ in _central(energy.astype(complex), h, frame, sigma, ends, radius, 0,
                                        rule["step"], rates=() if rates is None else rates,
                                        dispersion=None if rates is None else dispersion):
            weight = a*weights[sl]
            projected = g @ frame
            y = frame.T @ projected
            matrix += np.einsum("i,ijk->jk", weight, 1j*(y-_adj(y)))
            spectral = -2.*g.diagonal(axis1=1, axis2=2).imag
            profile += (scale*weight*f[sl]) @ spectral
            if rates is not None:
                surface = g[:, :, [0, -1]]
                n, p = (_occupied(projected, surface, rate[sl], feeds[j]).diagonal(
                    axis1=1, axis2=2).real for j, rate in enumerate(rates))
                direct += (scale*weight) @ n
                error += float((scale*weight) @ np.sum(abs(n+p-spectral), axis=1))
    return profile, matrix, direct, error


def _frozen(used, k, t, nodes, kt):
    """Проверить обе инжекции и обе линии на исходной оси до интегрирования."""
    rule, op = t["rule"], t["causal"]
    phase = np.array([0.])
    length = rule["length"]*len(nodes)

    def read(name):
        a = used[name][:, :, :, k]
        return a.transpose(2, 3, 0, 1).reshape(length, *a.shape[:2])

    rates = read("n"), read("p")
    width = rates[0]+rates[1]
    parts, factors = _derivatives(width[:, None], phase, op["area_stencil"], op.get("limiter", "dyadic"))
    energy, _ = _grid_values(rule, nodes)
    x = (energy-t["used_mu"])/kt
    norm = np.maximum(1., np.linalg.norm(width, axis=(-2, -1)))
    row = dict(k=k+1, limited=int(np.count_nonzero(factors < 1)), minimum_factor=float(factors.min()))
    for name, rate, f in zip(("n", "p"), rates, (_fermi(x), _fermi(-x)), strict=True):
        residual = np.linalg.norm(rate-f[:, None, None]*width, axis=(-2, -1))/norm
        row["kms_"+name] = float(residual.max())
        _require(row["kms_"+name] <= _MATRIX, "BDD observable KMS "+name)
    dispersion = read("r")
    for key, height in (("r", 0.), ("h", rule["y"]*len(nodes))):
        saved = dispersion if key == "r" else read("h")
        other = _line(parts, _kernel(length, phase, phase, height))[:, 0]
        row["mismatch_"+key] = float(_relative(saved.transpose(1, 2, 0), other.transpose(1, 2, 0)).max())
        _require(row["mismatch_"+key] <= _MATRIX, "BDD observable Cauchy "+key)
    return parts, factors[:, 0], dispersion, rates, row


def _physical_axes(src, t, kt):
    op, rule = t["causal"], t["rule"]
    _require(op["mode"] == "free" and op.get("area_rule") == "midpoint"
             and not {"area_refine", "width_mix", "drive_shift", "voltage"} & op.keys()
             and rule["phase"] == .5 and identical(t["metrics"]["roots"], 0)
             and t.get("transfer", {}).get("correction", False) is False
             and identical(t.get("transfer", {}).get("stride", 0), 0),
             "BDD observable requires uncorrected repeated midpoint at zero")
    first, n, h = rule["first"], rule["length"], rule["step"]
    _require(n >= 2 and h > 0 and 0 < rule["y"]*h < np.pi*min(kt, rule["tau"]),
             "BDD observable energy interval")
    b = src["matsubara"]
    return dict(kind="bdd-thermal-measure-v1", status="measured", source="used", field=0,
                energy_unit="E0", density_unit="sheet", first=first, length=n, step=h, lower=first*h,
                upper=(first+n)*h, y=rule["y"], mu=t["used_mu"], kT=float(kt), stencil=op["area_stencil"],
                limiter=op.get("limiter", "dyadic"), radial_order=t.get("radial", {}).get("order", 0),
                contacts={k: b[k] for k in ("periods", "left", "right", "hop")})


def _statistics(p, u, reference, profiles, matrices, factors):
    """Все разности берутся до суммирования по кольцам и координатам."""
    summary, potentials, bounds, rows = {}, {}, {}, []
    for key in _MEASURES:
        profile = profiles[key].sum(axis=1)
        delta, a = _poisson(p, u, profile)
        bounds[key] = a["r_P_roundoff_bound"]
        summary[key] = dict(number=float(profile.sum()), rP=a["r_P"], mean=a["mean"], dU=a["delta_U"])
        potentials[key] = u+delta
    rank = matrices["fine"].shape[0]
    for k in range(reference.shape[1]):
        direct, node, coarse, fine = (profiles[key][:, k] for key in _MEASURES)
        m = matrices["fine"][:, :, k]
        rows.append(dict(k=k+1, minimum_factor=float(factors[:, k].min()),
                         limited=int(np.count_nonzero(factors[:, k] < 1)),
                         direct_error=float(abs(direct-reference[:, k]).sum()),
                         thermal_error=float(abs(direct-node).sum()),
                         profile_error=float(abs(coarse-fine).sum()),
                         matrix_error=float(np.linalg.norm(m-matrices["coarse"][:, :, k])/math.sqrt(rank)),
                         window=float(np.linalg.norm(m-np.eye(rank))/math.sqrt(rank))))
    for key in ("direct_error", "thermal_error", "profile_error"):
        summary[key] = math.fsum(row[key] for row in rows)
    _require(summary["direct_error"] <= _NUMBER, "BDD observable stored direct profile")
    summary["matrix_error"] = max(row["matrix_error"] for row in rows)
    return dict(summary, rows=rows), potentials, bounds


def replay_observable(src, t, files, used, reference, *, coarse=(6, 8), fine=None):
    """Повтор по первичным данным. Проверяющий каталог отдельно проверяет их происхождение."""
    cfg, p = src["configuration"], src["passport"]
    measure = _measure(cfg, p)
    kt = _grid(src, measure)[-1]
    metadata = _physical_axes(src, t, kt)
    rule, q = t["rule"], len(area_nodes(t))
    rules = _rules(q, coarse, fine if fine is not None else (8, 2*(q+1)))
    field = dict(rule=rule, shift=0, voltage=0., potential=used["U"])
    frame, ends, radius, _, _, _, live = _geometry(
        dict(src["matsubara"], continuation=field), cfg, measure, files, used)
    nz, rank = frame.shape
    n, nk = rule["length"], len(live)
    scale = p["spin"]*np.array(measure[3])/(p["sheet_cm2"]*1.e4*p["L0_m"]**2)
    profiles = {key: np.zeros((nz, nk)) for key in _MEASURES}
    matrices = {key: np.zeros((rank, rank, nk), complex) for key in _SPECTRA}
    factors = np.empty((n*q, nk))
    rows, injection = [], []
    for k, h in enumerate(live):
        radial = list(_radial(t, k, h))
        args = frame, ends, radius, radial, t["used_mu"], kt, scale[k]
        nodes = rules["node"]["nodes"]
        parts, factors[:, k], dispersion, rates, row = _frozen(used, k, t, nodes, kt)
        rows.append(row)
        profile, matrix, direct, residual = _integrate(
            rule, nodes, dispersion, parts[0][:, 0], *args, rates=rates)
        injection.append(residual)
        profiles["node"][:, k], profiles["direct"][:, k] = profile, direct
        matrices["node"][:, :, k] = matrix
        del dispersion, rates
        for key in ("coarse", "fine"):
            for block, real, width in _off_grid(parts, n, q, rules[key]["nodes"]):
                profile, matrix, _, _ = _integrate(rule, block, real, width, *args)
                profiles[key][:, k] += profile
                matrices[key][:, :, k] += matrix
        del parts, real, width
    metrics, potentials, bounds = _statistics(p, used["U"], reference, profiles, matrices, factors)
    for row, source in zip(metrics["rows"], rows, strict=True):
        row.update(source)
    return dict(report=dict(metadata, rules=rules, **metrics), profiles=profiles, matrices=matrices,
                factors=factors, potentials=potentials, poisson_roundoff=bounds, injection_L1=injection)


def _small_arrays(folder, doc, t):
    dims = t["dimensions"]
    z, r, k = (dims[key] for key in ("cells", "rank", "rings"))
    n = t["rule"]["length"]*len(area_nodes(t))
    records = doc["mode_files"]
    seen = set()

    def read(name, shape, dtype="Float64"):
        key = "bdd_"+name
        record = records[key]
        _require(identical(record["shape"], shape) and record["element"] == dtype,
                 "BDD observable axes "+key)
        seen.add(key)
        return _array(folder, key, record, doc["mode_endian"]).copy()

    profiles = {key: read("profile_"+key, [z, k]) for key in _MEASURES}
    potentials = {key: read("potential_"+key, [z]) for key in _MEASURES}
    matrices = {key: read("mass_"+key, [r, r, k], "ComplexF64") for key in _SPECTRA}
    factors = read("factors", [n, k])
    _require(set(records) == seen == {p.stem for p in folder.glob("*.bin")},
             "BDD observable file set")
    _require(np.all((0 <= factors) & (factors <= 1)), "BDD observable factors")
    return dict(profiles=profiles, potentials=potentials, matrices=matrices, factors=factors)


def _binding(doc, t, previous, digests):
    header = dict(schema=_SCHEMA, physical_validation="pending", versions=t["versions"],
                  causal_sha256=t["causal_sha256"], **digests)
    _require(set(doc) == set(header) | {"mode_files", "mode_endian", "report"}
             and doc["mode_endian"] == t["mode_endian"] and doc["mode_endian"] in ("little", "big")
             and all(identical(doc[k], v) for k, v in header.items())
             and digests["input_sha256"] == t["input_sha256"] and digests["source_sha256"] == t["restart_sha256"]
             and digests["previous_sha256"] == t["previous_sha256"], "BDD observable source or version")
    transfer = t.get("transfer", {})
    _require(t["causal"].get("verify_transfer") is True and transfer.get("passed") is True
             and transfer.get("correction") is False and identical(transfer.get("stride"), 0)
             and identical(t["used_mu"], previous["fresh_mu"]), "BDD observable free transfer")
    for field in ("n", "p", "U"):
        _require(identical(t["mode_files"]["bdd_used_"+field], previous["mode_files"]["bdd_fresh_"+field]),
                 "BDD observable changed transfer "+field)


def _layout(src, t, report):
    kt = _grid(src, _measure(src["configuration"], src["passport"]))[-1]
    metadata = _physical_axes(src, t, kt)
    _require(type(report["workers"]) is int and report["workers"] > 0, "BDD observable workers")
    for key, value in metadata.items():
        if isinstance(value, float):
            _require(type(report[key]) is float, "BDD observable "+key)
            _same(report[key], value, "BDD observable "+key)
        else:
            _require(identical(report[key], value), "BDD observable "+key)
    q = len(area_nodes(t))
    rules = report["rules"]
    _require(set(rules) == set(_SPECTRA), "BDD observable rule names")
    specs = dict(node=(1, q), coarse=(6, 8), fine=(8, 2*(q+1)))
    for key in _SPECTRA:
        row = rules[key]
        order, panels = row["order"], row["panels"]
        _require(set(row) == {"kind", "order", "panels", "edges", "nodes"} and type(order) is int
                 and type(panels) is int and len(row["edges"]) == panels+1
                 and len(row["nodes"]) == order*panels, "BDD observable nodes "+key)
        _require(specs[key] == (order, panels), "BDD observable unexpected quadrature "+key)
    expected = _rules(q, specs["coarse"], specs["fine"])
    for key, mesh in expected.items():
        row = rules[key]
        _require(row["kind"] == mesh["kind"] and specs[key] == (mesh["order"], mesh["panels"])
                 and all(type(v) is float for v in row["edges"]), "BDD observable mesh "+key)
        _same(row["edges"], mesh["edges"], "BDD observable edges "+key, atol=16*_EPS)
        for saved, point in zip(row["nodes"], mesh["nodes"], strict=True):
            _require(set(saved) == set(point) and all(type(v) is float for v in saved.values())
                     and saved["weight"] > 0 and -.5 < saved["phase"] < .5,
                     "BDD observable node "+key)
            _same(saved["phase"], point["phase"], "BDD observable phase "+key, atol=16*_EPS)
            _same(saved["weight"], point["weight"], "BDD observable weight "+key,
                  atol=64*_EPS/mesh["panels"])
    return dict(coarse=specs["coarse"], fine=specs["fine"])


def _compare(doc, replay, saved, passport, u, reference):
    """Отдельно проверяем арифметику сохранённого отчёта и повтор физической подстановки."""
    report, expected = doc["report"], replay["report"]
    _require(set(report) == set(expected) | {"workers"}, "BDD observable report fields")
    metrics, potentials, bounds = _statistics(passport, u, reference, saved["profiles"],
                                              saved["matrices"], saved["factors"])
    errors = {}
    for key in _MEASURES:
        a, b = saved["profiles"][key], replay["profiles"][key]
        errors["profile_"+key] = _gap(a, b, "profile "+key, _NUMBER, summed=True)
        _gap(saved["potentials"][key], potentials[key], "Poisson "+key, _MATRIX)
        errors["potential_"+key] = _gap(saved["potentials"][key], replay["potentials"][key],
                                        "potential "+key, _MATRIX)
        _require(set(report[key]) == set(metrics[key]), "BDD observable Poisson fields")
        for field, value in metrics[key].items():
            limit = 64*_EPS+(bounds[key] if field == "rP" else 0.)
            _require(type(report[key][field]) is float, "BDD observable "+field)
            _same(report[key][field], value, "BDD observable "+key+" "+field, atol=limit)
    errors["factors"] = _gap(saved["factors"], replay["factors"], "limiter", _MATRIX)
    for key in _SPECTRA:
        m = saved["matrices"][key]
        error = np.linalg.norm(m-replay["matrices"][key], axis=(0, 1))/math.sqrt(len(m))
        _require(np.max(error) <= _MATRIX and np.max(abs(m-m.conj().swapaxes(0, 1))) <= _MATRIX,
                 "BDD observable mass "+key)
        errors["mass_"+key] = float(np.max(error))
    for key in ("direct_error", "thermal_error", "profile_error", "matrix_error"):
        _require(type(report[key]) is float and report[key] >= 0., "BDD observable "+key)
        _same(report[key], metrics[key], "BDD observable "+key, atol=64*_EPS)
    _require(len(report["rows"]) == len(expected["rows"]), "BDD observable ring count")
    for row, direct, test in zip(report["rows"], metrics["rows"], expected["rows"], strict=True):
        _require(set(row) == set(test), "BDD observable ring fields")
        for field in ("k", "limited"):
            _require(identical(row[field], direct[field]) and identical(row[field], test[field]),
                     "BDD observable ring "+field)
        for field in set(test)-{"k", "limited"}:
            _require(type(row[field]) is float and row[field] >= 0., "BDD observable ring "+field)
            if field in direct:
                _same(row[field], direct[field], "BDD observable ring "+field, atol=64*_EPS)
            else:
                _require(row[field] <= _MATRIX, "BDD observable ring "+field)
                _same(row[field], test[field], "BDD observable ring "+field, atol=_MATRIX)
    return errors


def _verify(card, source, step, observable, restart):
    for path in (source, step, observable, restart):
        _require(path.is_dir() and not path.is_symlink(), "BDD observable directory")
    _require(not card.is_symlink() and card.is_file(), "BDD observable card")
    src, seed_sha = _document(source, "summary.toml")
    t, step_sha = _document(step, "summary.toml")
    previous, previous_sha = _document(restart, "summary.toml")
    doc, signature = _document(observable, "summary.toml")
    digests = dict(input_sha256=hashlib.sha256(card.read_bytes()).hexdigest(),
                   source_sha256=seed_sha, step_sha256=step_sha, previous_sha256=previous_sha)
    _binding(doc, t, previous, digests)
    evidence = _Evidence()
    evidence.add(card, digests["input_sha256"])
    evidence.report(source, seed_sha, seed=True)
    evidence.report(restart, previous_sha)
    evidence.report(step, step_sha)
    evidence.add(observable/"summary.toml", signature)
    specs = _layout(src, t, doc["report"])
    for key, record in doc["mode_files"].items():
        _require(key.isidentifier(), "BDD observable file name")
        evidence.add(observable/(key+".bin"), record["sha256"])
    saved = _small_arrays(observable, doc, t)
    # Обязательны и исходная геометрия, и проверка свободного переноса обеих
    # инжекций. Одних совпадающих подписей summary.toml для этого недостаточно.
    old = verify_causal_step(card, source, step, restart=restart)
    _require(old["summary_sha256"] == step_sha and old["source_sha256"] == seed_sha,
             "BDD observable changed step")
    used, _, data = _arrays(step, t)
    files = {k: _array(source, k, src["mode_files"][k], src["mode_endian"])
             for k in ("bdd_frame", "bdd_diagonal", "bdd_links")}
    replay = replay_observable(src, t, files, used, data["I"], **specs)
    errors = _compare(doc, replay, saved, src["passport"], used["U"], data["I"])
    evidence.finish()
    _require(not observable.is_symlink() and {p.stem for p in observable.glob("*.bin")} == set(doc["mode_files"]),
             "BDD observable output changed")
    return dict(kind="bdd_thermal_observable", diagnostic_only=True, physical_validation="pending",
                summary_sha256=signature, causal_sha256=t["causal_sha256"], **digests,
                versions=t["versions"], checked_arrays=len(doc["mode_files"]), report=doc["report"],
                step_metrics=old["result"]["metrics"], replay_errors=errors,
                unverified=old["result"]["unverified"],
                injection_L1=replay["injection_L1"], replay=replay["report"])


def verify_observable(card: Path, source: Path, step: Path, observable: Path, *, restart: Path) -> dict:
    """Сверить отдельное измерение без замены шага, профиля или решения о сходимости."""
    try:
        return _verify(card, source, step, observable, restart)
    except (OSError, KeyError, IndexError, TypeError, AttributeError, ArithmeticError, np.linalg.LinAlgError) as exc:
        raise ValueError(f"invalid BDD thermal observable {exc}") from exc
