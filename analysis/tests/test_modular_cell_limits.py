"""Пилотная мера. Независимые проверки через прямую систему 2×2 и точную линию."""
import json
import math
from copy import deepcopy

import numpy as np
import pytest
from test_modular_cell_mass import _point

from qcl_negf_results import modular_cell_limits as limits
from qcl_negf_results.modular_cell_candidates import _modes
from qcl_negf_results.modular_cell_panels import panel_layout, panel_rules


def _case(model="M8", *, plan=None, centre=True):
    t, direct, low, high, pi = _point(model, step=math.pi, ne=3)
    if plan is None:
        plan = panel_rules([-.5, .5], [15], 5) if centre else panel_rules([-.5, .125, .5], [7, 7], 5)
    nz, _, ne, nk = high.shape
    values = np.zeros((nz+1, ne, nk, len(plan.low)), order="F")
    moments = {f"{key}_m{i}": np.zeros_like(high) for i in (1, 2) for key in ("low", "high")}
    return (t, low, high, moments, direct, values, plan), float(np.linalg.norm(pi))


def _set(args, scale, h, sample, *, pos=(0, 0, 0), l=None):
    _, low, high, moments, direct, values, plan = args
    z, e, k = pos
    for label, mass, row in (("low", low, l if l is not None else h), ("high", high, h)):
        mass[z, z, e, k] = scale*row[0]
        for i in (1, 2):
            moments[f"{label}_m{i}"][z, z, e, k] = scale*row[i]
    for j, (x, _) in enumerate(plan.low):
        v = float(sample(2*x))*scale
        values[z, e, k, j] = v
        values[-1, e, k, j] = np.add.accumulate(values[:-1, e, k, j])[-1]
        if x == 0.:
            direct["L"][z, z, e, k] = direct["P"][z, z, e, k] = v


def _checked(args, scale):
    for v in (args[1], args[2], *args[3].values(), *args[4].values(), args[5]):
        v.flags.writeable = False
    summary = limits.cell_limits(*args, scale=scale)
    out = limits.verify_cell_limits(*args, summary, scale=scale)
    json.dumps(out, allow_nan=False)
    assert out["verification"] and not out["coverage_verified"]
    assert not out["rounding"]
    assert {k: out[k] for k in summary} == summary
    return summary


@pytest.mark.parametrize("model", ["E0", "M5", "M8", "M10"])
@pytest.mark.parametrize("offset", [0., .02])
def test_weight_bound_matches_direct_inverse_and_residual_positivity(model, offset, monkeypatch):
    args, scale = _case(model)
    m = np.array([1.1, .07, .42])
    d = np.array([offset, .5*offset, .25*offset])
    _set(args, scale, m, lambda t: 3.+t, l=m+d, pos=(1, 2, 1))
    result = _checked(args, scale)
    assert result["invalid"] == 0
    assert not result["gap"]["flag"]
    eps = 4*128*math.ulp(1.)*max(1., *abs(m))
    delta = max(d[0]+d[1], d[1]+d[2])+eps
    upper = np.array([[m[0], m[1]], [m[1], m[2]]])+np.eye(2)*delta
    beta = m[0]-m[2]+d[0]+d[2]+eps
    active = set()
    for (x, _), row in zip(args[-1].low, result["limits"], strict=True):
        assert (row["e"], row["k"], row["component"]) == (3, 2, 2)
        t = 2*x
        q = np.array([1., t])
        a = 1./(q @ np.linalg.solve(upper, q))
        b = beta/(1.-t*t)
        active.add("hankel" if a < b else "edge")
        alpha = row["cap"]*row["value"]
        assert row["value"] == pytest.approx(3.+t)
        assert alpha == pytest.approx(min(a, b), rel=5.e-15)
        assert np.linalg.eigvalsh(upper-alpha*np.outer(q, q))[0] >= -2.e-15
        assert beta-alpha*(1.-t*t) >= -2.e-15
    assert active == {"hankel", "edge"}
    monkeypatch.setattr(limits, "_ELEMENTS", 1)
    assert _checked(args, scale) == result


