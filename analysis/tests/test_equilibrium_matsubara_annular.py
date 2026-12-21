"""Контроли площади по независимой полной цепи, две плотности и отказ на смешанной мере."""
import math

import numpy as np
import pytest
from test_equilibrium_matsubara import _check_data

from qcl_negf_results import equilibrium_matsubara as m
from qcl_negf_results.equilibrium_bdd_storage import _thermal
from qcl_negf_results.equilibrium_matsubara_annular import radial_rule


def _data(order):
    p = dict(k_nm_inv=[0., .25, .5], L0_m=2e-9, radial_method="annular")
    cfg = dict(matsubara_annular_order=order, rings=3)
    b = dict(annular_order=order, history=[dict(annular_order=order) for _ in range(2)],
             dyson_check=dict(min_G=.03, min_node_G=.01))
    return cfg, p, b, np.array([1., 8., 7.])/(64*math.pi)


def _chain():
    diagonal = np.array([.01, .04])[:, None]+np.outer([.1, .2], [0., .25, 1.])
    return diagonal, np.array([-.02]), (-.01, .003, -.002), 3, np.eye(2)


@pytest.mark.parametrize("order", [1, 2, 5, 16])
def test_full_open_chain(order):
    rule = radial_rule(*_data(order))
    z = np.array([.03, .04, .2])
    sigma = np.zeros((2, 2, len(z), 3, 5), complex)
    sigma[..., 3] = (-.01j*np.eye(2))[:, :, None, None]*np.arange(1, 4)
    u = np.array([.004, -.01])
    actual, check = m._invert(_chain(), u, .04, z, sigma, radial=rule)
    expected = np.zeros_like(actual)
    faces = np.array([0., .25, .75, 1.])**2
    xs, ws = np.polynomial.legendre.leggauss(order)
    low = math.inf
    for k in range(3):
        for x, w in zip(xs, ws, strict=True):
            t = ((1-x)*faces[k]+(1+x)*faces[k+1])/2
            d = np.tile([.01+.1*t, .04+.2*t]+u, 3)
            d[0] += .003
            d[-1] -= .002
            off = np.diag([-.02, -.01, -.02, -.01, -.02], 1)
            h = np.diag(d)+off+off.T
            for j, y in enumerate(z):
                full = np.linalg.inv((.04+1j*(y+.01*(k+1)))*np.eye(6)-h)
                block = full[2:4, 2:4]
                expected[:, :, j, k] += w*block/2
                low = min(low, np.linalg.eigvalsh(-block.imag).min())
    np.testing.assert_allclose(actual, expected, rtol=2e-13)
    assert check["min_node_G"] == pytest.approx(low)
    assert check["annular_order"] == order
    assert m._minimum(actual) >= low-1e-13


def test_bare_fermi_and_thermal_measures():
    rule = radial_rule(*_data(4))
    kt, mu = .04, .05
    n = m._mesh(7, 17)
    _, moment = _check_data(n, kt, False)
    z = (2*n+1)*math.pi*kt
    sigma = np.zeros((2, 2, len(z), 3, 5), complex)
    weights = np.array([1., 8., 7.])/16
    _, audit = m._invert(_chain(), np.zeros(2), mu, z, sigma, thermal=(weights, kt, moment, mu),
                         radial=rule, measure_grid="standard")
    f = audit["fermi_measure"]
    assert f["status"] == "conditional" and f["profile_L1"] <= 1e-11
    assert f["radius_source"] == "frozen_full_chain_residual" and np.shape(f["by_ring"]) == (3, 2)
    assert np.sum(f["by_ring"]) == pytest.approx(audit["bare_number"], abs=1e-11)
    np.testing.assert_allclose(audit["raw_profile"], audit["profile"], rtol=0., atol=1e-11)
    _, old = m._invert(_chain(), np.zeros(2), mu, z, sigma, thermal=(weights, kt, moment, mu))
    assert abs(old["bare_number"]-audit["bare_number"]) > 1e-4


@pytest.mark.parametrize("bad", [True, 4., 0, 129, -2, "8"])
def test_invalid_order(bad):
    with pytest.raises(ValueError, match="order"):
        radial_rule(*_data(bad))


@pytest.mark.parametrize("field", ["field_steps", "field_stride", "matsubara_contour", "gauss_edges"])
def test_mixed_route(field):
    cfg, p, b, wk = _data(4)
    cfg[field] = True
    with pytest.raises(ValueError, match="route"):
        radial_rule(cfg, p, b, wk)


def test_history_spectrum_and_boundary():
    cfg, p, b, wk = _data(4)
    with pytest.raises(ValueError, match="boundaries"):
        radial_rule(cfg, p, b, wk[::-1])
    b["dyson_check"]["min_node_G"] = .04
    with pytest.raises(ValueError, match="spectrum"):
        radial_rule(cfg, p, b, wk)
    b["dyson_check"].pop("min_node_G")
    with pytest.raises(ValueError, match="presence"):
        radial_rule(cfg, p, b, wk)
    del b["history"][0]["annular_order"]
    with pytest.raises(ValueError, match="history"):
        radial_rule(cfg, p, b, wk)
    cfg.pop("matsubara_annular_order")
    with pytest.raises(ValueError, match="history"):
        radial_rule(cfg, p, b, wk)


def test_cache_plan():
    layout = dict(dimensions=dict(cells=2, rank=2, rings=3, chain_cells=6), working_nodes=0)
    cfg = dict(max_dress=1)
    report = dict(configuration=cfg, passport=dict(acoustic=dict(shifts=1)))
    args = report, layout, dict(kernel=1), 106, 3, 3
    old = _thermal(*args)
    cfg.update(matsubara_annular_order=4)
    new = _thermal(*args)
    assert new["bare"]-old["bare"] == 16*4*(3*(6*3+12+16+2)+4)
    assert new["memory"]-old["memory"] == new["bare"]-old["bare"]
    assert new["dump"] == old["dump"]
