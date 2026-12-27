"""Аналитические меры для сверки отбора по двум сохранённым дугам."""
from copy import deepcopy
import json
import math

import numpy as np
import pytest

from qcl_negf_results import modular_cell_candidates as mc
from qcl_negf_results.modular_cell_history import _fejer
from qcl_negf_results.modular_cell_panels import panel_layout, panel_rules

_SCALE = math.sqrt(2.)
_EPS = math.ulp(1.)
_TAU = 128*2*_EPS*_SCALE


def _case(ne=3, nk=2, level=7):
    axes = dict(nz=2, ne=ne, nk=nk, step=.25)
    op = dict(guard_order=8, cell_level=level, quadrature="adaptive", cell_rule="resonance", cell_moments=True)
    capacity = min(4096, 8*ne*nk)
    cell = dict(rule="resonance", check="split_gauss_7_16", guard_order=8, level=level, cell_moments=True,
                candidate_capacity=capacity, candidate_bytes=2**20+16*(64*4+512*2)+1024*capacity,
                max_nodes=(1 << level)-1)
    t = dict(axes=axes, operator=op, plan=dict(cell=cell), model=dict(representation="bdd_coordinates"),
             projector_re=[1., 0., 0., 1.], projector_im=[0.]*4)
    m0 = np.zeros((2, 2, ne, nk), dtype=complex, order="F")
    moments = {f"{label}{j}": np.zeros_like(m0)
               for label in ("low_m", "high_m", "real_L", "real_P") for j in (1, 2)}
    for key in ("low_edge", "high_edge"):
        moments[key] = np.zeros((ne, nk))
    return t, m0.copy(), m0, moments


def _atom(data, t, v=(1., 0.), e=1, k=1):
    _, low, high, m = data
    mass = np.outer(v, np.conj(v))
    for name, a in (("low", low), ("high", high)):
        a[:, :, e-1, k-1] += mass
        for j in (1, 2):
            m[f"{name}_m{j}"][:, :, e-1, k-1] += mass*t**j


def _point(t, score, spread, e=1, k=1, kind="line"):
    return dict(phase=float(t/2), score=float(score), spread=float(spread), e=e, k=k, kind=kind)


def _gap(rule, phase):
    x = [-.5]+[p for p, _ in rule]+[.5]
    return max(b-a for a, b in zip(x, x[1:]) if a <= phase <= b)


def _record(data, points, *, ambiguous=0, edge=0, invalid=0, excluded=0., delta=0.):
    """По заданным вручную отметкам считаем опору, не используя их реконструкцию."""
    t = data[0]
    level = t["operator"]["cell_level"]
    points = sorted(points, key=lambda x: (-x["score"], x["phase"], x["spread"], x["e"], x["k"], x["kind"]))
    bounds, orders, ids, omitted = panel_layout(points, level)
    rules = panel_rules(bounds, orders, level)
    unresolved = 0
    for p in points:
        width, phase = p["spread"], p["phase"]
        g = _gap(rules.high, phase)
        unresolved += int(max(g, _gap(rules.shifted, phase)) > width or 2*g > _gap(_fejer(level), phase))
    status = int(invalid > 0)+2*(ambiguous > 0)+4*(edge > 0)+16*(delta > 1.e-5)
    s = dict(cells=t["axes"]["ne"]*t["axes"]["nk"], count=len(points), retained=len(points), dropped=0,
             edge=edge, invalid=invalid, ambiguous=ambiguous, status=status, excluded_mass=excluded,
             arc_difference=delta, score_sum=math.fsum(p["score"] for p in points),
             score_max=points[0]["score"] if points else 0., top=points[:8])
    reason = "no_candidates" if not points else "planned"
    if unresolved:
        reason = "budget" if omitted else "resolution"
    return dict(summary=s, bounds=bounds, orders=orders, chosen=[points[i] for i in ids],
                omitted=len(omitted), unresolved=unresolved, reason=reason, distinct=rules.distinct)


def test_nonorthogonal_complex_profiles_and_current_both_arcs():
    data = _case()
    _atom(data, -.5, e=2, k=2)
    _atom(data, .625, (.5j, 1.), e=2, k=2)
    # ‖M₀‖=7/4. Квадраты норм двойственных векторов равны 5/4 и 1.
    tau = 256*_EPS*1.75
    expected = [_point(-.5, .5/_SCALE, math.sqrt(1.25*tau), 2, 2),
                _point(.625, .625*1.25/_SCALE, math.sqrt(tau), 2, 2)]
    record = _record(data, expected)
    result = mc.verify_candidates(*data, record)
    assert result["verification"] and result["reason"] == "reproduced"
    assert not result["coverage_verified"] and "three_moments_only" in result["limits"]
    assert [c["phase"] for c in result["chosen"]] == pytest.approx([-.25, .3125])
    assert result["summary"]["cells"] == 6 and result["summary"]["invalid"] == 0
    assert json.loads(json.dumps(result, allow_nan=False)) == result
    assert result == mc.verify_candidates(*data, record)
    for key in ("low_m1", "high_m1"):
        data[-1][key] *= -1
    with pytest.raises(ValueError, match="candidate top"):
        mc.verify_candidates(*data, record)


