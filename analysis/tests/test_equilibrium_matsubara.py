"""Малая открытая БДД и проверки отказа, без Julia и архивов расчётов."""
from __future__ import annotations

import hashlib
import json
import math
import sys

import numpy as np
import pytest

from qcl_negf_results import equilibrium_matsubara as m
from qcl_negf_results.equilibrium import _CHANNELS, _E, _EPS0, _HBAR, _KB, _M0


def _save(root, report, key, a):
    path = root/(key+".bin")
    data = a.tobytes(order="F")
    path.write_bytes(data)
    report["mode_files"][key] = dict(element="ComplexF64" if np.iscomplexobj(a) else "Float64",
                                     shape=list(a.shape), sha256=hashlib.sha256(data).hexdigest())


def _check_data(n, kt, control):
    domain, count, tol = (2.**16.5, 719, 2e-15) if control else (2.**15, 460, 4e-15)
    if len(n) == 160:
        domain, count, tol = 2.**17, 719 if control else 550, 2e-15
    y = (2*n+1)*math.pi
    x = np.r_[0., np.geomspace(.01, domain, count)]
    line = y[:, None]/(1j*y[:, None]-x)
    coeff = np.linalg.lstsq(line.real.T, -.5*np.tanh(x/2), rcond=tol)[0]
    dest = m._control_indices(n) if control else n
    probes = np.unique(np.r_[dest, n[::7], np.arange(12), 24, 146, 1530, 7619, 76211, 355760, 1594521])
    expected_ranks = [70, 66] if len(n) == 160 else ([67, 64] if control else [59, 56])
    check = dict(control=control, sample_count=count, domain=domain, svd_tolerance=tol,
                 ranks=expected_ranks, ntest=1010, nfrequencies=len(probes),
                 moment_norm=float(np.sum(abs(coeff))), row_norm=4., function_error=1e-14,
                 integral_error=1e-15, moment_error=1e-14)
    return check, kt*y*coeff


