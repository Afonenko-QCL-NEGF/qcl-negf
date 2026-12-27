"""Малые положительные меры на трёх фазах и независимые отрицательные контроли."""
import json
import math

import numpy as np
import pytest

from qcl_negf_results import modular_cell_moments as cm
from qcl_negf_results.modular_cell_history import _cell_rule
from test_modular_cell_mass import _point


def _case(model="M3", shift=1, order=3, *, level=2, rule="fejer2"):
    t, files, low, high, pi = _point(model, step=.25)
    a = t["axes"]
    t.update(shift=shift, voltage=shift*a["step"], operator=dict(quadrature="adaptive", guard_order=order))
    z, _, ne, nk = high.shape
    a.update(links=[-2.-i for i in range(z-1)], en=[(i-2)*a["step"] for i in range(ne)],
             energy_scale_eV=.2, current_scale=3., target_dimless=1.5)
    for key in ("used_n", "used_p"):
        files[key] = np.zeros_like(high)
    m = {f"{name}{j}": np.zeros_like(high) for name in ("real_L", "real_P", "low_m", "high_m") for j in (1, 2)}
    for key in ("low_edge", "high_edge"):
        m[key] = np.zeros((ne, nk), order="F")
    v = np.arange(1, z+1)*1j**np.arange(z)/z
    w = np.linspace(.25, .75, z)
    a1, a2 = np.outer(v, v.conj()), np.outer(w, w)
    rows = []
    for phase, weight in _cell_rule(level, rule):
        profile, current = np.zeros(z), np.zeros(z+1)
        used = power = 0.
        for k, wk in enumerate(a["wk"]):
            for e in range(ne):
                cell = np.s_[:, :, e, k]
                n = files["used_n"][cell] = (1.+k)*a1
                p = files["used_p"][cell] = (1.+e)*a2
                l = (1.+phase)*a1+(1.+e)*np.eye(z)
                b = (1.-2*phase)*a2+(1.+k)*np.eye(z)
                gain = (np.trace(n@b)-np.trace(p@l)).real
                r = a["step"]/(2*math.pi)
                factor = wk*r*a["spin"]
                profile += factor*l.diagonal().real/a["target_dimless"]
                current[1:-1] += factor*a["current_scale"]*2*np.diag(l, 1).imag*a["links"]
                used += factor*a["current_scale"]*gain
                energy = a["energy_scale_eV"]*(a["en"][e]+phase*a["step"]-t["voltage"]/2)
                power += factor*a["current_scale"]*gain*energy
                files["L"][cell] += weight*l
                files["P"][cell] += weight*b
                for j in (1, 2):
                    m[f"real_L{j}"][cell] += weight*r*(2*phase)**j*l
                    m[f"real_P{j}"][cell] += weight*r*(2*phase)**j*b
        rows.append(dict(phase=phase, weight=weight, profile=profile.tolist(), current=current.tolist(),
                         balance=dict(used=float(power), collision_used=float(used))))
    high[:] = low[:] = (files["L"]+files["P"])*r
    for j in (1, 2):
        m[f"low_m{j}"][:] = m[f"high_m{j}"][:] = m[f"real_L{j}"]+m[f"real_P{j}"]
    return (t, files, low, high, m), np.linalg.norm(pi), rows