@pytest.mark.parametrize("width", [.001, 1.])
def test_one_exact_lorentzian_and_both_weights_of_its_centre(width):
    g = width
    mass = 2*math.atan(1./g)/math.pi
    exact = mass, 0., 2*g/math.pi-g*g*mass
    marks = []
    _modes(marks, 1, 1, np.array(exact).reshape(3, 1, 1), 0., 1., set())
    bounds, orders, _, _ = panel_layout(marks, 6)
    plan = panel_rules(bounds, orders, 6)
    args, scale = _case(plan=plan)
    _set(args, scale, exact, lambda t: 2*g/math.pi/(t*t+g*g))
    res = _checked(args, scale)
    j = next(i for i, (x, _) in enumerate(plan.low) if x == 0.)
    cap = res["limits"][j]["cap"]
    assert cap == pytest.approx(min(1., (mass-exact[2])*math.pi*g/2), abs=5.e-13)
    assert plan.high[plan.low_index[j]][1] < cap
    assert (plan.low[j][1] > cap) == (g < 1.)
    assert not res["gap"]["flag"]


@pytest.mark.parametrize("centre", [-.19, 0., .19])
def test_same_narrow_line_separates_overweight_from_missing_width(centre):
    plan = panel_rules([-.5, .5], [7], 5)
    args, scale = _case(plan=plan)
    g, c = .001, centre
    mass = (math.atan2(1.-c, g)+math.atan2(1.+c, g))/math.pi
    d = g*math.log(((1.-c)**2+g*g)/((1.+c)**2+g*g))/(2*math.pi)
    exact = mass, c*mass+d, (c*c-g*g)*mass+2*c*d+2*g/math.pi
    _set(args, scale, exact, lambda t: 2*g/math.pi/((t-c)**2+g*g))
    summary = _checked(args, scale)
    if c == 0.:
        assert not summary["gap"]["flag"]
        assert summary["limits"][1]["cap"] == pytest.approx(.001568797896925, rel=1.e-12)
        assert summary["limits"][1]["cap"] < dict(plan.high)[0.] < dict(plan.low)[0.]
    else:
        gap = summary["gap"]
        assert gap["flag"] and gap["lower"] == pytest.approx(.981920274266, rel=1.e-10)
        assert gap["left"] < c/2 < gap["right"]
        assert gap["phase"] == pytest.approx(exact[1]/(2*mass))
        assert min(row["cap"] for row in summary["limits"]) > .982


def test_small_hankel_complement_limits_an_off_centre_sample_far_below_the_mass():
    plan = panel_rules([-.5, .5], [7], 5)
    args, scale = _case(plan=plan)
    g = .001
    m0 = 2*math.atan(1./g)/math.pi
    _set(args, scale, (m0, 0., 2*g/math.pi-g*g*m0), lambda t: .01)
    bound = _checked(args, scale)["limits"][-1]
    assert bound["cap"] == pytest.approx(.12696257899, rel=1.e-9)
    assert bound["cap"]*bound["value"] < .002 < m0


def test_no_gap_on_a_high_only_node_but_a_true_open_interval_is_detected():
    args, scale = _case()
    plan = args[-1]
    phi = plan.high[0][0]
    assert phi not in dict(plan.low)
    _set(args, scale, (1., 2*phi, 4*phi*phi), lambda t: 0.)
    res = limits.cell_limits(*args, scale=scale)
    assert not res["gap"]["flag"]
    centre = (phi-.5)/2
    _set(args, scale, (2., 4*centre, 8*centre**2), lambda t: 0., pos=(1, 2, 0))
    res = _checked(args, scale)
    gap = res["gap"]
    assert gap["flag"] and (gap["e"], gap["k"], gap["component"]) == (3, 1, 2)
    assert (gap["left"], gap["right"]) == (-.5, phi)
    assert gap["phase"] == pytest.approx(centre)
    assert 1.999999 < gap["lower"] <= 2.
    assert all(row["cap"] == 1. for row in res["limits"])


def test_ambiguous_m0_alone_does_not_assign_a_line():
    args, scale = _case()
    _set(args, scale, (1., 0., 1./3), lambda t: .1)
    summary = _checked(args, scale)
    assert summary["invalid"] == 0 and not summary["gap"]["flag"]
    assert all(row["cap"] == 1. and row["value"] == pytest.approx(.1) for row in summary["limits"])


def test_difference_of_the_two_arcs_suppresses_a_nominal_gap():
    args, scale = _case()
    _set(args, scale, (1., .07, .07**2), lambda t: .25)
    assert limits.cell_limits(*args, scale=scale)["gap"]["flag"]
    args[3]["low_m2"][0, 0, 0, 0] = .25*scale
    assert not _checked(args, scale)["gap"]["flag"]


