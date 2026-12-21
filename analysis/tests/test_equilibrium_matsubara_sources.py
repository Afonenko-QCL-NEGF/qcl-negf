"""Прямые спектральные линии и пространственные вершины без итераций."""
import json
import math

import numpy as np
import pytest

from qcl_negf_results import equilibrium_matsubara_sources as ms
from qcl_negf_results.equilibrium import _CHANNELS, _E, _EPS0, _HBAR, _KB, _ifr_vertex
from qcl_negf_results.equilibrium_matsubara import _mesh


def _case(grid="standard", continuum=False):
    length, unit, step, kT = 2e-9, .2, .01, .02
    raw = dict(static_relative_permittivity=12., high_frequency_relative_permittivity=10.,
               sound_velocity="5000 m/s", mass_density="5300 kg/m^3", acoustic_deformation_potential="8 eV",
               alloy_potential=".5 eV", primitive_cell_volume="4e-29 m^3",
               interface_roughness_height="2e-10 m", interface_correlation_length="4e-9 m",
               layers=[dict(aluminium_fraction=.25, conduction_band_edge=".1 eV")])
    longitudinal = (dict(axis=[], weights=[], method="continuum") if continuum else
                    dict(axis=[-2., -1., 0., 1., 2.], weights=[.5, 1., 1., 1., .5]))
    a = dict(model="inelastic", algorithm="direct", vertex="point", shifts=2, cutoff=1.5*step,
             order=16, nangle=4, phase_limit=.4, active=[0, 1, 2])
    p = dict(voltage_per_period_V=0., lattice_K=kT*unit*_E/_KB, L0_m=length, E0_eV=unit,
             lo_meV=12., lo_steps=6, acoustic=a, resolved_physics={"physical": raw}, cells=[1],
             faces_nm=[0., 2.], tolerance_nm=1e-14, radial_weights=[.015], k_nm_inv=[0.],
             donor_cells_cm2=[3e10], interfaces_nm=[], q_s_nm_inv=.2, q_lo_nm_inv=.5,
             roughness="gaussian", bose=1/math.expm1(3), angular_method="uniform",
             qz_unit="1/L0", lo_longitudinal="continuum" if continuum else "axis",
             longitudinal_quadrature=longitudinal)
    cfg = dict(matsubara_grid=grid, angles=8, qz_nodes=5, qmax_nm_inv=1., rank=1, rings=1,
               lo_longitudinal=p["lo_longitudinal"])
    indices = _mesh(7, 17) if grid == "standard" else _mesh(9, 20)
    measure = (np.array(p["faces_nm"]), np.ones(1), step, np.array(p["radial_weights"]))
    args = dict(p=p, cfg=cfg, measure=measure, frame=np.ones((1, 1)), indices=indices, kT=kT,
                omega=(2*indices+1)*np.pi*kT)
    g, sigma = _exact(indices, continuum)
    return dict(**args, green=g, fresh=sigma)


def _exact(indices, continuum):
    # Три линии обоих знаков и непосредственно на μ. Суммарная масса 1.
    thermal, step, length, energy = .02, .01, 2e-9, .2*_E
    z = 1j*(2*indices+1)*np.pi

    def line(d):
        ans = np.zeros_like(z)
        for pole, mass in ((-2.25, .25), (0., .25), (1.45, .5)):
            f = 1/(1+math.exp(pole))
            prob = .5+(f-.5)*math.tanh(d/2)
            ans += mass*(prob/(z-pole+d)+(1-prob)/(z-pole-d))
        return ans/thermal

    g = line(0.)
    # Одна точечная вершина при k=0. Интегралы трёх шляпок от 0 до 1.5 шага.
    q_step = step*energy*length/(_HBAR*5000.)
    scale_la = (8*_E)**2*thermal/(5300*5000.**2*length**3*energy)
    la = .5*g
    for m, area in ((1, .875), (2, .125)):
        d = m*step/thermal
        la += area*d*(1+math.exp(-d))/(2*(1-math.exp(-d)))*line(d)
    la *= q_step*scale_la/np.pi
    # q_LO L₀=1. На конечной оси суммарный вес 1 + 2/2 + 1/5.
    lo = (_E**2*(.012*_E)*(1/10-1/12)/(4*np.pi*_EPS0*energy**2*length) *
          (np.pi if continuum else 2.2)*line(3.)/math.tanh(1.5))
    ii = (_E**2/(2*_EPS0*12*energy*.4))**2*3e14*g
    alloy = 4e-29/length**3*(.5/.2)**2*.25*.75*g
    return g[None, None, :, None], (.015*np.stack((lo, la, ii, 0*g, alloy), axis=-1))[None, None, :, None]


