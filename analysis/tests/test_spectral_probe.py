import json

import numpy as np
import pytest

from qcl_negf_results.spectral_probe import probe_spectral_cell


_GRID = np.arange(-5., 6.)
_CENTER = .337172277428235
_GAMMA = .003238365122616


def _line(z, pole=_CENTER, gamma=_GAMMA):
    return (1/(z-pole+1j*gamma))[:, None, None]


def _probe(retarded=_line, **options):
    defaults = dict(state_sha256="b"*64, energies_meV=_GRID, cell=5, tolerance=1e-8)
    return probe_spectral_cell(retarded, **(defaults | options))


def _mass(pole, gamma):
    return (np.arctan((.5-pole)/gamma)-np.arctan((-.5-pole)/gamma))/np.pi


def test_two_rules_miss_the_same_line_and_the_complex_probe_detects_it():
    coarse = _probe(order=12, grading=4)
    fine = _probe()
    exact = _mass(_CENTER, _GAMMA)
    assert abs(coarse.original[0, 0]-fine.original[0, 0]) < 4e-7
    for result in (coarse, fine):
        assert exact-result.original[0, 0].real > .84
        assert result.report["gap"] > .13
        assert result.report["physical_validation"] == "pending"
        assert result.report["coverage"] == "partial" and result.report["direct_control_required"]
        json.dumps(result.report, allow_nan=False)
    # The coarser rule still has a discrepancy in the surrounding cells.
    assert coarse.report["reason"] == "window_unresolved" and coarse.replacement is None
    assert fine.report["status"] == "refined" and fine.report["complex_samples"] == 6
    assert fine.report["refined_gap"] + fine.report["tail_bound"] + fine.report["estimated_error"] < 1e-8
    assert fine.report["refined_moment_gap"] + fine.report["moment_tail_bound"] < 1e-8
    assert fine.replacement[0, 0] == pytest.approx(exact, abs=1e-10)
    t, w = np.array(fine.report["refined_phases"]), np.array(fine.report["refined_weights"])
    assert np.all(abs(t) < .5) and np.all(w > 0) and sum(w) == pytest.approx(1.)
    np.testing.assert_allclose(fine.replacement, -np.einsum("i,ijk->jk", w, _line(t).imag)/np.pi)


def test_odd_moment_detects_misplacement_invisible_to_both_mass_estimates():
    # Five positive residues solve five scalar constraints. Unit total mass,
    # exact central mass and exact K sum for each of the two rules.
    poles = np.array([_CENTER, -.3066532440928233, -.41079464851554504,
                      -.3025799078534362, -.4236997644569083])
    weights = np.array([.8054001293000796, .016455330726215727, .038168409253900984,
                        .07178402937212926, .06819210134767437])

    def retarded(z):
        return ((1/(z[:, None]-poles+1j*_GAMMA))@weights)[:, None, None]

    for order, grading in [(12, 4), (18, 3)]:
        result = _probe(retarded, order=order, grading=grading)
        assert abs(result.original.item()-weights@_mass(poles, _GAMMA)) < 1e-12
        assert result.report["gap"] < 1e-12
        assert result.report["moment_gap"] > .07
        assert result.report["status"] != "within_probe_margin"
    assert result.report["status"] == "refined"
    t, w = np.array(result.report["refined_phases"]), np.array(result.report["refined_weights"])
    ratio = ((.5-poles)**2+_GAMMA**2)/((-.5-poles)**2+_GAMMA**2)
    exact = weights@(poles*_mass(poles, _GAMMA)+_GAMMA*np.log(ratio)/(2*np.pi))
    assert -(w*t)@retarded(t).imag.ravel()/np.pi == pytest.approx(exact, abs=1e-10)


def test_rescaling_and_complex_basis_preserve_the_matrix():
    u = np.array([[1., 1j], [1j, 1.]])/np.sqrt(2.)

    def retarded(z):
        y = (z-4.)/.25
        g = np.column_stack((1/(y-_CENTER+1j*_GAMMA), 1/(y+.25+.7j)))
        return (u*g[:, None, :])@u.conj().T/.25

    result = _probe(retarded, energies_meV=4.+.25*_GRID)
    expected = u@np.diag([_mass(_CENTER, _GAMMA), _mass(-.25, .7)])@u.conj().T
    np.testing.assert_allclose(result.replacement, expected, atol=1e-10, rtol=0.)


def test_partial_evidence_and_unresolved_probes_never_give_a_replacement():
    smooth = _probe(lambda z: _line(z, 0., 1.))
    assert smooth.report["status"] == "within_probe_margin"
    assert smooth.report["coverage"] == "partial" and smooth.replacement is None
    for options in ({"radius": 0}, {"cell": 0}, {"tolerance": 1e-12}, {"reference_error": 1e-8}):
        result = _probe(**options)
        assert result.report["reason"] == "tail_or_reference" and result.replacement is None
    depth = _probe(max_depth=0)
    assert depth.report["reason"] == "depth_exhausted" and depth.replacement is None
    assert depth.report["estimated_error"] is None
    assert depth.report["failed_phase_limits"][0] < depth.report["failed_phase_limits"][1]
    # A true atom is invisible on every off-pole real sample, at every GL order.
    atom = _probe(lambda z: _line(z, gamma=0.))
    assert atom.report["status"] == "inconclusive" and atom.report["reason"] == "window_unresolved"
    assert atom.replacement is None and atom.report["gap"] > .1


@pytest.mark.parametrize("change", [
    {"cell": -1}, {"cell": 11}, {"cell": True}, {"grading": 0}, {"order": 1}, {"radius": -1},
    {"max_depth": -1}, {"tolerance": 0}, {"tolerance": np.inf}, {"reference_error": -1.},
    {"reference_error": True}, {"state_sha256": "bad"}, {"energies_meV": [0., 1., 3.], "cell": 1},
    {"energies_meV": _GRID[::-1]}, {"energies_meV": _GRID*1j}, {"energies_meV": _GRID*np.nan},
    {"energies_meV": _GRID+1e15}, {"retarded": lambda z: 0.*_line(z)},
    {"retarded": lambda z: z}, {"retarded": lambda z: _line(z)*np.nan},
    {"retarded": lambda z: -_line(z)}, {"retarded": lambda z: 2.*_line(z)},
    {"retarded": lambda z: _line(z) if np.iscomplexobj(z) else -_line(z)},
    {"retarded": lambda z: _line(z) if np.iscomplexobj(z) else _line(z)*np.eye(2)},
])
def test_refuse_invalid_inputs_and_noncausal_samples(change):
    with pytest.raises(ValueError):
        _probe(**change)
