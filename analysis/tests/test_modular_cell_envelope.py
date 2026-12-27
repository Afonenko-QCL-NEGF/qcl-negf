"""Проверка всех скалярных опор с независимым явным перебором фаз и моментов."""
import bisect
import json
import math

import numpy as np
import pytest
from test_modular_cell_mass import _point

from qcl_negf_results import modular_cell_envelope as ce
from qcl_negf_results.modular_cell_panels import panel_rules


def _case(model="M8", *, centre=True, negative=False):
    t, files, low, high, pi = _point(model, step=math.pi, ne=3)
    nz, _, ne, nk = low.shape
    bounds = [-.5, -.25, .25 if centre else .125, .5]
    orders = [3, 23, 3]
    rules = panel_rules(bounds, orders, 5)
    info = {"level": 5, "nodes": [x for x, _ in rules.high], "weights": [w for _, w in rules.high],
            "panels": {"bounds": bounds, "orders": orders, "distinct": rules.distinct},
            "guard": {"scale": float(np.linalg.norm(pi))}}
    m = {key+str(j): np.zeros_like(low) for key in ("real_L", "real_P", "low_m", "high_m") for j in (1, 2)}
    direct = {key: np.zeros_like(low) for key in ("L", "P")}
    arrays = {key: np.empty((nz+1, ne, nk), dtype=float, order="F")
              for key in ("high_min", "high_max", "union_min", "union_max")}
    for k in range(nk):
        for e in range(ne):
            part = np.s_[:, :, e, k]
            constant = np.ones(nz)*(1.+e+k)
            slope = np.zeros(nz)
            slope[:2] = .75, -.75
            if negative and e == k == 0:
                constant[0] = .125

            def sample(x, constant=constant, slope=slope):
                diag = constant+2*x*slope
                return np.r_[diag, math.fsum(diag)]

            # h/(2π)=1/2. Две равные кинетики с независимой интегрируемой
            # линейной плотностью. В фазе максимума первой вторая минимальна.
            for name in ("L", "P"):
                direct[name][part] = np.diag(constant)
                for x, w in rules.high:
                    value = np.diag(sample(x)[:-1])
                    files[name][part] += w*value
                    for j in (1, 2):
                        m[f"real_{name}{j}"][part] += .5*w*(2*x)**j*value
            low[part] = high[part] = np.diag(constant)
            for prefix in ("low", "high"):
                m[prefix+"_m1"][part] = np.diag(slope/3)
                m[prefix+"_m2"][part] = np.diag(constant/3)
            main = [sample(x) for x, _ in rules.high]
            union = main+[sample(0.)]+[sample(x) for x, _ in rules.shifted]
            for name, points in (("high", main), ("union", union)):
                arrays[name+"_min"][:, e, k] = np.min(points, axis=0)
                arrays[name+"_max"][:, e, k] = np.max(points, axis=0)
    return t, files, low, high, m, direct, arrays, info


def _atom(args, e, k, phase, amplitude, *, z=0):
    _, _, low, high, m, *_ = args
    a = np.zeros_like(low[:, :, e, k])
    a[z, z] = amplitude
    low[:, :, e, k] = high[:, :, e, k] = a
    for order in (1, 2):
        for prefix in ("low", "high"):
            m[f"{prefix}_m{order}"][:, :, e, k] = (2*phase)**order*a