def test_trace_can_tighten_the_bound_when_arc_errors_cancel():
    args, scale = _case()
    for z, error in enumerate((.1, -.1)):
        _set(args, scale, (1., 0., .3), lambda t: 3., l=(1.+error, 0., .3), pos=(z, 1, 1))
    summary = _checked(args, scale)
    assert all((r["e"], r["k"], r["component"]) == (2, 2, 0) for r in summary["limits"])
    assert all(r["value"] == pytest.approx(6.) for r in summary["limits"])


def test_invalid_cell_does_not_hide_other_cells_and_negative_minimum_disables_it():
    args, scale = _case()
    _set(args, scale, (1., .5, .1), lambda t: 100.)  # Ханкель не положителен
    _set(args, scale, (1., 0., .5), lambda t: -1. if t < -.5 else 100., pos=(0, 1, 0))
    _set(args, scale, (1., 0., .3), lambda t: 100., l=(1., 0., 1.5), pos=(1, 2, 0))
    _set(args, scale, (1., -.06, .06**2), lambda t: 2., pos=(1, 2, 1))
    res = _checked(args, scale)
    assert res["invalid"] == 6
    assert res["gap"]["flag"] and res["gap"]["component"] == 2
    assert all((r["e"], r["k"], r["component"]) == (3, 2, 2) for r in res["limits"])


def test_no_valid_component_keeps_the_first_signed_sample_without_a_flag():
    args, scale = _case()
    nz, _, ne, nk = args[1].shape
    for z, e, k in np.ndindex(nz, ne, nk):
        _set(args, scale, (1., -.2, .04), lambda t: -1., pos=(z, e, k))
    result = _checked(args, scale)
    assert result["invalid"] == (nz+1)*ne*nk
    assert result["gap"]["phase"] == -.1
    assert not result["gap"]["flag"] and result["gap"]["lower"] == 0.
    for item in result["limits"]:
        assert item == {"cap": 1., "value": -1., "e": 1, "k": 1, "component": 1}


def test_a_pilot_with_the_same_total_but_mismatched_panel_measures_is_rejected():
    args, scale = _case(centre=False)
    plan = args[-1]
    saved = limits.cell_limits(*args, scale=scale)
    low = list(plan.low)
    x, w = low[0]
    y, v = low[-1]
    low[0], low[-1] = (x, w+.01), (y, v-.01)
    with pytest.raises(ValueError, match="panel width"):
        limits.verify_cell_limits(*args[:-1], plan._replace(low=tuple(low)), saved, scale=scale)


@pytest.mark.parametrize("v", [-math.ulp(1.), 0., 1.e-16])
def test_tiny_pilot_and_singular_hankel_are_not_a_zero_weight(v):
    args, scale = _case()
    _set(args, scale, (1., 0., 0.), lambda t: v)
    result = _checked(args, scale)
    assert result["invalid"] == 0
    for row in result["limits"]:
        assert row["cap"] == 1.
        assert row["value"] == v*scale/scale
        assert (row["k"], row["e"], row["component"]) == (1, 1, 1)


def test_first_minimum_in_kinetic_order_including_exact_tie_with_trace():
    args, scale = _case()
    for pos in ((0, 0, 1), (2, 2, 0)):
        _set(args, scale, (1., 0., .25), lambda t: 3., pos=pos)
    saved = _checked(args, scale)
    assert all((r["k"], r["e"], r["component"]) == (1, 3, 3) for r in saved["limits"])
    for component in (0, 1):
        copy = deepcopy(saved)
        copy["limits"][0].update(k=2, e=1, component=component)
        with pytest.raises(ValueError, match="stronger cap"):
            limits.verify_cell_limits(*args, copy, scale=scale)


def test_exact_centre_only_when_present_in_pilot():
    args, scale = _case(centre=False)
    _set(args, scale, (1., 0., .25), lambda t: 4.)
    reduced = (*args[:4], None, *args[5:])
    saved = limits.cell_limits(*reduced, scale=scale)
    assert limits.verify_cell_limits(*reduced, saved, scale=scale)["verification"]
    args, scale = _case()
    _set(args, scale, (1., 0., .25), lambda t: 4.)
    saved = limits.cell_limits(*args, scale=scale)
    args[4]["P"][0, 0, 0, 0] += 1.e-14
    with pytest.raises(ValueError, match="centre"):
        limits.verify_cell_limits(*args, saved, scale=scale)


