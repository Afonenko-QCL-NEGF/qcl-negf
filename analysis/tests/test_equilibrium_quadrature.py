"""Small independent checks of paired integration on the analytic one-orbital fixture."""
import hashlib
import json

import numpy as np
import pytest

from qcl_negf_results.equilibrium_field import field_defaults
from qcl_negf_results.equilibrium_phase import phase_files
from qcl_negf_results.equilibrium_quadrature import (RULES, _check_report, _compare, fresh_name, phase_rule,
                                                     quadrature_files, spectrum_name, verify_quadrature)
from test_equilibrium_phase import _fixture, _pv


def _jacobi(order, power):
    indices = np.arange(1, order)
    off = indices/np.sqrt(4*indices**2-1)
    nodes, vec = np.linalg.eigh(np.diag(off, 1)+np.diag(off, -1))
    x = (nodes+1)/2
    return [(float(sign*z**power/2), float(w**2*power*z**(power-1)/2))
            for sign in (-1, 1) for z, w in zip(x, vec[0], strict=True)]


@pytest.mark.parametrize("order,power", RULES)
def test_graded_weights_match_the_jacobi_matrix(order, power):
    pairs = phase_rule(order, power)
    np.testing.assert_allclose(pairs, _jacobi(order, power), rtol=2e-12, atol=0.)
    a, w = np.asarray(pairs).T
    assert len(a) == 2*order and min(w) > 0 and max(abs(a)) < .5
    assert sum(w) == pytest.approx(1., abs=1e-14)
    assert sum(w*a**2) == pytest.approx(1/12, abs=1e-14)
    assert sum(w*a**4) == pytest.approx(1/80, abs=1e-14)


def test_quadrature_option_requires_the_phase_witnesses():
    cfg = dict(field_stride=1, field_steps=1, energy_lo_min=-1, energy_lo_max=1,
               lo_steps=2, eta_meV=0., field_phase_check=True, dump_modes=True, field_quadrature="paired")
    field_defaults(cfg)
    for bad in ({"field_quadrature": True}, {"field_quadrature": "GL12p4"}, {"field_phase_check": False},
                {"dump_modes": False}, {"dump_sources": False}, {"eta_meV": .1}):
        with pytest.raises(ValueError, match="field"):
            field_defaults(cfg | bad)


def _case(root):
    t, applied, geometry = _fixture(root)
    t["configuration"]["field_quadrature"] = "paired"
    t["environment"]["field_storage"]["phase_dump"] = 62*16*7+2*16
    probe = t["field"]["phase_check"]
    quad = {key: probe[key] for key in ("input_sha256", "measure", "transport", "physical_validation", "kT")}
    quad.update(files={}, rules=[])
    t["field"]["quadrature_check"] = quad
    for order, power in RULES:
        pairs = _jacobi(order, power)
        probes = [(x, fresh_name(order, j)) for j, (x, _) in enumerate(pairs, 1)]
        temporary, _, _ = _fixture(root, probes)
        batch = temporary["field"]["phase_check"]
        rows = batch["samples"]
        quad["files"].update(batch["files"])
        weights = np.array([w for _, w in pairs])
        report = dict(order=order, power=power, count=len(pairs), weight_sum=weights.sum(), voltage_cells=1,
                      lo_cells=2, max_r_identity=0., max_r_dyson=0., min_psd_relative_L_U_A=[1.]*3,
                      min_gamma_ratio=1., max_gamma_error=1e-15)
        for key in ("profile", "raw_sheet_cm2", "projected_sheet_cm2", "current_A_cm2", "energy_flux_W_cm2",
                    "seam_bins_A_cm2", "used_trace_n_p_gamma", "fresh_trace_n_p_gamma"):
            report[key] = np.tensordot(weights, [row[key] for row in rows], axes=1)
        report["r_number"] = abs(report["raw_sheet_cm2"]/1e10-1)
        for group in ("used", "fresh", "balance"):
            report[group] = {key: np.tensordot(weights, [row[group][key] for row in rows], axes=1)
                             for key in rows[0][group] if key != "collision_relative"}
        matrix = 0.
        used, fresh = [], []
        for row, (x, w) in zip(rows, pairs, strict=True):
            row["weight"] = w
            k = np.arange(7)
            width = (1-abs(np.subtract.outer(k+x, k))).clip(0.).sum(axis=1)
            r = 1/(row["energy"]-_pv(k+x, k).sum(axis=1)+.5j*width)
            matrix += w*geometry["de"]/(2*np.pi)*(width @ abs(r)**2)
            sn = width/(1+np.exp(row["energy"]/quad["kT"]))
            sp = width-sn
            used.append([sn, sp, width])
            fresh.append([1.1*sn, .9*sp, 1.1*sn+.9*sp])
        a, b = np.array(used), np.array(fresh)
        diff, old, new = [weights @ np.sum(x**2, axis=2) for x in (a-b, a, b)]
        report["r_source_n_p_gamma"] = np.sqrt(diff/np.maximum(old, new))
        payload = np.array([matrix], dtype="<c16").tobytes()
        name = spectrum_name(order)
        (root/(name+".bin")).write_bytes(payload)
        quad["files"][name] = dict(sha256=hashlib.sha256(payload).hexdigest(), element="ComplexF64", shape=[1, 1, 1])
        report["spectral_error_by_ring"] = [abs(matrix-1)]
        quad["rules"].append(dict(order=order, power=power, status="ok", samples=rows, report=report))
    return t, applied, geometry


