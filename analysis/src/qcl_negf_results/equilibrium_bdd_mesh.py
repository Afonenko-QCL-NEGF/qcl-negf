"""Вложенные грани и родительские ячейки из исходного рецепта БДД."""
from __future__ import annotations

import numpy as np

from .equilibrium import _require


def resolve_cells(cfg, t):
    """Связать исходную карточку с фактическим числом ячеек до проверки паспорта."""
    p = t["passport"]
    active = "bdd_refinement" in cfg
    _require(active == ("refinement" in p), "BDD refinement presence")
    if active or "bdd_quadrature" in cfg:
        _require("bdd_layout" in t and "matsubara_grid" in cfg, "BDD resolution requires layout")
    if active:
        _require(cfg["cells"] == p["refinement"]["base_cells"]
                 and all(type(n) is int for n in cfg["cells"]), "BDD refinement base cells")
        return dict(cfg, cells=p["cells"])
    return cfg


def refined_faces(cfg, p, edges, jumps, tol):
    settings = cfg["bdd_refinement"]
    recipe = p["refinement"]
    levels = ("uniform_levels", "interface_levels", "donor_levels")
    _require(settings.keys() <= {"max_cells", *levels} and type(settings["max_cells"]) is int
             and all(type(settings.get(k, 0)) is int and 0 <= settings.get(k, 0) <= 60 for k in levels)
             and any(settings.get(k, 0) for k in levels), "BDD refinement levels")
    base = recipe["base_cells"]
    _require(len(base) == len(edges)-1 and all(type(n) is int and n > 0 for n in base)
             and sum(base) <= sum(cfg["cells"]) <= settings["max_cells"]
             and sum(cfg["cells"])+1 == len(p["faces_nm"]), "BDD refinement size")
    # Строим слои с исходным шагом. Цель на грани захватывает обе стороны,
    # в том числе у периодического шва. Общие дочерние ячейки считаются один раз.
    x = np.r_[np.concatenate([np.linspace(a, b, n, endpoint=False)
                              for a, b, n in zip(edges[:-1], edges[1:], base, strict=True)]), edges[-1]]
    parent = np.arange(1, len(x))
    uniform, interface, donor = (settings.get(k, 0) for k in levels)
    _require(not interface or len(jumps), "BDD refinement missing interfaces")
    for level in range(1-uniform, 1+max(interface, donor)):
        mark = np.full(len(parent), level <= 0)
        if level > 0:
            targets = list(jumps) if level <= interface else []
            if level <= donor:
                targets.append(cfg["donor_center_nm"])
            for z in targets:
                _require(-tol <= z <= x[-1]+tol, "BDD refinement position")
                if min(z, x[-1]-z) <= tol:
                    mark[0] = mark[-1] = True
                else:
                    mark |= (x[:-1] <= z+tol) & (x[1:] >= z-tol)
        _require(len(parent)+int(mark.sum()) <= sum(cfg["cells"]), "BDD refinement cell limit")
        parent = np.repeat(parent, 1+mark)
        x = np.sort(np.r_[x, (.5*(x[:-1]+x[1:]))[mark]])
    expected = dict(base_cells=base, base_nz=sum(base), uniform_levels=uniform, interface_levels=interface,
                    donor_levels=donor, donor_center_nm=cfg["donor_center_nm"], parent=parent.tolist())
    if cfg.get("donor_profile") == "layer":
        expected["donor_profile"] = "layer"
    _require(recipe == expected and all(type(i) is int for i in recipe["parent"])
             and all(type(recipe[k]) is int for k in (*levels, "base_nz")), "BDD refinement recipe or parent")
    _require(np.array_equal(np.diff(np.searchsorted(x, edges)), cfg["cells"]), "BDD refinement layers")
    return x
