"""Small non-orthonormal mode basis with an analytic trace and signed bond flux."""
import hashlib
import json

import numpy as np
import pytest

from qcl_negf_results.equilibrium import (_acoustic, _current_profile, _energy_contrast, _execution,
                                          _gauss_audit, _gauss_flux, _la_guard, verify_equilibrium)
from qcl_negf_results.transport import thermal_occupation


def _fixture(root):
    study = root / "point.yaml"
    study.write_text("id: abstract-chain\n")
    card = root / "card.toml"
    cfg = """schema="qcl-negf-equilibrium/v1"
study="point.yaml"
dump_modes=true
cells=[2]
periods=3
modes=2
rank=2
rings=2
kmax_nm_inv=0.1
lo_steps=1
phase=0.0
energy_lo_min=-2
energy_lo_max=2
free_steps=1
poisson_steps=0
tolerance=1e-8
projection_limit=1e-3
donor_center_nm=1.0
roughness="exponential"
"""
    card.write_text(cfg)
    # The metric differs from I, the coordinate spectral integral is I.
    phi = np.diag(np.arange(1., 7.)).astype(complex)
    inv = np.linalg.inv(phi)
    a = 2*np.pi/5 * inv**2
    l = .5*a
    l[3, 2] = .25j*2*np.pi/5/(3*4)
    l[2, 3] = l[3, 2].conjugate()
    wk = np.diff(np.square([0., .05, .1]))/(4*np.pi)
    hop = -1.054571817e-34**2/(2*9.1093837139e-31*.067*1.602176634e-19*.05*1e-18)
    j = -2*hop*(.5*wk.sum())*(1.602176634e-19**2*.05)/(1.054571817e-34*1e-18*1e4)
    data = {"Q": np.eye(2, dtype=complex), "modes": phi, "we": np.ones(5),
            "wk": wk, "hops": np.full((3, 2), hop)}
    for name, matrix in (("R", -.5j*a), ("A", a), ("L", l), ("U", a-l)):
        data[name] = np.broadcast_to(matrix[:, :, None, None], (6, 6, 5, 2))
    digests = ""
    for key, x in data.items():
        binary = x.tobytes(order="F")
        (root / f"{key}.bin").write_bytes(binary)
        element = "ComplexF64" if np.iscomplexobj(x) else "Float64"
        digests += f'[mode_files.{key}]\nshape={list(x.shape)}\nelement="{element}"\n'
        digests += f'sha256="{hashlib.sha256(binary).hexdigest()}"\n'
    sheet = float(2*wk.sum()*1e14)
    f = 1/(1+np.exp(np.arange(-2, 3)*.05*1.602176634e-19/(1.380649e-23*140)))
    # Local A = I times 2π/5. Each off-diagonal L entry has modulus 1/4
    # in those units. Symmetry gives equal lesser and greater residuals.
    fdt = np.sqrt(np.sum((.5-f)**2+.25**2)/np.sum(f**2))
    summary = root / "summary.toml"
    summary.write_text(f"""process="completed"
physical_validation="pending"
input_sha256="{hashlib.sha256(card.read_bytes()).hexdigest()}"
mode_iteration=1
mode_order="column-major"
mode_endian="little"
channels=["LO","acoustic","impurity","IFR","alloy"]
axis_convention="r_sigma_R_L_U and kms_current_A_cm2 are channel-major"
energy_origin="energy_meV and mu_meV relative to Eref_eV, history in E0_eV"
measure="g_s ΔE/(2π) times radial k dk/(2π), dimensionless E/E0 and k L0"
discrete_residual_limit=1e-8
mu_meV=0.0
mu_absolute_meV=0.0
construction_converged=false
poisson_enabled=false
poisson_converged=false
discrete_stationary=false
outer=[]
hartree_meV=[0,0]
[execution_options]
poisson_interval=0
spectral_scatter=false
packed_vertices=false
[configuration]
{cfg}fft=false
poisson_mix=0.5
poisson_tolerance=1e-7
[passport]
study_sha256="{hashlib.sha256(study.read_bytes()).hexdigest()}"
device_sha256="{'e'*64}"
author_inputs=[{{name="chain.yaml",sha256="{'e'*64}"}}]
cells=[2]
faces_nm=[0.0,1.0,2.0]
required_faces_nm=[0.0,2.0]
interfaces_nm=[]
error_nm=0.0
tolerance_nm={32*np.finfo(float).eps}
lattice_K=140
lo_K=140
voltage_per_period_V=0.0
spin=2
roughness="exponential"
causal_anchor="zero"
donor_center_nm=1.0
donor_centroid_nm=1.0
donor_cells_cm2=[{sheet/2},{sheet/2}]
projection_loss=0.0
screening_model="density_temperature"
q_s_nm_inv=0.07377698575700346
q_lo_nm_inv=0.3041799487974774
radial_method="annular"
angular_method="uniform"
lo_longitudinal="axis"
E0_eV=0.05
Eref_eV=0.0
L0_m=1e-9
lo_meV=50.0
bose={thermal_occupation(.05,140)}
sheet_cm2={sheet}
lo_steps=1
energy_meV=[-100,-50,0,50,100]
width_meV=50.0
k_nm_inv=[0.0,0.1]
radial_weights={wk.tolist()}
[passport.resolved_physics.scales]
energy="0.05 eV"
length="1e-9 m"
[passport.resolved_physics.physical_models]
screening="density_temperature"
screening_temperature_K=140.0
screening_mass_ratio=0.067
lo_population="thermal"
[passport.resolved_physics.scattering]
lo_phonon=true
interface_roughness=true
acoustic_phonon=true
alloy_disorder=true
ionized_impurity=true
[passport.resolved_physics.physical]
impurity_screening_wavenumber="0.07377698575700346 nm^-1"
lo_screening_wavenumber="0.3041799487974774 nm^-1"
static_relative_permittivity=12.9
interfaces=[]
lattice_temperature="140 K"
lo_temperature="140 K"
lo_phonon_energy="0.05 eV"
voltage_per_period="0 V"
spin_degeneracy=2
reference_energy="0 eV"
donor_sheet_density="{sheet*1e4} m^-2"
ionization_fraction=1.0
[[passport.resolved_physics.physical.layers]]
thickness="2e-9 m"
doped=true
conduction_band_edge="0 eV"
longitudinal_relative_mass=0.067
[initial]
number={2*wk.sum()}
profile={json.dumps([float(wk.sum())]*2)}
[last_dressed]
"μ"=0.0
number={2*wk.sum()}
projected={2*wk.sum()}
profile={json.dumps([float(wk.sum())]*2)}
[[history]]
"μ"=0.0
number={2*wk.sum()}
projected={2*wk.sum()}
cycle=1
r_sigma=1.0
[construction]
kms_relative=[0,0,0,0,0]
kms_weighted=[0,0,0,0,0]
[[free]]
profile={json.dumps([float(wk.sum())]*2)}
raw_sheet_cm2={sheet}
r_number=0
r_lesser={fdt}
r_greater={fdt}
r_identity=0.0
jump_backward=0.0
r_K=1.0
r_sigma_R_L_U={[[1,1,1]]*5}
spectral_error_by_ring=[0.0,0.0]
min_psd_relative_L_U_A=[0.0,0.0,-0.01]
current_A_cm2=[0.0,{j},0.0]
[free.used]
kms_relative=[0,0,0,0,0]
kms_weighted=[0,0,0,0,0]
power_to_electrons_W_cm2=[1,-1,0,0,0]
absolute_power_integral_W_cm2=[1,1,0,0,0]
[free.fresh]
kms_relative=[0,0,0,0,0]
kms_weighted=[0,0,0,0,0]
power_to_electrons_W_cm2=[0,0,0,0,0]
{digests}""")
    return card, summary, j


