"""Contract checks for the optional continuation, without launching a solver."""
from __future__ import annotations

import hashlib
from copy import deepcopy

import numpy as np
import pytest

from qcl_negf_results.equilibrium_field import field_defaults, verify_equilibrium_field
from qcl_negf_results.equilibrium_pv import check_retarded_residuals, hat_pv


@pytest.mark.parametrize("ne", (2, 5, 16))
def test_retarded_sources_agree_with_dense_hat_integral(ne):
    # The integral of each piece is a second difference of x log |x|.
    dx = np.subtract.outer(np.arange(ne), np.arange(ne))

    def primitive(x):
        return x*np.log(np.maximum(abs(x), 1))

    dense = (primitive(dx+1)-2*primitive(dx)+primitive(dx-1))/(2*np.pi)
    np.testing.assert_allclose(hat_pv(np.eye(ne)), dense.T, atol=1e-14)
    rng = np.random.default_rng(42)
    a, b = [rng.random((36, 2, ne, 2, 5)) for _ in range(2)]
    ew, rw = np.full(ne, .4), np.array([.2, .8])
    fro = np.r_[np.ones(6), np.full(30, 2.)]
    weight = fro[:, None, None, None]*ew[None, :, None, None]*rw[None, None, :, None]

    def energy(x):
        g = x.sum(axis=1)
        re = np.einsum("ij,pjkc->pikc", dense, g)
        return (weight*(re**2 + .25*g**2)).sum(axis=(0, 1, 2))

    report = np.zeros((5, 3))
    report[:, 0] = np.sqrt(energy(a-b)/energy(b))
    args = dict(energy_weights=ew, radial_weights=rw, reported=report)
    np.testing.assert_allclose(check_retarded_residuals(a, b, **args), report[:, 0])
    report[2, 0] *= 1.1
    with pytest.raises(ValueError, match="retarded source residual"):
        check_retarded_residuals(a, b, **args)


def _config():
    return dict(field_steps=2, field_stride=1, eta_meV=0., lo_steps=1, rank=2,
                energy_lo_min=-2, energy_lo_max=2, dump_sources=False, dump_modes=False)


@pytest.mark.parametrize("bad", [
    {"field_stride": False}, {"field_stride": -5}, {"field_stride": 0}, {"field_steps": 1.},
    {"field_steps": 0}, {"field_audit_period": 25}, {"field_audit_period": True}, {"eta_meV": .2},
    {"field_kinetics": "other"}, {"field_kinetics": "guarded_local_fft"}, {"field_foo": 1},
])
def test_bad_options(bad):
    with pytest.raises(ValueError, match="field"):
        field_defaults(_config() | bad)


def test_absent_or_partial(tmp_path):
    cfg = {"dump_modes": True}
    assert field_defaults(cfg) == {}
    assert verify_equilibrium_field(tmp_path, {"configuration": cfg}, None) is None
    with pytest.raises(ValueError, match="field options"):
        field_defaults({"field_steps": 1})
    with pytest.raises(ValueError, match="unexpected field"):
        verify_equilibrium_field(tmp_path, {"configuration": cfg, "field": {}}, None)
    (tmp_path/"field_U.bin").touch()
    with pytest.raises(ValueError, match="unexpected field"):
        verify_equilibrium_field(tmp_path, {"configuration": cfg}, None)
    assert field_defaults(_config()) == {"field_audit_period": 24, "field_kinetics": "direct"}


def _moments(power):
    return {"collision_A_cm2": [0.]*5, "collision_relative": [0.]*5,
            "absolute_collision_integral_A_cm2": [1.]*5,
            "power_to_electrons_W_cm2": [power]+[0.]*4,
            "absolute_power_integral_W_cm2": [abs(power)]+[0.]*4}