def _model(root, grid="standard"):
    # Девять равноотстоящих центров, три периода, нулевой вход Σ.
    # Центральная диагональ при μ в центре зоны равна 1/2 на каждом узле.
    length, unit, mass, kt = 2e-9, .2, .1, .03
    e0 = unit*_E
    t = _HBAR**2/(2*_M0*mass*e0*length**2)
    velocity = 5000.
    step = _HBAR*velocity/(length*e0)
    mu = 2*t
    dose, weight = .03, .01
    sheet = dose/(length**2*1e4)
    layer = dict(thickness="6e-9 m", conduction_band_edge="0 eV", aluminium_fraction=.25,
                 relative_permittivity=12., transverse_relative_mass=mass, longitudinal_relative_mass=mass)
    raw = dict(static_relative_permittivity=12., high_frequency_relative_permittivity=10.,
               sound_velocity="5000 m/s", mass_density="5300 kg/m^3", acoustic_deformation_potential="8 eV",
               alloy_potential=".5 eV", primitive_cell_volume="4e-29 m^3",
               interface_roughness_height="2e-10 m", interface_correlation_length="4e-9 m", layers=[layer])
    ac = dict(model="inelastic", algorithm="direct", vertex="point", shifts=1, cutoff=step, order=16,
              nangle=4, phase_limit=8., active=[0, 1])
    p = dict(voltage_per_period_V=0., lattice_K=kt*e0/_KB, L0_m=length, E0_eV=unit, Eref_eV=0.,
             lo_meV=3*step*unit*1e3, lo_steps=3, acoustic=ac, resolved_physics=dict(physical=raw),
             cells=[3], faces_nm=[0., 2., 4., 6.], tolerance_nm=3e-14, radial_weights=[weight],
             k_nm_inv=[0.], donor_cells_cm2=[0., sheet, 0.], interfaces_nm=[], q_s_nm_inv=.2,
             q_lo_nm_inv=.5, roughness="gaussian", bose=1/math.expm1(3*step/kt), spin=2,
             angular_method="uniform", qz_unit="1/L0", lo_longitudinal="continuum", sheet_cm2=sheet,
             longitudinal_quadrature=dict(axis=[], weights=[], method="continuum"), projection_loss=0.)
    cfg = dict(matsubara_grid=grid, lo_longitudinal="continuum", angles=8,
               rank=3, rings=1, periods=3, bdd_periods=3,
               modes=1, free_steps=8, max_dress=1, poisson_steps=2, interface_count=0, phase=0.,
               eta_meV=0., acoustic_model="inelastic", dump_modes=True, dump_sources=True,
               projection_limit=1e-8, tolerance=1e-12, poisson_tolerance=1e-7)
    count, factor = (120, 7) if grid == "standard" else (181, 9)
    n = np.unique(np.rint(2.**(np.arange(count)/factor)-1).astype(int))
    measure = (np.array(p["faces_nm"]), np.full(3, mass), step, np.array([weight]))
    angle = np.arange(1, 10)*math.pi/10
    columns = math.sqrt(.2)*np.sin(np.arange(4, 7)[:, None]*angle)
    energy = -2*t*np.cos(angle)
    dx = np.abs(np.subtract.outer(np.arange(3), np.arange(3)))

    def exact(dest):
        def shifted(shift):
            z = 1j*kt*math.pi*(2*dest[:, None]+1)-energy
            prob = .5-.5*np.tanh(energy/(2*kt))*math.tanh(shift/(2*kt))
            return np.einsum("wa,ia,ja->ijw", prob/(z+shift)+(1-prob)/(z-shift), columns, columns)

        green = shifted(0.)
        # Одна точка k=0. Точные интегралы (1−q)cos(qx) и q cos(qx), q ∈ [0,1].
        first = .5*np.sinc(dx/(2*math.pi))**2
        second = np.sinc(dx/math.pi)-first
        thermal = .5*step/kt
        la = (8*_E)**2*kt/(5300*velocity**2*length**3*e0*math.pi)
        acoustic = la*(first[..., None]*green + second[..., None]*
                       (thermal/math.tanh(thermal))*shifted(step))
        lo = _E**2*(3*step)*(1/10-1/12)/(4*_EPS0*e0*length*math.tanh(3*thermal))
        polar = lo*np.exp(-dx)[..., None]*shifted(3*step)
        impurity = (_E/(2*_EPS0*12*unit*length*.4))**2*dose*green
        alloy = 4e-29/length**3*(.5/unit)**2*.25*.75*np.eye(3)[..., None]*green
        channels = weight*np.stack((polar, acoustic, impurity, 0*green, alloy), axis=-1)
        return green[..., None], channels[:, :, :, None]

    g, fresh = exact(n)
    check, moment = _check_data(n, kt, False)
    residuals = np.max(np.linalg.norm(fresh, axis=(0, 1)), axis=(0, 1)).tolist()
    row = dict(step=1, action="raw", number=1., raw_number=1., profile_L1=0.,
               channel_residuals=residuals, r_sigma=max(residuals), r_green=1., mu=mu, free_count=0,
               mode="direct", groups=1, used_groups=1, bound=0., delta_mu=0.)
    b = dict(grid=grid, indices=n.tolist(), omega=((2*n+1)*math.pi*kt).tolist(), kT=kt,
             periods=3, interface_count=0, hop=-t, left=0., right=0., start="zero", bare_mu=mu,
             profile=[1/3]*3, raw_profile=[1/3]*3, status="budget", check=check, history=[row],
             free_count=0, dyson_check=dict(min_boundary=1., min_system=1., solve_residual=1e-16,
             reciprocity=0., min_S=0., min_G=m._minimum(g)),
             chain_check=dict(frame_error=0., centre_error=1e-15, eigen_residual=1e-15))
    report = dict(passport=p, matsubara=b, physical_validation="pending", discrete_stationary=False,
                  channels=_CHANNELS, construction_converged=False, poisson_enabled=True, mode_files={},
                  mode_endian=sys.byteorder, hartree_meV=[0.]*3, mu_meV=mu*unit*1e3,
                  mu_absolute_meV=mu*unit*1e3)
    files = dict(bdd_frame=np.eye(3), bdd_diagonal=np.full((3, 1), mu), bdd_links=np.full(2, -t),
                 matsubara_moment=moment, matsubara_G=g, matsubara_used=np.zeros_like(fresh),
                 matsubara_fresh=fresh)
    for name, a in files.items():
        _save(root, report, name, a)
    return report, cfg, measure, files, exact


