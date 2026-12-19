import numpy as np
import pytest

from qcl_negf_results.equilibrium_sources import check_source_residuals
from qcl_negf_results.source_residuals import source_alignment, source_broadening, source_residuals


GRID = dict(energy_meV=[-2., 0., 1.], k_nm_inv=[0., .1],
            energy_weights=[1., 2., .5], radial_weights=[.25, 1.])


def test_packed_residual_matches_dense_frobenius_and_reads_mapped_channel(tmp_path):
    # The two sides can cancel after contraction. Their residuals remain distinct.
    path = tmp_path / "source.bin"
    x = np.zeros((4, 2, 3, 2))
    y = np.memmap(path, mode="w+", dtype="<f8", shape=x.shape + (2,), order="F")
    y[..., 0] = np.nan
    y[..., 1] = 0.
    y[:, 0, 0, 0, 1] = [1., 2., 3., 4.]
    y[0, 0, 1, 1, 1] = 2.
    y[1, 0, 2, 1, 1] = 1.
    y[0, 1, 1, 1, 1] = 2.
    x[0, 1, 1, 1] = 3.
    fresh = np.memmap(path, mode="r", dtype="<f8", shape=y.shape, order="F")[..., 1]
    branches = source_residuals(x, fresh, **GRID, block_size=1)
    n, p = branches["Sn"], branches["Sp"]
    dense = np.array([[1., 3.+4.j], [3.-4.j, 2.]])
    area = np.outer(GRID["energy_weights"], GRID["radial_weights"])
    expected = area * np.array([[np.linalg.norm(dense)**2, 0.], [0., 4.], [0., 1.]])
    np.testing.assert_array_equal(n.area, area)
    np.testing.assert_allclose(n.squared, expected)
    np.testing.assert_allclose(n.fraction, expected / expected.sum())
    assert n.norm == pytest.approx(np.sqrt(expected.sum()))
    assert n.relative == 1.
    assert n.indices.tolist() == [[0, 0], [1, 1]]
    assert n.covered_fraction == pytest.approx(expected[:2].sum() / expected.sum())
    assert p.norm == pytest.approx(np.sqrt(2.))
    assert p.fresh_norm == pytest.approx(np.sqrt(8.))
    assert p.relative == pytest.approx(.5)
    assert p.indices.tolist() == [[1, 1]]
    gamma = source_broadening(x, fresh, **GRID, block_size=1)
    expected[1, 1] = area[1, 1] * (2.-1.)**2
    np.testing.assert_allclose(gamma.squared, expected)
    assert gamma.fresh_norm**2 == pytest.approx(expected.sum()+area[1, 1]*(4.**2-1.))


def test_site_ifr_uses_only_15_diagonals_and_seven_complex_pairs():
    a = np.zeros((29, 2, 3, 2))
    b = a.copy()
    b[[14, 15, 28], 0, 1, 1] = [3., 4., 5.]
    result = source_residuals(a, b, packing="ifr_site", **GRID)
    assert result["Sn"].squared[1, 1] == pytest.approx(2*(9+2*(16+25)))
    np.testing.assert_equal(source_broadening(a, b, packing="ifr_site", **GRID).squared,
                            result["Sn"].squared)
    with pytest.raises(ValueError, match="Hermitian"):
        source_residuals(a, b, **GRID)
    with pytest.raises(ValueError, match="29"):
        source_residuals(a[:4], b[:4], packing="ifr_site", **GRID)


def test_zero_reference_and_exact_zero_difference():
    a = np.zeros((1, 2, 3, 2))
    b = a.copy()
    a[0, 0, 2, 1] = 1.
    result = source_residuals(a, b, **GRID)
    assert result["Sn"].relative is None
    assert result["Sn"].covered_fraction == 1.
    assert source_broadening(a, b, **GRID).relative is None
    for r in (result["Sp"], source_residuals(a, a, **GRID)["Sn"], source_broadening(b, b, **GRID)):
        assert r.relative == r.norm == r.covered_fraction == 0.
        assert r.indices.shape == (0, 2)
        assert not r.fraction.any()


def test_reader_separates_broadening_peak_from_branch_peaks_and_retarded_residual():
    x = np.zeros((1, 2, 3, 2, 2))
    y = x.copy()
    x[0, 1, 1, 1, 0] = y[0, 0, 1, 1, 0] = 100.
    y[0, :, 0, 0, 0] = [1., 2.]
    # The second channel is identically zero. Column 0 belongs to a separate check.
    report = [[7., 1., np.sqrt(2*100**2+1)], [0., 0., 0.]]
    data = check_source_residuals(x, y, labels=["II", "LA"], reported=report, **GRID)
    for side in ("Sn", "Sp"):
        assert data["II"][side]["peak"]["energy_index"] == 1
    gamma = data["II"]["Gamma"]
    assert gamma["norm"] == pytest.approx(1.5)
    assert gamma["relative"] == pytest.approx(1.5/np.sqrt(2*100**2+1.5**2))
    assert gamma["peak"]["energy_index"] == 0
    assert gamma["peak"]["alignment"]["cosine"] == 1.
    assert gamma["nodes_for_90_percent"] == 1
    assert data["LA"]["Gamma"]["peak"] is None
    assert data["LA"]["Gamma"]["relative"] == 0.
    report[0][1] += .1
    with pytest.raises(ValueError, match="II Sn"):
        check_source_residuals(x, y, labels=["II", "LA"], reported=report, **GRID)


