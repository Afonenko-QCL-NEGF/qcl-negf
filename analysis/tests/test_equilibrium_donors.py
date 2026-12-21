"""Контроль Si по пересечениям с неравномерными ячейками."""
import numpy as np
import pytest

from qcl_negf_results.equilibrium import _donor_measure


def test_donor_layer_and_sheet():
    edges = np.array([0., 21.55, 24.45, 29.61])
    faces = np.array([0., 21.55, 22.275, 22.6375, 23., 23.3625, 23.725, 24.45, 29.61])
    tol = 16*np.finfo(float).eps*edges[-1]
    cfg = dict(matsubara_grid="standard", cells=[1, 6, 1], donor_center_nm=23., donor_profile="layer")
    layers = [dict(doped=x) for x in (False, True, False)]
    p = dict(resolved_physics=dict(physical=dict(layers=layers)), donor_centroid_nm=23.,
             donor_profile="layer", sheet_cm2=4.5e10)

    def check(fractions):
        p["donor_cells_cm2"] = np.r_[0., fractions, 0.]*p["sheet_cm2"]
        _donor_measure(cfg, p, faces, edges, tol)

    correct = np.array([2, 1, 1, 1, 1, 2])/8
    sheet = [0., 0., .5, .5, 0., 0.]
    check(correct)
    with pytest.raises(ValueError, match="distribution"):
        check(np.ones(6)/6)
    with pytest.raises(ValueError, match="coverage"):
        check(sheet)
    p["donor_profile"] = "sheet"
    with pytest.raises(ValueError, match="profile"):
        check(sheet)
    cfg["donor_profile"] = "sheet"
    check(sheet)
    del p["donor_profile"], cfg["donor_profile"]
    check(sheet)
    with pytest.raises(ValueError, match="support"):
        check(correct)
