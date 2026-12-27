"""Контроль общей квадратуры обращением всех периодов сразу на малом образце."""
import math
from types import SimpleNamespace

import numpy as np
import pytest

from test_modular import _model
from test_modular_green import _dense, _point

from qcl_negf_results.modular_cell_green import _plan, verify_cell_green
from qcl_negf_results.modular_green import _sigma, verify_green

_NODES = [-.47, -.16, .08, .27, .38]
_WEIGHTS = [.1, .2, .4, .2, .1]
_SAMPLES = [(0, 0), (1, 0), (3, 0), (4, 0), (2, 1)]


def _adaptive(tmp_path, shift, model="M10"):
    t, files = _point(tmp_path, shift)
    t["operator"]["quadrature"] = "adaptive"
    t["model"] = _model(model, "bdd_coordinates" if model == "E0" else None)
    if model in ("M5", "M8"):
        for key in ("used_n", "used_p"):
            files[key] *= np.eye(3)[:, :, None, None]
    return t, files


def _average(t, files, nodes=_NODES, weights=_WEIGHTS, samples=_SAMPLES, *, error=None):
    """В каждом узле своя плотная матрица. Результат собираем обычным суммированием."""
    outputs = ("G", "L", "P", "face_current")
    for key in outputs:
        files[key].fill(0.)
    for x, w in zip(nodes, weights, strict=True):
        state = {key: value.copy() for key, value in files.items()}
        if error == "interpolate":
            for name in ("used_n", "used_p"):
                y = files[name]
                state[name] = (1-abs(x))*y
                if x < 0:
                    state[name][:, :, 1:] += abs(x)*y[:, :, :-1]
                else:
                    state[name][:, :, :-1] += x*y[:, :, 1:]
        if error == "fermi":
            a = t["axes"]
            f = 1/(1+np.exp((a["en"]+x*a["step"]-t["mu"])/a["kT"]))
            width = state["used_n"]+state["used_p"]
            state["used_n"] = width*f[None, None, :, None]
            state["used_p"] = width-state["used_n"]
        for e, k in samples:
            _dense(t, state, e, k, phase=x, hilbert_phase=0. if error == "hilbert" else x)
            for name in outputs:
                files[name][..., e, k] += w*state[name][..., e, k]


@pytest.mark.parametrize("model,shift", [("E0", 0), ("M3", 1), ("M4", -1), ("M5", 2), ("M6", -2),
                                         ("M7", 3), ("M8", -3), ("M9", 0), ("M10", -2)])
def test_full_chain_at_each_node_both_signs_all_faces(tmp_path, model, shift):
    t, files = _adaptive(tmp_path, shift, model)
    _average(t, files)
    report = verify_cell_green(t, files, _NODES, _WEIGHTS, _SAMPLES)
    assert report["status"] == "checked" and report["max_error"] < 2e-13
    assert report["node_count"] == 5 and not report["coverage_verified"]
    a = t["axes"]
    for (e, k), row in zip(_SAMPLES, report["samples"], strict=True):
        assert row["e"] == e and row["k"] == k and row["origin"]+row["offset"]*shift == e
        assert row["errors"].keys() == {"G", "L", "P", "left", "right", "internal"}
        expected = files["face_current"][:, e, k]
        scale = a["wk"][k]*a["step"]*a["spin"]*a["current_scale"]/(2*np.pi)
        np.testing.assert_allclose(row["face_current"], expected, atol=2e-13)
        np.testing.assert_allclose(row["contribution_A_cm2"], scale*expected, atol=2e-13*scale)


def test_zero_phase_matches_centres_without_permitting_mode_substitution(tmp_path):
    t, files = _point(tmp_path, -2)
    for e, k in np.ndindex(5, 2):
        _dense(t, files, e, k)
    baseline = verify_green(t, files)
    with pytest.raises(ValueError, match="coordinate operator"):
        verify_cell_green(t, files, [0.], [1.])
    t["operator"]["quadrature"] = "adaptive"
    with pytest.raises(ValueError, match="coordinate operator"):
        verify_green(t, files)
    actual = verify_cell_green(t, files, [0.], [1.])
    assert actual["max_error"] < 2e-13 and actual["blocks_solved"] == baseline["blocks_solved"]
    for new, old in zip(actual["samples"], baseline["samples"], strict=True):
        for key in ("e", "k", "left", "right"):
            assert new[key] == pytest.approx(old[key], abs=2e-14)


@pytest.mark.parametrize("phase", [np.nextafter(-.5, 0.), -.13, .32, np.nextafter(.5, 0.)])
def test_shifted_log_including_adjacent_cells_and_exterior(phase):
    width = np.array([[.25, .02j], [-.02j, .7]])
    n = np.repeat(width[:, :, None], 5, axis=2)
    rows = np.arange(-3, 8)
    sigma = _sigma(n, np.zeros_like(n), rows, 3, 16, 1, phase=phase)
    for e, value in zip(rows, sigma, strict=True):
        # Постоянная Γ сворачивается до логарифма двух физических краёв.
        h = math.log(abs(((e+.5)+phase)/((e-4.5)+phase)))/(2*math.pi)
        expected = width*(h-(.5j if 0 <= e < 5 else 0.))
        np.testing.assert_allclose(value, expected, atol=3e-15, rtol=2e-15)