def _report(root, stride=1, steps=2, method="direct"):
    (root/"summary.toml").write_text("test = true\n")
    cfg = field_defaults(_config()) | _config() | dict(field_stride=stride, field_steps=steps,
                                                      field_kinetics=method, field_audit_period=3)
    p = dict(energy_meV=[-20., -10., 0., 10., 20.], width_meV=10., k_nm_inv=[0., .2],
             faces_nm=[0., 1., 2.], L0_m=1e-8, E0_eV=.1, sheet_cm2=1e10, lo_steps=1,
             cells=[2], donor_cells_cm2=[5e9, 5e9], lattice_K=140,
             resolved_physics={"physical": {"position_origin": "0 m", "layers": [
                 {"thickness": "2e-9 m", "relative_permittivity": 12.9}]}})
    # J_R(E)=J_L(E+V), with deliberately different interior current.
    left = [0., 0., 3., 0., 0.]
    right = np.roll(left, -stride).tolist()
    power = .03*stride
    zero = {"signed_A_cm2": [0., 0.], "L1_A_cm2": [0., 0.],
            "signed_W_cm2": [0., 0.], "L1_W_cm2": [0., 0.]}
    dj = dict(signed_A_cm2=[1., -1.], L1_A_cm2=[1., 1.],
              signed_W_cm2=[0., -power], L1_W_cm2=[0., abs(power)])
    cells = dict(divergence=dj, collision=dj, redistribution=zero, transport=dj,
                 split_error=zero, residual=zero, numerical=zero, unexplained=zero,
                 max_unexplained_cell=1, collision_trace_error_L1_A_cm2=0., redistribution_trace_L1_A_cm2=0.)
    field = dict(stride=stride, steps=steps, audit_period=3, kinetics=method, measure="verified",
                 voltage_V=.01*stride, geometry="fixed_equilibrium_modes", hartree="held", z0_nm=0.,
                 hartree_meV=[0., 0.], physical_validation="pending", direct_fallback=False, trajectory_verified=False,
                 initial_sha256="a"*64, history=[])
    dig = field["initial_sha256"]
    for i in range(1, steps+1):
        output = hashlib.sha256(str(i).encode()).hexdigest()
        balance = dict(current_spread_A_cm2=1., seam_L1_A_cm2=0., seam_unpaired_L1_A_cm2=0.,
                       continuity_A_cm2=0., field_W_cm2=power, field_plus_used_W_cm2=0.,
                       field_plus_fresh_W_cm2=.001, energy_continuity_W_cm2=0., seam_energy_defect_W_cm2=0.)
        trial = method != "direct" and steps >= 11 and i <= steps-8
        audit = not trial or i == 1 or i % 3 == 0 or i == steps-8
        row = dict(step=i, free=True, audited=audit, method="direct" if audit else method, fallback=False,
                   input_sha256=dig, output_sha256=output, current_A_cm2=[3., 4., 3.],
                   energy_flux_W_cm2=[0., 0., -power], seam_bins_A_cm2=[left, right],
                   used=_moments(-power), fresh=_moments(-power+.001), balance=balance, cell_balance=cells,
                   voltage_cells=stride, lo_cells=1, profile=[.005, .005], raw_sheet_cm2=1e10,
                   projected_sheet_cm2=1e10, r_number=0., r_sigma_R_L_U=[[0.]*3]*5, r_identity=0.,
                   r_K=0., r_dyson=0., spectral_error_by_ring=[0., 0.], change_L_U=[.1, .2],
                   min_psd_relative_L_U_A=[0., 0., 0.],
                   edge=dict(plus_lesser_greater_cm2=[0., 0.], minus_lesser_greater_cm2=[0., 0.]))
        if audit and trial:
            row["comparison"] = dict(agreement=True, report_error=1e-13, source_relative=0., final_check=i == steps-8,
                                     same_occupation=True, same_decisions=True, relative=[[0., 0.]]*5,
                                     count_zero=[[0, 0]]*5, count_small=[[0, 0]]*5,
                                     collision_scale_A_cm2=[1.]*5, collision_gap_A_cm2=[0.]*5,
                                     power_scale_W_cm2=[1.]*5, power_gap_W_cm2=[0.]*5)
        field["history"].append(row)
        dig = output
    fast = method != "direct" and steps >= 11
    budget = dict(dump=0, guard=int(method == "guarded_local_fft" and fast), vertices=int(fast),
                  checkpoint=3840 if fast else 0, rejection=3200 if fast else 0,
                  history=1024, memory=8192, disk=8192)
    return dict(configuration=cfg, passport=p, field=field, measure="verified", hartree_meV=[0., 0.],
                environment={"field_storage": budget})


