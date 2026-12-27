"""Опора из прямых обращений малой БДД с неравными толщинами 1, 2, 2 нм."""
import json
import math

import numpy as np
import pytest

from test_modular_green import _dense, _point
from qcl_negf_results import modular_group_response as response


def _measure(t, n, p, u, labels, phase=0.):
    a = t["axes"]
    work = dict(used_n=n, used_p=p, used_U=u, G=np.zeros_like(n), L=np.zeros_like(n),
                P=np.zeros_like(n), face_current=np.zeros((4, 5, 2)))
    charge = np.zeros((2, max(labels)))
    for e, k in np.ndindex(5, 2):
        _dense(t, work, e, k, phase=phase)
        weight = a["wk"][k]*a["step"]*a["spin"]/(2*np.pi*a["target_dimless"])
        for j, key in enumerate(("L", "P")):
            charge[j, labels[e]-1] += weight*work[key][:, :, e, k].trace().real
    return charge


def _dose(t, ratio):
    a, passport = t["axes"], t["passport"]
    dose = passport["sheet_cm2"]*ratio
    passport.update(sheet_cm2=dose, donor_cells_cm2=[dose, 0., 0.])
    passport["resolved_physics"]["physical"]["donor_sheet_density"] = f"{dose*1.e4} m^-2"
    a["target_dimless"] = dose*1.e4*passport["L0_m"]**2


def fixture(tmp_path, shift=2, sign=1, want=1.2, fraction=.01, *, tail=None):
    """Калибруем донорный лист так, чтобы выбрать ветвь общей поправки."""
    t, source = _point(tmp_path, shift)
    a = t["axes"]
    t["mu"] = 1.2
    t["plan"] = dict(pad=2*abs(shift))
    labels = [1+i % abs(shift) for i in range(5)]
    u = source["used_U"]
    diagonal = np.eye(3)[:, :, None, None]
    n = (source["used_n"].real*diagonal).astype(complex)
    p = (source["used_p"].real*diagonal).astype(complex)
    n[1, 1, 1, 0] = p[1, 1, 1, 0] = 0.
    if tail:
        {"n": n, "p": p}[tail][0, 0, 0, 0] = 2.**-60
    width = n+p
    fresh = dict(fresh_n=n.copy(), fresh_p=p.copy(), fresh_U=u.copy())
    ratio = float(_measure(t, n, p, u, labels)[0].sum())/want
    _dose(t, ratio)
    before = _measure(t, n, p, u, labels)[0]
    i_before = float(before.sum())
    capacity = amount = 0.
    if abs(i_before-1.) > 1.e-14:
        if i_before > 1.:
            amount = (i_before-1.)/i_before
            n, p = (n.real/i_before).astype(complex), p+amount*n
        else:
            x = (a["en"]-t["mu"])/a["kT"]
            f = np.exp(x)
            filled, empty = p*(1./(1.+f))[None, None, :, None], p*(f/(1.+f))[None, None, :, None]
            capacity = float(_measure(t, filled, width-filled, u, labels)[0].sum())
            amount = -(1.-i_before)/capacity
            n, p = n-amount*filled, (1.+amount)*p-amount*empty
    base = _measure(t, n, p, u, labels)[0]
    denom = np.maximum(width.real, np.finfo(float).tiny)
    gamma = float((abs(n+p-width)/denom).max())
    total = n+p
    r = np.divide(n*p, total, out=np.zeros_like(n), where=total.real > 0.)
    h = _measure(t, r, total-r, u, labels)[0]
    transfer = float(fraction*min(h[0], h[-1]))
    for e, g in enumerate(labels):
        signed = sign if g == 1 else -sign if g == len(h) else 0
        delta = (signed*transfer/h[g-1])*r[:, :, e]
        n[:, :, e] += delta
        p[:, :, e] -= delta
    start = _measure(t, n, p, u, labels)[0]
    expected = np.zeros_like(base)
    expected[0], expected[-1] = sign*transfer, -sign*transfer
    gamma = max(gamma, float((abs(n+p-width)/denom).max()))
    extra = 2*n.nbytes+8*3+8*5*(4*3*2+2+96)+1024
    info = dict(a=1, b=len(h), sign=sign, fraction=fraction, groups=len(h), labels=labels,
                I_before=i_before, I_base=float(base.sum()), I_start=float(start.sum()),
                before=before.tolist(), base=base.tolist(), start=start.tolist(), H=h.tolist(),
                t=transfer, amount=amount, capacity=capacity, gamma_error=gamma,
                group_error=float(abs(start-base-expected).max()), extra_bytes=extra)
    return t, fresh, dict(n=n, p=p, U=u), info


