"""Независимая сверка нормировки шести блоков истории БДД."""
from __future__ import annotations

import math
from collections import deque

import numpy as np

from .equilibrium import _E, _EPS, _EPS0, _KB, _require
from .equilibrium_matsubara import _widths

CONTOUR_METRICS = ("contour", "contour_floor")
FLOOR_METRICS = ("joint_floor", "contour_floor")


class FloorAudit:
    """История ограничена подготовкой одного шага, в том числе при рестарте."""

    def __init__(self, p, z, depth):
        scales = (p.get("lattice_K"), p.get("E0_eV"))
        _require(type(z) is int and z > 0 and all(type(x) in (float, int) and 0 < x < math.inf for x in scales),
                 "BDD floor scales")
        kT = (_KB/_E)*p["lattice_K"]/p["E0_eV"]
        du = 1e-10*kT
        _require(0 < du*du < math.inf, "BDD floor thermal scale")
        self.limits = (du*du, (1e-10/math.sqrt(z))**2, (1e-11)**2)
        self.history = deque(maxlen=depth)
        self.previous = [0.]*3
        self.rise = [0]*3
        self.dose = _E*p["sheet_cm2"]*1e4
        self.donors = np.abs(p["donor_cells_cm2"])/p["sheet_cm2"]
        layers = p["resolved_physics"]["physical"]["layers"]
        resistance = _widths(p)/np.repeat([a["relative_permittivity"] for a in layers], p["cells"])
        self.link = (2*_EPS0*p["E0_eV"]/(p["L0_m"]*self.dose))/(resistance+np.roll(resistance, 1))

    def _kinetics(self, j, peaks):
        # Промежуточных Γ в файлах нет. Из rΓ = rn+rp следует неравенство
        # треугольника для максимумов норм. На одной строке f²+(1−f)² ≤ 1.
        # Строго выросший максимум обязан остаться в окне до вытеснения этой строки.
        gamma, n, p = peaks
        margin = 1+1e-10
        _require(max(n, p) <= margin*gamma
                 and math.sqrt(gamma) <= margin*(math.sqrt(n)+math.sqrt(p))
                 and (min(j, self.history.maxlen) > 1 or n+p <= margin*gamma), f"BDD floor kinetic norms at step {j}")
        for i, value in enumerate(peaks):
            if value > self.previous[i]:
                self.rise[i] = j
            elif value < self.previous[i]:
                _require(j-self.rise[i] >= self.history.maxlen, f"BDD floor kinetic history at step {j}")
        self.previous = peaks

    def _profile_bounds(self, row, u, gauss):
        # Закон Гаусса даёт тот же дефект, что и L*U в Solver, с иным порядком
        # операций. Ограничиваем ошибку абсолютным трафаретом обеих граней
        # и пересекаем интервал с точными по смыслу границами L1/√z ... L1.
        norm = np.linalg.norm(gauss["cell_imbalance_C_m2"])/self.dose
        flux = self.link*(abs(u)+np.roll(abs(u), 1))
        scale = flux+np.roll(flux, -1)+self.donors+np.abs(row["profile"])
        error = 32*_EPS*np.linalg.norm(scale)
        l1, rounding = row["profile_L1"], 16*len(u)*_EPS
        lower = max(norm-error, (1-rounding)*l1/math.sqrt(len(u)))
        upper = min(norm+error, (1+rounding)*l1)
        _require(0 <= lower <= upper, f"BDD floor profile norm at step {row['j']}")
        return lower**2, upper**2

    def check(self, row, u, gauss):
        j, record = row["j"], row["floor"]
        _require(type(record) is dict and set(record) == {"denominators", "limited"}, f"BDD floor fields at step {j}")
        d, flags = record["denominators"], record["limited"]
        _require(type(d) is list and len(d) == 6 and all(type(x) is float and math.isfinite(x) and x >= 0 for x in d)
                 and type(flags) is list and len(flags) == 3 and all(type(x) is bool for x in flags),
                 f"BDD floor diagnostics at step {j}")
        self._kinetics(j, d[:3])
        delta = row["raw_U"]-u
        du, number = float(delta@delta), row["Iold"]-1.
        self.history.append(((du, du), self._profile_bounds(row, u, gauss), (number*number, number*number)))
        tol = max(128, 16*len(u))*_EPS
        for i, key in enumerate(("dU", "profile", "number")):
            low = max(item[i][0] for item in self.history)
            high = max(item[i][1] for item in self.history)
            limit, value = self.limits[i], d[i+3]
            if flags[i]:
                valid = low < limit and math.isclose(value, limit, rel_tol=tol)
            else:
                valid = high >= limit and (1-tol)*max(low, limit) <= value <= (1+tol)*high
            _require(valid, f"BDD floor {key} at step {j} (raw {low:g}…{high:g}, threshold {limit:g}, "
                            f"stored {value:g}, limited {flags[i]})")