@pytest.mark.parametrize("stride", [-1, 1])
def test_signed_field_and_missing_continuous_integrals(tmp_path, stride):
    t = _report(tmp_path, stride)
    report = verify_equilibrium_field(tmp_path, t, None)
    assert report["physical_validation"] == "pending"
    screen = report["free_tail"]
    assert screen["observed_steps"] == screen["missing"]["charge_fraction"] == 2
    assert screen["incomplete"] and screen["status"] == "violation"
    assert screen["metrics"]["applied_balance_W_cm2"]["violations"] == 0
    assert screen["metrics"]["fresh_balance_W_cm2"]["violations"] == 2
    assert screen["metrics"]["seam_L1_A_cm2"]["max_abs"] == 0
    assert report["history"][0]["mean_current_A_cm2"] == 3.5
    assert report["history"][0]["entry_current_A_cm2"] == 3.
    assert report["history"][0]["applied_W_cm2"] == -.03*stride
    assert report["history"][0]["fresh_W_cm2"] == -.03*stride+.001
    assert report["history"][0]["output_sha256"] == report["history"][1]["input_sha256"]


@pytest.mark.parametrize("key, value", [
    ("voltage_cells", -1), ("input_sha256", "b"*64), ("output_sha256", "abc"),
    ("step", 3), ("free", False), ("audited", False), ("raw_sheet_cm2", 1.2e10),
    ("fallback", True), ("fresh", _moments(0.)), ("energy_flux_W_cm2", [0., 0., .03]),
    ("seam_bins_A_cm2", [[0., 0., 3., 0., 0.], [1., 1., 1., 0., 0.]]),
])
def test_corrupt_field_row(tmp_path, key, value):
    t = _report(tmp_path)
    t["field"]["history"][-1][key] = value
    with pytest.raises(ValueError, match="field"):
        verify_equilibrium_field(tmp_path, t, None)


def test_packed_direct_controls(tmp_path):
    t = _report(tmp_path, -1, 11, "packed")
    hist = t["field"]["history"]
    report = verify_equilibrium_field(tmp_path, t, None)
    assert [r["method"] for r in report["history"]][:3] == ["direct", "packed", "direct"]
    hist[1]["r_K"] = .01
    with pytest.raises(ValueError, match="direct control"):
        verify_equilibrium_field(tmp_path, t, None)
    hist[1]["r_K"] = 0.
    hist[2]["comparison"]["final_check"] = False
    with pytest.raises(ValueError, match="final direct control"):
        verify_equilibrium_field(tmp_path, t, None)
    hist[2]["comparison"]["final_check"] = True
    hist[2]["comparison"]["source_relative"] = .01
    with pytest.raises(ValueError, match="comparison"):
        verify_equilibrium_field(tmp_path, t, None)


def test_opposing_collision_channels_cannot_pass_by_cancellation(tmp_path):
    t = _report(tmp_path, steps=8)
    last = t["field"]["history"][-1]
    last["used"]["collision_A_cm2"] = [0., 0., -.2, .2, 0.]
    last["fresh"]["collision_A_cm2"] = [.05, -.05, 0., 0., 0.]
    report = verify_equilibrium_field(tmp_path, t, None)
    assert report["free_tail"]["metrics"]["max_collision_A_cm2"]["first_violation"] == 8
    c = report["channel_screen"]
    assert c["used"]["first_masked_by_sum"] == c["used"]["first_violation"] == 8
    assert c["used"]["channel"] == "impurity" and c["used"]["signed_peak_A_cm2"] == -.2
    assert c["used"]["violations_by_channel"]["IFR"] == 1
    assert c["fresh"]["violating_steps"] == c["fresh"]["first_masked_by_sum"] == 0
    witness = {"limit_A_cm2": .05}
    for key in ("used", "fresh"):
        witness[key] = {k: v for k, v in c[key].items() if k not in ("violations_by_channel", "first_masked_by_sum")}
    t["field"]["channel_screen"] = witness
    assert "per_channel_decisions" in verify_equilibrium_field(tmp_path, t, None)["checked"]
    witness["used"]["signed_peak_A_cm2"] *= -1
    with pytest.raises(ValueError, match="channel screen"):
        verify_equilibrium_field(tmp_path, t, None)