def test_paired_integrals_and_rehashed_spectrum(tmp_path):
    t, applied, geometry = _case(tmp_path)
    assert len(phase_files(t)) == 2 and len(quadrature_files(t)) == 62
    out = verify_quadrature(tmp_path, t, applied, **geometry)
    json.dumps(out, allow_nan=False)
    assert out["comparison"]["rules"] == ["GL12p4", "GL18p3"]
    assert out["comparison"]["physical_validation"] == "pending"
    assert out["source_status"] == "mismatch" and out["source_limit"] == 1e-8
    assert out["max_source_residual"] == max(max(rule["r_source_n_p_gamma"]) for rule in out["rules"])
    for rule in out["rules"]:
        samples = rule["samples"]
        assert len(samples) == 2*rule["order"]
        assert rule["values"]["r_Sn"] == pytest.approx(1/11)
        mean = sum(row["weight"]*row["r_source_n_p_gamma"][2] for row in samples)
        assert abs(rule["values"]["r_Gamma"]-mean) > 1e-6
    data = t["field"]["quadrature_check"]
    key = spectrum_name(12)
    before = np.fromfile(tmp_path/(key+".bin"), dtype="<c16")[0]
    # Reflect the scalar around the target. Its spectral defect is unchanged.
    corrupt = np.array([2-before], dtype="<c16").tobytes()
    (tmp_path/(key+".bin")).write_bytes(corrupt)
    data["files"][key]["sha256"] = hashlib.sha256(corrupt).hexdigest()
    with pytest.raises(ValueError, match="quadrature A matrix"):
        verify_quadrature(tmp_path, t, applied, **geometry)


def test_quadrature_requires_one_input_and_exact_weights(tmp_path):
    t, _, _ = _case(tmp_path)
    data = t["field"]["quadrature_check"]
    data["input_sha256"] = "c"*64
    with pytest.raises(ValueError, match="input SHA-256"):
        quadrature_files(t)
    data["input_sha256"] = "a"*64
    rows = data["rules"][0]["samples"]
    rows[0]["weight"], rows[1]["weight"] = rows[1]["weight"], rows[0]["weight"]
    with pytest.raises(ValueError, match="quadrature weight"):
        quadrature_files(t)


def test_seam_norm_and_current_span_have_opposite_reduction_order(tmp_path):
    t, _, _ = _case(tmp_path)
    rule = t["field"]["quadrature_check"]["rules"][0]
    for row in rule["samples"]:
        sign = np.sign(row["phase"])
        row["current_A_cm2"][1] = sign
        # A zero sum and a zero first moment at either phase. The seam
        # histogram averages to zero, but its L1 error remains 4.
        row["seam_bins_A_cm2"][0, 1:4] = sign*np.array([1., -2., 1.])
        row["balance"].update(current_spread_A_cm2=1., seam_L1_A_cm2=4.)
    balance = rule["report"]["balance"]
    balance["seam_L1_A_cm2"] = 4.
    assert _check_report(rule, t["passport"], t["field"])[0] == pytest.approx(4.)
    balance["seam_L1_A_cm2"] = 0.
    with pytest.raises(ValueError, match="seam_L1"):
        _check_report(rule, t["passport"], t["field"])
    balance.update(seam_L1_A_cm2=4., current_spread_A_cm2=1.)
    with pytest.raises(ValueError, match="current_span"):
        _check_report(rule, t["passport"], t["field"])


def test_integrated_channel_swap_cannot_hide_behind_total_power(tmp_path):
    t, _, _ = _case(tmp_path)
    rule = t["field"]["quadrature_check"]["rules"][0]
    rule["report"]["fresh"]["power_to_electrons_W_cm2"][1:3] = [.1, -.1]
    with pytest.raises(ValueError, match="quadrature power_to_electrons"):
        _check_report(rule, t["passport"], t["field"])


def test_partial_quadrature_keeps_other_rule_but_no_comparison(tmp_path):
    t, applied, geometry = _case(tmp_path)
    data = t["field"]["quadrature_check"]
    bad = data["rules"][0]
    point = bad["samples"][1]
    failed = dict(status="unresolved", phase=point["phase"], weight=point["weight"],
                  reason="singular_gamma", ring=1, index=2)
    bad.update(**failed, j=2, samples=[bad["samples"][0], dict(failed, seconds=.1)])
    del bad["report"]
    data["files"] = {k: v for k, v in data["files"].items() if k.startswith("field_gl18_") or k == fresh_name(12, 1)}
    assert len(quadrature_files(t)) == 38
    out = verify_quadrature(tmp_path, t, applied, **geometry)
    assert out["comparison"] is None and out["profile_gap_L1_fraction"] is None
    assert out["source_status"] == "unresolved"
    assert "values" not in out["rules"][0] and out["rules"][1]["status"] == "ok"


def test_equal_norms_can_hide_a_profile_mismatch():
    rules = [dict(order=o, power=p, status="ok", values={"profile_L1_fraction": 6e-11, "fresh_balance_W_cm2": 0.},
                  profile=[s*6e-11, 0.], current_A_cm2=[0., 0.]) for (o, p), s in zip(RULES, (-1, 1))]
    result = _compare({"input_sha256": "a"*64, "measure": "verified"}, {"sheet_cm2": 1e-4, "L0_m": 1.},
                      rules, [np.eye(1)]*2, np.eye(1))
    assert result["comparison"]["observations"]["profile_L1_fraction"]["gap"] == 0
    assert result["profile_gap_exceeds_limit"] and result["profile_gap_signal"] == "refine"
