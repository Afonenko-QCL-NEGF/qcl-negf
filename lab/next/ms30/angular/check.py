"""Независимая сверка первых передач LA по сохранённым парам Solver."""
import hashlib
import itertools
import json
import re
import sys
import tomllib
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT / "analysis/src"))
import qcl_negf_results
from qcl_negf_results.equilibrium import _E, _KB, _radial, _require, _same, _values
from qcl_negf_results.equilibrium_matsubara_sources import _acoustic
from qcl_negf_results.modular_la_support import _pairs

LAGS = 16
FACES = np.array([0., 4.4, 7.525, 10.65, 11.74, 18.39, 20.67, 24.91, 29.15, 30.06, 33.11, 36.16])
MATERIAL = {"sound_velocity": "5240 m/s", "mass_density": "5300 kg/m^3",
            "acoustic_deformation_potential": "8 eV"}
STEP = 36.7/6912/100  # в E₀ = 100 мэВ
KT = _KB*140/(_E*.1)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_header(data, app):
    _require(Path(qcl_negf_results.__file__).resolve().is_relative_to((ROOT / "analysis/src").resolve()),
             "angular Analysis path")
    core, = tomllib.loads((ROOT / "runner/Manifest.toml").read_text())["deps"]["QCLNEGF"]
    versions = data["versions"]
    _require(re.fullmatch("[0-9a-f]{40}", app) and app == data["application"]
             and versions["tree_verified"] is True and versions["core_revision"] == core["repo-rev"]
             and versions["core_git_tree_sha1"] == core["git-tree-sha1"]
             and versions["runner"].get("commit", app) == app
             and data["edges_sha256"] == digest(HERE.parents[1] / "iv29/spectrum/edges.jl")
             and data["script_sha256"] == digest(HERE / "probe.jl"), "angular versions")
    ref = HERE.parents[1] / "iv29/spectrum/reference.toml"
    hashes = tomllib.loads(ref.read_text())["input_sha256"]
    _require(data["input_sha256"] == hashes and all(digest(ROOT / p) == h for p, h in hashes.items()),
             "angular inputs")
    _require(data["schema"] == "ms30-la-prefix/v1" and data["diagnostic_only"] is True
             and data["lags"] == list(range(LAGS)) and data["cutoff_meV"] == 19.
             and data["vertex"] == "cell" and data["phase_limit"] == 8., "angular scope")


