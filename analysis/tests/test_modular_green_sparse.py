"""Структура входных инжекций и стоимость независимого контроля фаз."""
from types import SimpleNamespace

import numpy as np
import pytest
from qcl_negf_results.modular_cell_green import _plan, verify_cell_green
from qcl_negf_results.modular_green import _sigma
from test_modular_cell_green import _NODES, _SAMPLES, _WEIGHTS, _adaptive, _average


@pytest.mark.parametrize("shift,model", [(2, "M5"), (-2, "M8")])
def test_diagonal_fft_count_and_full_kinetics(tmp_path, monkeypatch, shift, model):
    t, files = _adaptive(tmp_path, shift, model)
    _average(t, files)
    fft = np.fft.fft
    columns = []

    def record(a, *args, **kwargs):
        if a.ndim == 2:
            columns.append(a.shape[0])
        return fft(a, *args, **kwargs)

    monkeypatch.setattr(np.fft, "fft", record)
    report = verify_cell_green(t, files, _NODES, _WEIGHTS, _SAMPLES)
    assert report["diagonal_dispersion"] and report["dispersion_pairs"] == 3
    # Три класса в двух кольцах, один просмотр всех энергий каждого кольца.
    assert sum(columns) == 3*3*len(_NODES)
    assert report["source_scan_work"] == 4*2*5*3*4
    assert report["max_error"] < 2e-13
    assert [(r["e"], r["k"]) for r in report["samples"]] == _SAMPLES


def test_diagonal_sigma_keeps_exterior_and_clears_previous_block():
    n = np.eye(3)[:, :, None]*np.arange(5)
    p = .25*n
    rows = np.arange(-4, 10)
    out = np.full((len(rows), 3, 3), 9.+7.j)
    for phase in (0., -.38, .23):
        full = _sigma(n, p, rows, 3, 16, 2, phase=phase)
        reduced = _sigma(n, p, rows, 3, 16, 2, phase=phase, out=out, diagonal=True)
        np.testing.assert_array_equal(reduced, full)


def test_automatic_selection_and_source_scan_are_budgeted_before_read(tmp_path, monkeypatch):
    t, files = _adaptive(tmp_path, 2, "M8")
    points, *_, cost = _plan(t, files, None, 5, 2**20, 2**32)
    explicit = _plan(t, files, points, 5, 2**20, 2**32)[-1]
    assert cost["estimated_work"] == explicit["estimated_work"] + 4*5*2 + 3*5
    monkeypatch.setattr("qcl_negf_results.modular_cell_green._diagonal_sources",
                        lambda *_: pytest.fail("unexpected scan"))
    with pytest.raises(ValueError, match="work budget"):
        _plan(t, files, None, 5, 2**20, cost["estimated_work"]-1)
    monkeypatch.setattr("qcl_negf_results.modular_green._selection", lambda *_: pytest.fail("unexpected peak"))
    with pytest.raises(ValueError, match="work budget"):
        _plan(t, files, None, 5, 2**20, 1)


@pytest.mark.parametrize("name,i,j", [("used_n", 1, 0), ("used_p", 0, 2), ("both", 2, 1)])
def test_one_exact_nonzero_outside_sampled_class_forces_full(tmp_path, name, i, j):
    t, files = _adaptive(tmp_path, 2, "M8")

    def plan(limit=2**32):
        return _plan(t, files, [(1, 0)], 5, 2**20, limit)[-1]

    before = plan()
    # Энергия 4 вне выбранного класса. Малые элементы и взаимное
    # сокращение n+p не разрешают сокращать число БПФ.
    if name == "both":
        files["used_n"][i, j, 4, 0] = 1.j
        files["used_p"][i, j, 4, 0] = -1.j
    else:
        files[name][i, j, 4, 0] = 1.e-300j
    after = plan()
    assert not after["diagonal_dispersion"] and after["dispersion_pairs"] == 6
    with pytest.raises(ValueError, match="work budget"):
        plan(before["estimated_work"])
    t["model"]["covariance"] = "full"
    assert after["estimated_work"] == plan()["estimated_work"] + after["source_scan_work"]


def test_255_phases_need_actual_zero_proof(tmp_path):
    # Только план. Исходные данные двух инжекций занимают одну матрицу 11×11.
    t, _ = _adaptive(tmp_path, 2, "M5")
    t["operator"]["periods"] = t["configuration"]["bdd_periods"] = 9
    t["axes"].update(nz=11, ne=3585, nk=4, en=range(3585))
    shape = (11, 11, 3585, 4)
    files = {key: SimpleNamespace(shape=shape) for key in ("G", "L", "P", "used_n", "used_p")}
    files.update(face_current=SimpleNamespace(shape=(12, 3585, 4)), used_U=SimpleNamespace(shape=(11,)))

    def plan(limit=2**32):
        return _plan(t, files, [(17, 0), (215, 0)], 255, 128*2**20, limit)[-1]

    with pytest.raises(ValueError, match="work budget"):
        plan()
    dense = plan(2**33)
    files["used_n"] = files["used_p"] = np.broadcast_to(np.eye(11, dtype=complex)[:, :, None, None], shape)
    checked = plan()
    assert checked["estimated_work"] < 2**32 < dense["estimated_work"]
    assert checked["blocks_solved"] == dense["blocks_solved"] == 255*1900
    assert plan(checked["estimated_work"]) == checked
    with pytest.raises(ValueError, match="work budget"):
        plan(checked["estimated_work"]-1)
