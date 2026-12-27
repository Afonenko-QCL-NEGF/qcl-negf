"""Малые скалярные формулы для одного кольца, без обращения прибора."""
from copy import deepcopy
import json
import math

import numpy as np
import pytest

from qcl_negf_results.modular_radial_rule import verify_radial_rule


def _quadrature(a, b, order, poles):
    if not poles:
        x, w = np.polynomial.legendre.leggauss(order)
        return a+.5*(b-a)*(x+1.), .5*w

    # Только для синтетического эталона. Проекция умножения на t на
    # полиномы с помощью QR в положительной модифицированной мере.
    x, w = np.polynomial.legendre.leggauss(16)
    u = ((np.arange(24)[:, None]+.5*(1+x))/24).ravel()
    z = (np.array(poles)-a)/(b-a)

    def denominator(t):
        return abs(np.prod(t[:, None]-z, axis=1))**2

    weight = np.tile(w/48., 24)/denominator(u)
    basis = np.polynomial.legendre.legvander(2*u-1., order-1)
    q, _ = np.linalg.qr(np.sqrt(weight[:, None])*basis)
    values, states = np.linalg.eigh(q.T@(u[:, None]*q))
    weights = weight.sum()*states[0]**2*denominator(values)
    return a+(b-a)*values, weights/weights.sum()


def _rule(segments, order, mode="rational", reason="ok"):
    width = segments[-1][1]-segments[0][0]
    r = dict(nodes=[], weights=[], poles=[], mode=mode, reason=reason, check=0., panels=[])
    for i, (a, b, poles) in enumerate(segments):
        t, w = _quadrature(a, b, order, poles)
        records = [[z.real, z.imag] for z in poles]
        r["panels"].append(dict(lo=a, hi=b, first=i*order+1, last=(i+1)*order, poles=records,
                                degree=2*(order-len(poles))-1, check=0.))
        r["nodes"].extend(t.tolist())
        r["weights"].extend((w*((b-a)/width)).tolist())
        r["poles"].extend(deepcopy(records))
    return r


@pytest.mark.parametrize("order", [2, 8, 64])
def test_common_normalized_gauss_measure_on_original_interval(order):
    rule = _rule([(.03, .42, [])], order, "gauss", "requested")
    report = verify_radial_rule(rule, .03, .42, order, "gauss", order)
    json.dumps(report, allow_nan=False)
    assert report["status"] == "checked" and not report["coverage_verified"]
    assert not report["direct_required"] and report["panels"] == 1 and report["nodes"] == order
    assert report["measure"] == pytest.approx((.42-.03)/(4*math.pi))
    assert report["check"] < 1.e-12


@pytest.mark.parametrize("why", ["incomplete_poles", "budget", "moments", "invalid_poles", "resolution"])
def test_direct_fallback_keeps_the_whole_ring_and_requires_resolution(why):
    rule = _rule([(0., 1., [])], 4, "direct", why)
    result = verify_radial_rule(rule, 0., 1., 4, "rational", 12)
    assert result["direct_required"] and result["reason"] == why and not result["coverage_verified"]
    with pytest.raises(ValueError, match="mode"):
        verify_radial_rule(rule, 0., 1., 4, "gauss", 12)
    split = _rule([(0., .3, []), (.3, 1., [])], 4, "direct", why)
    with pytest.raises(ValueError, match="mode"):
        verify_radial_rule(split, 0., 1., 4, "rational", 12)


@pytest.mark.parametrize("a,b,poles", [
    (3.0625, 3.73625, [3.198460+.017165j]),  # Локальная опора 551/516.
    (0., 1., [.28+.23j, .7+.13j]),
    (0., 1., [.49+.18j]*3),
    (0., 1., [-.05+.2j]*2),
    (0., 1., [1.01+.1j]*2),
    (0., 1., [1.1+1.e-11j]*2),
    (0., 1., [-.11+1.e-18j, -.11+2.e-18j]),
])
def test_analytic_resolvents_mixed_pairs_and_multiplicity(a, b, poles):
    rule = _rule([(a, b, poles)], 8)
    report = verify_radial_rule(rule, a, b, 8, "rational", 8)
    assert report["poles"] == len(poles) and report["mode"] == "rational"
    assert report["check"] == max(report[k] for k in ("polynomial_error", "resolvent_error", "pair_error"))
    assert report["check"] < 1.e-12 and report["repetition_error"] < 1.e-9


def test_pole_shared_across_panels_and_normalized_weights():
    p = .49+.035j
    segments = [(0., .5, [p]), (.5, .75, [p]), (.75, 1., [])]
    rule = _rule(segments, 8)
    result = verify_radial_rule(rule, 0., 1., 8, "rational", 24)
    assert result["panels"] == 3 and result["nodes"] == 24 and result["poles"] == 2
    assert result["known_tail_checks"] == 1 and result["known_tail_error"] < 1.e-9
    assert [sum(rule["weights"][i:i+8]) for i in range(0, 24, 8)] == pytest.approx([.5, .25, .25])
    with pytest.raises(ValueError, match="budget"):
        verify_radial_rule(rule, 0., 1., 8, "rational", 23)
    rule["weights"][0] += 3.e-13
    rule["weights"][8] -= 3.e-13
    with pytest.raises(ValueError, match="panel mass"):
        verify_radial_rule(rule, 0., 1., 8, "rational", 24)
    segments[1] = (.5, .75, [])
    with pytest.raises(ValueError, match="selection"):
        verify_radial_rule(_rule(segments, 8), 0., 1., 8, "rational", 24)
    segments[1] = (.5, .75, [p, p])
    with pytest.raises(ValueError, match="multiplicity"):
        verify_radial_rule(_rule(segments, 8), 0., 1., 8, "rational", 24)


