"""Независимая проверка вещественного нуля и перехода к двум кинетикам."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _require, _same, _values
from .equilibrium_bdd_chain import _fermi, _kinetics, _ring, field_chain
from .equilibrium_bdd_direct import field_fresh
from .equilibrium_bdd_history import bridge_passed
from .equilibrium_bdd_kms import zero_audit
from .equilibrium_bdd_optical import compare_optical, optical_anchor
from .equilibrium_bdd_replay import _CURRENT, _MATRIX, _matrices
from .equilibrium_matsubara_sources import operator_source
from .equilibrium_contour import _dyson, _fresh, _grid, _vertices
from .equilibrium_matsubara import _minimum, _poisson, _relative


def _lower(used, fresh, green):
    return dict(r_sigma=float(np.max(_relative(used, fresh))),
                minimum_S=min(_minimum(used), _minimum(fresh)), minimum_G=_minimum(green))


def _lower_only(t, cfg, measure, files):
    """При исчерпании бюджета в нуле ещё нет двух кинетик."""
    b, p = t["matsubara"], t["passport"]
    field = b["continuation"]
    _, stride, mu, kt = _grid(t, measure)
    used, u = files["bdd_lower"], np.asarray(field["potential"])
    rule = dict(field["rule"], y=0.)
    pad = rule["pad"]
    z, g, _, _ = _dyson(b, files, u, rule, used)
    vertices = _vertices(p, cfg, measure, files["bdd_frame"], kt, stride, source=operator_source(t))
    fresh = _fresh(files, vertices, pad, mu, kt, np.asarray(b["omega"]), z, g)
    return _lower(used, fresh, g[:, pad:-pad].transpose(2, 3, 1, 0))


def _kms(f, fb, n, p):
    """Норма по каждому блоку, в том числе на почти пустых плечах."""
    norm = lambda a: np.linalg.norm(a, axis=(0, 1))
    error = 0.
    for k in range(n.shape[-1]):
        a, b = n[..., k], p[..., k]
        denom = np.maximum(norm(a)+norm(b), np.finfo(float).tiny)
        error = max(error, float(np.max(norm(fb*a-f*b)/denom)))
    return error


def _source_change(b, files, used, fresh, wk):
    """Второй раз нужны только кинетики с новой инжекцией на той же Gᴿ."""
    q, links = files["bdd_frame"], files["bdd_links"]
    rule = b["continuation"]["rule"]
    first, pad, step = rule["first"], rule["pad"], rule["step"]
    z = ((np.arange(first-pad, first+rule["length"]+pad)+rule["phase"])*step).astype(complex)
    ends, radius = (b["hop"], b["left"], b["right"]), b["periods"]//2
    shape = used["r"].shape
    g = {key: np.empty((len(z), shape[0], shape[0]), complex) for key in ("G", "L", "P")}
    total = np.zeros((2, 2))
    for k, weight in enumerate(wk):
        a, c = (_ring(state, k, shape) for state in (used, fresh))
        h = np.diag(files["bdd_diagonal"][:, k]+used["U"])+np.diag(links, 1)+np.diag(links, -1)
        _, _, _, residual, _ = _kinetics(z, h, q, ends, radius, 0, step, a, c, g)
        total += weight*residual
    return np.sqrt(total[:, 0]/np.maximum(total[:, 1], np.finfo(float).tiny))


def _bridge(t, cfg, measure, files, *, anchor=None, zero_probe=None):
    p, b = t["passport"], t["matsubara"]
    field = dict(b["continuation"], shift=0, voltage=0., voltage_mV=0.)
    zero = dict(t, matsubara=dict(b, continuation=field))
    u, rule, s = np.asarray(field["potential"]), field["rule"], files["bdd_lower"]
    pad = rule["pad"]
    x = rule["step"]*(np.arange(rule["length"])+rule["first"]+rule["phase"])
    f, fb = (_fermi(sign*(x-field["mu"])/b["kT"]) for sign in (1, -1))

    def initial():
        adj = s.swapaxes(0, 1).conj()
        width = 1j*(s-adj)
        return dict(r=.5*(s+adj), n=width*f[:, None], p=width*fb[:, None], h=files["contour_1_used"], U=u)

    # Вход нуля дешёво восстановить из S. Во время свёрток он не нужен.
    used = initial()
    green, report = field_chain(zero, cfg, measure, files, lower=s, used=used, fresh=used,
                                zero_probe=zero_probe)
    spectrum = None
    if "optical_rule" in field:
        optical, spectrum = optical_anchor(zero["matsubara"], files, used, green)
    sigma = s if anchor is None and spectrum is None else used["r"]-.5j*(used["n"]+used["p"])
    del used
    audit = "zero_audit" in field.get("bridge", {})
    vertices = None
    if audit:
        _, stride, _, kt = _grid(zero, measure)
        vertices = _vertices(p, cfg, measure, files["bdd_frame"], kt, stride, source=operator_source(t))
    actual = field_fresh(zero, cfg, measure, files, vertices=vertices, **green)
    if audit:
        # Отдельно обе вероятности, включая полосы LO на двух концах.
        grid = rule["step"]*(np.arange(-pad, len(x)+pad)+rule["first"]+rule["phase"])
        fe, fh = (_fermi(sign*(grid-field["mu"])/kt) for sign in (1, -1))
        checks = zero_audit(files["bdd_frame"], vertices, pad, fe, fh,
                            sigma.transpose(3, 2, 0, 1), green, actual, spectrum=spectrum)
        del sigma, spectrum
        del vertices
    fresh = {k: actual[k].transpose(2, 3, 1, 0) for k in "rnph"}
    # При нулевом сдвиге за окном отсутствует инжекция. KMS связывает
    # обе кинетики с шириной в ретардированном уравнении на той же оси.
    central = {k: green[k][:, pad:-pad].transpose(2, 3, 1, 0) for k in ("G0", "L", "P")}
    if anchor is not None:
        from .equilibrium_bdd_free_zero import anchor_row, upper_anchor

        upper = upper_anchor(files, green, actual, pad)
    del green
    lower = None
    if "bridge" not in field or field["bridge"]["passed"]:
        lower = _lower(s, fresh["r"]-.5j*(fresh["n"]+fresh["p"]), central["G0"])
    kms = _kms(f, fb, central["L"], central["P"])
    del central
    used = initial()
    kms = max(kms, _kms(f, fb, used["n"], used["p"]), _kms(f, fb, fresh["n"], fresh["p"]))
    _, _, residuals, minima = _matrices(used, None, actual, measure[3], field, b["kT"])
    a, c = _source_change(b, files, used, fresh, measure[3])
    check, charge = report["check"], report["charge"]
    residual = max(*residuals.values(), check["r_identity"], a, c, kms)
    minimum_psd = min(min(check["minimum_psd"]), min(minima))
    by_ring = np.asarray(charge["by_ring"]).ravel()
    reference = _values(b["contour"]["rules"][0]["by_ring"], by_ring.shape)
    difference = math.fsum(abs(by_ring-reference))
    _, gauss = _poisson(p, u, charge["profile"])
    bridge = dict(kms=kms, residual=float(residual), number=charge["number"], profile_L1=difference,
                  minimum_psd=float(minimum_psd), maximum_current=max(map(abs, report["currents"]["current"])),
                  r_P=gauss["r_P"], mean=gauss["mean"], delta_U=gauss["delta_U"])
    if audit:
        bridge["zero_audit"] = checks
    if "optical_rule" in field:
        bridge["optical"] = optical
    if anchor is not None:
        anchor.update(anchor_row(t, actual, report, bridge, upper, residuals, minima, a, c))
    return lower, bridge, gauss["r_P_roundoff_bound"]


def replay_zero(t, cfg, measure, files):
    """Проверяем последний шаг нуля. Предыдущая матрица G в нём не сохраняется."""
    f = t["matsubara"]["continuation"]
    relative = None
    if "bridge" in f:
        anchor = {} if "zero_rule" in f else None
        probe = {}
        lower, bridge, bound = _bridge(t, cfg, measure, files, anchor=anchor, zero_probe=probe)
        if lower is None:
            # При отказе моста проверяем нижний контур его собственным
            # оператором, без предположения о выполнении связи KMS.
            lower = _lower_only(t, cfg, measure, files)
        for key, value in bridge.items():
            if key == "optical":
                relative = compare_optical(f["bridge"][key], value)
                continue
            if key == "zero_audit":
                saved = f["bridge"][key]
                if anchor is None:
                    _require(saved["passed"] is value["passed"], "BDD zero audit replay verdict")
                for label in value.keys()-{"passed"}:
                    _same(saved[label], value[label], "BDD zero audit replay "+label, atol=_MATRIX)
                continue
            limit = _CURRENT if key == "maximum_current" else _MATRIX+(bound if key == "r_P" else 0.)
            _same(f["bridge"][key], value, "BDD zero bridge "+key, atol=limit)
        bridge["passed"] = bridge_passed(bridge)
    else:
        lower, bridge = _lower_only(t, cfg, measure, files), None
    row = f["lower"]["history"][-1]
    for key, value in lower.items():
        _same(row[key], value, "BDD real zero "+key, atol=_MATRIX)
    _require(min(lower["minimum_G"], lower["minimum_S"]) >= -1e-10, "BDD real zero positivity")
    agrees = ((not f["lower"]["passed"] or lower["r_sigma"] <= 1e-8)
              and (bridge is None or bridge["passed"] is f["bridge"]["passed"]))
    out = dict(lower=lower, bridge=bridge, agrees=agrees)
    if bridge is not None:
        if "spectral_cell_mass" in probe:
            out["spectral_cell_mass"] = probe.pop("spectral_cell_mass")
        out["fermi_anchor"] = probe
    if relative is not None:
        out["optical_relative_agrees"] = relative
    if bridge is not None and anchor is not None:
        from .equilibrium_bdd_free_zero import compare_zero

        out["anchor_agrees"] = compare_zero(f["bridge"]["free_zero"]["initial"], anchor) and agrees
    return out
