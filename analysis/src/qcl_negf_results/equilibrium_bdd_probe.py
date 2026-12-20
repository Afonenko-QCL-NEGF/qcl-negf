"""Матрицы одной подстановки БДД. Сверка интегралов не проверяет уравнений Solver."""
from __future__ import annotations

import hashlib
import math
from pathlib import Path

import numpy as np

from .equilibrium import _require
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_zero_arrays import digest, matrix, record


_LAYOUT = dict(schema="qcl-bdd-probe/v1", axes="rank,rank,energy,ring", order="Julia", endian="little",
               trial_units="E0^-1", step_units="E0", radial_measure="k_dk_over_2pi")


def _shape(x, wk):
    _require(x.ndim == 4 and x.dtype == np.dtype("<c16") and x.shape[0] == x.shape[1]
             and x.shape[-1] == len(wk) and min(x.shape) >= 1 and np.isfinite(x).all(),
             "BDD probe complex matrix")


def square(x, wk, step, weight):
    """Величина до деления. Форма rank, rank, energy, ring."""
    _shape(x, wk)
    _require(all(type(v) in (float, int) and math.isfinite(v) and v > 0 for v in (step, weight, *wk)),
             "BDD probe weights")
    sums = []
    for k, radial in enumerate(wk):
        a = np.asarray(x[:, :, :, k])
        sums.append(float(np.sum(a.real**2+a.imag**2))*radial)
    value = math.fsum(sums)*(step*weight/(2*math.pi))
    _require(math.isfinite(value) and (value > 0 or not np.any(x)), "BDD probe squared norm")
    return value


def terms(a, b, wk, step, weight):
    _require(a.shape == b.shape, "BDD probe matrix axes")
    return dict(old=square(a, wk, step, weight), new=square(b, wk, step, weight),
                delta=square(a-b, wk, step, weight))


def sources(old, new, wk, step, weight, *, retarded=False):
    """Складываем инжекции до вычитания и нормы, включая перекрёстные члены."""
    def parts(x):
        _require(x["n"].shape == x["p"].shape, "BDD probe source axes")
        y = dict(n=x["n"], p=x["p"], width=x["n"]+x["p"])
        if retarded:
            _require(x["n"].shape == x["r"].shape, "BDD probe retarded axes")
            y["r"] = x["r"]
        return y

    a, b = parts(old), parts(new)
    return {k: terms(a[k], b[k], wk, step, weight) for k in a}


def norm(rows, *, kinetic=False):
    _require(rows, "BDD probe missing rows")
    values = [[x[k] for x in rows] for k in ("old", "new", "delta")]
    _require(all(type(x) in (float, int) and math.isfinite(x) and x >= 0 for v in values for x in v),
             "BDD probe finite squares")
    old, new, delta = map(math.fsum, values)
    scale = old if kinetic else max(old, new)
    _require(scale > 0, "BDD probe zero denominator")
    return math.sqrt(delta/scale)


def compare(actual, expected):
    """Проверка совпадения только имеющихся слагаемых, без абсолютного floor."""
    _require(actual and set(actual) <= set(expected), "BDD probe keys")
    worst = 0.
    for key, row in actual.items():
        fields = set(row)
        _require(fields in ({"old", "new", "delta"}, {"old"}), "BDD probe partial numerator")
        for field in row:
            a, b = row[field], expected[key][field]
            _require(all(type(v) in (float, int) and math.isfinite(v) and v >= 0 for v in (a, b)),
                     "BDD probe recorded norm")
            relative = abs(a-b)/max(a, b) if a != b else 0.
            _require(relative <= 1e-10, f"BDD probe discrepancy {key} {field}")
            worst = max(worst, relative)
    return worst


def _fermi(x):
    v = np.exp(-np.abs(x))
    return np.where(x < 0, 1/(1+v), v/(1+v))


def fractions(grid, phase):
    j = np.arange(grid["length"])+grid["first"]
    z = ((j+phase)*grid["step"]-grid["mu"])/grid["kT"]
    f, fb = _fermi(z), _fermi(-z)
    _require(np.all(f > 0) and np.all(fb > 0), "BDD probe thermal fraction")
    return dict(n=f[None, None, :, None], p=fb[None, None, :, None])


