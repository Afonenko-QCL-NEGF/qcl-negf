"""Полная матрица пяти физических периодов против рекурсии граничных строк."""
import json

import numpy as np
import pytest

from qcl_negf_results.equilibrium import _E, _HBAR
from qcl_negf_results.equilibrium_bdd_chain import _contact_injection, field_chain


def _case(shift):
    # Две области с разными ширинами. Рама не содержит крайние ячейки.
    q = np.array([[.6, 0.], [0., .8], [.8, 0.], [0., .6]])
    faces = np.array([0., .5, 1., 2.5, 4.])
    wk = np.array([.007, .021])
    rule = dict(first=-3, length=13, pad=3, step=.041, phase=.5, y=.85, cut=-.085, tau=.095)
    field = dict(mu=.17, rule=rule, shift=shift, voltage=shift*rule["step"],
                 potential=[.008, -.005, -.002, .001])
    b = dict(kT=.06, hop=-.075, left=.031, right=-.014, periods=5, continuation=field)
    p = dict(spin=2, L0_m=7e-9, E0_eV=.14, sheet_cm2=3.1e10)
    cfg = dict(rings=2, rank=2)
    measure = faces, np.ones(4), rule["step"], wk
    diagonal = np.array([[.13, .22], [.16, .21], [.40, .49], [.33, .39]])
    links = np.array([-.021, -.055, -.038])
    axis = 1.+np.arange(26).reshape(1, 1, 13, 2)/19

    def state(scale):
        # Комплексные внедиагональные элементы проверяют ориентацию инжекции.
        n = scale*np.array([[.012, .007j], [-.007j, .023]])[:, :, None, None]/axis
        p = np.array([[.035, .006+.01j], [.006-.01j, .057]])[:, :, None, None]*axis/scale
        r = np.array([[.002, -.001j], [.001j, -.002]])[:, :, None, None]*axis
        return dict(n=n, p=p, r=r, h=r-.4j*(n+p), U=np.array([.021, -.014, .001, -.003]))

    lower = np.array([[-.019j, .002], [.002, .009-.027j]])[:, :, None, None]*axis
    files = dict(bdd_frame=q, bdd_diagonal=diagonal, bdd_links=links, contour_1_used=.7*lower)
    return dict(t=dict(passport=p, matsubara=b), cfg=cfg, measure=measure, files=files,
                lower=lower, used=state(1.), fresh=state(1.3))


def _dense(case, k, e, *, upper=False, zero=False):
    """Без исключения торцов. Сдвиг входит непосредственно в каждый диагональный блок."""
    b, files = case["t"]["matsubara"], case["files"]
    field, q = b["continuation"], files["bdd_frame"]
    rule, used = field["rule"], case["used"]
    ne, nz, count = rule["length"], len(q), b["periods"]
    mid = count//2
    z = (e+rule["first"]+rule["phase"]+1j*(rule["y"] if upper else 0.))*rule["step"]
    v = 0. if zero else field["voltage"]
    shift = 0 if zero else field["shift"]
    u = field["potential"] if zero else used["U"]
    faces = case["measure"][0]
    pos = (faces[1:]+faces[:-1])/(2*faces[-1])
    links = np.tile(np.r_[files["bdd_links"], b["hop"]], count)[:-1]
    h = (np.diag(links, 1)+np.diag(links, -1)).astype(complex)
    h[0, 0] += b["left"]
    h[-1, -1] += b["right"]
    rates = np.zeros((4, *h.shape), complex)
    sigma = (files["contour_1_used"] if upper else case["lower"]) if zero else (
        used["h"] if upper else used["r"]-.5j*(used["n"]+used["p"]))
    for m in range(-mid, mid+1):
        block = slice((m+mid)*nz, (m+mid+1)*nz)
        h[block, block] += np.diag(files["bdd_diagonal"][:, k]+u-v*(m+pos-.5))
        j = e+m*shift
        if 0 <= j < ne:
            h[block, block] += q @ sigma[:, :, j, k] @ q.T
            for i, key in enumerate(("n", "p", "n", "p")):
                rate = case["fresh" if i >= 2 else "used"][key]
                rates[i, block, block] = q @ rate[:, :, j, k] @ q.T
    g = np.linalg.inv(z*np.eye(len(h))-h)
    sl = slice(mid*nz, (mid+1)*nz)
    return g[sl, sl], g @ rates @ g.conj().T


