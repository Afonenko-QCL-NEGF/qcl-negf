"""Независимые потенциалы, матрицы рассеяния и метки трёхмерного экрана."""
from copy import deepcopy
import math

import numpy as np
import pytest
import test_equilibrium_bdd_export as sample
from test_equilibrium_bdd_layout import _adaptive_plan, _case
from test_equilibrium_bdd_sensitivity import _classify, _sample
from test_equilibrium_matsubara_sources import _case as lines

from qcl_negf_results.equilibrium import _E, _EPS0, _KB, _impurity_model
from qcl_negf_results.equilibrium_bdd_identity import identities
from qcl_negf_results.equilibrium_bdd_layout import _expect, _extended_settings, verify_layout
from qcl_negf_results.equilibrium_bdd_quadrature import _rules, verify_quadrature
from qcl_negf_results.equilibrium_bdd_storage import operator_storage
from qcl_negf_results.equilibrium_contour import _vertices
from qcl_negf_results.equilibrium_matsubara_sources import _elastic, verify_matsubara_scattering

exported = sample.exported
_MODEL = "periodic_debye"


def _marks(p):
    period = (p["faces_nm"][-1]-p["faces_nm"][0])*1e-9
    dielectric = p["resolved_physics"]["physical"]["static_relative_permittivity"]
    density = p["sheet_cm2"]*1e4/period
    length = math.sqrt(_EPS0*dielectric*_KB*p["lattice_K"]/(density*_E**2))
    return dict(impurity_model=_MODEL, impurity_debye_nm_inv=1e-9/length)


def _periodic_lines(mode):
    case = lines()
    p = case["p"]
    p["sheet_cm2"] = 3e10
    raw = p["resolved_physics"]["physical"]
    raw.update(donor_sheet_density="5e14 m^-2", ionization_fraction=.6,
               lattice_temperature=str(p["lattice_K"])+" K")
    raw["layers"][0].update(thickness="2e-9 m", doped=True)
    p.update(_marks(p), impurity_radial=mode)
    case["cfg"].update(impurity_model=_MODEL, impurity_radial=mode)
    return case


def _entry(p, q, x, y, d, dose):
    """Два размерных потенциала одного образа. q задан в 1/L₀."""
    e0, l0 = p["E0_eV"]*_E, p["L0_m"]
    wave = math.hypot(q/l0, p["impurity_debye_nm_inv"]*1e9)
    period = p["faces_nm"][-1]*1e-9
    assert math.exp(-80*wave*period) < 1e-14
    potential = _E**2/(2*_EPS0*12*wave)
    images = [d*l0+i*period for i in range(-40, 41)]
    return dose*1e4*(potential/(e0*l0))**2*math.fsum(
        math.exp(-wave*(abs(x*l0-z)+abs(y*l0-z))) for z in images)


@pytest.mark.parametrize("mode", ["node", "cell_pair"])
def test_real_and_imaginary_axes_with_three_exact_lines(mode):
    case = _periodic_lines(mode)
    p, cfg = case["p"], case["cfg"]
    wk = p["radial_weights"][0]
    def covariance(q):
        return _entry(p, q, .5, .5, .5, p["sheet_cm2"])

    if mode == "node":
        expected = wk*covariance(0.)
    else:
        # Расстояние двух равномерных точек диска q=2R sin(t).
        nodes, weights = np.polynomial.legendre.leggauss(64)
        t = (1+nodes)*np.pi/4
        sine, cosine = np.sin(t), np.cos(t)
        density = 16/np.pi*sine*(np.pi/2-t-sine*cosine)*cosine
        q = math.sqrt(16*np.pi*wk)*sine
        expected = wk*np.pi/4*np.dot(weights*density, list(map(covariance, q)))
    with pytest.raises(ValueError, match="impurity"):
        verify_matsubara_scattering(**case)
    case["fresh"][..., 2] = expected*case["green"]
    out = verify_matsubara_scattering(**case)
    assert out["impurity_model"] == _MODEL and out["impurity_debye_nm_inv"] == p["impurity_debye_nm_inv"]
    assert max(out["channel_residuals"].values()) < 1e-12
    shifts, _, _ = _vertices(p, cfg, case["measure"], case["frame"], case["kT"], 1)
    assert shifts[0][0] == 0
    assert shifts[0][2].item() == pytest.approx(expected, rel=2e-12, abs=0.)
    altered = dict(p, q_s_nm_inv=.41, q_lo_nm_inv=.37)
    other, _, _ = _vertices(altered, cfg, case["measure"], case["frame"], case["kT"], 1)
    assert np.array_equal(other[0][2], shifts[0][2])
    assert not np.array_equal(other[1][2], shifts[1][2])