def test_energy_contrast_detects_a_sampled_peak_only():
    for n in range(4, 15):
        x = np.arange(n)
        w = _energy_contrast(n)
        assert w.sum() == w @ x == 0.
        assert w[1] == -2 and w[-1] == n % 2
        assert abs(w @ np.exp(-100*(x-1)**2)) > 1.99
        assert abs(w @ np.exp(-1000*(x-1.5)**2)) < 1e-50


def test_equilibrium_replays_energy_warning_and_rejects_forged_decisions(tmp_path):
    card, summary, _ = _fixture(tmp_path)
    text = summary.read_text() + """
[resolution]
method="energy_split_v1"
off_grid="unverified"
status="inconclusive"
reasons=[]
number_fraction=0.0
profile_L1_fraction=0.0
max_current_A_cm2=0.0
spectral_by_ring=[0.0,0.0]
"""
    summary.write_text(text)
    result = verify_equilibrium(card, tmp_path)
    assert result["resolution"]["matrix_replay"]
    assert "off_grid_equations" in result["unverified"]
    for before, after in (("inconclusive", "passed"), ("unverified", "verified"),
                          ("number_fraction=0.0", "number_fraction=-1.0"),
                          ("profile_L1_fraction=0.0", "profile_L1_fraction=1e-5"),
                          ("spectral_by_ring=[0.0", "spectral_by_ring=[0.1"),
                          ("max_current_A_cm2=0.0", "max_current_A_cm2=nan")):
        summary.write_text(text.replace(before, after))
        with pytest.raises(ValueError):
            verify_equilibrium(card, tmp_path)


