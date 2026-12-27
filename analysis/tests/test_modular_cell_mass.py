"""Спектральный контроль без чтения файлов и обращения устройства."""
import json
import math

import numpy as np
import pytest

from qcl_negf_results.modular import _model
from qcl_negf_results import modular_cell_mass as cell


def _point(model="M3", *, step=2*math.pi, ne=5):
    model = _model(model)
    nz = {"wannier_5": 5, "wannier_8": 8, "bdd_coordinates": 3}[model["representation"]]
    pi = np.eye(nz, dtype=complex)
    if model["representation"] != "bdd_coordinates":
        pi *= .6
        pi[0, 1], pi[1, 0] = .125j, -.125j
    axes = dict(nz=nz, ne=ne, nk=2, step=step, wk=[.01, .4], spin=2.)
    t = dict(axes=axes, model=model, projector_re=pi.real.ravel("F").tolist(), projector_im=pi.imag.ravel("F").tolist())
    shape = (nz, nz, ne, 2)
    high = np.zeros(shape, dtype=complex, order="F")
    files = {k: np.zeros_like(high) for k in ("G", "L", "P")}
    return t, files, high.copy(order="F"), high, pi


@pytest.mark.parametrize("model", ["E0"]+[f"M{i}" for i in range(1, 11)])
def test_three_independent_distances_and_projector_for_all_models(model):
    t, files, low, high, pi = _point(model, step=math.pi)
    high[:] = low[:] = pi[:, :, None, None]/4.
    # Шаг/2π = 1/2. Обе кинетики и независимый скачок из G дают high.
    files["L"][:] = .25*high
    files["P"][:] = 1.75*high
    files["G"][:] = -1j*high
    low[0, 1, 1, 1] += .2j
    low[1, 0, 1, 1] -= .2j
    files["L"][0, 0, 2, 0] += .5
    files["P"][0, 0, 4, 0] -= .25
    files["G"][1, 1, 0, 1] += .125j
    for array in (low, high, *files.values()):
        array.flags.writeable = False
    r = cell.verify_cell_mass(t, files, low, high)
    json.dumps(r, allow_nan=False)
    norm = np.linalg.norm(pi)
    assert set(r) == {"guard_error", "mass_error", "green_error", "minimum_psd", "hermitian_error", "peak"}
    assert r["guard_error"] == pytest.approx(math.sqrt(2)*.2/norm)
    assert r["mass_error"] == pytest.approx(.375/norm)
    assert r["green_error"] == pytest.approx(.125/norm)
    assert r["minimum_psd"] == pytest.approx(np.linalg.eigvalsh(pi)[0]/4)
    assert r["hermitian_error"] == 0.
    assert r["peak"] == dict(e=3, k=1, value=pytest.approx(.25/norm))


def test_compensating_cells_and_worst_ring_differ_from_peak(monkeypatch):
    t, files, low, high, pi = _point(ne=13)
    # Кольцо 1 даёт максимум суммы, кольцо 2 даёт одиночный максимум.
    # Суммы матриц на обоих кольцах в точности нулевые.
    files["L"][0, 1, [1, 2, 8, 12], 0] = [.5, -.5, .5, -.5]
    files["L"][0, 1, [4, 10], 1] = [.75, -.75]
    files["L"][1, 0] = files["L"][0, 1].conj()
    files["G"][:] = -.5j*files["L"]
    low[:] = files["L"]
    assert not files["L"].sum(axis=2).any()
    before = cell.verify_cell_mass(t, files, low, high)
    monkeypatch.setattr(cell, "_ELEMENTS", 18)
    after = cell.verify_cell_mass(t, files, low, high)
    expected = math.sqrt(2)/np.linalg.norm(pi)
    for key in ("guard_error", "mass_error", "green_error"):
        assert before[key] == pytest.approx(2*expected)
        assert after[key] == pytest.approx(before[key])
    assert after["peak"] == dict(e=5, k=2, value=pytest.approx(.75*expected))


def test_nonhermitian_reference_and_negative_upper_triangle_spectrum():
    t, files, low, high, pi = _point()
    high[0, 1, -1, 1] = 1j
    high[1, 1, -1, 1] = .25j
    r = cell.verify_cell_mass(t, files, low, high)
    assert r["minimum_psd"] == pytest.approx(-1.)
    assert r["hermitian_error"] == pytest.approx(1.5/np.linalg.norm(pi))
    assert r["peak"]["e"] == t["axes"]["ne"] and r["peak"]["k"] == 2


def _fejer(width, centre, n):
    # Открытое правило Фейера второго рода на [0,1] для нормированной линии.
    theta = np.pi*np.arange(1, n+1)/(n+1)
    w = 2*np.sin(theta)*sum(np.sin(j*theta)/j for j in range(1, n+1, 2))/(n+1)
    x = .5*(1+np.cos(theta))
    assert min(w) > 0 and math.fsum(w) == pytest.approx(1.)
    return float(w@(width/(np.pi*((x-centre)**2+width**2))))


