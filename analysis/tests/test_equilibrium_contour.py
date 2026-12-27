"""Один уровень с известным вычетом и независимыми весами сдвигов LO/LA."""
import hashlib
import json
import math

import numpy as np
import pytest

from qcl_negf_results import equilibrium_contour as contour
from qcl_negf_results.equilibrium import _E, _EPS0, _HBAR, _KB, _read_modes
from qcl_negf_results.equilibrium_matsubara import _mesh


def _moments(kt):
    y = (2*_mesh(7, 17)+1)*math.pi
    x = np.r_[0., np.geomspace(.01, 2.**15, 460)]
    matrix = (y[:, None]/(1j*y[:, None]-x)).real
    coeff = np.linalg.lstsq(matrix.T, -.5*np.tanh(x/2), rcond=4e-15)[0]
    return kt*y, kt*y*coeff


def test_complex_regular_pair_below_fermi_poles():
    kt, mu = .02, -.03
    omega, moment = _moments(kt)
    z = mu+kt*np.array([-.8+1.5j, .7j, 2.2+1.1j])
    level = mu+kt*np.array([-1.9, 0., 1.3])
    g = 1/(mu+1j*omega[None, :]-level[:, None])
    y = contour._regular(z, mu, omega, moment, g[:, :, None, None])
    f = lambda e: 1/(np.exp((e-mu)/kt)+1)
    exact = (f(level)[:, None]-f(z))/(z-level[:, None])
    np.testing.assert_allclose(y[:, :, 0, 0], exact, rtol=2e-12, atol=1e-12)
    assert np.max(abs(exact.imag)) > 1.


@pytest.mark.parametrize("slice_rows", [slice(None), slice(1, 3)])
def test_regular_projection_reflects_before_rows(slice_rows):
    """Даже при квадратном блоке G†Q не равно (GQ)†."""
    mu, omega, moment = .01, np.array([.1, .32]), np.array([.2, -.34])
    z = np.array([.02, .17+.03j])
    q = np.array([[.6, 0.], [0., 1.], [.8, 0.]])
    h = np.array([[.01, .05j, .03], [-.05j, -.1, .02j], [.03, -.02j, .23]])
    g, a = (np.linalg.inv((mu+sign*1j*omega[:, None, None])*np.eye(3)-h)[None]
            for sign in (1, -1))
    u, v = ((x @ q)[:, :, slice_rows] for x in (g, a))
    got = contour._regular_pair(z, mu, omega, moment, u, v)
    full = contour._regular(z, mu, omega, moment, g)
    np.testing.assert_allclose(got, (full @ q)[:, :, slice_rows], atol=1e-13)
    assert np.max(abs(got-contour._regular_pair(z, mu, omega, moment, u, u.conj()))) > 1e-3
    with pytest.raises(ValueError, match="paired"):
        contour._regular_pair(z, mu, omega, moment, u, v[:, :, :1])


def _fresh(z):
    # Уровень в μ. Оба переноса имеют вероятность 1/2.
    step, length, energy, kt = .01, 2e-9, .2*_E, .02
    def line(m):
        return .5/(z-m*step)+.5/(z+m*step)
    lo = (_E**2*(.012*_E)*(1/10-1/12)/(4*_EPS0*energy**2*length)
          * line(6)/math.tanh(1.5))
    # При k = 0 интеграл трёх шляпок от нуля до 1,5 шага известен.
    la = .5/z
    for m, area in ((1, .875), (2, .125)):
        u = m*step/(2*kt)
        la += area*u/math.tanh(u)*line(m)
    la *= step*energy*length/(_HBAR*5000.) * (8*_E)**2*kt/(5300*5000.**2*length**3*energy*np.pi)
    impurity = (_E**2/(2*_EPS0*12*energy*.4))**2*7.5e15/z
    alloy = 4e-29/length**3*(.5/.2)**2*.25*.75/z
    return .015*(lo+la+impurity+alloy)


