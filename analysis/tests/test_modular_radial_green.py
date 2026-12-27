"""Полное обращение на всех радиусах и отрицательные проверки сохранённых средних."""
from copy import deepcopy
import math
from types import SimpleNamespace

import numpy as np
import pytest

from test_modular import _model
from test_modular_green import _dense, _point

from qcl_negf_results import modular_radial_green as rg
from qcl_negf_results.equilibrium import _E, _HBAR, _M0
from qcl_negf_results.modular_radial_green import verify_radial_green

_SAMPLES = [(0, 0), (1, 0), (3, 0), (4, 0), (2, 1)]
_OUTPUTS = ("G", "L", "P", "face_current")


def _radial(tmp_path, shift, model="M10", method="rational", dispersion="causal"):
    t, files = _point(tmp_path, shift, dispersion)
    t["operator"]["radial_rule"] = method
    t["model"] = _model(model, "bdd_coordinates" if model == "E0" else None)
    if model in ("E0", "M5", "M8"):
        for key in ("used_n", "used_p"):
            files[key] *= np.eye(3)[:, :, None, None]
    layers = t["passport"]["resolved_physics"]["physical"]["layers"]
    layers[0]["transverse_relative_mass"] = .082
    layers[1]["transverse_relative_mass"] = .103
    rules = [dict(nodes=[.0002, .0011, .0023], weights=[.17, .41, .42]),
             dict(nodes=[.0031, .0089], weights=[.71, .29])]
    if method == "gauss":
        x, w = np.polynomial.legendre.leggauss(3)
        rules = [dict(nodes=lo+(hi-lo)*(1+x)/2, weights=w/2)
                 for lo, hi in ((0., .0025), (.0025, .01))]
    return t, files, rules


def _reference(t, files, rules, samples=_SAMPLES):
    """Плотный решатель имеет известный поперечный член. Заменяем его через добавку к U."""
    kinetic = _HBAR**2/(2*_M0*_E*.2*1e-18)
    original = np.array([.067, .09, .09])
    transverse = np.array([.082, .103, .103])
    state = {key: value.copy() for key, value in files.items()}
    for e, k in samples:
        for name in _OUTPUTS:
            files[name][..., e, k] = 0.
        for node, weight in zip(rules[k]["nodes"], rules[k]["weights"], strict=True):
            state["used_U"] = files["used_U"]+kinetic*(node/transverse-(.1*k)**2/original)
            _dense(t, state, e, k)
            for name in _OUTPUTS:
                files[name][..., e, k] += weight*state[name][..., e, k]


@pytest.mark.parametrize("model,shift,method,dispersion", [
    ("E0", 0, "gauss", "causal"), ("M5", 1, "rational", "causal"), ("M8", -1, "gauss", "causal"),
    ("M9", -2, "rational", "truncated"), ("M10", 2, "rational", "causal"),
    ("M10", -3, "rational", "causal"), ("M10", 0, "rational", "causal")])
def test_full_reference_nonuniform_transverse_mass(tmp_path, model, shift, method, dispersion):
    t, files, rules = _radial(tmp_path, shift, model, method, dispersion)
    _reference(t, files, rules)
    for array in files.values():
        array.flags.writeable = False
    report = verify_radial_green(t, files, rules, samples=_SAMPLES)
    assert report["status"] == "checked" and report["max_error"] < 2e-13
    assert report["radial_rule"] == method and report["dispersion"] == dispersion
    assert report["dispersion_rings"] == 2 and not report["coverage_verified"]
    assert report["node_counts"] == [len(r["nodes"]) for r in rules]
    a = t["axes"]
    for (e, k), row in zip(_SAMPLES, report["samples"], strict=True):
        assert row["e"] == e and row["k"] == k and row["origin"]+row["offset"]*shift == e
        assert row["node_count"] == len(rules[k]["nodes"]) and math.isclose(row["weight_sum"], 1.)
        assert row["errors"].keys() == {"G", "L", "P", "left", "right", "internal"}
        expected = files["face_current"][:, e, k]
        scale = a["wk"][k]*a["step"]*a["spin"]*a["current_scale"]/(2*np.pi)
        np.testing.assert_allclose(row["face_current"], expected, atol=2e-13)
        np.testing.assert_allclose(row["contribution_A_cm2"], scale*expected, atol=2e-13*scale)


def test_one_sigma_for_many_classes_in_ring(tmp_path, monkeypatch):
    t, files, rules = _radial(tmp_path, -2)
    _reference(t, files, rules, np.ndindex(5, 2))
    calls = []
    actual = rg._sigma

    def counted(n, p, rows, *args):
        calls.append(len(rows))
        return actual(n, p, rows, *args)

    monkeypatch.setattr(rg, "_sigma", counted)
    report = verify_radial_green(t, files, rules, samples=_SAMPLES)
    assert calls == [7+6, 7]
    cost = report["estimated_work"]
    with pytest.raises(ValueError, match="work budget"):
        verify_radial_green(t, files, rules, samples=_SAMPLES, max_work=cost-1)
    assert len(calls) == 2
    assert verify_radial_green(t, files, rules)["max_error"] < 2e-13


def test_wrong_matrices_or_currents_and_quadrature_weights(tmp_path):
    t, files, rules = _radial(tmp_path, 2)
    point = [(2, 1)]
    _reference(t, files, rules, point)
    for name in ("G", "L", "P"):
        bad = files[name].copy()
        bad[1, 0, 2, 1] += .005j
        with pytest.raises(ValueError, match="Green "+name+" at"):
            verify_radial_green(t, dict(files, **{name: bad}), rules, samples=point)
    for i, why in enumerate(("left", "internal", "internal", "right")):
        face = files["face_current"].copy()
        face[i, 2, 1] += .01
        with pytest.raises(ValueError, match="Green "+why):
            verify_radial_green(t, dict(files, face_current=face), rules, samples=point)
    for bad in (dict(weights=[.29, .71]), dict(nodes=[.0031, .009])):
        with pytest.raises(ValueError, match="Green G"):
            verify_radial_green(t, files, [rules[0], rules[1] | bad], samples=point)


