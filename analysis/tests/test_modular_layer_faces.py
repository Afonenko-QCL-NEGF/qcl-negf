"""Все грани V843 при чтении синтетических матриц и при рестарте."""
from copy import deepcopy

import numpy as np
import pytest
from test_modular import _base, _point, _publish, _read, _sha, _toml

from qcl_negf_results.equilibrium import _E, _HBAR, _M0
from qcl_negf_results.modular import verify_modular
from qcl_negf_results.modular_phase_run import _rule


# Геометрия examples/v843-spectrum/dupont-v843.yaml. Условия и сами
# матрицы искусственные. Грани и толщины заданы независимо, в нм.
_EDGES = np.array([0., 4.4, 10.65, 11.74, 18.39, 20.67, 29.15, 30.06, 36.16])
_WIDTHS = np.array([4.4, 6.25, 1.09, 6.65, 2.28, 8.48, .91, 6.1])


def _v843(root, nz):
    cfg, _, p, axes = _base(root, nz)
    cells = np.array([1, 2, 1, 1, 1, 2, 1, 2])*(nz//11)
    assert sum(cells) == nz
    widths = np.repeat(_WIDTHS/cells, cells)
    faces = np.r_[0., np.cumsum(widths)]
    centre = widths[0]/2
    cfg.update(cells=cells, donor_center_nm=centre)
    card = _toml(cfg)
    (root/"equilibrium.toml").write_bytes(card)
    p.update(cells=cells, faces_nm=faces, required_faces_nm=_EDGES, interfaces_nm=_EDGES[:-1],
             donor_center_nm=centre, donor_centroid_nm=centre, tolerance_nm=16*np.finfo(float).eps*_EDGES[-1])
    raw = p["resolved_physics"]["physical"]
    raw["interfaces"] = [f"{z}e-9 m" for z in _EDGES[:-1]]
    masses = [.08775, .067]*4
    raw["layers"] = [dict(thickness=f"{w}e-9 m", doped=i == 0, relative_permittivity=12.9,
                          conduction_band_edge="0 eV" if i % 2 else ".2175 eV",
                          longitudinal_relative_mass=m, transverse_relative_mass=m)
                     for i, (w, m) in enumerate(zip(_WIDTHS, masses, strict=True))]
    mw = np.repeat(masses, cells)*widths
    axes.update(faces_nm=faces, links=-_HBAR**2/(_M0*_E*.2*1e-18)/(mw[:-1]+mw[1:])/
                np.sqrt(widths[:-1]*widths[1:]))
    return cfg, _sha(card), p, axes


@pytest.mark.parametrize("nz", (11, 22))
def test_v843_all_layers_before_and_after_restart(tmp_path, nz):
    first, parent = _point(tmp_path, 0, nz=nz, base=_v843)
    card, child = _point(tmp_path, -1, parent, nz=nz, base=_v843)
    for path, report in ((parent, verify_modular(first, parent)),
                         (child, verify_modular(card, child, restart=parent))):
        p = _read(path)["passport"]
        z = np.asarray(report["faces_nm"])[np.r_[0, np.cumsum(p["cells"])]]
        np.testing.assert_allclose(z[:-1], _EDGES[:-1], rtol=0., atol=p["tolerance_nm"])
        np.testing.assert_allclose(np.diff(z), _WIDTHS, rtol=0., atol=p["tolerance_nm"])
        assert abs(z[-1] - _EDGES[-1]) <= p["tolerance_nm"]

    original, next_point = _read(parent), _read(child)
    # Сдвиг каждой внутренней границы влево с компенсацией в соседнем слое.
    # Полная длина периода, число ячеек и подписи остаются согласованными.
    for i in range(1, len(_WIDTHS)):
        old = deepcopy(original)
        p = old["passport"]
        index = sum(p["cells"][:i])
        p["faces_nm"][index] -= 1.e-6
        old["axes"]["faces_nm"][index] -= 1.e-6
        p["required_faces_nm"][i] -= 1.e-6
        p["interfaces_nm"][i] -= 1.e-6
        _publish(parent, old)
        with pytest.raises(ValueError, match="faces_nm"):
            verify_modular(first, parent)
        _publish(child, dict(next_point, previous_sha256=_sha((parent/"summary.toml").read_bytes())))
        with pytest.raises(ValueError, match="restart axes"):
            verify_modular(card, child, restart=parent)
        # Смещение записано и в родителе, и в продолжении. Простое
        # сравнение двух сводок пропустило бы его.
        bad = deepcopy(next_point)
        bad.update(previous_sha256=_sha((parent/"summary.toml").read_bytes()),
                   axes=old["axes"], passport=p)
        _publish(child, bad)
        with pytest.raises(ValueError, match="faces_nm"):
            verify_modular(card, child, restart=parent)

    # Сами толщины меняются на одинаковое значение с противоположными
    # знаками. Теперь все сохранённые координаты остались исходными.
    old = deepcopy(original)
    layers = old["passport"]["resolved_physics"]["physical"]["layers"]
    layers[4]["thickness"], layers[5]["thickness"] = "2.27e-9 m", "8.49e-9 m"
    _publish(parent, old)
    with pytest.raises(ValueError, match="faces_nm"):
        verify_modular(first, parent)
    _publish(child, dict(next_point, previous_sha256=_sha((parent/"summary.toml").read_bytes())))
    with pytest.raises(ValueError, match="restart passport resolved_physics"):
        verify_modular(card, child, restart=parent)


def test_fixed_phase_faces_use_only_mesh_tolerance(tmp_path):
    _, parent = _point(tmp_path, 0, nz=11, base=_v843)
    t = _read(parent)
    t.update(request=dict(shift=0), operator=dict(rule=dict(nodes=[0.], weights=[1.], bounds=[-.5, .5])))
    _rule(t)
    t["axes"]["faces_nm"][-3] -= 2*t["passport"]["tolerance_nm"]
    with pytest.raises(ValueError, match="phase faces"):
        _rule(t)