@pytest.mark.parametrize("shift,sign,want,fraction", [
    (2, 1, 1.2, .01), (-2, -1, 1.2, 1.), (2, 0, .8, .01),
    (3, -1, .8, .2), (-3, 1, .8, .1), (2, 1, 1., 1.), (-2, 0, 1., 1.),
])
def test_direct_inverse_and_reciprocal_traces(tmp_path, shift, sign, want, fraction):
    t, fresh, files, info = fixture(tmp_path, shift, sign, want, fraction)
    for array in (*fresh.values(), *files.values()):
        array.flags.writeable = False
    report = response.verify_group_response(t, fresh, files, info)
    assert json.loads(json.dumps(report, allow_nan=False)) == report
    assert report["source_verified"] and report["I_before"] == pytest.approx(want, abs=1.e-13)
    assert report["I_start"] == pytest.approx(1., abs=1.e-13)
    assert max(report["errors"].values()) < 2.e-13
    assert max(report["max_error_ulp"].values()) <= report["limit_ulp"]
    assert report["H"] == pytest.approx(info["H"], abs=1.e-13)
    assert report["t"] == pytest.approx(info["t"], abs=1.e-13)
    assert report["capacity"] == pytest.approx(info["capacity"], abs=1.e-13)
    assert report["amount"] == pytest.approx(info["amount"], abs=1.e-13)
    expected = np.zeros(info["groups"])
    expected[0], expected[-1] = sign*info["t"], -sign*info["t"]
    np.testing.assert_allclose(np.subtract(report["start"], report["base"]), expected, rtol=0., atol=1.e-13)
    charge = _measure(t, files["n"], files["p"], files["U"], info["labels"])
    np.testing.assert_allclose(report["start_p"], charge[1], rtol=1.e-13, atol=1.e-14)


def test_fp_requires_frozen_width_instead_of_width_of_fp_and_its_partner(tmp_path):
    t, fresh, files, info = fixture(tmp_path, want=.8)
    x = (t["axes"]["en"]-t["mu"])/t["axes"]["kT"]
    p = fresh["fresh_p"]
    filled = p/(1.+np.exp(x)[None, None, :, None])
    wrong = float(_measure(t, filled, p-filled, files["U"], info["labels"])[0].sum())
    assert abs(wrong-info["capacity"]) > 1.e-3
    with pytest.raises(ValueError, match="capacity"):
        response.verify_group_response(t, fresh, files, dict(info, capacity=wrong))


