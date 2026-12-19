"""Контроль масс независимо от положения атомов внутри ячеек."""
import numpy as np
import pytest

from qcl_negf_results.equilibrium_bdd_cells import _interval, cell_mass_bounds, cell_mass_report


def _upper(n, height, positions, weights):
    z = np.arange(n)+.5+1j*height
    return (1/(z[:, None]-positions)) @ weights


@pytest.mark.parametrize("y", [1., 1.5, 5.75])
def test_positive_measure_with_edges_and_exterior(y):
    n = 129
    rng = np.random.default_rng(59)
    m = rng.random((n+2, 4))**3
    m /= m.sum(axis=0)
    hg = np.column_stack([
        _upper(n, y, np.r_[np.arange(n)+phase, -.1, n+1], m[:, i])
        for i, phase in enumerate([0., .5, 1., rng.random(n)])
    ])
    r = cell_mass_bounds(m[:n], hg, y, -44, 2.)
    assert r["bound"] == r["violated"] == 0 and r["worst"] is None


def test_displaced_peaks_both_directions_and_weights():
    n, y = 400, 5.75
    hg = _upper(n, y, np.array([80.5, 300.5]), np.eye(2))
    m = np.zeros((n, 2))
    m[80, 1] = m[300, 0] = 1.
    r = cell_mass_bounds(m, hg, y, -100, .75)
    assert r["violated"] == r["cells"] == 2
    assert 1.49 < r["remove"] <= 1.5 and 1.49 < r["insert"] <= 1.5
    assert r["bound"] == pytest.approx(r["remove"]+r["insert"])
    w = r["worst"]
    actual = [80, 300][w["cell"]]
    index = (380-actual if w["direction"] == "remove" else actual)-100
    assert -99 <= w["first"] <= index <= w["last"] <= 298
    assert cell_mass_bounds(m, hg, y, -100, 1.5)["bound"] == pytest.approx(2*r["bound"])
    summary = cell_mass_report([r], dict(y=y, first=-100, length=400))
    assert summary["diagnostic_only"] and summary["lag"] == 1
    assert summary["bound"] == r["bound"] and summary["quantity"] == "spectral_mass"


def test_interval_matches_all_off_diagonal_and_singleton_choices():
    rng = np.random.default_rng(103)
    a, b = rng.normal(size=(2, 31, 5))
    value, first, last = _interval(a, b)
    for k in range(5):
        indices = np.triu_indices(31)
        i = (a[indices[0], k]+b[indices[1], k]).argmax()
        assert (first[k], last[k]) == (indices[0][i], indices[1][i])
        assert value[k] == a[first[k], k]+b[last[k], k]


def test_unsupported_filter_or_damaged_axis():
    m = np.ones((8, 2))/8
    with pytest.raises(ValueError, match="cell rule"):
        cell_mass_bounds(m, m, .5, -2, 1.)
    with pytest.raises(ValueError, match="cell arrays"):
        cell_mass_bounds(m, m[:, :1], 5., -2, 1.)
    with pytest.raises(ValueError, match="cell arrays"):
        cell_mass_bounds(m, m*np.nan, 5., -2, 1.)