@pytest.mark.parametrize("mode", ["node", "cell_pair"])
def test_periodic_cut_and_full_covariance(mode):
    p = _periodic_lines(mode)["p"]
    raw = p["resolved_physics"]["physical"]
    radii = np.array([0., .35, .7])
    faces = np.array([0., .16, .34, .50, .70, 1.])
    x, w = (faces[1:]+faces[:-1])/2, np.diff(faces)
    dose = np.array([0., 1e10, 0., 2e10, 0.])
    p["radial_weights"] = np.diff(np.array([0., .175, .525, .7])**2)/(4*np.pi)
    def matrix(x, w, dose):
        return _elastic(dict(p, donor_cells_cm2=dose), raw, x, w, np.eye(len(x)), radii, 12)[0]

    original = matrix(x, w, dose)
    order = np.array([2, 3, 4, 0, 1])
    moved = matrix((x[order]-faces[2]) % 1., w[order], dose[order])
    for i, j in np.ndindex(3, 3):
        a = original[i, j]
        assert np.array_equal(a, original[j, i])
        assert np.linalg.eigvalsh(a)[0] >= -1e-13*np.linalg.norm(a)
        for sl in (slice(3), slice(3, 5)):
            group = order[sl]
            np.testing.assert_allclose(a[np.ix_(group, group)], moved[i, j, sl, sl], rtol=2e-12, atol=0.)
        if mode == "node":
            q = np.abs(radii[i]-radii[j]*np.exp(2j*np.pi*np.arange(12)/12))
            oracle = [[math.fsum(_entry(p, z, u, v, x[k], dose[k]) for k in (1, 3) for z in q)/12
                       for v in x] for u in x]
            np.testing.assert_allclose(a, oracle, rtol=2e-12, atol=0.)


def test_layout_links_model_screening_and_operator(exported, tmp_path):
    _, t, given, measure, files = _case(exported, tmp_path)
    cfg, p, layout = t["configuration"], t["passport"], t["bdd_layout"]
    old = identities(t)
    markers = _marks(p)
    for item in (p, t["matsubara"], t["bdd_applied"]):
        item.update(markers)
    cfg["impurity_model"] = given["impurity_model"] = _MODEL
    layout["axes"]["impurity"].update(model=_MODEL, debye_nm_inv=markers["impurity_debye_nm_inv"])
    layout.update(centres_L0=[.5, 1.5, 2.5], widths_L0=[1., 1., 1.])
    _extended_settings(layout, cfg, given, p, schema="qcl-negf-bdd-layout/v3")
    t["identities"] = identities(t)
    assert t["identities"]["model"] != old["model"]
    assert t["identities"]["algorithm"] == old["algorithm"]
    assert verify_layout(t, given, measure, files)["impurity_model"] == _MODEL
    plan = {key: value for key, value in t.items() if key not in ("bdd_applied", "matsubara")}
    assert verify_layout(plan, given, measure)["planned"]
    for path in ("matsubara.impurity_model", "matsubara.impurity_debye_nm_inv",
                 "bdd_applied.impurity_model", "bdd_applied.impurity_debye_nm_inv",
                 "bdd_layout.axes.impurity.debye_nm_inv", "bdd_layout.channels.impurity.model",
                 "bdd_layout.settings.impurity_model.applied"):
        bad = deepcopy(t)
        obj = bad
        *keys, key = path.split(".")
        for name in keys:
            obj = obj[name]
        obj[key] = math.nextafter(obj[key], math.inf) if key.endswith("nm_inv") else "single_2d"
        with pytest.raises(ValueError, match="impurity"):
            verify_layout(bad, given, measure, files)
    bad = deepcopy(t)
    bad["passport"]["impurity_debye_nm_inv"] = p["q_lo_nm_inv"]
    assert identities(bad) == t["identities"]
    with pytest.raises(ValueError, match="Debye"):
        verify_layout(bad, given, measure, files)
    for option in ("single_2d", "unknown", True):
        with pytest.raises(ValueError, match="impurity"):
            _impurity_model(dict(cfg, impurity_model=option), p)
    with pytest.raises(ValueError, match="override"):
        _impurity_model(dict(cfg, impurity_debye_nm_inv=.1), p)
    legacy = {key: value for key, value in t.items() if key not in ("bdd_layout", "bdd_applied", "identities")}
    with pytest.raises(ValueError, match="model layout"):
        verify_layout(legacy, given, measure, files)