@pytest.mark.parametrize("sign", [-1, 1])
def test_subcentres_equal_three_dense_phases_for_piecewise_constant_inputs(tmp_path, sign):
    t, source = _point(tmp_path, sign)
    a = t["axes"]
    eye = np.eye(3)[:, :, None, None]
    n, p = [(source[key].real*eye).astype(complex) for key in ("used_n", "used_p")]
    u = source["used_U"]
    # При неизменных диагоналях на трёх частях ядро Коши телескопируется
    # до интеграла целой ячейки на фазах −1/3, 0 и 1/3, включая торцы.
    charge = np.stack([_measure(t, n, p, u, [1]*5, phase)[:, 0] for phase in (-1/3, 0., 1/3)], axis=1)/3
    _dose(t, float(charge[0].sum()))
    charge /= charge[0].sum()
    a["step"] /= 3
    a["en"] = (a["en"][:, None]+a["step"]*np.array([-1., 0., 1.])).ravel()
    a["ne"] = 15
    t.update(shift=sign*3, voltage=sign*3*a["step"], request=dict(offgrid=3), plan=dict(pad=6, offgrid={}))
    t["operator"]["offgrid"] = 3
    files = dict(n=n.repeat(3, axis=2), p=p.repeat(3, axis=2), U=u)
    info = dict(labels=[1, 2, 3]*5, groups=3, I_start=1., start=charge[0].tolist())
    report = response.verify_group_response(t, None, files, info)
    assert not report["source_verified"] and not {"base", "before", "capacity", "H"} & report.keys()
    np.testing.assert_allclose([report["start"], report["start_p"]], charge, rtol=1.e-12, atol=1.e-14)
    a["en"][2] += 1.e-6
    with pytest.raises(ValueError, match="nodes"):
        response.verify_group_response(t, None, files, info)


def test_ring_batch_and_memory_limit(tmp_path):
    data = fixture(tmp_path)
    normal = response.verify_group_response(*data)
    # В ограниченном бюджете обрабатываем по одному кольцу.
    small = response.verify_group_response(*data, max_bytes=96*1024)
    assert small["layout"]["rings"] == 1 and small["layout"]["estimated_bytes"] <= 96*1024
    assert normal["layout"]["rings"] == 2
    for key in ("H", "before", "base", "start", "start_p"):
        assert small[key] == pytest.approx(normal[key], abs=1.e-13)
    with pytest.raises(ValueError, match="memory"):
        response.verify_group_response(*data, max_bytes=64)


@pytest.mark.parametrize("tail", ("n", "p"))
def test_unresolved_in_width_still_visible_in_each_injection(tmp_path, tail):
    t, fresh, files, info = fixture(tmp_path, sign=0, want=1., tail=tail)
    assert info["amount"] == 0.
    response.verify_group_response(t, fresh, files, info)
    width = files["n"]+files["p"]
    files[tail][0, 0, 0, 0] *= 2.
    assert np.array_equal(width, files["n"]+files["p"])
    with pytest.raises(ValueError, match="transfer "+tail):
        response.verify_group_response(t, fresh, files, info)


@pytest.mark.parametrize("name", ["labels", "faces", "seam", "U", "Gamma", "diagonal", "amount", "H", "start",
                                  "transfer", "target", "pad"])
def test_altered_records_fail_independent_check(tmp_path, name):
    t, fresh, files, info = fixture(tmp_path)
    if name == "labels":
        info["labels"][2] = 2
    elif name == "faces":
        t["axes"]["faces_nm"] = np.array([0., .9, 3., 5.])
    elif name == "seam":
        t["passport"]["interfaces_nm"][1] = 1.1
    elif name == "U":
        fresh["fresh_U"][0] += 1.e-5
    elif name == "Gamma":
        fresh["fresh_p"][0, 0, 0, 0] += 1.e-5
    elif name == "diagonal":
        files["p"][1, 0, 0, 0] = 1.e-30j
    elif name == "amount":
        info["amount"] += 1.e-6
    elif name == "H":
        info["H"][0] += .001
    elif name == "start":
        info["start"][0] += 1.e-6
        info["start"][1] -= 1.e-6
    elif name == "transfer":
        # Прямое I не видит такую малую подмену. Γ сохранена точно.
        index = (0, 0, 2, 1)
        before = files["n"][index]+files["p"][index]
        files["n"][index] += 2.**-42
        files["p"][index] -= 2.**-42
        assert files["n"][index]+files["p"][index] == before
    elif name == "target":
        t["axes"]["target_dimless"] *= 1.01
    else:
        t["plan"]["pad"] -= 1
    with pytest.raises(ValueError, match="transfer n" if name == "transfer" else None):
        response.verify_group_response(t, fresh, files, info)