def test_v58_positive_but_narrow_line_between_all_nodes():
    # Синтетический аналог b20-risk-v58. Сравнение правил 3→7
    # ошибочно считает ячейку с положительной Γ разрешённой.
    centre, width = math.sqrt(5)-2, .5*2.44e-4*2.**-40
    coarse, fine = (_fejer(width, centre, n) for n in (3, 7))
    exact = (math.atan((1-centre)/width)+math.atan(centre/width))/np.pi
    assert 0 < abs(coarse-fine) < 1.e-9 and exact-fine > .99
    t, files, low, high, pi = _point(step=1.)
    v = np.array([1., 1j, 0.])/math.sqrt(2.)
    channel = np.outer(v, v.conj())
    key = np.s_[:, :, 3, 1]
    high[key] = exact*channel
    low[key] = high[key]
    files["L"][key] = .3*2*np.pi*fine*channel
    files["P"][key] = .7*2*np.pi*fine*channel
    files["G"][key] = -1j*np.pi*fine*channel
    r = cell.verify_cell_mass(t, files, low, high)
    expected = (exact-fine)/np.linalg.norm(pi)
    assert r["guard_error"] == 0.
    assert r["mass_error"] == pytest.approx(expected) and r["green_error"] == pytest.approx(expected)
    assert r["peak"] == dict(e=4, k=2, value=pytest.approx(expected))
    files["used_n"] = np.zeros_like(high)
    files["used_p"] = np.zeros_like(high)
    files["used_n"][key] = files["used_p"][key] = width*channel
    assert cell.count_weak_cells(t, files, high) == 1
    # Широкое ортогональное направление скрывает это же слабое.
    files["used_n"][2, 2, 3, 1] = 1.
    assert cell.count_weak_cells(t, files, high) == 0
    assert cell.verify_cell_mass(t, files, low, high)["mass_error"] == pytest.approx(expected)
    # Если опоры тоже пропустили полюс, малые числа не дают доказательства.
    low[key], high[key] = coarse*channel, fine*channel
    missed = cell.verify_cell_mass(t, files, low, high)
    assert max(missed[k] for k in ("mass_error", "green_error", "guard_error")) < 1.e-9
    assert "accepted" not in missed and "status" not in missed


def test_weak_cell_thresholds_and_actual_used_pair(monkeypatch):
    t, files, _, high, pi = _point(step=.5)
    gamma = math.sqrt(np.finfo(float).eps)*.5
    limit = 1.e-10*np.linalg.norm(pi)
    n = files["used_n"] = np.zeros_like(high)
    p = files["used_p"] = np.zeros_like(high)
    files["fresh_n"] = np.ones_like(high)
    files["fresh_p"] = np.ones_like(high)
    high[0, 0, :, 0] = [limit, np.nextafter(limit, math.inf), 1., 1., 1.]
    high[1, 2, -1, 1] = 1j
    n[0, 0, 1, 0] = p[0, 0, 1, 0] = gamma/2
    p[0, 0, 2, 0] = np.nextafter(gamma, math.inf)
    n[1, 2, 3, 0] = 1j
    n[0, 0, -1, 1] = 1.e-230
    # k=1, e=2 и 5. k=2, e=5. При равенстве ширина включается,
    # спектральная масса исключается.
    monkeypatch.setattr(cell, "_ELEMENTS", 9)
    assert cell.count_weak_cells(t, files, high) == 3
    for key in ("used_n", "used_p"):
        with pytest.raises(ValueError, match="shape or type "+key):
            cell.count_weak_cells(t, dict(files, **{key: n[:, :, :-1]}), high)
        bad = files[key].copy()
        bad[-1, -1, -1, -1] = np.nan
        with pytest.raises(ValueError, match="nonfinite "+key):
            cell.count_weak_cells(t, dict(files, **{key: bad}), high)
    high[0, 0, -1, -1] = np.inf
    with pytest.raises(ValueError, match="nonfinite high"):
        cell.count_weak_cells(t, files, high)


@pytest.mark.parametrize("magnitude", [1.e-250, 1.e210])
def test_scaled_frobenius_avoids_squared_underflow_and_overflow(magnitude):
    t, files, low, high, pi = _point()
    files["P"][0, 1, 2, 0] = complex(magnitude, -magnitude)
    with np.errstate(over="raise", divide="raise", invalid="raise"):
        r = cell.verify_cell_mass(t, files, low, high)
    assert r["mass_error"]/magnitude == pytest.approx(math.sqrt(2)/np.linalg.norm(pi))
    assert r["peak"]["value"] == r["mass_error"]


@pytest.mark.parametrize("name", ["low", "high", "G", "L", "P"])
def test_reject_nonfinite_wrong_shape_and_wrong_element_even_in_last_ring(name):
    t, files, low, high, _ = _point()
    arrays = dict(files, low=low, high=high)
    x = arrays[name]
    for invalid in (x.swapaxes(2, 3), x.astype(np.complex64), x.real):
        trial = dict(arrays, **{name: invalid})
        with pytest.raises(ValueError, match="shape or type "+name):
            cell.verify_cell_mass(t, trial, trial["low"], trial["high"])
    for bad in (np.nan, complex(1., np.inf)):
        x[0, -1, -1, -1] = bad
        with pytest.raises(ValueError, match="nonfinite "+name):
            cell.verify_cell_mass(t, files, low, high)


def test_explicit_projector_and_valid_measure_are_required():
    t, files, low, high, _ = _point()
    for step in (0., -1., True, math.nan, math.inf):
        with pytest.raises(ValueError, match="mass axes"):
            cell.verify_cell_mass(dict(t, axes=dict(t["axes"], step=step)), files, low, high)
    for key in ("projector_re", "projector_im"):
        with pytest.raises(ValueError, match="projector"):
            cell.verify_cell_mass({k: v for k, v in t.items() if k != key}, files, low, high)
    with pytest.raises(ValueError, match="projector"):
        cell.verify_cell_mass(dict(t, projector_re=[0.]*9), files, low, high)
    r = cell.verify_cell_mass(t, files, low, high)
    assert r["peak"] == dict(e=1, k=1, value=0.)