def test_wrong_geometry_potential_or_independent_injection(tmp_path):
    t, files, rules = _radial(tmp_path, -2)
    point = [(2, 1)]
    _reference(t, files, rules, point)
    wrong = deepcopy(t)
    wrong["passport"]["resolved_physics"]["physical"]["layers"][0]["transverse_relative_mass"] = .067
    with pytest.raises(ValueError, match="Green G"):
        verify_radial_green(wrong, files, rules, samples=point)
    with pytest.raises(ValueError, match="Green G"):
        verify_radial_green(t, dict(files, used_U=files["used_U"]+.01), rules, samples=point)
    # Σ и G сохранены. Перенос части n в p обязан изменить отдельную L.
    wrong = dict(files, used_n=files["used_n"]*.75, used_p=files["used_p"]+.25*files["used_n"])
    with pytest.raises(ValueError, match="Green L"):
        verify_radial_green(t, wrong, rules, samples=point)
    t["operator"]["dispersion"] = "truncated"
    with pytest.raises(ValueError, match="Green G"):
        verify_radial_green(t, files, rules, samples=point)


def test_bad_axes_unselected_rules_or_representation(tmp_path):
    t, files, rules = _radial(tmp_path, 0)
    for bad in (dict(weights=[.7, .2]), dict(weights=[0., 1.]), dict(weights=[True, False]),
                dict(nodes=[math.nan, .004]), dict(nodes=[.0021, .004]), dict(nodes=[.003, .011]),
                dict(nodes=[.004, .003]), dict(nodes=[.003, .003]), dict(nodes=[[.003], [.004]])):
        with pytest.raises(ValueError, match="radial Green"):
            verify_radial_green(t, files, [rules[0], rules[1] | bad], samples=[(0, 0)])
    with pytest.raises(ValueError, match="ring count"):
        verify_radial_green(t, files, rules[:1])
    with pytest.raises(ValueError, match="BDD model"):
        verify_radial_green(dict(t, model=_model("M2")), files, rules)
    t["operator"]["radial_rule"] = "original"
    with pytest.raises(ValueError, match="BDD model"):
        verify_radial_green(t, files, rules)
    t["operator"].update(radial_rule="gauss", quadrature="adaptive")
    with pytest.raises(ValueError, match="coordinate operator"):
        verify_radial_green(t, files, rules)


def test_bounded_radial_batches_and_refusal_before_solve(tmp_path, monkeypatch):
    t, files, rules = _radial(tmp_path, 1)
    x, w = np.polynomial.legendre.leggauss(17)
    rules[0] = dict(nodes=.00125*(1+x), weights=w/2)
    _reference(t, files, rules)
    report = verify_radial_green(t, files, rules, samples=_SAMPLES)
    limited = verify_radial_green(t, files, rules, samples=_SAMPLES, max_bytes=report["estimated_bytes"]-1)
    assert limited["estimated_bytes"] < report["estimated_bytes"]
    assert limited["node_batch"] < report["node_batch"] and limited["max_error"] < 2e-13
    assert limited["estimated_work"] == report["estimated_work"]
    monkeypatch.setattr(rg, "_geometry", lambda *_: pytest.fail("late budget rejection"))
    for options in (dict(max_bytes=4096), dict(max_work=report["estimated_work"]-1)):
        with pytest.raises(ValueError, match="budget"):
            verify_radial_green(t, files, rules, samples=_SAMPLES, **options)


def test_unchanged_energy_axis_and_physical_units(tmp_path, monkeypatch):
    t, files, rules = _radial(tmp_path, -1)
    monkeypatch.setattr(rg, "_sigma", lambda *_: pytest.fail("late geometry rejection"))
    for key in ("en", "wk", "faces_nm", "links", "spin", "current_scale"):
        wrong = deepcopy(t)
        wrong["axes"][key] = t["axes"][key]*1.01
        with pytest.raises(ValueError, match="radial Green"):
            verify_radial_green(wrong, files, rules, samples=_SAMPLES)
    t["passport"]["cells"] = [1, 200_000]
    with pytest.raises(ValueError, match="dimension mismatch"):
        verify_radial_green(t, files, rules, samples=_SAMPLES)


def test_plan_for_long_chain_uses_only_dimensions(tmp_path):
    # Численную подстановку не запускаем. Вместо файлов передаём
    # объекты без данных и без операции чтения по индексу.
    t, _, _ = _radial(tmp_path, 1)
    nz, ne, nk = 11, 3585, 52
    t["axes"].update(nz=nz, ne=ne, nk=nk, en=range(ne))
    shapes = dict.fromkeys(("G", "L", "P", "used_n", "used_p"), (nz, nz, ne, nk))
    shapes.update(used_U=(nz,), face_current=(nz+1, ne, nk))
    files = {key: SimpleNamespace(shape=shape) for key, shape in shapes.items()}
    samples = [(101, 0), (2001, nk-1)]
    *_, cost = rg._plan(t, files, samples, [128]*nk, 128 << 20, 1 << 32)
    assert cost["estimated_bytes"] <= 128 << 20 and cost["node_batch"] <= 32
    assert cost["blocks_solved"] == 2*128*(ne+4)
    with pytest.raises(ValueError, match="work budget"):
        rg._plan(t, files, samples, [1024]*nk, 128 << 20, 1 << 32)
