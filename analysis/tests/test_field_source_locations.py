"""Localization of the three residuals on a common, physically shifted axis."""
import json

import numpy as np
import pytest

from qcl_negf_results.equilibrium_quadrature import verify_quadrature
from qcl_negf_results.field_source_locations import SourceLocations
from test_equilibrium_quadrature import _case


def _passport():
    return {"energy_meV": [-2., 0., 2., 4., 6.], "k_nm_inv": [0., .1], "lo_steps": 2}


def test_shift_sign_links_different_centers_without_renormalizing_halves():
    loc = SourceLocations(5, 2)
    # Two halves of [2,4] belong to centers 2 and 3. Their largest
    # contribution and the largest *relative* error are one LO apart.
    right = np.array([[1., 1., 4.], [0., 4., 4.], [9., 100., 169.],
                      [0., 9., 9.], [1., 4., 9.]])
    left = np.array([[0., 4., 4.], [0., 1., 1.], [0., 1., 1.],
                     [4., 64., 100.], [0., 4., 4.]])
    loc.add(0, .25, .6, 1, 0, 1., right)
    loc.add(0, -.25, .4, 0, 0, 2., left)
    total = np.zeros((3, 3))
    total[0] = .15*right.sum(axis=0)+.4*left.sum(axis=0)
    report = loc.report(_passport(), total, np.array([2., 0., 0.]))
    assert report["Sp"] is report["Gamma"] is None
    sn = report["Sn"]
    peak = sn["peak_interval"]
    assert peak["index"] == 2 and peak["energy_bounds_meV"] == [2., 4.]
    assert peak["ring_index"] == 0 and peak["k_nm_inv"] == 0.
    assert peak["squared_fraction"] == pytest.approx((.15*9+.4*4)/total[0, 0])
    assert peak["r_contribution"] == pytest.approx(np.sqrt((.15*9+.4*4)/total[0, 2]))
    assert sn["peak_center"]["index"] == 3
    assert sn["peak_center"]["energy_bounds_meV"] == [3., 5.]
    assert sn["peak_relative_interval"]["index"] == 0
    assert [item["index"] for item in sn["lo_neighbors"]] == [0, 4]
    assert sn["lo_neighbors"][1]["energy_bounds_meV"] == [6., 7.]
    assert sn["outer_half_fraction"] == pytest.approx(.15/total[0, 0])
    with pytest.raises(ValueError, match="location integral"):
        loc.report(_passport(), total*2, np.array([2., 0., 0.]))


def test_tiny_branch_and_outer_neighbor_do_not_wrap_around():
    loc = SourceLocations(5, 2)
    values = np.array([[.25, 1., .25]])
    loc.add(1, -.25, .25, 0, 0, 1.e-190, values)
    loc.add(1, -.05, .25, 0, 0, 2.e-190, values)
    total = np.zeros((3, 3))
    total[1] = (.25/4+.25)*values[0]
    report = loc.report(_passport(), total, np.array([0., 2.e-190, 0.]))["Sp"]
    assert report["peak_interval"]["index"] == -1
    assert report["peak_interval"]["energy_bounds_meV"] == [-3., -2.]
    assert report["peak_interval"]["r_contribution"] == pytest.approx(.5)
    assert report["outer_half_fraction"] == pytest.approx(1.)
    assert report["r_outside_peak_and_lo"] == 0.
    assert report["intervals_to_remove_at_fixed_norm"] == 1
    neighbor, = report["lo_neighbors"]
    assert neighbor["index"] == 1 and neighbor["ring_index"] is None and neighbor["r_local"] is None
    json.dumps(report, allow_nan=False)


@pytest.mark.parametrize("factor, expected", [(.5, 1), (1.5, 2)])
def test_small_tail_survives_roundoff_in_the_total(factor, expected):
    loc = SourceLocations(5, 2)
    # The peak and its LO neighbor carry unit and negligible weight. The
    # remaining interval alone decides if masking just the peak suffices.
    values = np.zeros((5, 3))
    values[0] = [1., 1., 0.]
    values[1] = [factor*1.e-16, factor*1.e-16, 0.]
    values[2] = [1.e-24, 1.e-24, 0.]
    loc.add(0, .1, 1., 0, 0, 1., values)
    total = np.zeros((3, 3))
    total[0] = values.sum(axis=0)
    sn = loc.report(_passport(), total, np.ones(3))["Sn"]
    assert sn["r_outside_peak_and_lo"] == pytest.approx(np.sqrt(factor)*1.e-8, abs=1.e-22)
    assert sn["intervals_to_remove_at_fixed_norm"] == expected


def test_within_limit_requires_no_masking():
    loc = SourceLocations(5, 2)
    value = np.array([[1.e-18, 1., 1.]])
    loc.add(2, -.1, 1., 0, 0, 1., value)
    total = np.zeros((3, 3))
    total[2] = value[0]
    gamma = loc.report(_passport(), total, np.ones(3))["Gamma"]
    assert gamma["intervals_to_remove_at_fixed_norm"] == 0


@pytest.mark.parametrize("phase, weight", [(0., .2), (.5, .2), (-.5, .2), (.1, 0.), (.1, np.nan)])
def test_rejects_an_ambiguous_half_or_invalid_weight(phase, weight):
    with pytest.raises(ValueError, match="location measure"):
        SourceLocations(5, 2).add(0, phase, weight, 0, 0, 1., np.ones((5, 3)))


@pytest.mark.parametrize("branch, ring, start", [(-1, 0, 0), (0, -1, 0), (0, 0, -2), (0, 1, 4)])
def test_rejects_wrapping_or_truncated_blocks(branch, ring, start):
    with pytest.raises(ValueError, match="location indices"):
        SourceLocations(5, 2).add(branch, .1, .2, ring, start, 1., np.ones((2, 3)))


def test_paired_reader_keeps_the_whole_rule_denominator(tmp_path):
    t, applied, geometry = _case(tmp_path)
    out = verify_quadrature(tmp_path, t, applied, **geometry)
    for rule in out["rules"]:
        assert 0. <= rule["r_P_charge_floor"] <= rule["r_P"]+1.e-12
        for i, branch in enumerate(("Sn", "Sp", "Gamma")):
            data = rule["source_localization"][branch]
            residual = rule["r_source_n_p_gamma"][i]
            if residual == 0:
                assert data is None
                continue
            for entry in (data["peak_interval"], data["peak_center"], *data["lo_neighbors"]):
                assert entry["r_contribution"] == pytest.approx(residual*np.sqrt(entry["squared_fraction"]))
    assert out["physical_validation"] == "pending" and out["source_status"] == "mismatch"
