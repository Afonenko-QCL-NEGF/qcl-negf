"""Подписи, индексы и веса ядер рассеяния в точке qcl-modular/v1."""
from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np

from .equilibrium import _CHANNELS, _require, _same
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_measurement import _array
from .modular_models import S_IDS
from .modular_offgrid import offgrid_factor
from .modular_resolved_la import resolved_la, resolved_shifts


@dataclass(frozen=True)
class Kernel:
    group: list[int]
    shifts: list[int]
    emission: list[float]
    absorption: list[float]
    covariance: np.ndarray
    probes: np.ndarray | None

    def pair(self, i, j):
        first, last = sorted((self.group[i], self.group[j]))
        return (last-1)*last//2+first-1


def _groups(model, name, nk):
    if name == "alloy":
        count = 1
    elif model["groups"] == "all_rings" or (name == "impurity" and model["groups"] == "impurity_rings"):
        count = nk
    elif name == "LO" and model["groups"] == "two_lo_one_elsewhere":
        count = 2
    else:
        count = 1
    # Граница a-го блока в Solver равна floor(a*nk/count).
    return [(k*count+nk-1)//nk for k in range(1, nk+1)], count*(count+1)//2


def _thermal(t, name, *, inherited=False):
    p = t["passport"]
    s = offgrid_factor(t)
    if name == "LO":
        return [s*p["lo_steps"]], [1.+p["bose"]], [p["bose"]]
    if name == "acoustic" and t["model"]["la"] == "inelastic_paired":
        if resolved_la(t) and not inherited:
            shifts = list(range(1+resolved_shifts(t)))
        else:
            shifts = [s*m for m in range(1+p["acoustic"]["shifts"])]
        if inherited:
            # Веса наследуются с точным шагом исходного оператора.
            x = np.arange(1, len(shifts))*t["plan"]["offgrid"]["step"]/t["axes"]["kT"]
        else:
            x = np.asarray(shifts[1:])*t["axes"]["step"]/t["axes"]["kT"]
        em = -.5*x/np.expm1(-x)
        return shifts, np.r_[.5, em], np.r_[.5, em*np.exp(-x)]
    return [0], [.5], [.5]


def _file(directory, label, record, shape):
    _require(record["element"] == "Float64" and identical(record["shape"], shape),
             "modular kernel shape or type "+label)
    return _array(directory, label, record, "little")


def read_kernels(root, t, *, inherited=False):
    """Проверить также предыдущую точку без повторной свёртки родителя."""
    directory = root/"kernels"
    _require(directory.is_dir() and not directory.is_symlink(), "modular kernel directory")
    _require(not inherited or resolved_la(t), "modular LA inherited kernel mode")
    witness = t["inherited_kernels" if inherited else "kernel_witness"]
    model, axes = t["model"], t["axes"]
    nz, nk = axes["nz"], axes["nk"]
    enabled = dict(LO=model["lo"] != "off", acoustic=True, impurity=model["impurity"],
                   IFR=model["ifr"], alloy=model["alloy"])
    names = [name for name in _CHANNELS if enabled[name]]
    _require(isinstance(witness, dict) and witness.keys() == set(names) == t["channels"].keys(),
             "modular kernel channels")
    kernels, expected = {}, set()
    for name in names:
        row = witness[name]
        fields = {"group", "shifts", "emission", "absorption", "covariance"}
        _require(row.keys() == fields or (row.keys() == fields | {"probes"} and name == "IFR"
                                          and model["covariance"] == "full"), "modular kernel fields "+name)
        group, pairs = _groups(model, name, nk)
        shifts, emission, absorption = _thermal(t, name, inherited=inherited)
        _require(identical(row["group"], group) and identical(row["shifts"], shifts)
                 and all(0 <= shift < axes["ne"] for shift in shifts), "modular kernel indices "+name)
        for key, values in (("emission", emission), ("absorption", absorption)):
            _require(isinstance(row[key], list) and all(type(x) is float and math.isfinite(x) and x >= 0
                                                       for x in row[key]), "modular kernel factors "+name)
            _same(row[key], values, "modular kernel "+name+" "+key)
        width = 1 if name == "alloy" or model["covariance"] == "D" else nz
        probes = None
        if "probes" in row:
            count = row["probes"]["shape"][0]
            _require(type(count) is int and count > 0, "modular kernel probes")
            probes = _file(directory, name+"_probes", row["probes"], [count, nz])
            expected.add(name+"_probes.bin")
        dims = [nz, width] if probes is None else [1, 1]
        covariance = _file(directory, name+"_covariance", row["covariance"], [*dims, len(shifts), pairs])
        if model.get("id") in S_IDS:
            grouping = "impurity_rings" if model["id"] == "S3IIPairs" else "one_per_channel"
            _require(model["groups"] == grouping and model["covariance"] == "D"
                     and np.min(covariance) >= 0., "modular S diagonal covariance "+name)
        expected.add(name+"_covariance.bin")
        kernels[name] = Kernel(group, shifts, row["emission"], row["absorption"], covariance, probes)
    _require(expected == {p.name for p in directory.iterdir()}, "modular kernel file set")
    return kernels