def test_same_profile_two_positions_and_flat_background():
    data = _case()
    for phase in (-.5, .5):
        _atom(data, phase, (math.sqrt(.5), 0.))
    score = .125/_SCALE
    pts = [_point(0., score/2, .25)]+[_point(x, score/4, math.sqrt(_TAU), kind="split") for x in (-.5, .5)]
    result = mc.verify_candidates(*data, _record(data, pts, ambiguous=1))
    assert "ambiguous" in result["limits"] and not result["coverage_verified"]
    assert result["summary"]["status"] == 2 and not result["differences"]
    for key in ("low_m2", "high_m2"):
        data[-1][key][:] = data[2]/3
    empty = mc.verify_candidates(*data, _record(data, [], ambiguous=1))
    assert empty["panel_reason"] == "no_candidates" and empty["summary"]["count"] == 0
    # У равномерного фона и пары атомов те же моменты. Отсутствие
    # выделенной фазы никогда не переводит шаг в проверенные.
    pair = _case()
    for sign in (-1, 1):
        _atom(pair, sign/math.sqrt(3), (math.sqrt(.5), 0.))
    hidden = mc.verify_candidates(*pair, _record(pair, [], ambiguous=1))
    assert not hidden["coverage_verified"] and hidden["summary"] == empty["summary"]


@pytest.mark.parametrize("gamma", [0., 2.**-72])
def test_zero_and_positive_narrow_width_indistinguishable(gamma):
    data = _case()
    # Интегралы плотности g/[π((t-μ)²+g²)] на [−1,1].
    mu = .25
    mass = 1. if not gamma else (math.atan((1-mu)/gamma)+math.atan((1+mu)/gamma))/math.pi
    centred = gamma/(2*math.pi)*math.log(((1-mu)**2+gamma**2)/((1+mu)**2+gamma**2))
    m1 = mu*mass+centred
    m2 = (mu**2-gamma**2)*mass+2*mu*centred+2*gamma/math.pi
    for side, a in zip(("low", "high"), data[1:3], strict=True):
        a[0, 0, 0, 0] = mass
        data[-1][side+"_m1"][0, 0, 0, 0] = m1
        data[-1][side+"_m2"][0, 0, 0, 0] = m2
    p = _point(mu, (1-3*mu**2)/2/_SCALE, math.sqrt(_TAU))
    r = mc.verify_candidates(*data, _record(data, [p]))
    assert r["verification"] and not r["coverage_verified"]
    assert r["summary"]["top"][0]["phase"] == .125


def test_arc_disagreement_and_excluded_mass():
    data = _case()
    _atom(data, .25)
    _atom(data, -.25, (0., 2.**-30))
    data[1][0, 0, 0, 0] += .125
    width = math.sqrt(.125+_TAU)
    p = _point(.25, (1-3*.25**2)/2/_SCALE, width)
    record = _record(data, [p], excluded=2.**-60, delta=.125/_SCALE)
    r = mc.verify_candidates(*data, record)
    assert r["summary"]["excluded_mass"] == pytest.approx(2.**-60, abs=1.e-25)
    assert "arc_difference" in r["limits"] and r["summary"]["status"] == 16
    data[1][0, 0, 0, 0] += .125
    with pytest.raises(ValueError, match="arc difference"):
        mc.verify_candidates(*data, record)


def test_edges_survive_invalid_matrix_hankel():
    data = _case()
    _atom(data, 0.)
    _atom(data, 0., (0., 1.))
    for side in ("high", "low"):
        data[-1][side+"_m1"][:, :, 0, 0] = [[0., .75j], [-.75j, 0.]]
        data[-1][side+"_m2"][:, :, 0, 0] = np.eye(2)/4.
        data[-1][side+"_edge"][0, 0] = 1.
    x = np.polynomial.legendre.leggauss(16)[0][0]
    h = math.sin(math.pi/2*((1+x)/2)**3)/2
    edge = [_point(s*(1-2*h), 1/_SCALE, h, kind="edge") for s in (-1, 1)]
    r = mc.verify_candidates(*data, _record(data, edge, invalid=1, edge=1))
    assert r["summary"]["status"] == 5
    assert [c["phase"] for c in r["chosen"]] == pytest.approx([-.5+h, .5-h])
    assert {"edge", "invalid"} <= set(r["limits"])