def _reference(args):
    """Медленная скалярная опора для малой сетки. Сравнение в исходном порядке."""
    _, _, low, high, m, _, arrays, info = args
    nz, _, ne, nk = high.shape
    p = info["panels"]
    rules = panel_rules(p["bounds"], p["orders"], info["level"])
    scale = info["guard"]["scale"]
    all_nodes = sorted({0., *info["nodes"], *(x for x, _ in rules.shifted)})
    out = info["support"] = {}
    eps = math.ulp(1.)

    def tol(*xs):
        return 128*eps*max(1., *map(abs, xs))

    def invalid(v):
        a, b, c = v
        err = tol(*v)
        return a < -err or c < -err or a+err < c or abs(b) > math.sqrt(a+err)*math.sqrt(c+err)

    for name, prefix, nodes in (("high", "high", info["nodes"]), ("combined", "union", all_nodes)):
        weights = info["weights"] if name == "high" else [1./len(nodes)]*len(nodes)
        s = 0.
        for w in sorted(weights):
            s += w
        grid = [-.5, *nodes, .5]
        r = out[name] = {"nodes": len(nodes), "coverage_verified": False, "components": (nz+1)*ne*nk,
                         "invalid_low": 0, "invalid_high": 0, "invalid_values": 0, "gaps": 0, "unreachable": 0}
        for k in range(nk):
            for e in range(ne):
                for z in range(nz+1):
                    coord = {"e": e+1, "k": k+1, "component": (z+1) % (nz+1)}

                    def arc(arr, z=z, e=e, k=k):
                        v = arr[:, :, e, k].real
                        x = 0.
                        for i in (range(nz) if z == nz else [z]):
                            x += float(v[i, i])
                        return x/scale

                    l = tuple(map(arc, (low, m["low_m1"], m["low_m2"])))
                    h = tuple(map(arc, (high, m["high_m1"], m["high_m2"])))
                    d0, d1, d2 = [abs(x-y) for x, y in zip(l, h, strict=True)]
                    lo, hi = [float(arrays[prefix+s][z, e, k])/scale for s in ("_min", "_max")]
                    bad = (invalid(l), invalid(h), lo < -tol(lo))
                    r["invalid_low"] += int(bad[0])
                    r["invalid_high"] += int(bad[1])
                    r["invalid_values"] += int(bad[2])
                    m0, m1, m2 = h
                    x = min(.5, max(-.5, m1/m0/2)) if m0 > 0 else 0.
                    j = max(1, bisect.bisect_left(grid, x))
                    a, b = 2*grid[j-1], 2*grid[j]
                    value = (a+b)*m1-m2-a*b*m0
                    err = d2+abs(a+b)*d1+abs(a*b)*d0+4*tol(*h)
                    flag = not any(bad) and value > err
                    width = (b-a)/2
                    gap = dict(coord, flag=flag, value=value, uncertainty=err, left=a/2, right=b/2,
                               lower=(value-err)/(width*width) if flag else 0.)
                    r["gaps"] += int(flag)
                    if "gap" not in r or gap["lower"] > r["gap"]["lower"]:
                        r["gap"] = gap
                    above = m0-hi >= lo-m0
                    value = max(m0-hi, lo-m0)
                    bound = hi if above else lo
                    err = d0+tol(m0, bound)+abs(s-1.)*abs(bound)
                    flag = not any(bad) and value > err
                    mass = dict(coord, flag=flag, value=value, uncertainty=err, minimum=lo, maximum=hi,
                                lower=value-err if flag else 0., side=("above" if above else "below") if flag else "none")
                    r["unreachable"] += int(flag)
                    if "mass" not in r or mass["lower"] > r["mass"]["lower"]:
                        r["mass"] = mass
    return out