def test_altered_centre_is_detected_even_when_its_trace_and_all_limits_are_unchanged():
    args, scale = _case()
    _set(args, scale, (1., 0., .3), lambda t: 1.e3)
    for z in (0, 1):
        _set(args, scale, (1., 0., .3), lambda t: .1, pos=(z, 1, 0))
    saved = limits.cell_limits(*args, scale=scale)
    j = next(i for i, (x, _) in enumerate(args[-1].low) if x == 0.)
    args[5][0, 1, 0, j] += .01
    args[5][1, 1, 0, j] -= .01
    with pytest.raises(ValueError, match="centre"):
        limits.verify_cell_limits(*args, saved, scale=scale)


def test_reconstructed_nodes_can_differ_by_one_ulp_without_changing_the_witness():
    args, scale = _case()
    _set(args, scale, (1., 0., .3), lambda t: 5.)
    plan = args[-1]
    idx = plan.low_index[0]
    low, high = list(plan.low), list(plan.high)
    assert low[0][0] == high[idx][0] < 0.
    x = math.nextafter(low[0][0], 0.)
    low[0], high[idx] = (x, low[0][1]), (x, high[idx][1])
    recorded = plan._replace(low=tuple(low), high=tuple(high))
    saved = limits.cell_limits(*args[:-1], recorded, scale=scale)
    checked = limits.verify_cell_limits(*args, saved, scale=scale)
    assert checked["verification"] and checked["limits"][0]["cap"] == pytest.approx(saved["limits"][0]["cap"])


def test_different_functions_tied_at_a_noncentral_node_have_an_uncertain_minimum():
    args, scale = _case()
    node = 2*args[-1].low[0][0]
    eps = 512*math.ulp(1.)
    for j, first in enumerate((.1, -.1)):
        upper = np.array([[1.+eps, first], [first, .4+eps]])
        q = np.array([1., node])
        target = 5./(q @ np.linalg.solve(upper, q))
        _set(args, scale, (1., first, .4), lambda t, target=target: target if t == node else 0., pos=(j, j, 0))
    saved = limits.cell_limits(*args, scale=scale)
    checked = limits.verify_cell_limits(*args, saved, scale=scale)
    assert checked["limits"][0]["cap"] == pytest.approx(.2)
    assert not checked["verification"] and checked["rounding"] == ["cap"]


def test_two_nearly_tied_gaps_get_an_explicit_rounding_failure():
    args, scale = _case()
    plan = args[-1]
    t = plan.high[0][0]+plan.high[1][0]
    for j, sign in enumerate((1., -1.)):
        _set(args, scale, (1., sign*t, t*t), lambda u: 0., pos=(0, 2, j))
    saved = limits.cell_limits(*args, scale=scale)
    checked = limits.verify_cell_limits(*args, saved, scale=scale)
    assert checked["gap"]["flag"] and not checked["verification"] and checked["rounding"] == ["gap"]


@pytest.mark.parametrize("field", ["shape", "dtype", "trace", "nonfinite", "imag", "scale", "nesting",
                                    "cap", "value", "location", "phase", "gap", "invalid", "sign", "count"])
def test_corrupt_pilot_contour_or_signed_witness_is_rejected(field):
    args, scale = _case()
    _set(args, scale, (1., .08, .08**2), lambda t: 5.)
    saved = limits.cell_limits(*args, scale=scale)
    assert saved["gap"]["flag"]
    if field == "shape":
        args = (*args[:5], args[5].transpose(0, 2, 1, 3), args[6])
    elif field == "dtype":
        args = (*args[:5], args[5].astype(np.float32), args[6])
    elif field == "trace":
        args[5][-1, -1, -1, -1] += .1
    elif field == "nonfinite":
        args[5][0, 1, 1, 0] = math.inf
    elif field == "imag":
        args[1][0, 0, -1, 0] = 1j
    elif field == "scale":
        scale *= 1.1
    elif field == "nesting":
        args = (*args[:-1], args[-1]._replace(low_index=args[-1].low_index[::-1]))
    elif field == "cap":
        saved["limits"][0]["cap"] *= .9
    elif field == "value":
        saved["limits"][0]["value"] *= 1.001
    elif field == "location":
        saved["limits"][0]["component"] = True
    elif field == "phase":
        saved["gap"]["phase"] += .001
    elif field == "gap":
        saved["gap"]["lower"] *= .95
    elif field == "invalid":
        saved["invalid"] += 1
    elif field == "sign":
        saved["gap"]["flag"] = False
    else:
        saved["limits"].pop()
    with pytest.raises(ValueError):
        limits.verify_cell_limits(*args, saved, scale=scale)