def test_equilibrium_replays_matrix_step_and_rejects_relabelled_summaries(tmp_path):
    card, summary, j = _fixture(tmp_path)
    report = verify_equilibrium(card, tmp_path)
    assert report["discrete_stationary"] is False
    assert report["physical_validation"] == "pending"
    assert report["free"][0]["used"]["sum_power_W_cm2"] == 0.
    assert report["free"][0]["used"]["power_L1_W_cm2"] == 2.
    assert report["free"][0]["psd_defect"] == .01
    assert report["free"][0]["max_abs_current_face_nm"] == 1.
    assert report["free"][0]["mean_current_A_cm2"] == pytest.approx(j/2)
    assert report["last_free_maxima"]["current_span_A_cm2"] == j
    assert report["last_free_maxima"]["abs_seam_difference_A_cm2"] == 0.
    assert "free_current_decomposition_closure" in report["unverified"]
    assert report["free"][0]["max_spectral_error_k_nm_inv"] == 0.
    assert max(report["last_matrices"]["spectral_error_by_ring"]["A"]) < 1e-14
    assert report["last_matrices"]["current_A_cm2"][1] == pytest.approx(j)
    assert j > 0
    original = summary.read_text()
    for before, after, match in (
        ("discrete_stationary=false", "discrete_stationary=true", "stationarity"),
        ("faces_nm=[0.0,1.0", "faces_nm=[0.0,1.1", "faces_nm"),
        ("width_meV=50.0", "width_meV=45.0", "energy width"),
        ("donor_centroid_nm=1.0", "donor_centroid_nm=1.1", "donor centroid"),
        ('radial_method="annular"', 'radial_method="gauss_k_squared"', "quadrature method"),
        ("lo_phonon=true", "lo_phonon=false", "scattering channels"),
        ("static_relative_permittivity=12.9", "static_relative_permittivity=11.2", "thermal screening"),
        ("spectral_scatter=false", "spectral_scatter=true", "execution options"),
        ("r_identity=0.0", "r_identity=1.0", "r_identity"),
        ("power_to_electrons_W_cm2=[1,-1", "power_to_electrons_W_cm2=[2,-2", "power integral bound"),
        ("min_psd_relative_L_U_A=[0.0", "min_psd_relative_L_U_A=[2.0", "PSD minimum"),
        ("r_number=0", "r_number=1", "charge residual"),
        ("ring=[0.0,0.0]", "ring=[0.1,0.0]", "spectral integral"),
        (str(j), str(-j), "bond current"),
    ):
        assert before in original
        summary.write_text(original.replace(before, after))
        with pytest.raises(ValueError, match=match):
            verify_equilibrium(card, tmp_path)
    # Renew the envelope as well. A valid digest cannot certify the physics.
    for key, reason in (("U", "r_greater"), ("R", "retarded jump")):
        path = tmp_path / f"{key}.bin"
        data = path.read_bytes()
        altered = (.75*np.frombuffer(data, np.complex128)).tobytes()
        path.write_bytes(altered)
        summary.write_text(original.replace(hashlib.sha256(data).hexdigest(), hashlib.sha256(altered).hexdigest()))
        with pytest.raises(ValueError, match=reason):
            verify_equilibrium(card, tmp_path)
        path.write_bytes(data)
    summary.write_text(original)
    (tmp_path / "L.bin").write_bytes(bytes((tmp_path / "L.bin").stat().st_size))
    with pytest.raises(ValueError, match="SHA-256"):
        verify_equilibrium(card, tmp_path)