def support(sigma, grid, phase):
    """Тепловой вход при нулевом поле. Обе доли вычисляются независимо."""
    _require(sigma.shape[2] == grid["length"], "BDD probe energy axis")
    f = fractions(grid, phase)
    adjoint = sigma.conj().swapaxes(0, 1)
    width = 1j*(sigma-adjoint)
    return dict(r=.5*(sigma+adjoint), n=f["n"]*width, p=f["p"]*width)


def interpolate(left, right, grid, lo, phase, hi):
    """Фазы лежат в [0,1). При hi=1 правая опора — φ=0 в следующей ячейке."""
    _require(0 <= lo < phase < hi <= 1, "BDD probe held-out phase")
    a, b = fractions(grid, lo), fractions(grid, 0. if hi == 1 else hi)
    f = fractions(grid, phase)
    u = (phase-lo)/(hi-lo)
    out = {}
    for key in ("r", "n", "p"):
        x, y = left[key], right[key]
        _require(x.shape == y.shape and x.shape[2] == grid["length"], "BDD probe shift shape")
        if key != "r":
            x, y = x/a[key], y/b[key]
        if hi == 1:
            z = x.copy()
            z[:, :, :-1] = (1-u)*x[:, :, :-1]+u*y[:, :, 1:]
        else:
            z = (1-u)*x+u*y
        out[key] = z if key == "r" else f[key]*z
    return out


def _array_sha(a):
    h = hashlib.sha256()
    for k in range(a.shape[-1]):
        h.update(a[:, :, :, k].tobytes(order="F"))
    return h.hexdigest()


def trial_inputs(g, occupied, empty, new_n, new_p, wk):
    inputs = dict(G=g, L=occupied, P=empty, fresh_n=new_n, fresh_p=new_p)
    for a in inputs.values():
        _shape(a, wk)
        _require(a.shape == g.shape, "BDD trial matrix shape")
    return {k: _array_sha(v) for k, v in inputs.items()}


def trial(site, active, wk, step, expected, *, evidence=None):
    """Опись пробного решения должна быть привязана к первичной выдаче вне проверяемой папки.

    В отсутствие описи и самих матриц проверяются только исходные нормы.
    Совпадение норм и SHA не заменяет независимую подстановку оператора.
    """
    ids = ("summary_sha256", "observation_sha256", "operator_sha256", "matrices_sha256")
    _require(set(site) == {*ids, "round", "step", "role", "phase", "weight", "method"}
             and all(digest(site[k]) for k in ids)
             and type(site["round"]) is int and site["round"] > 0
             and type(site["step"]) is int and site["step"] >= 0
             and site["role"] in ("coarse", "fine", "check")
             and site["method"] in ("sampled", "linear", "direct")
             and type(site["phase"]) is float and 0 <= site["phase"] < 1
             and type(site["weight"]) is float and 0 < site["weight"] <= 1, "BDD probe site")
    g, l, p, new_n, new_p = active
    hashes = trial_inputs(g, l, p, new_n, new_p, wk)
    weight = site["weight"]
    args = wk, step, weight
    if evidence is None:
        measured = {key: dict(old=square(a, *args)) for key, a in (("K_n", l), ("K_p", p))}
        return dict(status="missing_trial", terms=measured, agreement=compare(measured, expected))
    root, seal = evidence
    _require(isinstance(root, Path) and root.is_dir() and not root.is_symlink(), "BDD trial folder")
    d, _ = record(root/"index.toml", digest(seal))
    _require(set(d) == set(_LAYOUT) | {"site", "wk", "step_E", "inputs", "files"}
             and all(d[k] == v for k, v in _LAYOUT.items()) and identical(d["site"], site)
             and identical(d["inputs"], hashes) and identical(d["wk"], wk) and identical(d["step_E"], step)
             and d["files"].keys() == {"trial_L", "trial_P"}
             and {p.name for p in root.iterdir()} == {"index.toml", "trial_L.bin", "trial_P.bin"},
             "BDD trial binding")
    x, y = [matrix(root, d["files"], label, g.shape) for label in ("trial_L", "trial_P")]
    measured = dict(K_n=terms(l, x, *args), K_p=terms(p, y, *args))
    return dict(status="recorded_terms_match", terms=measured, agreement=compare(measured, expected))