@pytest.mark.parametrize("model", ["E0", "M5", "M8", "M10"])
@pytest.mark.parametrize("centre", [True, False])
def test_positive_measure_has_signed_first_cell_even_without_flags(model, centre, monkeypatch):
    args = _case(model, centre=centre)
    summary = _reference(args)
    _, files, low, high, m, direct, bounds, _ = args
    for a in (*files.values(), low, high, *m.values(), *direct.values(), *bounds.values()):
        a.flags.writeable = False
    report = ce.verify_cell_envelope(*args)
    json.dumps(report, allow_nan=False)
    assert report["verification"] and report["coverage_verified"] is False
    assert "individual_phase_responses" in report["unverified"]
    assert bounds["high_max"][-1, 0, 0] < bounds["high_max"][:-1, 0, 0].sum()
    centre_peak = report["observed"]["centre"]
    assert centre_peak["component"] == 3 and centre_peak["actual"] == 1.
    assert centre_peak["value"] == 0. and centre_peak["side"] == "none"
    mean_peak = report["observed"]["mean"]
    x = mean_peak["actual"]
    assert mean_peak["value"] == max(x-mean_peak["maximum"], mean_peak["minimum"]-x)
    assert abs(mean_peak["value"]) < 1.e-12
    for key in ("high", "combined"):
        assert report[key]["unreachable"] == report[key]["possible_gaps"] == 0
        for label in ("mass", "gap"):
            item = report[key][label]
            assert item == summary[key][label]
            assert item["value"] < 0 and item["component"] == item["e"] == item["k"] == 1
    monkeypatch.setattr(ce, "_ELEMENTS", 1)
    assert report == ce.verify_cell_envelope(*args)


@pytest.mark.parametrize("direction", [-1, 1])
@pytest.mark.parametrize("tamper", ["high", "combined"])
def test_atom_between_outermost_phase_and_cell_edge(direction, tamper):
    args = _case()
    p = args[-1]["panels"]
    rules = panel_rules(p["bounds"], p["orders"], 5)
    nearest = max(abs(x) for x, _ in rules.shifted+rules.high)
    phase = direction*(nearest+.5)/2
    _atom(args, 2, 0, phase, 64.)
    _atom(args, 0, 1, phase, 64.)
    summary = _reference(args)
    report = ce.verify_cell_envelope(*args)
    assert report["verification"]
    for key in ("high", "combined"):
        r = report[key]
        assert r["gaps"] == 4 and r["gap"] == summary[key]["gap"]
        g = r["gap"]
        assert (g["k"], g["e"], g["component"]) == (1, 3, 1)
        assert g["left"] < phase < g["right"] and direction*.5 in (g["left"], g["right"])
        assert r["mass"]["side"] == "above" and r["mass"] == summary[key]["mass"]
    # При точном равенстве допустима только первая тройка в порядке k,e,z.
    summary[tamper]["gap"].update(e=1, k=2)
    with pytest.raises(ValueError, match="worst gap"):
        ce.verify_cell_envelope(*args)


def test_same_phase_trace_marks_mass_missed_by_every_diagonal():
    args = _case()
    for mass in args[2:4]:
        mass[0, 0, 0, 0] += .25
        mass[1, 1, 0, 0] += .25
    _reference(args)
    report = ce.verify_cell_envelope(*args)
    for key in ("high", "combined"):
        assert report[key]["unreachable"] == 1
        mass = report[key]["mass"]
        assert mass["side"] == "above" and mass["component"] == 0
        assert mass["value"] == pytest.approx(.5/math.sqrt(3.))
    for mass in args[2:4]:
        mass[0, 0, 0, 0] -= .5
        mass[1, 1, 0, 0] -= .5
    _reference(args)
    assert ce.verify_cell_envelope(*args)["combined"]["mass"]["side"] == "below"


@pytest.mark.parametrize("phase", [-.5, 0., .5])
def test_atom_at_either_edge_or_centre_not_in_high(phase):
    args = _case(centre=False)
    assert 0. not in args[-1]["nodes"]
    _atom(args, 2, 1, phase, 10.)
    _reference(args)
    result = ce.verify_cell_envelope(*args)
    assert result["high"]["gaps"] == (2 if phase == 0. else 0)
    assert result["combined"]["possible_gaps"] == 0
    assert result["combined"]["unreachable"] > 0


def test_invalid_triples_and_arc_disagreement_are_not_positive_evidence():
    args = _case(negative=True)
    _, _, _, _, m, _, _, _ = args
    _atom(args, 1, 1, .125, 10.)
    m["low_m2"][0, 0, 1, 1] = 9.
    m["high_m1"][0, 0, 1, 0] = -12.
    m["low_m1"][1, 1, 2, 1] = 50.
    summary = _reference(args)
    report = ce.verify_cell_envelope(*args)
    for key in summary:
        for field in ("invalid_low", "invalid_high", "invalid_values"):
            assert report[key][field] == summary[key][field] > 0
        assert report[key]["gaps"] == 0 and report[key]["unreachable"] == summary[key]["unreachable"]