def test_current_signed_extrema_on_nonuniform_faces_and_channel_cancellation():
    faces = [0., 1., 3., 7.]
    row = {"current_A_cm2": [1., -2., 4., 0.],
           "fdt_current_A_cm2": [1.e6, 1.e6, 1.e6, 1.e6],
           "spectral_current_A_cm2": [-1.e6, -1.e6, -1.e6, -1.e6],
           "kms_current_A_cm2": [[1., -2., 4., 0.]]+[[0.]*4]*4,
           "closure_A_cm2": 1.e-11}
    out = _current_profile(row, faces)
    assert out["mean_current_A_cm2"] == pytest.approx(9.5/7.)
    assert out["min_current_face_nm"] == 1. and out["max_current_face_nm"] == 3.
    assert out["current_span_A_cm2"] == 6. and out["seam_right_minus_left_A_cm2"] == -1.
    assert out["max_abs_cell_jump_A_cm2"] == 6. and out["max_jump_cell_faces_nm"] == [1., 3.]
    assert out["current_closure_A_cm2"] == 0.
    with pytest.raises(ValueError, match="current closure"):
        _current_profile({**row, "current_A_cm2": [1., 2., 4., 0.]}, faces)
    with pytest.raises(ValueError, match="incomplete"):
        _current_profile({k: v for k, v in row.items() if k != "closure_A_cm2"}, faces)
    with pytest.raises(ValueError, match="shape"):
        _current_profile({**row, "kms_current_A_cm2": np.zeros((4, 5))}, faces)
    with pytest.raises(ValueError, match="current cuts"):
        _current_profile(row, [0., 1., 1., 7.])


def test_periodic_charge_floor_is_attained_at_fixed_density():
    # Widths 1, 2, 1. The periodic matrix has the widths as its left
    # null vector, even for this nonuniform dielectric and cell grid.
    layers = [{"relative_permittivity": eps, "thickness": f"{width}e-9 m"}
              for width, eps in ((1, 2.), (2, 4.), (1, 2.))]
    p = {"L0_m": 1e-9, "E0_eV": 1., "cells": [1, 1, 1],
         "resolved_physics": {"physical": {"layers": layers}}, "donor_cells_cm2": [0., 1e13, 1e13]}
    profile = [.02, .10, .09]
    b = 1.602176634e-19/(8.8541878128e-12*1e-9)*np.array([.02, 0., -.01])
    operator = np.array([[4., -2., -2.], [-1., 2., -1.], [-2., -2., 4.]])
    best = np.linalg.lstsq(operator, b, rcond=None)[0]*1e3
    result = _gauss_flux(p, best, profile)
    floor = result["r_P_charge_floor"]
    assert floor > 0 and result["r_P"] == pytest.approx(floor, abs=1.e-13)
    other = _gauss_flux(p, [0., 0., 0.], profile)
    assert other["r_P_charge_floor"] == floor < other["r_P"]
    neutral = _gauss_flux(p, best, [.01, .10, .09])
    assert neutral["r_P_charge_floor"] < 1.e-14 < neutral["r_P"]
    with pytest.raises(ValueError):
        _gauss_flux(p, best, [.01, .10])