def _case(root):
    raw = dict(static_relative_permittivity=12., high_frequency_relative_permittivity=10.,
               sound_velocity="5000 m/s", mass_density="5300 kg/m^3", acoustic_deformation_potential="8 eV",
               alloy_potential=".5 eV", primitive_cell_volume="4e-29 m^3",
               interface_roughness_height="2e-10 m", interface_correlation_length="4e-9 m",
               layers=[dict(aluminium_fraction=.25, conduction_band_edge=".1 eV",
                            thickness="2e-9 m", relative_permittivity=12.)])
    a = dict(vertex="point", shifts=2, cutoff=.015, order=16, nangle=4, phase_limit=.4, active=[0, 1, 2])
    p = dict(voltage_per_period_V=0., lattice_K=.02*.2*_E/_KB, L0_m=2e-9, E0_eV=.2, spin=2,
             lo_meV=12., lo_steps=6, acoustic=a, resolved_physics={"physical": raw}, cells=[1],
             k_nm_inv=[0.], donor_cells_cm2=[7.5e11], sheet_cm2=7.5e11, interfaces_nm=[],
             q_s_nm_inv=.2, q_lo_nm_inv=.5, roughness="gaussian", bose=1/math.expm1(3),
             qz_unit="1/L0", lo_longitudinal="continuum",
             longitudinal_quadrature=dict(axis=[], weights=[], method="continuum"))
    cfg = dict(rank=1, rings=1, angles=8, matsubara_contour=True)
    measure = np.array([0., 2.]), np.ones(1), .01, np.array([.015])
    omega, moment = _moments(.02)
    b = dict(kT=.02, history=[dict(mu=0.)], periods=3, hop=0., left=0., right=0., omega=omega,
             profile=[1.], contour=dict(passed=False, rules=[], profile_L1=0.))
    t = dict(passport=p, matsubara=b, hartree_meV=[0.], mode_files={}, mode_endian="little")
    files = dict(matsubara_G=(1/(1j*omega))[None, None, :, None], matsubara_moment=moment,
                 bdd_frame=np.ones((1, 1)), bdd_diagonal=np.zeros((1, 1)), bdd_links=np.empty(0))
    h, pad, first, n = .005, 12, -312, 636
    for i, (phi, y, offset) in enumerate(((.5, 5.75, 144), (0., 5.25, 136)), 1):
        z = (np.arange(first, first+n)+phi+1j*y)*h
        fresh = _fresh(z)
        for key in ("used", "fresh", "previous"):
            name = f"contour_{i}_{key}"
            data = (fresh if key == "fresh" else np.zeros(n)).astype("<c16").tobytes()
            (root/(name+".bin")).write_bytes(data)
            t["mode_files"][name] = dict(element="ComplexF64", shape=[1, 1, n, 1],
                                          sha256=hashlib.sha256(data).hexdigest())
        # f(μ) = 1/2. Вес кольца со спином равен целевой дозе, поэтому N/N₀ = 1/2.
        edge = (first-pad+phi+1j*y)*h
        far = (first+n+pad-1+phi+1j*y)*h
        row = dict(step=1, free_count=0, r_green=1., r_sigma=min(1., max(abs(fresh))),
                   min_G=min(-(1/edge).imag, -(1/far).imag), min_S=0.)
        b["contour"]["rules"].append(dict(first=first, length=n, pad=pad, step=h, phase=phi,
             y=y, cut=(first+offset)*h, tau=4*h, free_count=0, history=[row], number=.5,
             profile=[.5], by_ring=[.5], profile_L1=.5, r_P=.015/(.015+1e-14), mean_U=0., passed=False))
    shapes = contour.contour_shapes(t, cfg, measure)
    files.update({name: _read_modes(root, t, name, shape) for name, shape in shapes.items()})
    return t, cfg, measure, files


def test_raw_charge_is_preserved_and_false_acceptance_rejected(tmp_path):
    t, cfg, measure, files = _case(tmp_path)
    result = contour.verify_contour(tmp_path, t, cfg, measure, files)
    json.dumps(result, allow_nan=False)
    assert result["physical_validation"] == "pending" and not result["passed"]
    assert result["profile_L1"] < 1e-11
    for row in result["rules"]:
        assert row["checked_j"] == list(range(-312, 324))
        assert row["checked_blocks"] == 636 and row["fresh_error"] < 1e-12
        assert row["independent_r_sigma"] == pytest.approx(row["r_sigma"], abs=1e-12)
    assert "fresh_outside_probes" not in result["open_checks"]
    for row in result["rules"]:
        assert row["number"] == pytest.approx(.5, abs=1e-11)
        assert row["gauss"]["r_P_charge_floor"] > .99 and "delta_U" not in row["gauss"]
    t["matsubara"]["contour"]["passed"] = True
    with pytest.raises(ValueError, match="joint verdict"):
        contour.verify_contour(tmp_path, t, cfg, measure, files)