def _summary(point, scale):
    t, _, _, high, m = point
    ne, nk = high.shape[2:]
    order = t["operator"]["guard_order"]

    def measure(x):
        if x.ndim == 2:
            return 2*x/scale
        return np.array([[np.linalg.norm(x[:, :, e, k])/scale for k in range(nk)] for e in range(ne)])

    def peak(a):
        k, e = np.unravel_index(a.T.argmax(), a.T.shape)
        return dict(e=int(e)+1, k=int(k)+1, value=float(a[e, k]))

    def height(n):
        x = np.polynomial.legendre.leggauss(n)[0][0]
        return .5*t["axes"]["step"]*math.sin(math.pi*(1+x)**3/16)

    out = {k: dict.fromkeys(("L1", "L2", "P1", "P2"), 0.) for k in ("nested", "shifted")}
    for key in out["nested"]:
        out["nested"][key] = float(measure(m["real_"+key]).sum(0).max())
    for j in (1, 2):
        arc = m[f"high_m{j}"]
        g = measure(arc-m[f"low_m{j}"]).sum(0).tolist()
        err = measure(m[f"real_L{j}"]+m[f"real_P{j}"]-arc)
        rings = err.sum(0).tolist()
        out[f"m{j}"] = dict(kinetic=max(rings), contour=max(g), peak=peak(err), rings=rings, guard_rings=g)
    edge = measure(m["high_edge"])
    rings = edge.sum(0).tolist()
    out["edge"] = dict(risk=max(rings), rings=rings, peak=peak(edge),
                       low_height=height(order), high_height=height(2*order))
    return out


@pytest.mark.parametrize("model", ["E0"]+[f"M{i}" for i in range(1, 11)])
def test_positive_moments_are_checked_independently_on_both_kinetics_and_arcs(model):
    point, scale, rows = _case(model)
    summary = _summary(point, scale)
    for x in (*point[1].values(), *point[2:4], *point[-1].values()):
        x.flags.writeable = False
    report = cm.verify_moments(*point, summary, rows=rows, direct=point[1])
    json.dumps(report, allow_nan=False)
    for key in ("m1", "m2", "edge"):
        assert report[key]["rings"] == [0., 0.]
    assert max(report["rows"].values()) < 1.e-13
    assert report["unverified"] == ["shifted"]
    assert max(report["centre_m2"].values()) < 1.e-14
    assert report["nested"] == pytest.approx(summary["nested"])
    assert report["coverage_verified"] is False
    assert set(report["defects"]) == {"L", "P", "low", "high"}
    for record in report["defects"].values():
        assert record["hermitian"]["value"] < 1.e-14
        assert min(record[k]["value"] for k in ("minimum_hankel", "minimum_support")) > 0.
    assert report["samples"] == [(0, 0), (1, 0)]


@pytest.mark.parametrize("rule", ["fejer2", "edge_cubic"])
@pytest.mark.parametrize("key", ["L", "P"])
def test_three_phase_rule_uses_actual_centre_and_zero_nested_moments(key, rule):
    point, scale, rows = _case(rule=rule)
    summary = _summary(point, scale)
    direct = {name: point[1][name].copy() for name in ("L", "P")}
    r = cm.verify_moments(*point, summary, rows=rows, direct=direct)
    assert r["unverified"] == ["shifted"]
    direct[key][0, 0, -1, -1] += .01
    with pytest.raises(ValueError, match="centre "+key):
        cm.verify_moments(*point, summary, rows=rows, direct=direct)
    summary["nested"][key+"1"] += .001
    with pytest.raises(ValueError, match="nested"):
        cm.verify_moments(*point, summary, rows=rows)


def test_three_phase_identity_does_not_apply_to_the_seven_phase_rule():
    point, scale, rows = _case(level=3)
    summary = _summary(point, scale)
    report = cm.verify_moments(*point, summary, rows=rows, direct=point[1])
    assert "centre_m2" not in report and "nested" not in report
    assert report["unverified"] == ["nested", "shifted"]


@pytest.mark.parametrize("shift", [0, -2, 1])
def test_phase_energy_and_charge_use_one_measure_per_cell(shift, monkeypatch):
    point, scale, rows = _case(shift=shift)
    summary = _summary(point, scale)
    monkeypatch.setattr(cm, "_ELEMENTS", 1)
    measured = cm.verify_moments(*point, summary, rows=rows)
    assert max(measured["rows"].values()) < 1.e-13
    rows[-1]["balance"]["used"] += .01
    with pytest.raises(ValueError, match="used power"):
        cm.verify_moments(*point, summary, rows=rows)


