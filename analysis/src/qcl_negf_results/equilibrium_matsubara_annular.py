"""Независимый интеграл тепловой БДД по площади колец при одной Σ на кольцо."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _EPS, _require, _same, _values


def annular_order(cfg, p):
    n = cfg["matsubara_annular_order"]
    _require(type(n) is int and 1 <= n <= 128 and cfg["rings"] > 1
             and p.get("radial_method") == "annular" and "gauss_edges" not in cfg
             and "gauss_orders" not in cfg and cfg.get("matsubara_contour", False) is False
             and not any(k.startswith("field") for k in cfg), "thermal annular order or route")
    return n


def radial_rule(cfg, p, b, weights):
    """Проверяем назначенную меру вплоть до каждого шага и восстанавливаем грани из весов."""
    enabled = "matsubara_annular_order" in cfg
    expected = annular_order(cfg, p) if enabled else None
    for row in (b, *b["history"]):
        n = row.get("annular_order")
        _require(("annular_order" in row) == enabled and type(n) is type(expected) and n == expected,
                 "thermal annular order history")
    check = b["dyson_check"]
    _require(("min_node_G" in check) == enabled, "thermal node spectrum presence")
    if not enabled:
        return None
    _require("contour" not in b and "continuation" not in b, "thermal annular output")
    inner = float(_values(check["min_node_G"], ()))
    _require(-1e-10 <= inner <= check["min_G"]+1e-11, "thermal node spectrum")
    shape = (cfg["rings"],)
    k = _values(p["k_nm_inv"], shape)*p["L0_m"]*1e9
    wk = _values(weights, shape)
    _require(k[0] == 0 and np.all(np.diff(k) > 0) and np.all(wk > 0), "thermal ring measure")
    faces = np.r_[0., 4*math.pi*np.cumsum(wk)]
    midpoints = (k[1:]+k[:-1])/2
    _same(faces, np.r_[0., midpoints, k[-1]]**2, "thermal ring boundaries", rtol=64*len(k)*_EPS)
    nodes, w = np.polynomial.legendre.leggauss(expected)
    t = faces[:-1]+np.outer(.5*(nodes+1), np.diff(faces))
    _require(np.all(w > 0) and abs(math.fsum(w)-2.) <= 128*_EPS
             and np.all((faces[:-1] < t) & (t < faces[1:])), "thermal ring nodes")
    return k**2, t, .5*w


def _fermi(grid, thermal, omega, moments, fractions, profile):
    from .equilibrium_fermi import thermal_measure

    if grid != "standard":
        return {"status": "unavailable", "reason": "unsupported_grid"}
    if any(radius is None for _, radius in moments):
        return {"status": "unavailable", "reason": "inverse_enclosure"}
    # Сохранить независимые интервалы для всех абсцисс до умножения на площадь.
    # Иначе компенсация ошибок в средней G может скрыть нарушение на одном узле.
    diagonal, radii = zip(*moments, strict=True)
    weights, kt, _, _ = thermal
    wk = np.outer(fractions, weights).ravel()
    check = thermal_measure(grid, kt, omega, np.concatenate(diagonal), wk,
                            moment_radius=np.concatenate(radii, axis=1))
    check["radius_source"] = "frozen_full_chain_residual"
    if "profile" in check:
        check["profile_L1"] = math.fsum(abs(profile-check["profile"]))
        rows = np.reshape(check["by_ring"], (len(fractions), len(weights), -1))
        check["by_ring"] = [[math.fsum(cell) for cell in ring.T] for ring in rows.transpose(1, 0, 2)]
    return check


def invert_annular(chain, potential, mu, omega, sigma, radial, thermal, measure_grid):
    """Сначала обращаем матрицы при каждом k², затем усредняем G и обе плотности."""
    from .equilibrium_matsubara import _invert_points, _minimum

    diagonal, *rest = chain
    k2, nodes, fractions = radial
    base = diagonal[:, :1]
    slope = (diagonal[:, -1:]-base)/k2[-1]
    _require(np.all(slope > 0), "thermal transverse mass")
    _same(diagonal, base+slope*k2, "thermal affine diagonal",
          rtol=0., atol=128*_EPS*max(1., np.max(abs(diagonal))))
    g = np.zeros(sigma.shape[:4], dtype=complex, order="F")
    audit = dict(inverse=0., min_node_G=math.inf, annular_order=len(fractions))
    moments = [] if measure_grid is not None else None
    if thermal is not None:
        profiles = {key: np.zeros(len(base)) for key in ("profile", "raw_profile")}
        audit.update(bare_number=0., min_occupation=math.inf, max_occupation=-math.inf)
    for t, w in zip(nodes, fractions, strict=True):
        part = (base+slope*t, *rest)
        value, row = _invert_points(part, potential, mu, omega, sigma, thermal=thermal,
                                    measure_grid=measure_grid, moments=moments)
        audit["min_node_G"] = min(audit["min_node_G"], _minimum(value))
        audit["inverse"] = max(audit["inverse"], row["inverse"])
        g += w*value
        if thermal is not None:
            for name in profiles:
                profiles[name] += w*np.asarray(row[name])
            audit["bare_number"] += float(w)*row["bare_number"]
            audit["min_occupation"] = min(audit["min_occupation"], row["min_occupation"])
            audit["max_occupation"] = max(audit["max_occupation"], row["max_occupation"])
    _require(audit["min_node_G"] >= -1e-10, "thermal node dissipation")
    if thermal is not None:
        audit.update((name, v.tolist()) for name, v in profiles.items())
        if moments is not None:
            audit["fermi_measure"] = _fermi(measure_grid, thermal, omega, moments, fractions,
                                             profiles["profile"])
    return g, audit