@pytest.mark.parametrize("grid", ["standard", "refined"])
def test_bare_budget_and_analytic_scattering(tmp_path, grid):
    t, cfg, measure, *_ = _model(tmp_path, grid)
    result = m.verify_matsubara(tmp_path, t, cfg, measure)
    json.dumps(result, allow_nan=False)
    assert result["status"] == "budget" and not result["construction_converged"]
    assert not result["last_step_passed"] and "last_step_disagreement" not in result["open_checks"]
    assert max(result["operator"]["fixed_point_residuals"].values()) == pytest.approx(result["r_sigma"])
    assert result["operator"]["checked_channels"] == _CHANNELS
    assert result["physical_validation"] == "pending" and not result["discrete_stationary"]
    assert result["profile"] == pytest.approx([1/3]*3, abs=1e-12)
    assert result["projection_error"] < 1e-12 and result["gauss"]["r_P"] > .9
    assert result["control"] is None and result["free_count"] == 0
    audit = result["fermi_measure"]
    if grid == "standard":
        assert audit["status"] == "conditional" and audit["bound_L1"] < 1e-10
        assert audit["by_ring"][0] == pytest.approx([1/3]*3, abs=1e-12)
        assert audit["profile_L1"] < 1e-12
        assert audit["radius_source"] == "frozen_full_chain_residual"
        assert audit["moment_scope"] == "individual_real_imaginary"
        assert audit["real_error_L1"]+audit["imag_error_L1"] <= audit["bound_L1"]
    else:
        assert audit == {"status": "unavailable", "reason": "unsupported_grid"}


@pytest.mark.parametrize("name", ["bdd_frame", "bdd_diagonal", "bdd_links", "matsubara_moment",
                                  "matsubara_G", "matsubara_used", "matsubara_fresh"])
def test_changed_binary_with_matching_digest(tmp_path, name):
    t, cfg, measure, files, _ = _model(tmp_path)
    if name == "matsubara_fresh":
        # Даже после замены всех заявленных невязок новую Σ отклоняет независимый оператор.
        files[name] *= .99
        row = t["matsubara"]["history"][0]
        row["r_sigma"] *= .99
        row["channel_residuals"] = [.99*x for x in row["channel_residuals"]]
    else:
        files[name].flat[0] += .01
    _save(tmp_path, t, name, files[name])
    with pytest.raises(ValueError, match="fresh" if name == "matsubara_fresh" else None):
        m.verify_matsubara(tmp_path, t, cfg, measure)


@pytest.mark.parametrize("key,value", [
    ("bdd_periods", 4), ("interface_count", True), ("matsubara_compress", 1),
    ("field_stride", -1), ("dump_sources", False), ("phase", .25), ("free_steps", 7),
    ("acoustic_model", "elastic"), ("la_algorithm", "guarded_local_fft"), ("fft", True),
    ("angular_tolerance", 1e-8), ("longitudinal_tolerance", 1e-8),
])
def test_bad_options(key, value, tmp_path):
    t, cfg, measure, *_ = _model(tmp_path)
    with pytest.raises(ValueError):
        m.verify_matsubara(tmp_path, t, cfg | {key: value}, measure)


