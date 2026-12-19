"""Signed phase transport, unchanged Cauchy transform and independent scalar replay."""
from __future__ import annotations

import hashlib
import math

import numpy as np
import pytest

from qcl_negf_results import equilibrium as eq
from qcl_negf_results.equilibrium_field import field_defaults
from qcl_negf_results.equilibrium_phase import (_Unresolved, _ring_table, phase_files,
                                                 verify_phase_check)
from qcl_negf_results.equilibrium_sources import _pack, _unpack


def _pv(query, nodes):
    a = np.subtract.outer(query, nodes)

    def primitive(x):
        return x*np.log(abs(x))

    return (primitive(a+1)+primitive(a-1)-2*primitive(a))/(2*np.pi)


@pytest.mark.parametrize("phase", [-.25, .25])
def test_noncommuting_thermal_knots_and_both_tapers(phase):
    # Cross the 32-energy strip boundary. The widths rotate, while the
    # fractions have a common imaginary off-diagonal and two different μ.
    knots = np.arange(39)
    gamma = np.zeros((len(knots), 2, 2), complex)
    gamma[:, 0, 0], gamma[:, 1, 1] = 1+.2*np.sin(knots), .5
    gamma[:, 0, 1] = gamma[:, 1, 0] = .25*np.cos(knots)
    v = np.array([[1., 1j], [1j, 1.]])/np.sqrt(2)

    def occupation(energies, width):
        f = 1/(1+np.exp(.3*(energies[:, None]-[15., 20.])))
        fractions = (v*f[:, None]) @ v.conj().T
        w, q = np.linalg.eigh(width)
        root = (q*np.sqrt(w[:, None])) @ q.conj().transpose(0, 2, 1)
        return root @ fractions @ root

    sn = occupation(knots, gamma)
    operands = _pack(np.stack([sn, gamma-sn], axis=1)).transpose(2, 1, 0)
    table, ratio, error = _ring_table(operands, phase, 3, .3)
    query = np.arange(-3, len(knots)+3) + phase
    hats = np.maximum(0., 1-abs(np.subtract.outer(query, knots)))
    width = np.einsum("ij,jab->iab", hats, gamma)
    reference = occupation(query, width)
    n, p, g, pv = _unpack(table.transpose(1, 2, 0), 2)
    np.testing.assert_allclose(n, reference, atol=2e-14)
    np.testing.assert_allclose(p, width-reference, atol=2e-14)
    np.testing.assert_allclose(g, width, atol=2e-14)
    np.testing.assert_allclose(pv, np.einsum("ij,jab->iab", _pv(query, knots), gamma), atol=5e-14)
    assert error < 1e-13 and ratio > .1
    assert np.linalg.norm(g[0]) == 0 and np.linalg.norm(pv[0]) > 0


def test_cubic_interior_and_positive_linear_edge():
    f = np.array([.1, .95, .15, .2, .9, .4])
    table, _, _ = _ring_table(np.stack([f, 1-f])[None], .25, 1, .7)
    x = .25

    def moved(i, j):
        return f[i]/(f[i]+(1-f[i])*math.exp(.7*(x-j)))

    z = np.arange(-1, 3)
    weight = [math.prod((x-j)/(k-j) for j in z if j != k) for k in z]
    vals = np.array([moved(2+k, k) for k in z])
    a, b = weight @ np.sqrt(vals), weight @ np.sqrt(1-vals)
    assert table[0, 0, 3] == pytest.approx(a*a/(a*a+b*b), abs=1e-14)
    assert table[0, 0, 1] == pytest.approx((1-x)*moved(0, 0)+x*moved(1, 1), abs=1e-14)


def test_nonthermal_matrix_transport_is_covariant_under_basis_rotation():
    rng = np.random.default_rng(6932)
    a = rng.normal(size=(9, 2, 3, 3))+1j*rng.normal(size=(9, 2, 3, 3))
    sources = a @ a.conj().swapaxes(-2, -1) + .2*np.eye(3)
    unitary, _ = np.linalg.qr(a[0, 0])

    def replay(matrices):
        table, _, _ = _ring_table(_pack(matrices).transpose(2, 1, 0), .25, 2, .5)
        return _unpack(table.transpose(1, 2, 0), 3)

    rotated = replay(unitary @ sources @ unitary.conj().T)
    expected = unitary @ replay(sources) @ unitary.conj().T
    np.testing.assert_allclose(rotated, expected, rtol=2e-13, atol=2e-13)


@pytest.mark.parametrize("phase", [-.25, .25])
def test_hole_branch_survives_rounding_of_the_electron_fraction(phase):
    knots = np.arange(7)
    holes = 1e-190*np.exp((knots-3)*.4)
    # Inferring 1−F from the dominant branch would return zero everywhere.
    values = np.stack([np.ones(7), holes])[None]
    table, _, _ = _ring_table(values, phase, 1, .4)
    query = np.arange(-1, 8)+phase
    width = np.maximum(0., 1-abs(np.subtract.outer(query, knots))).sum(axis=1)
    expected = 1e-190*np.exp((query-3)*.4)*width
    np.testing.assert_allclose(table[0, 1], expected, atol=0., rtol=2e-14)


