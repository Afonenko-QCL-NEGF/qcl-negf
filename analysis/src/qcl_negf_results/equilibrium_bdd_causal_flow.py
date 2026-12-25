"""Причинная подстановка БДД. Токи, мощность и локальный источник на прямой кинетике."""
from __future__ import annotations

import numpy as np

from .equilibrium import _E, _HBAR, _require
from .equilibrium_bdd_chain import _collision, _moments
from .equilibrium_bdd_direct import _split
from .equilibrium_bdd_replay import _AMPS, _CURRENT, _POWER, _gap


def zero_flow(rule, mu, kt, passport, links, *, shift=0):
    """Фазу задаёт фактическая энергетическая сетка одной подстановки."""
    n, pad = rule["length"], rule["pad"]
    nz = len(links)+1
    centre = slice(pad, pad+n)
    (z, b, f), (y, _, fy), fb, _ = _split(rule, mu, kt)
    ev = passport["E0_eV"]
    scale = _E**2*ev/(_HBAR*passport["L0_m"]**2*1e4)
    voltage = shift*rule["step"]
    return dict(centre=centre, energy=(z[centre]-.5*voltage)*ev, eta=y[0].imag*ev,
                shift=shift, voltage=voltage*ev, thermal=fy[centre],
                scale=passport["spin"]*rule["step"]*scale/(2*np.pi), links=links,
                left=(fb+b)[centre], window=f[centre], current=np.zeros((n, nz+1)),
                direct=np.zeros(nz+1), cross=np.zeros(nz-1), collision=np.zeros((n, 2)),
                source=np.zeros(nz), moments=np.empty((2, n, nz), complex))


def add_ring(row, wk, anti, flow, seam, green, used, fresh):
    """На шве знаки заданы нетто-поступлениями из соседних периодов."""
    s = row["centre"]
    a = wk*row["scale"]
    factor = 2*a*row["links"]
    l, p = flow[:, s]
    upper = row["thermal"][:, None]*anti[s]
    row["current"][:, [0, -1]] += a*seam[s]
    row["current"][:, 1:-1] += factor*(row["left"][:, None]*l-row["window"][:, None]*p+upper.real)
    row["cross"] -= factor*row["eta"]*upper.imag.sum(0)
    row["direct"][1:-1] += factor*l.sum(0)
    row["collision"] += a*_collision({k: g[s] for k, g in green.items()}, used, fresh)
    row["source"] += 2*a*row["moments"][0].real.sum(0)


def finish_flow(row):
    """Модули берутся на своих энергиях до сложения по позициям."""
    row["direct"][[0, -1]] = row["current"][:, [0, -1]].sum(0)
    result = _moments(row["current"], row["direct"], row["collision"], row["energy"],
                      row["shift"], row["voltage"], cross=row["cross"])
    return dict(current=result["current"], direct=result["direct"], flux=result["flux"],
                source=row["source"].tolist(), balance=result["balance"])


def fold_flow(total, phase, weight):
    if total is None:
        total = {k: np.zeros_like(phase[k]) for k in ("current", "direct", "flux", "source")}
        total["balance"] = {k: 0. for k in phase["balance"]}
    for key in ("current", "direct", "flux", "source"):
        total[key] += weight*np.asarray(phase[key])
    for key, value in phase["balance"].items():
        total["balance"][key] += weight*value
    return total


def verify_flow(saved, actual):
    """Сверка с прямым решением. Применяется точность чтения полевого шага."""
    a = dict(actual, maximum_current=float(np.max(np.abs(actual["current"]))),
             equation=np.diff(actual["direct"])-actual["source"])
    a["balance"] = dict(a["balance"], spread=float(np.ptp(a["current"])))
    _require(set(a) == set(saved) and set(a["balance"]) == set(saved["balance"]),
             "BDD causal flow fields")
    amp, power = 0., 0.
    for values, check, amps in ((a, saved, ("current", "direct", "source", "equation", "maximum_current")),
                                (a["balance"], saved["balance"], _AMPS)):
        for name, value in values.items():
            if name == "balance":
                continue
            if name in amps:
                amp = max(amp, _gap(check[name], value, name, _CURRENT))
            else:
                power = max(power, _gap(check[name], value, name, _POWER))
    return dict(error_A_cm2=amp, error_W_cm2=power, maximum_current=a["maximum_current"],
                maximum_local_error_A_cm2=float(np.max(abs(a["equation"]))), balance=a["balance"])