def test_each_panel_passes_its_own_moments_but_misses_neighbor_tail():
    p = .36+.035j
    segments = [(0., .5, [p]), (.5, 1., [])]
    verify_radial_rule(_rule(segments[:1], 4), 0., .5, 4, "rational", 4)
    verify_radial_rule(_rule(segments[1:], 4, "gauss", "no_poles"), .5, 1., 4, "rational", 4)
    with pytest.raises(ValueError, match="tail moments"):
        verify_radial_rule(_rule(segments, 4), 0., 1., 4, "rational", 8)


def test_no_nearby_poles_allows_multiple_gauss_panels():
    rule = _rule([(0., .2, []), (.2, 1., [])], 4, "gauss", "no_poles")
    assert verify_radial_rule(rule, 0., 1., 4, "rational", 8)["panels"] == 2
    for mode, reason in (("rational", "ok"), ("gauss", "requested"), ("direct", "no_poles")):
        with pytest.raises(ValueError, match="mode"):
            verify_radial_rule(dict(rule, mode=mode, reason=reason), 0., 1., 4, "rational", 8)


def test_single_resolvent_can_pass_while_pair_fails():
    # У GL13 ошибка интеграла резольвенты <1e−9. Парный момент
    # на внешнем почти вещественном полюсе ошибается сильнее.
    r = _rule([(0., 1., [])], 13)
    p = [[1.2, 1.e-12]]
    r["poles"] = p
    r["panels"][0].update(poles=p, degree=23)
    x, w = np.array(r["nodes"]), np.array(r["weights"])
    assert abs(w@(1./(1.2-x))-math.log(6.)) < 1.e-9
    assert abs(.24*(w@(1./(1.2-x)**2))-1.) > 1.e-9
    with pytest.raises(ValueError, match="radial moments"):
        verify_radial_rule(r, 0., 1., 13, "rational", 13)


def test_single_pole_rule_cannot_be_relabelled_as_double():
    r = _rule([(0., 1., [.5+.08j])], 4)
    verify_radial_rule(r, 0., 1., 4, "rational", 4)
    r["poles"] *= 2
    r["panels"][0].update(poles=r["poles"], degree=3)
    with pytest.raises(ValueError, match="repeated pole"):
        verify_radial_rule(r, 0., 1., 4, "rational", 4)


@pytest.mark.parametrize("path,value", [
    (("nodes", 0), 0.), (("nodes", 1), 1), (("weights", 1), 0.), (("weights", 1), math.nan),
    (("mode",), "direct"), (("reason",), "no_poles"), (("check",), False), (("check",), 1.e-10),
    (("panels", 0, "lo"), 0), (("panels", 0, "hi"), .99), (("panels", 0, "first"), True),
    (("panels", 0, "last"), 7), (("panels", 0, "degree"), 12), (("panels", 0, "check"), 1.e-10),
    (("panels", 0, "poles", 0, 1), 0.), (("panels", 0, "poles", 0, 1), -1.e-3),
    (("panels", 0, "poles", 0, 1), 1.e-18), (("poles", 0, 1), 1), (("poles", 0, 0), math.inf),
])
def test_invalid_types_modes_moments_and_indices(path, value):
    rule = _rule([(0., 1., [.3+.12j])], 8)
    target = rule
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises(ValueError, match="radial"):
        verify_radial_rule(rule, 0., 1., 8, "rational", 8)


@pytest.mark.parametrize("what", ["redistribute", "sum", "order", "swap", "reported", "ellipse", "pole"])
def test_signed_changes_and_wrong_reference(what):
    r = _rule([(0., 1., [.23+.13j, .79+.09j])], 8)
    if what == "redistribute":
        r["weights"][2] += .002
        r["weights"][4] -= .002
    elif what == "sum":
        r["weights"][2] += 3.e-13
    elif what == "order":
        r["poles"].reverse()
    elif what == "swap":
        r["poles"].reverse()
        r["panels"][0]["poles"].reverse()
    elif what == "reported":
        r["check"] = r["panels"][0]["check"] = 1.e-10
    elif what == "ellipse":
        r = _rule([(0., 1., [2.+.1j])], 8)
    else:
        r["poles"][0][1] = r["panels"][0]["poles"][0][1] = .15
    with pytest.raises(ValueError, match="radial"):
        verify_radial_rule(r, 0., 1., 8, "rational", 8)


@pytest.mark.parametrize("args", [(-1., 1., 2, "gauss", 2), (0., 0., 2, "gauss", 2),
                                  (0., 1., True, "gauss", 2), (0., 1., 65, "gauss", 65),
                                  (0., 1., 2, "auto", 2), (0., 1., 2, "gauss", 2.)])
def test_invalid_requests(args):
    with pytest.raises(ValueError, match="request"):
        verify_radial_rule({}, *args)