def test_unresolved_cold_shift_precedes_cubic_normalization():
    # At output 2 the left knot is shifted by .75*60=45 thermal units.
    # Independent shifts would give n=1 and p=.5 before normalization.
    values = np.ones((1, 2, 7))
    values[:, 1] = math.exp(-45.)
    with pytest.raises(_Unresolved, match="invalid_fraction") as error:
        _ring_table(values, -.25, 2, 60.)
    assert error.value.index == 2


@pytest.mark.parametrize("pair,reason", [([0., 0.], "singular_gamma"), ([1.2, -.2], "invalid_fraction")])
def test_unresolved_transport_does_not_invent_populations(pair, reason):
    values = np.full((1, 2, 7), .5)
    values[0, :, 3] = pair
    with pytest.raises(_Unresolved, match=reason) as error:
        _ring_table(values, -.25, 1, .8)
    assert error.value.index == 4


def test_explicit_option_needs_both_binary_witnesses():
    cfg = dict(field_stride=1, field_steps=1, energy_lo_min=-1, energy_lo_max=1,
               lo_steps=2, eta_meV=0., field_phase_check=True, dump_modes=True)
    assert "field_phase_check" not in field_defaults(cfg)
    for bad in ({"field_phase_check": 1}, {"dump_modes": False}, {"dump_sources": False}, {"eta_meV": .2}):
        with pytest.raises(ValueError, match="field"):
            field_defaults(cfg | bad)


def _fixture(root, probes=None):
    # One central orbital. Real links carry no current. The two outer
    # copies have zero overlap and the scalar resolvent is analytic.
    n, de, kt, unit = 7, .125, .1, .1
    knots = np.arange(n)
    energy = (knots-3)*de
    p = dict(energy_meV=energy*unit*1e3, k_nm_inv=[0.], E0_eV=unit, spin=2., lo_steps=2,
             lattice_K=kt*eq._E*unit/eq._KB, L0_m=1e-8, sheet_cm2=1e10, faces_nm=[0., 1., 2.],
             donor_cells_cm2=[5e9, 5e9], cells=[2], resolved_physics={"physical":{"layers":[
                 {"relative_permittivity": 12., "thickness":"2e-9 m"}]}})
    digest = "a"*64
    data = dict(input_sha256=digest, measure="verified", rule="quarter_steps", transport="cubic_fermi",
                kT=kt, physical_validation="pending", files={}, samples=[])
    field = dict(stride=1, voltage_V=de*unit, measure="verified", phase_check=data, hartree_meV=[0., 0.],
                 history=[dict(input_sha256=digest, profile=[.01, 0.], current_A_cm2=[1., 2., 1.],
                               balance={"field_plus_fresh_W_cm2":.1})])
    t = dict(passport=p, field=field, configuration={"rank":1, "field_phase_check":True}, mode_endian="little",
             environment={"field_storage":{"phase_dump":32*n, "phase_memory":16*12*n}})
    geometry = dict(de=de, wk=np.array([.5]), overlap=np.eye(1), bases=np.array([0., 1., 0.])[:, None, None],
                    phi=np.array([0., 1., 0., 0.])[:, None], hops=np.ones((3, 1)), h=np.zeros((1, 1, 1)),
                    hartree=np.zeros((1, 1)), scale=1.)
    w = de/(2*np.pi)
    f = 1/(1+np.exp(energy/kt))
    applied = np.zeros((1, 2, n, 1, 5))
    applied[0, :, :, 0, 0] = [f, 1-f]

    def moment(total, others):
        return [float(total)]+[0.]*others

    def traces(a, b):
        return list(w*np.array([a.sum(), b.sum(), (a+b).sum()]))

    if probes is None:
        probes = ((-.25, "field_phase_minus_fresh"), (.25, "field_phase_plus_fresh"))
    for phase, name in probes:
        e = energy+phase*de
        width = np.maximum(0, 1-abs(np.subtract.outer(knots+phase, knots))).sum(axis=1)
        occ = 1/(1+np.exp(e/kt))
        sn, sp = width*occ, width*(1-occ)
        r = 1/(e-_pv(knots+phase, knots).sum(axis=1)+.5j*width)
        ell, hole = sn*abs(r)**2, sp*abs(r)**2
        fresh = np.array([1.1*sn, .9*sp], dtype="<f8")[None, :, :, None]
        payload = fresh.tobytes(order="F")
        (root/(name+".bin")).write_bytes(payload)
        data["files"][name] = dict(shape=list(fresh.shape), element="Float64", sha256=hashlib.sha256(payload).hexdigest())
        flow = .2*w*sn*hole
        power = e*unit*flow
        used = dict(collision_A_cm2=[0.], power_to_electrons_W_cm2=[0.], absolute_power_integral_W_cm2=[0.],
                    absolute_collision_integral_A_cm2=[0.], collision_relative=[0.])
        renewed = dict(collision_A_cm2=moment(flow.sum(),4), power_to_electrons_W_cm2=moment(power.sum(),4),
                       absolute_power_integral_W_cm2=moment(abs(power).sum(),4),
                       absolute_collision_integral_A_cm2=moment(flow.sum(),4), collision_relative=moment(.1,4))
        balance = dict(current_spread_A_cm2=0., seam_L1_A_cm2=0., seam_unpaired_L1_A_cm2=0.,
                       continuity_A_cm2=0., field_W_cm2=0., field_plus_used_W_cm2=0.,
                       field_plus_fresh_W_cm2=power.sum(), energy_continuity_W_cm2=0., seam_energy_defect_W_cm2=0.)
        sheet = ell.sum()*w*1e12
        gn = 1.1*sn+.9*sp
        data["samples"].append(dict(status="ok", seconds=1., phase=phase, voltage_cells=1, lo_cells=2, energy=e,
                 current_A_cm2=[0.]*3, energy_flux_W_cm2=[0.]*3, seam_bins_A_cm2=np.zeros((2, n)),
                 profile=[ell.sum()*w, 0.], raw_sheet_cm2=sheet, projected_sheet_cm2=sheet, r_number=abs(sheet/1e10-1),
                 spectral_error_by_ring=[abs(w*(ell+hole).sum()-1)], min_gamma_ratio=1., max_gamma_error=1e-15,
                 r_identity=0., r_dyson=0., min_psd_relative_L_U_A=[1.]*3, used=used, fresh=renewed, balance=balance,
                 used_trace_n_p_gamma=traces(sn, sp), fresh_trace_n_p_gamma=traces(1.1*sn, .9*sp),
                 r_source_n_p_gamma=[1/11, .1, np.linalg.norm(gn-width)/max(map(np.linalg.norm, (gn, width)))]))
    return t, applied, geometry