@pytest.mark.parametrize("grid,continuum", [("standard", False), ("refined", True)])
def test_five_channels_from_exact_lines_and_extra_frequencies(tmp_path, grid, continuum):
    case = _case(grid, continuum)
    for key in ("fresh", "green"):
        data = case[key]
        path = tmp_path/(key+".bin")
        path.write_bytes(data.tobytes(order="F"))
        case[key] = np.memmap(path, dtype=complex, shape=data.shape, mode="r", order="F")
    extra = np.array([0, 127, 2, 17388])
    cg, expected = _exact(extra, continuum)
    received = []
    out = ms.verify_matsubara_scattering(**case, control_indices=extra, control_green=cg,
                                        control_sink=received.append)
    json.dumps(out, allow_nan=False)
    assert out["checked_channels"] == _CHANNELS and not out["unchecked_channels"]
    assert "fixed_point_residuals" not in out
    assert max(out["channel_residuals"].values()) < 1e-12
    assert out["control_evaluated"] and len(received) == 1
    np.testing.assert_allclose(received[0], expected, atol=1e-14, rtol=1e-12)
    # При изменённой контрольной G меняются упругие члены и только LA₀ из фононов.
    ms.verify_matsubara_scattering(**case, control_indices=extra, control_green=2*cg,
                                   control_sink=received.append)
    np.testing.assert_allclose(received[1][..., 2:], 2*expected[..., 2:], atol=1e-14, rtol=1e-12)
    np.testing.assert_array_equal(received[1][..., 0], received[0][..., 0])
    assert not np.allclose(received[1][..., 1], received[0][..., 1])


def test_fresh_replay_and_stationarity_are_distinct():
    case = _case()
    initial = np.zeros_like(case["fresh"])
    initial[0, 0, 3, 0, 3] = 1.01e-12j
    out = ms.verify_matsubara_scattering(**case, applied=initial)
    assert max(out["channel_block_max"].values()) < 1e-12
    assert out["fixed_point_residuals"]["IFR"] == 1.01e-12
    for j, name in enumerate(_CHANNELS):
        x, y = initial[..., j], case["fresh"][..., j]
        peak = np.max(abs(x-y)/np.maximum(1., np.maximum(abs(x), abs(y))))
        assert out["fixed_point_residuals"][name] == pytest.approx(peak, abs=1e-15, rel=1e-13)


@pytest.mark.parametrize("channel", _CHANNELS)
def test_each_channel_is_required_even_for_zero_strength(channel):
    case = _case()
    value = case["fresh"][..., _CHANNELS.index(channel)]
    if channel == "IFR":
        value[0, 0, 0, 0] = 1e-300j
    else:
        value *= 2  # в ядре столкновений нет спинового множителя
    with pytest.raises(ValueError, match=channel):
        ms.verify_matsubara_scattering(**case)


def test_unreconstructed_angles_and_qz_reject_before_control():
    case = _case()
    case["cfg"]["longitudinal_tolerance"] = .001
    with pytest.raises(ValueError, match="unchecked LO"):
        ms.verify_matsubara_scattering(**case)
    case = _case()
    case["cfg"]["angular_tolerance"] = .001
    case["p"]["angular_method"] = "adaptive"
    with pytest.raises(ValueError, match="unchecked LO, impurity, IFR"):
        ms.verify_matsubara_scattering(**case, control_indices=np.array([0]),
                                       control_green=case["green"][:, :, :1], control_sink=pytest.fail)


def test_reject_inconsistent_measures_axes_and_incomplete_control():
    case = _case()
    case["p"]["radial_weights"] = [.03]
    with pytest.raises(ValueError, match="radial"):
        ms.verify_matsubara_scattering(**case)
    case = _case()
    case["p"]["longitudinal_quadrature"]["weights"][0] = 1.
    with pytest.raises(ValueError, match="LO weights"):
        ms.verify_matsubara_scattering(**case)
    with pytest.raises(ValueError, match="control G"):
        ms.verify_matsubara_scattering(**_case(), control_indices=np.array([0]))
    case = _case()
    case["omega"][0] *= 2
    with pytest.raises(ValueError, match="frequencies"):
        ms.verify_matsubara_scattering(**case)


def _slab():
    p = _case()["p"]
    raw = p["resolved_physics"]["physical"]
    raw["layers"].append(dict(aluminium_fraction=0., conduction_band_edge="0 eV"))
    p.update(cells=[2, 1], faces_nm=[0., 1., 2.5, 4.5], interfaces_nm=[0., 2.5],
             donor_cells_cm2=[1e10, 2e10, 0.])
    faces = np.array(p["faces_nm"])/2.
    return p, raw, .5*(faces[1:]+faces[:-1]), np.diff(faces), np.array([0., .28])


