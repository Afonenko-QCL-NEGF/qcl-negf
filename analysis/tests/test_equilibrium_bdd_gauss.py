"""Квадратура в x = (k/kmax)² на открытой цепи БДД."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pytest
from test_equilibrium_bdd_export import _model_bdd, _publish, _state, _verify

from qcl_negf_results import equilibrium as eq
from qcl_negf_results.equilibrium_bdd_field import _card_options
from qcl_negf_results.equilibrium_matsubara_sources import _pairs


def _analytic(orders):
    # Независимые формулы на [-1, 1] для порядков 1, 2 и 3.
    d, q = 1/math.sqrt(3), math.sqrt(3/5)
    rule = {1: ((0.,), (2.,)), 2: ((-d, d), (1., 1.)), 3: ((-q, 0., q), (5/9, 8/9, 5/9))}
    edges = [0., 1/36, 1/9, 1/4, 1.]
    x, w = [], []
    for a, b, order in zip(edges[:-1], edges[1:], orders, strict=True):
        nodes, weights = rule[order]
        x.extend((a+b)/2 + (b-a)*t/2 for t in nodes)
        w.extend((b-a)*y/2 for y in weights)
    return edges, orders, np.array(x), np.array(w)


@pytest.mark.parametrize("orders", [[1, 1, 1, 1], [1, 2, 1, 3], [2, 2, 2, 3], [3, 3, 3, 3]])
def test_panel_moments_and_first_ring_angles(orders):
    edges, _, x, w = _analytic(orders)
    kmax = .6
    k, wk = eq._radial(dict(gauss_edges=edges, gauss_orders=orders, rings=sum(orders), kmax_nm_inv=kmax))
    assert 0 < k[0] < k[-1] < kmax and min(wk) > 0
    np.testing.assert_allclose(k, kmax*np.sqrt(x), rtol=2e-15)
    np.testing.assert_allclose(wk, kmax**2/(4*math.pi)*w, rtol=2e-15)
    i = 0
    for a, b, order in zip(edges[:-1], edges[1:], orders, strict=True):
        part = slice(i, i+order)
        for power in range(2*order):
            actual = wk[part] @ ((k[part]/kmax)**(2*power))
            expected = kmax**2/(4*math.pi)*(b**(power+1)-a**(power+1))/(power+1)
            assert math.isclose(actual, expected, rel_tol=5e-15)
        i += order
    # Для k₁ > 0 требуется весь набор углов даже при i = j = 1.
    for count, midpoints in ((64, False), (32, True)):
        i, j, transfer = next(_pairs(k, count, midpoints=midpoints))
        assert i == j == 0 and len(transfer) == count
        angles = np.arange(count)*math.pi/count
        phi = angles+math.pi/(2*count) if midpoints else 2*angles
        np.testing.assert_allclose(transfer**2, 2*k[0]**2*(1-np.cos(phi)), atol=1e-17)
        assert np.count_nonzero(transfer == 0) == (0 if midpoints else 1)


@pytest.mark.parametrize("invalid", [
    {"gauss_edges": [0., 1.]}, {"gauss_orders": [2]},
    {"gauss_edges": [], "gauss_orders": []},
    {"gauss_edges": [False, 1.], "gauss_orders": [2]},
    {"gauss_edges": [0., 1.], "gauss_orders": [2.]},
    {"gauss_edges": [0., 1.], "gauss_orders": [3]},
    {"gauss_edges": [0., .5, 1.], "gauss_orders": [0, 2]},
    {"gauss_edges": [0., .5], "gauss_orders": [2]},
])
def test_bad_gauss_card(invalid):
    with pytest.raises(ValueError, match="Gauss panels"):
        eq._radial(dict(rings=2, kmax_nm_inv=.6, **invalid))


def test_degenerate_last_panel():
    with pytest.raises(ValueError, match="Gauss radial measure"):
        eq._radial(dict(rings=4, kmax_nm_inv=.6, gauss_edges=[0., math.nextafter(1., 0.), 1.],
                        gauss_orders=[2, 2]))


def test_public_gauss_bdd_and_interior_nodes(tmp_path):
    with TemporaryDirectory(dir=tmp_path) as folder:
        root = Path(folder)
        args = _model_bdd(root, gauss=_analytic([2, 2, 2, 3]))
        t, cfg, _, files, *_ = args
        _state(*args)
        _publish(root, t, files)
        result = _verify(root)
        field = result["continuation"]
        assert field["replay"]["checked_blocks"] == 9*882
        assert field["replay"]["r_sigma"] < 1e-12
        assert field["numerical_free_count"] == 8 and field["physical_validation"] == "pending"
        with pytest.raises(ValueError, match="Gauss panels"):
            _card_options({k: v for k, v in cfg.items() if k != "gauss_edges"})
        p = t["passport"]
        with pytest.raises(ValueError, match="Gauss radial measure"):
            eq._measure(cfg, dict(p, k_nm_inv=[0.] + p["k_nm_inv"][1:]))
        with pytest.raises(ValueError, match="Gauss radial measure"):
            eq._measure(cfg, dict(p, k_nm_inv=p["k_nm_inv"][:-1] + [cfg["kmax_nm_inv"]]))
        with pytest.raises(ValueError, match="Gauss radial measure"):
            eq._measure(cfg, dict(p, radial_weights=np.array(p["radial_weights"])*(1+5e-14)))
        with pytest.raises(ValueError, match="quadrature method"):
            eq._measure(cfg, dict(p, radial_method="annular"))