@pytest.mark.parametrize("error,shift,reason", [("hilbert", 2, "G"), ("interpolate", -1, "G"),
                                               ("fermi", 0, "L")])
def test_shift_must_reach_hilbert_but_not_injections(tmp_path, error, shift, reason):
    t, files = _adaptive(tmp_path, shift)
    _average(t, files, error=error)
    with pytest.raises(ValueError, match="Green "+reason+" at"):
        verify_cell_green(t, files, _NODES, _WEIGHTS, _SAMPLES)


def test_wrong_weights_or_saved_matrix_or_face(tmp_path):
    t, files = _adaptive(tmp_path, -1)
    point = [(2, 1)]
    _average(t, files, samples=point)
    with pytest.raises(ValueError, match="Green G"):
        verify_cell_green(t, files, _NODES, [.2, .1, .4, .2, .1], point)
    for key in ("G", "L", "P"):
        x = files[key].copy()
        x[0, 1, 2, 1] += .005j
        with pytest.raises(ValueError, match="Green "+key+" at"):
            verify_cell_green(t, dict(files, **{key: x}), _NODES, _WEIGHTS, point)
    for i, reason in enumerate(("left", "internal", "internal", "right")):
        face = files["face_current"].copy()
        face[i, 2, 1] += .001
        with pytest.raises(ValueError, match="Green "+reason):
            verify_cell_green(t, dict(files, face_current=face), _NODES, _WEIGHTS, point)


def test_invalid_rules_geometry_or_dispersion(tmp_path):
    t, files = _adaptive(tmp_path, 1)
    for x, w in (([], []), ([0], [1.]), ([0.], [True]), ([0.], [1]), ([np.nan], [1.]),
                 ([0.], [np.inf]), ([-.5], [1.]), ([.5], [1.]), ([.1, .1], [.2, .8]),
                 ([.2, -.1], [.5, .5]), ([-.1, .1], [.3]), ([0.], [.99]),
                 ([-.4, .4], [1., 0.]), ([-.4, .4], [-.1, 1.1]), (np.zeros(1, np.float32), [1.]),
                 (np.zeros((1, 1)), [1.])):
        with pytest.raises(ValueError, match="cell Green"):
            verify_cell_green(t, files, x, w)
    with pytest.raises(ValueError, match="BDD model"):
        verify_cell_green(dict(t, model=_model("M2")), files, _NODES, _WEIGHTS)
    with pytest.raises(ValueError, match="coordinate operator"):
        verify_cell_green(dict(t, model=_model("E0")), files, _NODES, _WEIGHTS)
    t["operator"]["dispersion"] = "truncated"
    with pytest.raises(ValueError, match="causal"):
        verify_cell_green(t, files, _NODES, _WEIGHTS)


def test_budget_split_and_rejection_before_solves(tmp_path, monkeypatch):
    t, files = _adaptive(tmp_path, 2)
    x, w = np.polynomial.legendre.leggauss(15)
    x, w = x/2, w/2
    _average(t, files, x, w)
    report = verify_cell_green(t, files, x, w, _SAMPLES)
    smaller = verify_cell_green(t, files, x, w, _SAMPLES, max_bytes=report["estimated_bytes"]-1)
    assert smaller["phase_batch"] < report["phase_batch"] and smaller["max_error"] < 2e-13
    assert smaller["estimated_bytes"] < report["estimated_bytes"]
    assert smaller["estimated_work"] == report["estimated_work"]
    monkeypatch.setattr("qcl_negf_results.modular_cell_green._geometry", lambda *_: pytest.fail("late refusal"))
    for kw in (dict(max_bytes=4096), dict(max_work=report["estimated_work"]-1)):
        with pytest.raises(ValueError, match="budget"):
            verify_cell_green(t, files, x, w, _SAMPLES, **kw)


def test_large_shape_budget_only_no_arrays_or_numerical_evaluation(tmp_path):
    # Входы содержат только размеры, к данным обращаться нельзя.
    t, _ = _adaptive(tmp_path, 1, "M8")
    t["axes"].update(nz=11, ne=3585, nk=52, en=range(3585))
    shapes = dict.fromkeys(("G", "L", "P", "used_n", "used_p"), (11, 11, 3585, 52))
    shapes.update(used_U=(11,), face_current=(12, 3585, 52))
    files = {k: SimpleNamespace(shape=v) for k, v in shapes.items()}
    samples = [(17, 0), (989, 51)]
    *_, cost = _plan(t, files, samples, 63, 128*2**20, 2**32)
    assert cost["estimated_bytes"] <= 128*2**20 and 1 <= cost["phase_batch"] < 63
    assert cost["blocks_solved"] == 2*63*(3585+4)
    with pytest.raises(ValueError, match="work budget"):
        _plan(t, files, samples, 255, 128*2**20, 2**32)