def test_ifr_vertex_requires_matching_bdd_card_and_passport():
    v = dict(ifr_vertex="local_product")
    cfg = dict(matsubara_grid="standard")
    assert _ifr_vertex(cfg, {}) == "amplitude"
    assert _ifr_vertex(cfg | v, v) == "local_product"
    for card, passport in ((v, v), (cfg, v), (cfg | v, {}), (cfg | v, dict(ifr_vertex="unknown"))):
        with pytest.raises(ValueError, match="IFR vertex"):
            _ifr_vertex(card, passport)


@pytest.mark.parametrize("product", [False, True])
@pytest.mark.parametrize("rough", ["gaussian", "exponential"])
def test_spatial_vertices_against_explicit_local_matrices(rough, product):
    p, raw, x, widths, k = _slab()
    p["roughness"] = rough
    if product:
        p["ifr_vertex"] = "local_product"
    wk = np.array([.007, .031])
    q = np.array([[1., 1.], [1., -1.], [0., 2.]])/np.sqrt([2., 6.])
    g = np.array([[[1.-2j, .4j], [.4j, -1.-1j]], [[.6-1j, .5], [.5, 1.-.7j]]])[:, None]
    ii, probes, strength, angular = ms._elastic(p, raw, x, widths, q, k, 8)
    got = [ms._spatial(g, q, ii, wk), ms._sites(g, probes, strength, angular*wk),
           ms._sites(g, q, ms._alloy(p, raw, widths), wk[None])]
    # Считаем V G V для каждой вершины по отдельности. Шов односторонний.
    wave = q / np.sqrt(widths[:, None])
    first, inner = wave[0], (4*wave[1]+3*wave[2])/7.
    faces = [np.sqrt(np.pi)*.1*2*.5*np.outer(v, v) for v in (first, inner)]
    if product:
        # Одна случайная высота на обе ячейки. Корреляция сторон грани сохраняется.
        d = np.sqrt(np.pi)*.1*2*.5*np.array([[1., 0., 0.], [0., 4/7, 3/7]])/widths
        np.testing.assert_allclose(ms._interface_products(p, raw, x, widths), d, atol=1e-16, rtol=2e-14)
        faces = [q.T @ np.diag(row) @ q for row in d]
    # У объёмного сплава остаётся мера ячейки Δx после четырёх огибающих.
    alloy = [math.sqrt(4e-29/(2e-9)**3*.25*.75*widths[i])*2.5*np.outer(v, v)
             for i, v in enumerate(wave[:2])]
    expected = np.zeros((3, *g.shape), complex)
    for i, j in np.ndindex(2, 2):
        for a in range(8):
            radius = math.sqrt(k[i]**2+k[j]**2-2*k[i]*k[j]*math.cos(2*np.pi*a/8))
            factor = math.exp(-radius**2) if rough == "gaussian" else 2/(1+4*radius**2)**1.5
            for site, dose in enumerate((1e14, 2e14)):
                v = q.T @ np.diag(np.exp(-radius*abs(x-x[site]))) @ q
                v *= _E*math.sqrt(dose)/(2*_EPS0*12*.2*(radius+.4))
                expected[0, i] += wk[j]/8*(v @ g[j] @ v)
            for v in faces:
                expected[1, i] += wk[j]*factor/8*(v @ g[j] @ v)
        for v in alloy:
            expected[2, i] += wk[j]*(v @ g[j] @ v)
    for actual, ref in zip(got, expected, strict=True):
        np.testing.assert_allclose(np.broadcast_to(actual, ref.shape), ref, atol=1e-17, rtol=2e-14)


def test_cell_la_against_integrated_plane_waves_and_separate_hats():
    p, raw, x, widths, k = _slab()
    p["acoustic"]["vertex"] = "cell"
    actual = np.stack(list(ms._acoustic(p, raw, x, widths, k, .01, .02)))
    # Независимое интегрирование с 96 узлами и точной разностью фаз
    # на обеих гранях вместо sinc в центрах ячеек.
    hv = _HBAR*5000/(2e-9*.2*_E)
    scale = (8*_E)**2*.02/(5300*5000.**2*(2e-9)**3*.2*_E)
    nodes, weights = np.polynomial.legendre.leggauss(96)
    expected = np.zeros_like(actual)
    for i, j in np.ndindex(2, 2):
        for phi in np.pi*(np.arange(4)+.5)/4:
            radius2 = k[i]**2+k[j]**2-2*k[i]*k[j]*math.cos(phi)
            limits = np.sqrt(np.maximum(0., (np.array([0., .01, .015])/hv)**2-radius2))
            for a, b in zip(limits[:-1], limits[1:], strict=True):
                z = (nodes+1)*(b-a)*.5+a
                t = np.sqrt(z**2+radius2)*hv/.01
                lo, hi = (np.exp(1j*np.outer(x+s*widths, z)) for s in (-.5, .5))
                wave = (hi-lo)/(1j*np.outer(widths, z))
                for m, channel in enumerate(expected):
                    w = weights*np.maximum(0., 1.-abs(t-m))*(b-a)*scale/(8*np.pi)
                    channel[i, j] += ((wave*w) @ wave.conj().T).real
    np.testing.assert_allclose(actual, expected, rtol=2e-12, atol=1e-16)