def test_peak_in_union_sensitive_to_last_digit_is_inconclusive():
    args = _case()
    info = args[-1]
    p = info["panels"]
    rule = panel_rules(p["bounds"], p["orders"], 5)
    nodes = sorted({0., *info["nodes"], *(x for x, _ in rule.shifted)})
    j = bisect.bisect_left(nodes, .127)
    a, b = 2*nodes[j-1], 2*nodes[j]
    t = (a+b)/2
    scale = info["guard"]["scale"]
    _atom(args, 1, 1, t/2, scale)
    for key in ("low_m2", "high_m2"):
        args[4][key][0, 0, 1, 1] = scale*((a+b)*t-a*b-512*math.ulp(1.))
    _reference(args)
    report = ce.verify_cell_envelope(*args)
    assert report["verification"] is False
    assert report["rounding"] == ["shifted_threshold"]
    assert report["combined"]["gaps"] < report["combined"]["possible_gaps"]


def test_distinct_shifted_panels_can_tie_without_ambiguity_in_counts():
    args = _case()
    p = args[-1]["panels"]
    rules = panel_rules(p["bounds"], p["orders"], 5)
    # Две крайние панели совпадают после переноса на 3/4 шага. В каждом
    # промежутке между первыми узлами двух правил стоит атом равной массы.
    phase = (rules.high[0][0]+rules.shifted[0][0])/2
    _atom(args, 0, 1, phase, 40.)
    _atom(args, 2, 0, phase+.75, 40.)
    _reference(args)
    report = ce.verify_cell_envelope(*args)
    assert not report["verification"] and report["rounding"] == ["shifted_peak"]
    r = report["combined"]
    assert r["uncertain_peak"] and r["possible_gaps"] == r["gaps"] == 4


@pytest.mark.parametrize(("sign", "side"), [(1., "above"), (-1., "below")])
def test_signed_roundoff_of_mean_is_visible_with_no_change_to_coverage(sign, side):
    args = _case()
    _reference(args)
    # Третья диагональ постоянна на всех фазах. Малое отклонение среднего
    # от min=max лежит в границах ошибки суммирования на 29 узлах.
    args[1]["P"][2, 2, 2, 1] += sign*5.e-14
    report = ce.verify_cell_envelope(*args)
    point = report["observed"]["mean"]
    assert report["verification"] and not report["coverage_verified"]
    assert point["side"] == side and 0. < point["value"] < 4.e-14
    assert (point["e"], point["k"]) == (3, 2)


def test_signed_replay_uses_actual_shifted_endpoint_within_roundoff():
    args = _case()
    phase = .14
    _atom(args, 2, 1, phase, 64.)
    row = _reference(args)["combined"]["gap"]
    # Левый узел получен отдельной квадратурой Гаусса. Один ulp сдвига
    # меняет остаток от вычитания близких произведений.
    assert row["left"] not in args[-1]["nodes"]
    row["left"] = math.nextafter(row["left"], row["right"])
    a, b = 2*row["left"], 2*row["right"]
    m0, m1, m2 = (64.*(2*phase)**j/math.sqrt(3.) for j in range(3))
    row["value"] = (a+b)*m1-m2-a*b*m0
    d = row["right"]-row["left"]
    row["lower"] = (row["value"]-row["uncertainty"])/(d*d)
    checked = ce.verify_cell_envelope(*args)
    assert checked["verification"] and checked["combined"]["gap"] == row