@pytest.mark.parametrize("shift", [0, 1, -1, 5, -5])
@pytest.mark.parametrize("complex_energy", [False, True])
def test_both_walls_and_injection_across_the_whole_window(shift, complex_energy):
    case = _case(shift)
    if complex_energy:
        case["t"]["matsubara"]["continuation"]["flux_rule"] = "complex-energy-v1"
    greens, data = field_chain(**case)
    json.dumps(data, allow_nan=False)
    p, b = case["t"]["passport"], case["t"]["matsubara"]
    field, q = b["continuation"], case["files"]["bdd_frame"]
    rule, wk = field["rule"], case["measure"][3]
    step, pad, n = rule["step"], rule["pad"], rule["length"]
    v = field["voltage"]
    e0, length = p["E0_eV"], p["L0_m"]
    coef = _E**2*e0/(_HBAR*length**2*1e4)
    dose = p["sheet_cm2"]*length**2*1e4
    links = np.r_[b["hop"], case["files"]["bdd_links"], b["hop"]]
    charge = np.zeros((2, 4))
    direct, current, moment = np.zeros((3, 5))
    seam = np.zeros((2, n))
    collision = np.zeros((2, n))
    trial = np.zeros((2, 2))
    spectra = []
    for k in range(2):
        a = wk[k]*step*p["spin"]/(2*np.pi)
        total = np.zeros((2, 2), complex)
        for e in range(-pad, n+pad):
            real, rates = _dense(case, k, e)
            upper, _ = _dense(case, k, e, upper=True)
            lo, _ = _dense(case, k, e, zero=True)
            hi, _ = _dense(case, k, e, zero=True, upper=True)
            projected = q.T @ rates[:, 8:12, 8:12] @ q
            l, u = projected[:2]
            expected = dict(G=q.T @ real @ q, L=l, P=u, Y=q.T @ upper @ q, G0=q.T @ lo @ q, Y0=q.T @ hi @ q)
            for key, block in expected.items():
                np.testing.assert_allclose(greens[key][k, pad+e], block, atol=1e-10, rtol=2e-11)
            if not 0 <= e < n:
                continue
            trial[:, 0] += wk[k]*np.sum(abs(projected[2:]-projected[:2])**2, axis=(-2, -1))
            trial[:, 1] += wk[k]*np.sum(abs(projected[:2])**2, axis=(-2, -1))
            total += step*(l+u)/(2*np.pi)
            for j, state in enumerate((case["used"], case["fresh"])):
                into = state["n"][:, :, e, k] @ u
                out = state["p"][:, :, e, k] @ l
                collision[j, e] += a*coef*np.trace(into-out).real

            def weight(z):
                return 1/((np.exp((z-field["mu"])/b["kT"])+1)*(np.exp((rule["cut"]-z)/rule["tau"])+1))

            energy = (e+rule["first"]+rule["phase"])*step
            f, fy = weight(energy), weight(energy+1j*step*rule["y"])
            remainder = rates[0]-f*(rates[0]+rates[1])
            charge[k] += a/dose*(remainder.diagonal().real[8:12]-2*(fy*upper.diagonal()).imag)
            raw = 2*a*coef*links*rates[0].diagonal(1).imag[7:12]
            corrected = raw.copy()
            corrected[1:-1] = 2*a*coef*links[1:-1]*(
                remainder.diagonal(1).imag[8:11]+(fy*(upper-upper.T).diagonal(1)).real)
            direct += raw
            current += corrected
            weighted = e0*(energy-v/2)*raw
            z = energy+1j*step*rule["y"] if complex_energy else energy
            weighted[1:-1] = 2*a*coef*links[1:-1]*e0*(
                (energy-v/2)*remainder.diagonal(1).imag[8:11]
                +((z-v/2)*fy*(upper-upper.T).diagonal(1)).real)
            moment += weighted
            seam[:, e] += raw[[0, -1]]
        spectra.append(np.linalg.norm(total-np.eye(2))/np.sqrt(2.))
    check, cur = data["check"], data["currents"]
    np.testing.assert_allclose(data["charge"]["by_ring"], charge, atol=2e-12)
    np.testing.assert_allclose(data["charge"]["profile"], charge.sum(0), atol=2e-12)
    assert data["charge"]["number"] == pytest.approx(charge.sum(), abs=3e-12)
    for name, arr in dict(current=current, direct=direct, flux=moment, seam=seam, collision=collision).items():
        np.testing.assert_allclose(cur[name], arr, atol=2e-8, rtol=1e-10)
    gap = sum(abs((seam[1, j] if 0 <= j < n else 0.)-(seam[0, j+shift] if 0 <= j+shift < n else 0.))
              for j in range(-n, 2*n))
    b = cur["balance"]
    assert b["seam_L1"] == pytest.approx(gap, abs=1e-8)
    assert b["continuity_L1"] < 1e-8
    for j, name in enumerate(("used", "fresh")):
        x = (np.arange(n)+rule["first"]+rule["phase"])*step-v/2
        power = e0*(x @ collision[j])
        assert b["field_plus_"+name] == pytest.approx(e0*v*current[0]+power, abs=1e-8)
        assert b[name] == pytest.approx(power, abs=1e-8)
    assert check["r_identity"] < 1e-12 and min(check["minimum_psd"]) >= -1e-12
    np.testing.assert_allclose([check["r_K_n"], check["r_K_p"]], np.sqrt(trial[:, 0]/trial[:, 1]), atol=1e-13)
    np.testing.assert_allclose(check["spectral_error_by_ring"], spectra, atol=1e-12)
    assert data["inverse"] < 1e-13
    if shift:
        audit = data["flux_audit"]
        assert audit["complex_energy"] is complex_energy
        assert audit["complex_weight_error_W_cm2"] < 1e-9
        assert audit["local_error_W_cm2"] < 1e-9
        assert audit["legacy_local_error_W_cm2"] > 1e-6
        assert audit["correction_W_cm2"][0] == audit["correction_W_cm2"][-1] == 0.
        assert np.linalg.norm(greens["L"][:, :pad]) > 1e-6
        assert np.linalg.norm(greens["P"][:, -pad:]) > 1e-6
        # Ошибка сдвига не должна скрыться за совпадением суммарных токов.
        unshifted = abs(seam[1]-seam[0]).sum()
        assert not np.isclose(gap, unshifted, atol=1e-8, rtol=1e-10)
    else:
        assert np.max(abs(greens["L"][:, :pad])) == 0.