@pytest.mark.parametrize("name", ["left", "frequency", "moment", "mu", "number", "status",
                                  "previous", "claimed", "truncated"])
def test_false_report(tmp_path, name):
    t, cfg, measure, *_ = _model(tmp_path)
    b = t["matsubara"]
    if name == "left":
        b["left"] += .001
    elif name == "frequency":
        b["indices"][14] += 1
        b["omega"][14] += 2*math.pi*b["kT"]
    elif name == "moment":
        b["check"]["moment_error"] = 1e-10
    elif name == "mu":
        t["mu_absolute_meV"] += 1.
    elif name == "number":
        b["profile"][1] *= .9
    elif name == "status":
        b["status"], t["construction_converged"] = "converged", True
    elif name == "previous":
        t["mode_files"]["matsubara_previous_G"] = t["mode_files"]["matsubara_G"]
    elif name == "claimed":
        t["discrete_stationary"] = True
    elif name == "truncated":
        cfg["max_dress"] += 1
    with pytest.raises(ValueError):
        m.verify_matsubara(tmp_path, t, cfg, measure)


@pytest.mark.parametrize("grid", ["standard", "refined"])
def test_control_five_shared_and_twenty_eight_new(tmp_path, grid):
    t, _, _, files, exact = _model(tmp_path, grid)
    b = t["matsubara"]
    ix = np.array(b["indices"])
    dest = m._control_indices(ix)
    g, source = exact(dest)
    s = np.linalg.norm(source, axis=(0, 1))
    row = dict(indices=dest.tolist(), check=_check_data(ix, b["kT"], True)[0], r_green=0.,
               r_sigma=float(s.max()), r_new=float(s[5:].max()), r_anchor=float(s[:5].max()),
               channel_residuals=s.max(axis=(0, 1)).tolist(), min_S=0., min_G=m._minimum(g), passed=False)
    chain = files["bdd_diagonal"], files["bdd_links"], (b["hop"], 0., 0.), 3, files["bdd_frame"]
    args = chain, np.zeros(3), b["bare_mu"], b["grid"], ix, b["kT"], files["matsubara_G"], files["matsubara_used"]
    audit, kwargs = m._control(row, *args)
    assert audit["checked_passed"] is None
    assert len(set(dest).difference(ix)) == 28 and len(set(dest).intersection(ix)) == 5
    np.testing.assert_allclose(kwargs["control_green"], g, atol=1e-12)
    kwargs["control_sink"](source)
    assert audit["checked_passed"] is False
    with pytest.raises(ValueError):
        m._control(row | {"passed": True}, *args)
    with pytest.raises(ValueError):
        m._control(row | {"indices": dest[::-1].tolist()}, *args)


def test_schur_ends_against_full_open_chain():
    rng = np.random.default_rng(42)
    z = np.array([-.3+.07j, .37+.11j])
    frame = np.linalg.qr(rng.normal(size=(5, 2)))[0]
    h = np.diag(np.arange(5)/10.)-np.diag([.8]*4, 1)-np.diag([.8]*4, -1)
    sigma = np.stack((np.diag([.1-.02j, .2-.04j]), np.diag([.3-.08j, .4-.03j])), axis=-1)
    ends, periods = (-.6, .25, -.15), 5
    calculated, _ = m._central(z, h, frame, sigma, ends, periods)
    for i, omega in enumerate(z):
        full = np.kron(np.eye(periods), h+frame@sigma[..., i]@frame.T)
        for k in range(5, 25, 5):
            full[k-1, k] = full[k, k-1] = ends[0]
        full[0, 0] += ends[1]
        full[-1, -1] += ends[2]
        centre = np.linalg.inv(omega*np.eye(25)-full)[10:15, 10:15]
        np.testing.assert_allclose(calculated[i], centre, atol=1e-13, rtol=1e-13)