@pytest.mark.parametrize("continuum", [False, True])
def test_lo_spatial_kernel_and_azimuth(continuum):
    p, raw, x, _, k = _slab()
    case = _case(continuum=continuum)
    for key in ("longitudinal_quadrature", "lo_longitudinal"):
        p[key] = case["p"][key]
    kernel = ms._optical(p, case["cfg"], raw, x, k)
    z = np.arange(-2, 3)
    distance = np.subtract.outer(x, x)
    coeff = _E**2*(.012*_E)*(1/10-1/12)/(4*np.pi*_EPS0*(.2*_E)**2*2e-9)/math.tanh(1.5)
    for i, j in np.ndindex(2, 2):
        value = np.zeros_like(distance)
        for phi in np.pi*np.arange(8)/4:
            a = math.sqrt(k[i]**2+k[j]**2-2*k[i]*k[j]*math.cos(phi)+1)
            if continuum:
                value += np.exp(-a*abs(distance))*np.pi/a
            else:
                value += np.trapezoid(np.cos(distance[..., None]*z)/(a*a+z*z), z)
        np.testing.assert_allclose(kernel[i, j], coeff*value/8, rtol=1e-14, atol=1e-17)


def test_weak_channel_cannot_hide_behind_absolute_floor():
    a = np.full((2, 3, 2, 2), 1e-300j)
    with pytest.raises(ValueError, match="relative"):
        ms._residual("alloy", a, a*1.01)


def test_rotated_frame_noncommuting_rings_and_control_order():
    case = _case()
    p, raw, x, widths, k = _slab()
    wk = np.array([.007, .031])
    p.update(k_nm_inv=(k/2).tolist(), radial_weights=wk.tolist(), roughness="exponential")
    p["acoustic"]["vertex"] = "cell"
    q = np.array([[1., 1.], [1., -1.], [0., 2.]])/np.sqrt([2., 6.])
    rotation = np.array([[.6, .8], [-.8, .6]])
    controls = np.array([63, 2, 2713, 135, 0])
    indices = np.r_[case["indices"], controls]
    z = 1j*(2*indices+1)*np.pi

    def lines(shift):
        ans = np.zeros((2, len(z), 2, 2), complex)
        for j, (basis, centers) in enumerate(((np.eye(2), (-4., .1)), (rotation, (3.2, -1.5)))):
            for pole, v in zip(centers, basis, strict=True):
                f = 1/(1+math.exp(pole))
                prob = .5+(f-.5)*math.tanh(shift/2)
                g = (prob/(z-pole+shift)+(1-prob)/(z-pole-shift))/.02
                ans[j] += g[:, None, None]*np.outer(v, v)
        return ans

    # Пространственные операторы проверены выше. Здесь перенос каждой
    # линии аналитический. Полученную Σ поворачиваем вместе с базисом.
    g = lines(0.)
    lo = ms._spatial(lines(3.), q, ms._optical(p, case["cfg"], raw, x, k), wk)
    la = np.zeros_like(g)
    for m, kernel in enumerate(ms._acoustic(p, raw, x, widths, k, .01, .02)):
        strength = .25*m/math.tanh(.25*m) if m else 1.
        la += strength*ms._spatial(lines(.5*m), q, kernel, wk)
    ii, probes, strength, angular = ms._elastic(p, raw, x, widths, q, k, 8)
    impurity = ms._spatial(g, q, ii, wk)
    rough = ms._sites(g, probes, strength, angular*wk)
    alloy = ms._sites(g, q, ms._alloy(p, raw, widths), wk[None])

    def rotate(value):
        return (rotation.T @ np.broadcast_to(value, g.shape) @ rotation).transpose(2, 3, 1, 0)

    sigma = np.stack([rotate(c) for c in (lo, la, impurity, rough, alloy)], axis=-1)
    n = len(case["indices"])
    case["cfg"].update(rank=2, rings=2)
    case.update(p=p, frame=q @ rotation, green=rotate(g)[:, :, :n], fresh=sigma[:, :, :n],
                measure=(np.array(p["faces_nm"]), np.ones(3), .01, wk))
    received = []
    out = ms.verify_matsubara_scattering(**case, control_indices=controls, control_green=rotate(g)[:, :, n:],
                                        control_sink=received.append)
    assert max(out["channel_residuals"].values()) < 1e-12
    np.testing.assert_allclose(received[0], sigma[:, :, n:], atol=1e-14, rtol=1e-12)
    case["green"][0, 1, 0, 0] += .1j
    with pytest.raises(ValueError, match="G transpose"):
        ms.verify_matsubara_scattering(**case)