@pytest.mark.parametrize("target", ["number", "by_ring", "phase", "step", "delta_U", "passed", "history"])
def test_reject_false_report(tmp_path, target):
    t, cfg, measure, files = _case(tmp_path)
    row = t["matsubara"]["contour"]["rules"][0]
    if target == "history":
        row["history"][-1]["r_sigma"] = 0.
    else:
        row[target] = {"by_ring": [1.], "passed": True}.get(target, 1.)
    with pytest.raises(ValueError, match="contour"):
        contour.verify_contour(tmp_path, t, cfg, measure, files)


@pytest.mark.parametrize("line, index", [(1, 0), (1, 7), (2, 7), (2, -3)])
def test_integrity_and_physics_are_separate(tmp_path, line, index):
    t, cfg, measure, files = _case(tmp_path)
    key = f"contour_{line}_fresh"
    path = tmp_path/(key+".bin")
    data = files.pop(key).copy()
    # Вне прежней выборки сохраняются знак диссипации и максимум r_sigma.
    data[0, 0, index, 0] *= .8
    path.write_bytes(data.tobytes(order="F"))
    with pytest.raises(ValueError, match="SHA-256"):
        _read_modes(tmp_path, t, key, data.shape)
    t["mode_files"][key]["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    files[key] = _read_modes(tmp_path, t, key, data.shape)
    with pytest.raises(ValueError, match="fresh scattering"):
        contour.verify_contour(tmp_path, t, cfg, measure, files)


def test_full_diagonal_and_free_outer_bands():
    # Непроецированная вторая клетка и обе внешние стенки.
    b = dict(hop=-.02, left=.001, right=.002, periods=3)
    files = dict(bdd_frame=np.array([[1.], [0.]]), bdd_links=np.array([-.01]),
                 bdd_diagonal=np.array([[.15], [.2]]))
    rule = dict(first=-1, pad=2, length=3, phase=.5, y=5.75, step=.01)
    sigma = np.full((1, 1, 3, 1), .03-.012j)
    z, g, diag, err = contour._dyson(b, files, np.zeros(2), rule, sigma)
    assert err < 1e-12
    h = np.diag(np.tile([.15, .2], 3))
    h[0, 0] += .001
    h[-1, -1] += .002
    off = np.diag([-.01, -.02, -.01, -.02, -.01], 1)
    for i, x in enumerate(z):
        applied = np.diag(np.tile([.03-.012j, 0.], 3)) if 2 <= i < 5 else 0.
        full = np.linalg.inv(x*np.eye(6)-h-off-off.T-applied)
        np.testing.assert_allclose(g[0, i, 0, 0], full[2, 2], atol=1e-13)
        if 2 <= i < 5:
            np.testing.assert_allclose(diag[0, i-2], np.diag(full)[2:4], atol=1e-13)


def test_gauss_and_column_major_ring_profiles():
    p = dict(cells=[2], L0_m=2e-9, E0_eV=.2, sheet_cm2=7.5e11, donor_cells_cm2=[1.5e11, 6e11],
             resolved_physics=dict(physical=dict(layers=[dict(thickness="4e-9 m", relative_permittivity=12.)])))
    ring = np.array([[.1, .25], [.3, .35]])
    # Период из двух клеток с разностью числа ±0,15 и двумя гранями между ними.
    u = np.array([1., -1.])*.15*.03*_E/(_EPS0*.2*2e-9*4*12)
    b = dict(profile=[.35, .65])
    rule = dict(by_ring=[.1, .3, .25, .35], profile=b["profile"], profile_L1=0.,
                number=1., r_P=0., mean_U=0., delta_U=0.)
    outcome = contour._observables(p, b, rule, u, ring)["gauss"]
    assert outcome["r_P"] < 1e-12 and outcome["delta_U"] < 1e-12
    # Сохранена общая плотность, перепутаны вклады колец.
    rule["by_ring"] = [.15, .25, .2, .4]
    with pytest.raises(ValueError, match="resolved ring"):
        contour._observables(p, b, rule, u, ring)


def test_negative_spectral_weight_fails_even_outside_probes(tmp_path):
    t, cfg, measure, files = _case(tmp_path)
    name = "contour_1_previous"
    files[name] = files[name].copy()
    files[name][0, 0, 7, 0] = 1e-4j
    with pytest.raises(ValueError, match="previous dissipation"):
        contour.verify_contour(tmp_path, t, cfg, measure, files)