def test_stationary_window_and_chemical_update(tmp_path):
    t, cfg, *_ = _model(tmp_path)
    b, p = t["matsubara"], t["passport"]
    cfg.update(max_dress=12, matsubara_compress=True)
    p["acoustic"]["shifts"] = 4
    first = b["history"][0] | dict(groups=4, used_groups=4)
    shifted = first | dict(action="chemical", step=2, number=1.5, raw_number=1.5, r_green=.1,
                           delta_mu=-b["kT"]*math.log(1.5), mode="compressed", used_groups=2, bound=1e-15)
    free = first | dict(action="free", mu=first["mu"]+shifted["delta_mu"], r_green=0., r_sigma=0.,
                        channel_residuals=[0.]*5, r_P=0., delta_U=0., mean_U=0., min_S=0., min_G=1.)
    tail = [free | dict(step=i+3, free_count=i) for i in range(9)]
    b.update(history=[first, shifted, *tail], status="converged", control=dict(passed=True), free_count=8)
    assert m._history(p, cfg, b, np.zeros(3)) == 0
    b.update(status="unresolved", control=dict(passed=False))
    assert m._history(p, cfg, b, np.zeros(3)) == 0
    tail[0]["free_count"] = 1
    with pytest.raises(ValueError):
        m._history(p, cfg, b, np.zeros(3))
    tail[0]["free_count"] = 0
    shifted["delta_mu"] *= -1
    with pytest.raises(ValueError):
        m._history(p, cfg, b, np.zeros(3))
    shifted.update(delta_mu=-shifted["delta_mu"], bound=3e-14)
    with pytest.raises(ValueError):
        m._history(p, cfg, b, np.zeros(3))
    shifted.update(mode="fallback", used_groups=4)
    assert m._history(p, cfg, b, np.zeros(3)) == 0
    tail[-1].update(mode="compressed", bound=1e-16, used_groups=2)
    with pytest.raises(ValueError):
        m._history(p, cfg, b, np.zeros(3))


def test_two_poisson_profiles_and_last_budget(tmp_path):
    t, cfg, *_ = _model(tmp_path)
    p, b = t["passport"], t["matsubara"]
    cfg.update(max_dress=5, poisson_steps=1)
    u = np.zeros(3)
    x = np.array([.22, .45, .33])
    raw = x + np.array([0., 1e-12, -1e-12])
    shift, audit = m._poisson(p, u, x)
    _, direct = m._poisson(p, u, raw)
    # Явная периодическая матрица с запретом постоянной моды.
    scale = _E*p["sheet_cm2"]*1e4*p["L0_m"]/(_EPS0*p["E0_eV"])
    matrix = 12.*(np.ones((3, 3))-3*np.eye(3))
    np.testing.assert_allclose(matrix@shift, scale*(np.array([0., 1., 0.])-x), atol=1e-12)
    first = b["history"][0]
    step = first | dict(step=2, action="poisson", r_green=0., r_sigma=0., channel_residuals=[0.]*5,
                        r_P=max(audit["r_P"], direct["r_P"]), min_S=0., min_G=.2, mean_U=0.,
                        delta_U=max(audit["delta_U"], direct["delta_U"]), delta_mu=float(x@shift),
                        profile=x, raw_profile=raw, profile_L1=sum(abs(x-raw)), U=u, next_U=shift)
    new = np.array([.28, .4, .32])
    _, second = m._poisson(p, shift, new)
    last = step | dict(step=3, mu=first["mu"]+step["delta_mu"], U=shift, next_U=shift, delta_mu=0.,
                       profile=new, raw_profile=new, profile_L1=0., r_P=second["r_P"],
                       mean_U=second["mean"], delta_U=second["delta_U"])
    b.update(history=[first, step, last])
    assert m._history(p, cfg, b, shift) == 1
    last["next_U"] = np.zeros(3)
    with pytest.raises(ValueError):
        m._history(p, cfg, b, shift)