def test_support_cutoff_lapack_disagreement_has_explicit_limit():
    data = _case()
    # Значение ровно на пороге в numpy. Свидетель предполагает
    # округление вверх на предыдущей реализации разложения M₀.
    data[1][0, 0, 0, 0] = data[2][0, 0, 0, 0] = _TAU
    p = _point(0., _TAU/2/_SCALE, .5)
    result = mc.verify_candidates(*data, _record(data, [p], ambiguous=1))
    assert not result["verification"] and not result["coverage_verified"]
    assert result["reason"] == "rounding_sensitive"
    assert result["rounding"]["causes"]["support"] == 1
    assert {"chosen", "count", "top"} <= set(result["differences"])
    assert result["reported"]["count"] == 1 and result["summary"]["count"] == 0


def test_clustered_pair_uses_invariant_subspace_not_two_arbitrary_directions():
    data = _case()
    _atom(data, .25)
    _atom(data, .25+64*_EPS, (0., 2.))
    # T имеет собственные значения 1 и 4. След TΛ⁻¹ равен двум.
    mu = .25+4*64*_EPS/5
    tau = 256*_EPS*math.sqrt(17.)
    p = _point(mu, 5*(1-3*mu**2)/2/_SCALE, math.sqrt(2*tau/5))
    r = mc.verify_candidates(*data, _record(data, [p]))
    assert len(r["chosen"]) == 1 and not r["differences"]
    assert r["chosen"][0]["phase"] == pytest.approx(mu/2, abs=1.e-15)


def test_close_scores_can_reorder_but_an_unrelated_cell_is_rejected():
    data = _case()
    _atom(data, -.5)
    _atom(data, .5, e=2)
    p = _point(-.5, .5/_SCALE, math.sqrt(_TAU))
    q = _point(.5, math.nextafter(.5/_SCALE, 1.), math.sqrt(_TAU), e=2)
    r = mc.verify_candidates(*data, _record(data, [p, q]))
    assert not r["verification"] and r["differences"] == ["top"]
    assert r["reported"]["top"][0]["e"] == 2 and r["summary"]["top"][0]["e"] == 1
    with pytest.raises(ValueError, match="candidate top"):
        mc.verify_candidates(*data, _record(data, [p, dict(q, e=3)]))


def test_mixed_profile_pair_with_nearest_edge_constraint():
    data = _case()
    # μ=7/8 и v=1/16. Непривязанная симметричная пара выходит за край.
    # l=1/2, r=1/8, веса 1/5 и 4/5.
    _atom(data, .375, (math.sqrt(.2), 0.))
    _atom(data, 1., (math.sqrt(.8), 0.))
    score = .875/2/_SCALE
    pair = [_point(.875, score, .125),
            _point(.375, score*.2, math.sqrt(_TAU), kind="split"),
            _point(math.nextafter(1., 0.), score*.8, math.sqrt(_TAU), kind="split")]
    r = mc.verify_candidates(*data, _record(data, pair, ambiguous=1))
    assert "ambiguous" in r["limits"]
    assert not r["differences"] and all(abs(x["phase"]) < .5 for x in r["chosen"])


def test_all_cells_including_unpublished_priorities():
    data = _case(ne=12, nk=1)
    points = []
    for e in range(1, 13):
        t = .25+e/32
        _atom(data, t, e=e)
        points.append(_point(t, max(t, abs(3*t*t-1)/2)/_SCALE, math.sqrt(_TAU), e=e))
    record = _record(data, points)
    r = mc.verify_candidates(*data, record)
    assert r["omitted"] == 8 and r["summary"]["count"] == 12
    assert len(r["summary"]["top"]) == 8
    bad = deepcopy(record)
    bad["omitted"] -= 1
    with pytest.raises(ValueError, match="candidate omitted"):
        mc.verify_candidates(*data, bad)
    # Сокращаем только тестовую ёмкость, чтобы пройти две отсечки.
    s, retained, _, _ = mc._replay(*data[1:], _SCALE, .01, 3, set())
    assert s["dropped"] == 9 and s["status"] == 8
    assert [x["e"] for x in retained] == [12, 11, 10]


@pytest.mark.parametrize("damage", ["operator", "missing", "low", "projector", "measure", "edge", "real", "plan"])
def test_refuse_missing_support_or_substitution(damage):
    data = _case()
    record = _record(data, [])
    t, _, _, moments = data
    if damage == "operator":
        t["operator"]["cell_moments"] = False
    elif damage == "missing":
        del moments["real_P2"]
    elif damage == "low":
        data = (t, None, *data[2:])
    elif damage == "projector":
        del t["projector_im"]
    elif damage == "measure":
        record["bounds"][1] += 1.e-5
    elif damage == "edge":
        moments["low_edge"][0, 0] = -1.
    elif damage == "real":
        moments["real_L1"][0, 0, 0, 0] = np.nan
    else:
        t["plan"]["cell"]["candidate_capacity"] += 1
    with pytest.raises(ValueError):
        mc.verify_candidates(*data, record)