def test_same_mass_different_centroid_or_variance_and_cell_cancellation():
    point, scale, _ = _case()
    _, files, low, high, m = point
    assert np.array_equal(high, low)
    # Равные и противоположные ошибки в первом кольце. Во втором
    # отдельная ячейка даёт больший пик, но меньшую сумму норм.
    m["real_L1"][0, 0, [0, 2], 0] += [.25, -.25]
    m["real_P1"][0, 0, 3, 1] += .4
    m["real_P2"][0, 0, 1, 0] += .5
    m["low_m1"][0, 1, 4, 1] += .1j
    m["low_m1"][1, 0, 4, 1] -= .1j
    m["low_m2"][1, 1, 3, 0] -= .25
    m["high_edge"][0, 1] = .02
    m["low_edge"][2, 1] = .01
    report = cm.verify_moments(*point, _summary(point, scale))
    assert report["peak_m0"]["value"] == 0.
    assert report["m1"]["kinetic"] == pytest.approx(.5/scale)
    assert report["m1"]["peak"] == dict(e=4, k=2, value=pytest.approx(.4/scale))
    assert report["m2"]["kinetic"] == pytest.approx(.5/scale)
    assert report["m1"]["contour"] == pytest.approx(.1*math.sqrt(2)/scale)
    assert report["edge"]["risk"] == pytest.approx(.04/scale)
    assert "rows" in report["unverified"]
    assert (3, 1) in report["samples"] and (1, 0) in report["samples"]
    assert (0, 1) in report["samples"] and (2, 1) in report["samples"]
    files["L"][0, 0, 4, 0] += 1.
    low[2, 2, 1, 1] += 2.
    report = cm.verify_moments(*point, _summary(point, scale))
    assert report["peak_m0"]["e"] == 5
    assert len(set(report["samples"])) == len(report["samples"]) == 8
    assert (4, 0) in report["samples"]


def test_positive_lines_can_hide_displacement_or_a_split_in_the_same_mass():
    point, scale, _ = _case()
    t, files, low, high, m = point
    # В одной ячейке линия переехала с t=−1/4 в +1/4. В другой
    # одиночная при t=0 заменилась равными линиями в t=±1/2.
    # Суммарная масса на всех четырёх опорах совпадает точно.
    u = np.asarray([1., 1j, 0.])/math.sqrt(2.)
    a = np.outer(u, u.conj())
    for e, first, second, centre, square in ((1, .25, 1/16, -.25, 1/16), (4, 0., .25, 0., 0.)):
        sl = np.s_[:, :, e, 1]
        files["L"][sl] = a*(2*math.pi/t["axes"]["step"])
        files["P"][sl] = 0.
        high[sl] = low[sl] = a
        m["real_L1"][sl], m["real_L2"][sl] = first*a, second*a
        m["real_P1"][sl] = m["real_P2"][sl] = 0.
        m["low_m1"][sl] = m["high_m1"][sl] = centre*a
        m["low_m2"][sl] = m["high_m2"][sl] = square*a
    r = cm.verify_moments(*point, _summary(point, scale))
    assert r["peak_m0"]["value"] < 1.e-14
    assert r["m1"]["peak"] == dict(e=2, k=2, value=pytest.approx(.5/scale))
    assert r["m2"]["peak"] == dict(e=5, k=2, value=pytest.approx(.25/scale))
    for d in r["defects"].values():
        assert d["minimum_hankel"]["value"] > -1.e-14
        assert d["minimum_support"]["value"] > -1.e-14


def test_hankel_and_support_detect_violations_in_separate_kinetics_and_contour():
    point, scale, _ = _case()
    _, _, _, _, m = point
    # У M₁ нулевой след. Его недопустимое направление обнаруживает
    # блочный тест даже при совпадающих диагональных моментах.
    m["real_L1"][0, 1, 1, 1] += 2j
    m["real_L1"][1, 0, 1, 1] -= 2j
    m["real_P2"][1, 1, 2, 0] += 2.
    m["low_m2"][2, 2, 3, 1] -= 2.
    m["high_m1"][0, 0, 4, 0] += .25j
    r = cm.verify_moments(*point, _summary(point, scale))["defects"]
    assert r["L"]["minimum_hankel"]["value"] < -1.
    assert r["L"]["minimum_hankel"]["e"] == 2
    assert r["P"]["minimum_support"]["value"] < -1.
    assert r["P"]["minimum_support"]["e"] == 3
    assert r["low"]["minimum_hankel"]["value"] < -1.
    assert r["high"]["hermitian"] == dict(e=5, k=1, order=1, value=pytest.approx(.5/scale))