def test_broadening_differences_precede_sum_and_exact_transfer_has_no_peak():
    x = np.zeros((1, 2, 3, 2))
    y = x.copy()
    x[0, 1, 1, 1] = y[0, 0, 1, 1] = 100.
    gamma = source_broadening(x, y, **GRID)
    assert gamma.norm == gamma.relative == 0.
    assert gamma.indices.size == 0
    x[0, 1, 0, 1] = y[0, 1, 0, 1] = 2.**56
    y[0, 0, 0, 1] = 1.
    assert source_broadening(x, y, **GRID).norm == 1.


def test_ties_use_grid_order_and_full_coverage_keeps_small_nonzero_nodes():
    x = np.zeros((1, 2, 3, 2))
    y = x.copy()
    y[0, 0, 0] = [2., 1.]
    half = source_residuals(x, y, coverage=.5, **GRID)["Sn"]
    assert half.indices.tolist() == [[0, 0]]
    assert half.covered_fraction == .5
    y[0, 0, 2, 1] = 1e-14
    full = source_residuals(x, y, coverage=1, **GRID)["Sn"]
    assert full.indices.tolist() == [[0, 0], [0, 1], [2, 1]]
    assert full.covered_fraction == 1.


@pytest.mark.parametrize("bad", [
    dict(energy_meV=[0., 0., 1.]), dict(energy_meV=[0., np.nan, 2.]),
    dict(k_nm_inv=[-.1, .1]), dict(k_nm_inv=[.2, .1]), dict(k_nm_inv=[0.]),
    dict(energy_weights=[1., 2.]), dict(radial_weights=[[1., 2.]]),
    dict(radial_weights=[0., 1.]), dict(radial_weights=[-1., 1.]),
    dict(energy_weights=[1., 2., np.inf]), dict(energy_weights=[1j, 1., 2.]),
    dict(radial_weights=[True, False]), dict(energy_weights=[1e308]*3, radial_weights=[2., 1.]),
    dict(coverage=0.), dict(coverage=True), dict(coverage=1.1), dict(coverage=np.nan),
    dict(block_size=False), dict(block_size=0), dict(block_size=.5), dict(packing="unknown"),
])
def test_invalid_measure_or_policy(bad):
    x = np.zeros((1, 2, 3, 2))
    with pytest.raises(ValueError):
        source_residuals(x, x, **(GRID | bad))
    with pytest.raises(ValueError):
        source_broadening(x, x, **(GRID | bad))


def test_invalid_arrays_and_unrepresentable_norms():
    x = np.zeros((4, 2, 3, 2))
    for bad in (x[None], x[:, 0], x[:, :1], x[:0], x[:1], x.astype(complex), np.ma.masked_array(x)):
        with pytest.raises(ValueError):
            source_residuals(x, bad, **GRID)
    for value in (np.nan, np.inf, 1e308, 1e-250):
        y = x.copy()
        y[-1, -1, -1, -1] = value
        with pytest.raises(ValueError):
            source_residuals(x, y, **GRID, block_size=1)


def test_alignment_reads_only_selected_nodes_with_frobenius_weights():
    x = np.zeros((4, 2, 3, 2))
    y = x.copy()
    x[:, :, 2, 1] = [[1., 2.], [1., 2.], [0., 0.], [0., 0.]]
    y[:, :, 2, 1] = [[2., 3.], [1., 2.], [1., 0.], [0., 0.]]
    first = source_residuals(x, y, **GRID)["Sn"].indices[:1]
    x[0, 0, 0, 1] = np.nan
    result, = source_alignment(x, y, first)
    assert result == pytest.approx(dict(
        energy_index=2, ring_index=1, cosine=1/np.sqrt(3),
        gamma_relative=np.sqrt(6)/6, transverse_fraction=1/3,
        trace_fraction_applied=1/3, trace_fraction_fresh=3/8,
        trace_fraction_change=3/8-1/3))
    with pytest.raises(ValueError, match="nonfinite"):
        source_alignment(x, y, [(0, 1)])


def test_alignment_distinguishes_fixed_broadening_and_zero_sources():
    x = np.zeros((29, 2, 3, 2))
    y = x.copy()
    x[14, :, 1, 0] = [1., 2.]
    y[14, :, 1, 0] = [2., 1.]
    y[14, :, 2, 0] = [1., 2.]
    fixed, zero, common = source_alignment(x, y, [(1, 0), (0, 0), (2, 0)], packing="ifr_site")
    assert fixed["cosine"] == -1 and fixed["gamma_relative"] == 0.
    assert fixed["transverse_fraction"] is None
    assert fixed["trace_fraction_change"] == pytest.approx(1/3)
    assert all(v is None for k, v in zero.items() if not k.endswith("_index"))
    assert common["cosine"] == common["gamma_relative"] == 1.
    assert common["transverse_fraction"] == 0.
    assert common["trace_fraction_change"] is None
    assert source_alignment(x, y, [], packing="ifr_site") == []
    for bad in ([1, 0], [[0, 0, 1]], [[0, -1]], [[3, 0]], [[0, 2]], [[False, 1]], [[1., 0]]):
        with pytest.raises(ValueError):
            source_alignment(x, y, bad, packing="ifr_site")