def test_packed_must_recheck_each_channel_on_a_change(tmp_path):
    t = _report(tmp_path, steps=11, method="packed")
    field = t["field"]
    field["channel_screen"] = {}
    for i, row in enumerate(field["history"][:2]):
        row["fresh"]["collision_A_cm2"] = [.2, .05 if i == 0 else float(np.nextafter(.05, 1.)), 0., 0., 0.]
    with pytest.raises(ValueError, match="field direct control"):
        verify_equilibrium_field(tmp_path, t, None)


def test_timing_separates_trials_from_controls(tmp_path):
    t = _report(tmp_path, -1, 11, "packed")
    field = t["field"]
    field.update(seconds=20., plan_seconds=.1, initial_hash_seconds=.01)
    for row in field["history"]:
        row.update(trial_seconds=.5 if row["step"] <= 3 else 0., hash_seconds=.01,
                   direct_seconds=float(row["audited"]), comparison_seconds=.1 if "comparison" in row else 0.)
    timing = verify_equilibrium_field(tmp_path, t, None)["timing"]
    assert timing["accepted"] == dict(trial_calls=3, direct_calls=10, comparisons=2,
                                      trial_seconds=1.5, direct_seconds=10., comparison_seconds=.2,
                                      hash_seconds=.11)
    assert timing["discarded"]["trial_calls"] == 0
    field["history"][-1]["trial_seconds"] = 1.
    with pytest.raises(ValueError, match="field timing"):
        verify_equilibrium_field(tmp_path, t, None)


def test_unpaired_edge_kept_in_shifted_seam(tmp_path):
    t = _report(tmp_path)
    row = t["field"]["history"][-1]
    # The change preserves both moments, but the leftmost bin has no partner.
    row["seam_bins_A_cm2"][0] = [1., -2., 4., 0., 0.]
    row["balance"]["seam_L1_A_cm2"] = 4.
    with pytest.raises(ValueError, match="seam_unpaired"):
        verify_equilibrium_field(tmp_path, t, None)
    row["balance"]["seam_unpaired_L1_A_cm2"] = 1.
    assert verify_equilibrium_field(tmp_path, t, None)["history"][-1]["values"]["seam_L1_A_cm2"] == 4.


def test_cancelling_powers_keep_signed_fresh_criterion(tmp_path):
    t = _report(tmp_path)
    row = t["field"]["history"][-1]
    powers = [1e6, -.029, -1e6, 0., 0.]
    row["fresh"].update(power_to_electrons_W_cm2=powers, absolute_power_integral_W_cm2=list(map(abs, powers)))
    row["balance"]["field_plus_fresh_W_cm2"] = .03 + (1e6-.029-1e6)
    out = verify_equilibrium_field(tmp_path, t, None)
    assert out["history"][-1]["values"]["fresh_balance_W_cm2"] == pytest.approx(.001, abs=1e-15)
    assert out["free_tail"]["metrics"]["fresh_balance_W_cm2"]["violations"] == 2
    row["balance"]["field_plus_fresh_W_cm2"] = 0.
    with pytest.raises(ValueError, match="field_plus_fresh"):
        verify_equilibrium_field(tmp_path, t, None)