def test_periodic_gauss_uses_both_half_cells_and_each_final_profile():
    # Widths (1, 2, 1) and dielectric constants (2, 4, 2) give equal
    # resistances 1/2. U = (3,-1,-1) meV has zero weighted mean.
    eps0 = 8.8541878128e-12
    coupling = 1.602176634e-19/(eps0*1e-9)
    profile = [.016/coupling, .18-.008/coupling, .18-.008/coupling]
    layers = [{"relative_permittivity": permittivity, "thickness": f"{width}e-9 m"}
              for width, permittivity in ((1, 2.), (2, 4.), (1, 2.))]
    p = {"L0_m": 1e-9, "E0_eV": 1., "cells": [1, 1, 1], "faces_nm": [0., 1., 3., 4.],
         "resolved_physics": {"physical": {"layers": layers}}, "donor_cells_cm2": [0., 1.8e13, 1.8e13]}
    zero = {"r_P": 0., "mean": 0., "neutrality": 0.}
    steps = [{"profile": profile.copy(), "gauss": zero} for _ in range(3)]
    record = {"construction_converged": True, "passport": p, "hartree_meV": [3., -1., -1.],
              "last_dressed": {"profile": profile}, "outer": [zero], "free": steps}
    gauss = _gauss_audit(record)
    assert gauss["residuals_passed"] and len(gauss["last_free"]) == 3
    for row in [gauss["last_dressed"], *gauss["last_free"]]:
        np.testing.assert_allclose(row["displacement_C_m2"], np.array([.008, -.008, 0., .008])*eps0/1e-9)
        assert row["max_cell_imbalance_C_m2"] < 1e-16
    for item in steps:
        # Preserve the integrated number exactly. The affected internal
        # jump nevertheless disagrees with the stored field.
        item["profile"][1] -= .001
        item["profile"][2] += .001
        with pytest.raises(ValueError, match="Gauss residual"):
            _gauss_audit(record)
        item["profile"] = profile.copy()
    with pytest.raises(ValueError, match="Poisson gauge"):
        _gauss_audit({**record, "hartree_meV": [4., 0., 0.]})
    layers[1]["relative_permittivity"] = 2.
    with pytest.raises(ValueError, match="Gauss residual"):
        _gauss_audit(record)


def test_inelastic_la_replays_detailed_balance_and_cutoff():
    cfg = {"acoustic_model": "inelastic", "la_cutoff_meV": 1.2}
    kt = 1.380649e-23*140/(1.602176634e-19*.1)
    x = np.arange(3)*.01/kt
    emission = np.r_[.5, x[1:]/(2*(1-np.exp(-x[1:])))]
    a = {"model": "inelastic", "elastic": False, "step": .01, "kT": kt, "shifts": 2,
         "algorithm": "direct", "vertex": "cell", "nangle": 32, "order": 16, "phase_limit": 8.,
         "cutoff": .012, "cutoff_meV": 1.2, "temperature_K": 140., "emission": emission,
         "absorption": emission*np.exp(-x), "active": [0, 1, 2]}
    p = {"lattice_K": 140., "width_meV": 1., "energy_meV": [-1., 0., 1.], "E0_eV": .1, "acoustic": a}
    _acoustic(cfg, p)
    _acoustic({**cfg, "la_algorithm": "guarded_local_fft"},
              {**p, "acoustic": {**a, "algorithm": "guarded_local_fft"}})
    for change in ({"active": [0, 1, 3]}, {"active": [0, 2]}, {"shifts": 1}, {"elastic": True},
                   {"absorption": emission}, {"temperature_K": 150.}):
        with pytest.raises(ValueError):
            _acoustic(cfg, {**p, "acoustic": {**a, **change}})
    with pytest.raises(ValueError, match="LA shift count"):
        _acoustic(cfg, {**p, "energy_meV": [0., 1.]})
    with pytest.raises(ValueError, match="elastic LA overrides"):
        _acoustic({**cfg, "acoustic_model": "elastic"}, p)