@pytest.mark.parametrize("entry, reason", [((0, 0, .001), "profile"), ((0, 1, .001j), "current"),
                                           ((0, 2, .001), "collision")])
@pytest.mark.parametrize("order", [1, 2])
def test_opposite_kinetic_edits_preserve_spectrum_but_change_phase_journal(entry, reason, order):
    # На уровне 3 прежние кинетики не записаны. Журнал фаз даёт
    # дополнительный независимый контроль при прежней сумме L+P.
    point, scale, rows = _case(level=3)
    summary = _summary(point, scale)
    i, j, x = entry
    for kinetic, sign in (("L", 1.), ("P", -1.)):
        a = point[-1][f"real_{kinetic}{order}"]
        a[i, j, 2, 1] += sign*x
        if i != j:
            a[j, i, 2, 1] += sign*x.conjugate()
    with pytest.raises(ValueError, match=reason):
        cm.verify_moments(*point, summary, rows=rows)


@pytest.mark.parametrize("name", ["m1", "m2", "edge"])
def test_peak_is_checked_at_declared_coordinates_even_for_tiny_values(name):
    point, scale, _ = _case()
    m = point[-1]
    if name == "edge":
        m["high_edge"][[2, 4], [0, 1]] = 5.e-15
    else:
        key = "high_"+name
        m[key][0, 2] = 0.
        m["real_L"+name[-1]][0, 2] = 0.
        m["real_P"+name[-1]][0, 2] = 0.
        m[key][0, 2, [2, 4], [0, 1]] = 5.e-15
    summary = _summary(point, scale)
    peak = summary[name]["peak"]
    peak.update(e=5, k=2)
    cm.verify_moments(*point, summary)
    peak["value"] *= 2.
    with pytest.raises(ValueError, match="peak value"):
        cm.verify_moments(*point, summary)
    peak["value"] *= .5
    peak.update(e=2, k=2)
    with pytest.raises(ValueError, match="peak position"):
        cm.verify_moments(*point, summary)
    peak.update(e=True)
    with pytest.raises(ValueError, match="peak"):
        cm.verify_moments(*point, summary)


@pytest.mark.parametrize("name,key", [("m1", "rings"), ("m2", "guard_rings"), ("m1", "contour"),
                                      ("m2", "kinetic"), ("edge", "risk"), ("edge", "rings"),
                                      ("edge", "high_height"), ("edge", "low_height")])
def test_reject_changed_report_including_smallest_heights(name, key):
    point, scale, _ = _case(order=64)
    summary = _summary(point, scale)
    cm.verify_moments(*point, summary)
    if key.endswith("rings"):
        summary[name][key][-1] += .01
    elif key.endswith("height"):
        summary[name][key] *= 2.
    else:
        summary[name][key] += .01
    with pytest.raises(ValueError, match=key):
        cm.verify_moments(*point, summary)


@pytest.mark.parametrize("name", [*sorted(cm._MATRICES), "low_edge", "high_edge"])
def test_all_moment_files_checked_including_last_cell(name):
    point, scale, _ = _case()
    summary = _summary(point, scale)
    m, x = point[-1], point[-1][name]
    for y in (x.swapaxes(-2, -1), x.astype(np.float32 if x.ndim == 2 else np.complex64)):
        m[name] = y
        with pytest.raises(ValueError, match=name):
            cm.verify_moments(*point, summary)
    m[name] = x
    x[..., -1, -1] = -1. if x.ndim == 2 else np.nan
    with pytest.raises(ValueError, match=name):
        cm.verify_moments(*point, summary)
    del m[name]
    with pytest.raises(ValueError, match="file set"):
        cm.verify_moments(*point, summary)