@pytest.mark.parametrize("checkpoint,guard", [(0, False), (1, False), (1, True)])
def test_permanent_fallback_after_mismatch(tmp_path, checkpoint, guard):
    t = _report(tmp_path, -1, 11, "guarded_local_fft" if guard else "packed")
    hist = t["field"]["history"]
    if guard:
        _add_guard(t)
    detected = 3 if checkpoint else 1
    rejected = deepcopy(hist[checkpoint:detected])
    if guard:
        # A failed LA audit forces replay even when the returned source
        # has already been replaced with a matching direct sum.
        bad = rejected[-1]["la_guard"]
        bad.update(disabled=True, audit=float("inf"))
        bad["last"].update(raw=float("inf"), audit=float("inf"), suspect=1, repaired=1)
    else:
        rejected[-1]["comparison"].update(agreement=False, same_decisions=False)
    rejected[-1]["fallback"] = True
    payload = np.zeros((4, 2, 5, 2, 5), dtype="<f8").tobytes()
    digest = hashlib.sha256(payload).hexdigest()
    (tmp_path/"field_rejected_source.bin").write_bytes(payload)
    if checkpoint:
        rejected[0]["output_sha256"] = digest
    else:
        t["field"]["initial_sha256"] = hist[0]["input_sha256"] = digest
    rejected[-1]["input_sha256"] = digest
    for row in hist[checkpoint:]:
        row.update(method="direct", audited=True, fallback=True)
        row.pop("comparison", None)
        row.pop("la_guard", None)
    replay = dict(checkpoint_step=checkpoint, detected_step=detected, discarded=rejected,
                  input_sha256=digest, trial_output_sha256="b"*64,
                  source_file=dict(sha256=digest, endian="little", element="Float64", shape=[4, 2, 5, 2, 5]))
    t["field"].update(direct_fallback=True, replay=replay)
    result = verify_equilibrium_field(tmp_path, t, None)
    assert result["direct_fallback"] and result["replay"]["discarded_steps"] == len(rejected)
    assert result["direct_steps"] == result["free_tail"]["observed_steps"] == 11
    hist[checkpoint].update(method="packed", audited=False)
    with pytest.raises(ValueError, match="direct control"):
        verify_equilibrium_field(tmp_path, t, None)
    hist[checkpoint].update(method="direct", audited=True)
    rejected[-1]["input_sha256"] = "e"*64
    with pytest.raises(ValueError, match="source handover"):
        verify_equilibrium_field(tmp_path, t, None)
    rejected[-1]["input_sha256"] = digest
    (tmp_path/"field_rejected_source.bin").write_bytes(payload[::-1][:-1] + b"\x01")
    with pytest.raises(ValueError, match="field_rejected_source SHA-256"):
        verify_equilibrium_field(tmp_path, t, None)


def _add_guard(t):
    t["configuration"]["acoustic_model"] = "inelastic"
    t["passport"]["acoustic"] = {"model": "inelastic", "cutoff_meV": 19., "shifts": 2}
    hist = t["field"]["history"]
    for row in hist:
        row["la"] = {"stationary_lattice_K": 140., "max_shift": 2, "cutoff_meV": 19.,
                     "lower_L_U_cm2": [0., 1.], "upper_L_U_cm2": [1., 0.]}
    for i, row in enumerate(hist[:3], 1):
        row["la_guard"] = dict(calls=i, audits=(i+1)//2, disabled=False, final_check=i == 3, audit=0.,
                               last=dict(mode="fft" if i == 2 else "freeze", suspect=0, repaired=0, raw=0., audit=0.))


def test_la_guard_and_scheduled_direct_controls(tmp_path):
    t = _report(tmp_path, -1, 11, "guarded_local_fft")
    _add_guard(t)
    hist = t["field"]["history"]
    assert verify_equilibrium_field(tmp_path, t, None)["direct_fallback"] is False
    hist[2]["la_guard"]["last"].update(raw=float("inf"), suspect=1, repaired=1)
    assert verify_equilibrium_field(tmp_path, t, None)["direct_fallback"] is False
    hist[1]["la_guard"]["last"].update(raw=float("inf"), suspect=1, repaired=1)
    with pytest.raises(ValueError, match="guard discrepancy"):
        verify_equilibrium_field(tmp_path, t, None)
    hist[1]["la_guard"]["last"].update(raw=0., suspect=0, repaired=0)
    hist[2]["la_guard"]["last"]["audit"] = .01
    hist[2]["la_guard"]["audit"] = .01
    with pytest.raises(ValueError, match="guard disable"):
        verify_equilibrium_field(tmp_path, t, None)