@pytest.mark.parametrize("centre", [True, False])
def test_only_the_union_is_required_to_contain_an_independent_centre(centre):
    args = _case(centre=centre)
    _, _, _, _, _, direct, bounds, _ = args
    direct["L"][0, 0, -1, -1] += 4.
    bounds["union_max"][0, -1, -1] += 2.
    bounds["union_max"][-1, -1, -1] += 2.
    _reference(args)
    if centre:
        with pytest.raises(ValueError, match="centre outside high"):
            ce.verify_cell_envelope(*args)
    else:
        report = ce.verify_cell_envelope(*args)
        assert report["verification"] and report["observed"]["centre"]["value"] == 0.


def test_positive_weights_rule_out_mean_equal_to_nonconstant_minimum():
    args = _case(centre=False)
    _, files, _, _, _, _, arrays, _ = args
    _reference(args)
    pos = (0, 0, -1, -1)
    files["L"][pos] = 2*arrays["high_min"][0, -1, -1]-files["P"][pos]
    with pytest.raises(ValueError, match="missing extremum"):
        ce.verify_cell_envelope(*args)


def test_joint_moments_reject_an_impossible_pair_even_when_their_trace_is_unchanged():
    args = _case()
    _, _, _, _, m, _, arrays, info = args
    _reference(args)
    second = math.fsum(w*(2*x)**2 for w, x in zip(info["weights"], info["nodes"], strict=True))
    # На первой диагонали второй момент в точности равен интегралу от
    # минимума. Тогда и первый момент отклонения от минимума должен исчезнуть.
    final = second*arrays["high_min"][0, -1, -1]
    for i, target in enumerate((final, 8*second-final)):
        pos = (i, i, -1, -1)
        m["real_L2"][pos] = target-m["real_P2"][pos]
    with pytest.raises(ValueError, match="joint weighted moments"):
        ce.verify_cell_envelope(*args)


@pytest.mark.parametrize("field", ["gaps", "invalid_values", "coverage_verified", "nodes", "side",
                                    "signed_mass", "signed_gap", "boundary", "uncertainty", "scale", "weight"])
def test_altered_report_is_rejected(field):
    args = _case()
    info = args[-1]
    row = _reference(args)["combined"]
    if field == "signed_mass":
        row["mass"]["value"] *= -1
    elif field == "signed_gap":
        row["gap"]["value"] *= -1
    elif field == "side":
        row["mass"]["side"] = "above"
    elif field == "boundary":
        row["gap"]["right"] += .001
    elif field == "uncertainty":
        row["gap"]["uncertainty"] *= 2.
    elif field == "coverage_verified":
        row[field] = True
    elif field == "weight":
        info["weights"][1] *= .8
    elif field == "scale":
        info["guard"]["scale"] *= 1.01
    else:
        row[field] += 1
    with pytest.raises(ValueError):
        ce.verify_cell_envelope(*args)


@pytest.mark.parametrize("change", ["shape", "dtype", "nan", "mean", "centre", "trace", "union", "M1", "M2", "imag"])
def test_altered_arrays_are_rejected_even_away_from_reported_peak(change):
    args = _case()
    _, files, _, high, m, direct, bounds, _ = args
    _reference(args)
    pos = (0, 0, -1, -1)
    if change == "shape":
        bounds["high_min"] = bounds["high_min"].transpose(0, 2, 1)
    elif change == "dtype":
        bounds["high_max"] = bounds["high_max"].astype(np.complex128)
    elif change == "nan":
        bounds["union_max"][0, -1, -1] = np.nan
    elif change == "mean":
        files["P"][pos] += 20.
    elif change == "centre":
        direct["L"][pos] += 20.
    elif change == "trace":
        bounds["union_max"][-1, -1, -1] *= 2.
    elif change == "union":
        bounds["union_min"][0, -1, -1] = bounds["high_min"][0, -1, -1]+.01
    elif change == "imag":
        high[pos] += 1j
    else:
        m["real_L"+change[-1]][pos] -= 40.
    with pytest.raises(ValueError):
        ce.verify_cell_envelope(*args)