def test_interface_extension_invariant_to_orientation():
    # Разные ширины, неодинаковые продольные и поперечные массы и оба торца.
    widths = np.array([1.]*3+[2.]*3)
    faces = np.r_[0., np.cumsum(widths)]
    mass = np.array([.08]*3+[.12]*3)
    layers = [dict(thickness="3e-9 m", conduction_band_edge=".1 eV", transverse_relative_mass=.07),
              dict(thickness="6e-9 m", conduction_band_edge="0 eV", transverse_relative_mass=.11)]
    p = dict(L0_m=1e-8, E0_eV=.2, Eref_eV=.015, cells=[3, 3], k_nm_inv=[.4],
             interfaces_nm=[0., 3.], resolved_physics=dict(physical=dict(layers=layers)))
    cfg = dict(periods=3, modes=1, rank=4, interface_count=2, projection_limit=.9)
    base, diagonal, links, ends = m._bdd(p, (faces, mass, 0., np.ones(1)))
    kinetic = _HBAR**2*1e18/(2*_M0*_E*.2)
    w = np.tile(widths, 3)
    mw = w*np.tile(mass, 3)
    conductance = kinetic/np.r_[mw[0], (mw[1:]+mw[:-1])/2, mw[-1]]
    bands = np.tile(np.array([.085]*3+[-.015]*3), 3)/.2
    off = -conductance[1:-1]/np.sqrt(w[:-1]*w[1:])
    h = np.diag(bands+(conductance[1:]+conductance[:-1])/w)+np.diag(off, 1)+np.diag(off, -1)
    np.testing.assert_allclose(m._open_chain(base, links, ends, 3), h, atol=1e-13)
    np.testing.assert_allclose(diagonal[:, 0]-base, kinetic*.4**2/np.array([.07]*3+[.11]*3))
    modes = np.linalg.eigh(h)[1][:, :3]
    basis = np.linalg.svd(np.hstack(np.split(modes, 3)))[0]
    probes = np.zeros((6, 2))
    probes[0, 0], probes[2:4, 1] = 1., [2., 1/math.sqrt(2)]
    frame = np.linalg.qr(np.hstack((probes, basis[:, :2])), mode="complete")[0]
    q = frame[:, :4]
    loc = modes@np.linalg.eigh(modes.T@np.diag(np.cumsum(w)-.5*w)@modes)[1]
    p["projection_loss"] = float(max(np.linalg.norm(loc-np.kron(np.eye(3), q@q.T)@loc, axis=0)))
    rotation = np.linalg.qr(np.random.default_rng(42).normal(size=(4, 4)))[0]
    audit = m._frame_check(p, cfg, q@rotation, base, links, ends)
    assert audit["outside_subspace"] < 1e-11
    with pytest.raises(ValueError, match="subspace"):
        m._frame_check(p, cfg, frame[:, [0, 1, 2, 4]], base, links, ends)
    with pytest.raises(ValueError, match="probes"):
        m._frame_check(p, cfg, frame[:, 1:5], base, links, ends)


def test_matrix_norms_use_each_block():
    # Сильный блок не маскирует изменение в слабом. Норма каждого блока
    # использует максимум двух масштабов и единицы.
    a = np.zeros((2, 2, 3, 2), dtype=complex)
    b = a.copy()
    a[:, :, 0, 0] = 1e8
    b[:, :, 0, 0] = 1e8+1.
    a[:, :, 1, 0] = .25
    a[:, :, 2, 1] = -1j*np.eye(2)
    b[:, :, 2, 1] = -2j*np.eye(2)
    observed = m._relative(a, b)
    np.testing.assert_allclose(observed, [[1/(1e8+1), 0.], [.5, 0.], [0., .5]])
    assert m._minimum(a) == 0.
    a[0, 0, 1, 0] += .02j
    assert m._minimum(a) == pytest.approx(-.02)