def test_independent_quarter_step_replay(tmp_path):
    t, applied, geometry = _fixture(tmp_path)
    assert phase_files(t) == {"field_phase_minus_fresh", "field_phase_plus_fresh"}
    result = verify_phase_check(tmp_path, t, applied, **geometry)
    assert result["coverage"] == "partial" and result["physical_validation"] == "pending"
    assert [row["phase"] for row in result["samples"]] == [-.25, .25]
    assert result["samples"][1]["r_source_n_p_gamma"][0] == pytest.approx(1/11)
    assert result["source_status"] == "mismatch" and result["source_limit"] == 1e-8
    assert result["max_source_residual"] == max(max(row["r_source_n_p_gamma"]) for row in result["samples"])
    sample = result["samples"][1]
    assert sample["delta_from_node"]["charge_fraction"] == pytest.approx(sample["signed_charge_fraction"])
    assert sample["delta_from_node"]["mean_current_A_cm2"] == -1.5
    assert sample["delta_from_node"]["max_abs_current_change_A_cm2"] == 2.
    data = t["field"]["phase_check"]
    data["input_sha256"] = "b"*64
    with pytest.raises(ValueError, match="phase input"):
        phase_files(t)
    data["input_sha256"] = "a"*64
    row = data["samples"][0]
    row["profile"].reverse()
    with pytest.raises(ValueError, match="phase profile"):
        verify_phase_check(tmp_path, t, applied, **geometry)
    row["profile"].reverse()
    name = "field_phase_minus_fresh"
    file = tmp_path/(name+".bin")
    corrupt = np.fromfile(file, dtype="<f8")
    corrupt[2] += .2
    corrupt.tofile(file)
    data["files"][name]["sha256"] = hashlib.sha256(file.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match="phase fresh_trace"):
        verify_phase_check(tmp_path, t, applied, **geometry)


def test_unresolved_probe_does_not_require_a_fresh_file(tmp_path):
    t, applied, geometry = _fixture(tmp_path)
    data = t["field"]["phase_check"]
    applied[:, :, 2] = 0.
    data["samples"] = [dict(phase=x, status="unresolved", reason="singular_gamma", ring=1, index=3, seconds=.1)
                       for x in (-.25, .25)]
    with pytest.raises(ValueError, match="phase files"):
        phase_files(t)
    data["files"].clear()
    assert not phase_files(t)
    result = verify_phase_check(tmp_path, t, applied, **geometry)
    assert all(row["failure_reproduced"] for row in result["samples"])
    assert result["source_status"] == "unresolved" and result["max_source_residual"] is None


def test_fresh_moment_cannot_be_forged_with_a_consistent_balance(tmp_path):
    t, applied, geometry = _fixture(tmp_path)
    sample = t["field"]["phase_check"]["samples"][1]
    sample["fresh"]["power_to_electrons_W_cm2"][0] += .005
    sample["fresh"]["absolute_power_integral_W_cm2"][0] += .005
    sample["balance"]["field_plus_fresh_W_cm2"] += .005
    with pytest.raises(ValueError, match="field phase fresh power_to_electrons"):
        verify_phase_check(tmp_path, t, applied, **geometry)