def test_field_chain_rejects_mismatched_metadata_or_sources():
    case = _case(1)
    field = case["t"]["matsubara"]["continuation"]
    field["voltage"] *= -1
    with pytest.raises(ValueError, match="voltage"):
        field_chain(**case)
    field["voltage"] *= -1
    case["fresh"]["n"][1, 0, 5, 1] += .02j
    with pytest.raises(ValueError, match="Hermitian source"):
        field_chain(**case)
    case = _case(1)
    case["used"]["p"] = case["used"]["p"].swapaxes(2, 3)
    with pytest.raises(ValueError, match="axes"):
        field_chain(**case)
    case = _case(-1)
    case["t"]["matsubara"]["periods"] = 4
    with pytest.raises(ValueError, match="periods"):
        field_chain(**case)


def test_thermal_probe_on_same_inputs_and_corruption():
    from qcl_negf_results.equilibrium_fermi import compare_anchor

    # Оба контакта, две инжекции и полный скачок G без повторного обращения.
    case, probe = _case(0), {}
    with pytest.raises(ValueError, match="probe state"):
        field_chain(**case, zero_probe=probe)
    with pytest.raises(ValueError, match="probe state"):
        field_chain(**_case(1), zero_probe=probe)
    b = case["t"]["matsubara"]
    field = b["continuation"]
    rule = field["rule"]
    x = rule["step"]*(np.arange(rule["length"])+rule["first"]+rule["phase"])
    f = 1/(1+np.exp((x-field["mu"])/b["kT"]))
    source = case["used"]
    source.update(U=np.asarray(field["potential"]), r=case["lower"].real.astype(complex))
    gamma = -2*case["lower"].imag
    source.update(n=(gamma*f[:, None]).astype(complex), p=(gamma*(1-f[:, None])).astype(complex))
    field_chain(**case, zero_probe=probe)
    check = {"status": "conditional", "by_ring": probe["contour"]}
    row = compare_anchor(check, probe)
    assert row["status"] == "conditional" and row["contour_L1"] < 1e-10
    assert row["direct_L1"] > 1e-6 and row["residual_L1"] < 1e-10
    source["n"], source["p"] = source["p"], source["n"]
    field_chain(**case, zero_probe=probe)
    assert compare_anchor(check, probe)["status"] == "inconsistent"
    source["n"], source["p"] = source["p"], source["n"]
    source["r"][0, 0, 0, 0] += .001
    field_chain(**case, zero_probe=probe)
    assert compare_anchor(check, probe)["status"] == "inconsistent"


def test_contact_injection_preserves_tiny_orthogonal_residual_and_sign():
    s, delta, z = 2.**-900, 2.**-31, 1+.5j
    # Строка контакта равна v†, точная инжекция для ранга один равна s δ².
    a = np.array([[-z+delta, 1.]]*3).conj()
    rate = np.array([[[1., z], [z.conjugate(), 1.25]]]*3)*s
    rate[1, 1, 1] -= s*np.finfo(float).eps
    rate[2].fill(0.)
    expected = s*np.array([delta**2, delta**2-np.finfo(float).eps, 0.])
    np.testing.assert_array_equal(_contact_injection(a, rate), expected)