@pytest.mark.parametrize("mode", ["node", "cell_pair"])
def test_adaptive_model_and_exact_axis(exported, tmp_path, mode):
    _, t, _, _, _ = _case(exported, tmp_path)
    plan = _adaptive_plan(t)
    cfg, p = t["configuration"], t["passport"]
    cfg.update(impurity_model=_MODEL, impurity_radial=mode)
    p.update(_marks(p), impurity_radial=mode)
    options = plan["options"]
    options.update(impurity_model=_MODEL, impurity_radial=mode)
    plan["controls"] = _rules(options, cfg)
    plan["axes"]["impurity_debye_nm_inv"] = p["impurity_debye_nm_inv"]
    assert verify_quadrature(t, planned=True, expect=_expect)["status"] == "planned"
    del options["impurity_model"]
    with pytest.raises(ValueError, match="quadrature.options"):
        verify_quadrature(t, planned=True, expect=_expect)
    options["impurity_model"] = _MODEL
    plan["axes"]["impurity_debye_nm_inv"] = math.nextafter(p["impurity_debye_nm_inv"], 0.)
    with pytest.raises(ValueError, match="quadrature impurity screening"):
        verify_quadrature(t, planned=True, expect=_expect)


@pytest.mark.parametrize("location", ["passport", "matsubara", "bdd_applied"])
def test_false_restart_marker_after_updated_sha(exported, tmp_path, location):
    root, t, _, _, _ = _case(exported, tmp_path)
    replay = tmp_path/"replay"
    sample._resume(root, replay)
    t[location].update(_marks(t["passport"]))
    data = sample._toml(t)
    (root/"summary.toml").write_bytes(data)
    amended = sample._read(replay)
    amended["restart_sha256"] = sample._sha(data)
    (replay/"summary.toml").write_bytes(sample._toml(amended))
    with pytest.raises(ValueError, match="restart (passport|thermal|bdd_applied)"):
        sample._verify(replay, restart=root)


def test_distinct_from_grid_change_and_storage():
    a = _sample()
    b = deepcopy(a)
    b["cfg"]["impurity_model"] = _MODEL
    assert _classify(a, b) == ([], ["uncontrolled:impurity_model"])
    b["cfg"]["impurity_radial"] = "cell_pair"
    b["axes"]["impurity"] = "cell_pair"
    assert _classify(a, b) == (["impurity_quadrature"], ["uncontrolled:impurity_model"])
    args = (21, 8, 3, 65, 3, 1, 4, 129, 64, 106, "standard")
    for vertex in (True, False):
        la, old = operator_storage(*args, local_product=vertex)
        other, new = operator_storage(*args, local_product=vertex, periodic_debye=True)
        assert other == la
        assert new["required_bytes"]-old["required_bytes"] == new["static"]-old["static"] == 40*21