def test_packed_collision_methods_and_legacy_results():
    options = {"spectral_scatter": True, "packed_vertices": True, "poisson_interval": 0}
    old = {"free": [{}, {}, {}], "execution_options": options}
    assert _execution(options, old) is None
    requested = {**options, "packed_kinetics": True}
    methods = ["packed_pair", "packed_pair", "coordinate"]
    steps = [{"collision_method": name} for name in methods]
    new = {"free": steps, "execution_options": requested}
    assert _execution(requested, new) == methods
    assert _execution({**requested, "acoustic_model": "inelastic"}, new) == methods
    default = {"free": [steps[-1]]*3, "execution_options": {**options, "packed_kinetics": False}}
    assert _execution(options, default) == ["coordinate"]*3
    for cfg, t in (
        (requested, old),
        (requested, {**new, "free": steps[:2]}),
        (requested, {**new, "free": [{}, *steps[1:]]}),
        (requested, {**new, "execution_options": options}),
        (requested, default),
        (options, new),
        ({**requested, "packed_vertices": False}, new),
    ):
        with pytest.raises(ValueError):
            _execution(cfg, t)


def test_la_guard_rejects_missing_audits_and_false_convergence():
    cfg = {"acoustic_model": "inelastic", "la_algorithm": "guarded_local_fft",
           "spectral_scatter": True, "rings": 2, "tolerance": 1e-8}
    geometry = {"nfft": 8, "width": 4, "blocks": 3}
    budget = {**geometry, "kernel": 32, "build": 16, "check": 4, "repair": 4, "fft": 32, "peak": 72}
    check = dict(suspect=0, repaired=0, unresolved=0, relative=0., kms=0., weighted=0.)
    modes = ["audit", "fft", "freeze", "direct", "direct"]
    history = [{"la_check": dict(check, mode=mode), "r_sigma": r}
               for mode, r in zip(modes, [1., .01, 1e-9, 1e-9, 1e-9], strict=True)]
    guard = dict(**geometry, audit_period=24, calls=5, direct=4, audits=2, workers=2, peak_bytes=72,
                 suspect=0, repaired=0, last=history[-1]["la_check"], direct_only=True, shutdown=False,
                 max_relative=0., max_kms=0., max_weighted=0.)
    t = {"history": history, "la_guard": guard,
         "passport": {"acoustic": {"shifts": 2, "workers": 2}, "energy_meV": list(range(7))},
         "environment": {"la_storage": {"peak": 64}, "la_guard_storage": budget, "required_memory_bytes": 180}}
    history[1]["la_check"]["relative"] = 1e-11
    assert _la_guard(cfg, t)
    for change in ({"peak_bytes": 100}, {"width": 8}, {"shutdown": True}, {"direct_only": False}, {"calls": 1}):
        with pytest.raises(ValueError):
            _la_guard(cfg, {**t, "la_guard": {**guard, **change}})
    with pytest.raises(ValueError):
        _la_guard({**cfg, "la_algorithm": "direct"}, t)
    with pytest.raises(ValueError):
        _la_guard({**cfg, "spectral_scatter": False}, t)
    history[2]["la_check"]["unresolved"] = 1
    del history[2]["la_check"]["weighted"]
    with pytest.raises(ValueError, match="fallback"):
        _la_guard(cfg, t)
    assert _la_guard(cfg, {**t, "la_guard": {**guard, "shutdown": True}})
    history[2]["la_check"] = dict(check, mode="freeze")
    history[1]["r_sigma"] = 1e-11
    with pytest.raises(ValueError, match="audit sequence"):
        _la_guard(cfg, t)
    history[1]["r_sigma"] = .01
    history[0]["la_check"]["mode"], history[1]["la_check"]["mode"] = "fft", "audit"
    with pytest.raises(ValueError, match="audit sequence"):
        _la_guard(cfg, t)