def measure(nk):
    k, wk = _radial(dict(rings=nk, kmax_nm_inv=.6, gauss_edges=[(i/6)**2 for i in (0, 1, 3, 5, 6)],
                         gauss_orders=[nk//4]*4))
    return k, wk*100  # k в нм⁻¹, веса в единицах Solver (L₀ = 10 нм)


def verify_grid(grid, nk):
    _require(type(grid["rings"]) is int and grid["rings"] == nk and grid["lattice_K"] == 140
             and grid["lo_meV"] == 36.7 and grid["E0_eV"] == .1 and grid["L0_m"] == 1.e-8,
             "angular axes")
    _same([grid[key] for key in MATERIAL], [5240., 5300., 8.], "angular material")
    _same([grid["M6_step"], grid["S3_step"]], [STEP, STEP], "angular steps")
    for key, faces in (("faces_nm", FACES), ("interfaces_nm", FACES[[0, 1, 3, 4, 5, 6, 8, 9]])):
        _same(grid[key], faces, key, rtol=0., atol=16*36.16*sys.float_info.epsilon)
    k, wk = measure(nk)
    _same(grid["k_nm_inv"], k, "angular radii")
    _same(grid["radial_weights"], wk, "angular radial measure")


def passport(nk, angle, order):
    k, wk = measure(nk)
    la = dict(nangle=angle, order=order, shifts=3579, phase_limit=8., vertex="cell", cutoff=.19)
    return dict(E0_eV=.1, L0_m=1.e-8, k_nm_inv=k, radial_weights=wk, acoustic=la,
                resolved_physics=dict(physical=MATERIAL))


def replay(p):
    """Analysis разбивает интеграл по интервалам, Solver суммирует по отдельным шляпкам."""
    k = p["k_nm_inv"]*10
    j, i = np.tril_indices(len(k))
    blocks = _acoustic(p, MATERIAL, (FACES[1:]+FACES[:-1])/20, np.diff(FACES)/10, k, STEP, KT)
    return np.stack([np.diagonal(b[i, j], axis1=-2, axis2=-1)
                     for b in itertools.islice(blocks, LAGS)], axis=1)


def check_case(case, nk, angle, order):
    _require(type(case["nangle"]) is int and type(case["order"]) is int
             and (case["nangle"], case["order"]) == (angle, order), "angular rule")
    p = passport(nk, angle, order)
    pairs, _ = _pairs(p)
    raw = _values(case["raw"], (len(pairs)*LAGS*11,)).reshape(len(pairs), LAGS, 11)
    mean = _values(case["mean"], (LAGS*11,)).reshape(LAGS, 11)
    _require(np.all(raw >= 0) and np.all(mean >= 0), "angular positivity")
    x = np.arange(LAGS)*STEP/KT
    emission = np.r_[.5, -.5*x[1:]/np.expm1(-x[1:])]
    _same(case["emission"], emission, "angular emission")
    _same(case["absorption"], emission*np.exp(-x), "angular absorption")
    upper = np.arange(1, LAGS+1)*STEP
    sampled = np.array([pair["sampled"] for pair in pairs])[:, None]
    allowed = np.array([pair["min_energy"] for pair in pairs])[:, None] < upper
    _require(np.all(abs(sampled-upper) > 128*sys.float_info.epsilon*upper), "ambiguous threshold")
    active = np.any(raw > 0, axis=-1)
    _require(np.array_equal(active, sampled < upper), "angular pair support")
    opened = np.where(active.any(axis=0), (~active).sum(axis=0), 0)
    _require(all(type(i) is int for i in case["opened"])
             and np.array_equal(case["opened"], opened), "angular opened pairs")
    weights = np.array([pair["weight"] for pair in pairs])
    _same(mean, np.einsum("p,pmz->mz", weights, raw), "angular mixture", rtol=1.e-12)
    _same(raw, replay(p), "angular independent integral", rtol=1.e-9)
    first = np.flatnonzero(active.any(axis=0))
    _require(first.size > 0, "angular empty prefix")
    return dict(rings=nk, angles=angle, order=order, first_active_lag=int(first[0]),
                min_sampled_meV=float(sampled.min()*100),
                active_pairs=[[[pair["i"], pair["j"]] for pair, ok in zip(pairs, mask, strict=True) if ok]
                              for mask in active.T],
                missed_by_angle=(allowed & ~active).sum(axis=0).tolist(),
                forbidden=(~allowed).sum(axis=0).tolist(), opened=opened.tolist(),
                opened_pair_weight=(weights @ (~active & active.any(axis=0))).tolist(),
                sum_diagonal=mean.sum(axis=1).tolist())


def check(data, app):
    verify_header(data, app)
    rows = []
    for grid, nk in zip(data["grids"], (4, 16), strict=True):
        verify_grid(grid, nk)
        rules = itertools.product((16, 32, 64, 128), (16, 32))
        for case, (angle, order) in zip(grid["cases"], rules, strict=True):
            result = check_case(case, nk, angle, order)
            if order == 32:
                # Сравнение на всех ячейках и парах. Влияние на ток здесь не измеряется.
                for key in ("raw", "mean"):
                    a, b = np.asarray(previous[key]), np.asarray(case[key])
                    result[key+"_order_relative_l1"] = float(abs(a-b).sum()/abs(b).sum())
            previous = case
            rows.append(result)
    return dict(schema="ms30-la-support/v1", application=app, versions=data["versions"],
                step_meV=100*STEP, lags=list(range(LAGS)), rows=rows,
                diagnostic_only=True, transport=False)


def main(app, path):
    raw = path.read_bytes()
    result = check(tomllib.loads(raw.decode()), app)
    _require(raw == path.read_bytes(), "changed angular return")
    print(json.dumps(dict(result, sha256=hashlib.sha256(raw).hexdigest()), indent=2, allow_nan=False))


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]))
