"""Small trajectories exercising comparisons after the normal archive verification."""
import copy
import hashlib
import json
from pathlib import Path
import sys

import numpy as np
import pytest

from qcl_negf_results import field_comparison as cmp
from qcl_negf_results.cli import main
from qcl_negf_results.equilibrium_quadrature import RULES, fresh_name, phase_rule, spectrum_name, verify_quadrature
from qcl_negf_results.resolution import compare_integrals
from test_equilibrium_quadrature import _case


def _write(root, name, data):
    raw = data.tobytes(order="F")
    (root/(name+".bin")).write_bytes(raw)
    return dict(shape=list(data.shape), element="ComplexF64" if np.iscomplexobj(data) else "Float64",
                sha256=hashlib.sha256(raw).hexdigest())


def _run(root, method="direct", ne=3, phase=False):
    root.mkdir()
    channels = ["LO", "acoustic", "impurity", "IFR", "alloy"]
    p = dict(k_nm_inv=[0., .2], energy_meV=list(range(ne)), lattice_K=50., sheet_cm2=5e10, L0_m=1e-8)
    cfg = dict(rank=2, modes=2, periods=1, field_kinetics=method, field_phase_check=phase)
    files = {"field_H0": "fixed", "field_hamiltonian": "fixed"}
    for key in cmp._MATRICES:
        x = (np.ones((2, 2, ne, 2), "<c16") if key in cmp._MODES
             else np.zeros((4, 2, ne, 2, 5), "<f8") if key in cmp._SOURCES
             else np.ones((4, 2, ne, 2), "<f8"))
        files[key] = _write(root, key, x)
    row = dict(profile=[.025, .025], r_number=0., current_A_cm2=[2., 2., 2.],
               balance=dict(field_plus_fresh_W_cm2=0., field_plus_used_W_cm2=0.),
               used=dict(collision_A_cm2=[0.]*5), fresh=dict(collision_A_cm2=[0.]*5))
    raw_field = dict(files=files, history=[], initial_sha256="0"*64, measure="one", steps=11,
                     stride=-1, geometry="fixed", hartree="held", hartree_meV=[0., 0.],
                     voltage_V=-.01, z0_nm=0.)
    field = dict(kinetics=method, steps=11, history=[], direct_fallback=False, replay=None,
                 initial_sha256=raw_field["initial_sha256"], voltage_V=-.01, measure="one",
                 free_tail={"source_sha256": "a"*64, "status": "violation"})
    for i in range(1, 12):
        actual = method if i == 2 else "direct"
        digest = str(i % 10)*64
        raw_field["history"].append(dict(copy.deepcopy(row), step=i, input_sha256=str(i-1)[-1]*64,
                                         output_sha256=digest))
        field["history"].append(dict(step=i, method=actual, audited=actual == "direct", values={"r_K": 1e-8}))
    if phase:
        samples = [dict(copy.deepcopy(row), phase=v, status="ok") for v in (-.25, .25)]
        raw_field["phase_check"] = dict(samples=samples, files={
            name: _write(root, name, np.ones((4, 2, ne, 2), "<f8")) for name in cmp._PHASE_FILES.values()})
        field["phase_check"] = dict(measure="one", rule="quarter", transport="test", kT=.02,
                                     input_sha256="f"*64, samples=[
            dict(status="ok", phase=x["phase"], balance={}, signed_charge_fraction=0.,
                 spectral_error_by_ring=[.1, .2], r_P=0., r_source_n_p_gamma=[.1]*3) for x in samples])
    raw = dict(source_identity={k: {"source_tree_sha256": "b"*64} for k in ("runner", "core")},
               toolchain={"manifest_sha256": "e"*64}, passport=p, field=raw_field, configuration=cfg,
               channels=channels, mode_files={"modes": {"sha256": "f"*64}}, initial={}, free=[], last_dressed={},
               mu_meV=1., hartree_meV=[0., 0.], construction={}, measure="one", mode_endian="little",
               mode_iteration=3, mode_order="column-major", source_pair={}, axis_convention="a", energy_origin="b")
    return cmp._Run(root, raw, field)


def _integrals(check):
    check["comparison"] = compare_integrals(*(
        dict(state_sha256=check["input_sha256"], measure=check["measure"],
             rule=str(rule["order"]), values=rule["values"]) for rule in check["rules"]))


def _paired(root, method="direct"):
    run = _run(root, method, phase=True)
    run.raw["configuration"]["field_quadrature"] = "paired"
    raw = run.raw["field"]["quadrature_check"] = dict(files={}, rules=[])
    check = run.field["quadrature_check"] = dict(
        measure="one", transport="test", kT=.02, input_sha256="f"*64, rules=[],
        profile_gap_signal="within_observed_margin", profile_gap_exceeds_limit=False)
    for order, power in RULES:
        params = dict(order=order, power=power, status="ok")
        report = copy.deepcopy(run.raw["field"]["history"][-1])
        values = dict(charge_fraction=0., profile_L1_fraction=0., applied_balance_W_cm2=0.,
                      fresh_balance_W_cm2=0., r_Sn=.99e-8, r_Sp=0., r_Gamma=0.)
        a = dict(**params, samples=[], report=report)
        x = dict(**params, samples=[], values=values, r_P=0., balance=dict(continuity_A_cm2=0., seam_L1_A_cm2=0.))
        for j, (phase, weight) in enumerate(phase_rule(order, power), 1):
            for dest, src in ((a, run.raw["field"]), (x, run.field)):
                sample = copy.deepcopy(src["phase_check"]["samples"][0])
                sample.update(phase=phase, weight=weight, status="ok")
                dest["samples"].append(sample)
            name = fresh_name(order, j)
            raw["files"][name] = _write(root, name, np.full((4, 2, 3, 2), j, "<f8"))
        name = spectrum_name(order)
        raw["files"][name] = _write(root, name, np.ones((2, 2, 2), "<c16"))
        raw["rules"].append(a)
        check["rules"].append(x)
    _integrals(check)
    return run


def test_cli_separates_first_sha_difference_drift_and_decision_change(tmp_path, monkeypatch, capsys):
    a, b = _run(tmp_path/"a"), _run(tmp_path/"b", "packed")
    hist = b.raw["field"]["history"]
    hist[1]["output_sha256"] = hist[2]["input_sha256"] = "b"*64
    hist[2]["current_A_cm2"][1] += 5e-7
    hist[3]["profile"] = [.025+3e-12, .025-3e-12]  # Almost unchanged total charge.
    hist[4]["balance"]["field_plus_used_W_cm2"] = 6e-8
    hist[5]["balance"]["field_plus_fresh_W_cm2"] = 6e-8
    hist[6]["current_A_cm2"][1] += 1.1e-6
    b.field["history"][7]["values"]["r_K"] = float(np.nextafter(1e-8, np.inf))
    monkeypatch.setattr(cmp, "_read", lambda card, root: {"a": a, "b": b}[root.name])
    monkeypatch.setattr(sys, "argv", ["qcl-negf-results", "compare-field-trajectories", "A", "a", "B", "b"])
    main()
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "diverged" and not result["acceleration_authorized"]
    assert result["first_output_difference"] == result["first_difference"] == 2
    assert result["first_input_difference"] == result["first_observable_difference"] == 3
    assert result["first_violation"] == 4 and result["first_decision_difference"] == 8
    assert result["steps"][3]["gaps"]["profile_L1_fraction"] == pytest.approx(1.2e-10)
    assert [r["violations"] for r in result["steps"][3:8]] == [
        ["profile_L1_fraction"], ["applied_balance_W_cm2"], ["fresh_balance_W_cm2"],
        ["max_current_A_cm2"], ["decisions"]]
    assert result["steps"][6]["max_current_face"] == 1
    assert result["steps"][7]["decision_changes"]["r_K"] == {"direct": True, "trial": False}
    assert len(result["matrices"]) == 8 and result["physical_validation"] == "pending"
    assert result["accelerated_steps"] == 1
    sys.argv[3] = "b"
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2 and "direct field reference" in capsys.readouterr().err


def test_checked_phase_pair_and_incomplete_probe(tmp_path):
    a, b = [_run(tmp_path/name, phase=True) for name in ("left", "right")]
    report = cmp._compare(a, b)
    assert report["status"] == "within_limits" and report["first_difference"] is None
    assert len(report["phase_checks"]) == 2 and report["accelerated_steps"] == 0
    assert "quadrature_checks" not in report
    b.raw["field"]["phase_check"]["samples"][1]["current_A_cm2"][0] += .01
    report = cmp._compare(a, b)
    assert report["first_violation"] == 11 and report["phase_checks"][1]["violations"] == ["max_current_A_cm2"]
    b.field["phase_check"]["samples"][0]["status"] = "unresolved"
    with pytest.raises(ValueError, match="incomplete field phase"):
        cmp._compare(a, b)


def test_paired_analytic_replay_uses_the_verified_schema(tmp_path):
    raw, applied, geometry = _case(tmp_path)
    check = verify_quadrature(tmp_path, raw, applied, **geometry)
    run = cmp._Run(tmp_path, raw, {"quadrature_check": check})
    p = raw["passport"]
    report = cmp._quadrature(run, run, p["sheet_cm2"]*p["L0_m"]**2*1e4)
    assert not report["decision_changes"] and not any(r["violations"] for r in report["rules"])
    json.dumps(report, allow_nan=False)


def test_paired_checks_every_unweighted_phase_and_side(tmp_path):
    a, b = _paired(tmp_path/"a"), _paired(tmp_path/"b", "packed")
    report = cmp._compare(a, b)
    assert report["status"] == "within_limits" and report["first_difference"] is None
    assert len(report["phase_checks"]) == 2
    rules = report["quadrature_checks"]["rules"]
    assert [(r["order"], r["power"], len(r["samples"])) for r in rules] == [(12, 4, 24), (18, 3, 36)]
    for r in rules:
        assert [s["j"] for s in r["samples"]] == list(range(1, 2*r["order"]+1))
        assert all([g["side"] for g in s["total_fresh"]["groups"]] == ["Sn", "Sp"] for s in r["samples"])
    # A tiny integration weight cannot hide an error at the first phase.
    raw = b.raw["field"]["quadrature_check"]
    raw["rules"][0]["samples"][0]["current_A_cm2"][1] += 2e-6
    name = fresh_name(18, 36)
    data = np.full((4, 2, 3, 2), 36., "<f8")
    data[2, 1, 2, 1] += 1e-8
    raw["files"][name] = _write(b.root, name, data)
    report = cmp._compare(a, b)
    assert report["status"] == "diverged" and report["first_violation"] == 11
    assert report["steps"][-1]["violations"] == ["quadrature_gl12", "quadrature_gl18"]
    first, second = report["quadrature_checks"]["rules"]
    assert first["samples"][0]["violations"] == ["max_current_A_cm2"]
    assert second["violations"] == ["sample_36"]
    sn, sp = second["samples"][-1]["total_fresh"]["groups"]
    assert sn["within_limits"] and not sp["within_limits"] and sp["peak_indices"] == [2, 1]


def test_paired_full_integrals_and_spectral_mass(tmp_path):
    a, b = _paired(tmp_path/"a"), _paired(tmp_path/"b")
    raw = b.raw["field"]["quadrature_check"]
    first, second = (row["report"] for row in raw["rules"])
    first["profile"] = [.025+3e-12, .025-3e-12]
    second["current_A_cm2"][2] -= 2e-6
    second["balance"].update(field_plus_used_W_cm2=6e-8, field_plus_fresh_W_cm2=-6e-8)
    name = spectrum_name(12)
    data = np.ones((2, 2, 2), "<c16")
    data[0, 1, 1] += 8e-12j
    raw["files"][name] = _write(b.root, name, data)
    report = cmp._compare(a, b)
    assert report["first_difference"] == report["first_observable_difference"] == report["first_violation"] == 11
    x, y = report["quadrature_checks"]["rules"]
    assert x["violations"] == ["profile_L1_fraction", "spectrum"]
    assert x["gaps"]["profile_L1_fraction"] == pytest.approx(1.2e-10)
    assert x["spectrum"]["max_scaled"] == pytest.approx(4e-12, abs=1e-25)
    assert x["spectrum"]["groups"][0]["peak_indices"] == [1]
    assert y["violations"] == ["max_current_A_cm2", "applied_balance_W_cm2", "fresh_balance_W_cm2"]
    assert y["max_current_face"] == 2
    raw["files"][name]["sha256"] = "0"*64
    with pytest.raises(ValueError, match="SHA-256"):
        cmp._compare(a, b)


def test_paired_decision_to_refine_is_part_of_the_comparison(tmp_path):
    direct, trial = _paired(tmp_path/"a"), _paired(tmp_path/"b")
    check = trial.field["quadrature_check"]
    check["rules"][1]["values"]["r_Sn"] = .97e-8
    _integrals(check)
    report = cmp._compare(direct, trial)
    assert report["first_difference"] == report["first_decision_difference"] == report["first_violation"] == 11
    assert report["steps"][-1]["violations"] == ["quadrature_decisions"]
    assert report["quadrature_checks"]["decision_changes"] == {
        "r_Sn": {"direct": "within_observed_margin", "trial": "refine"}}
    assert not any(rule["violations"] for rule in report["quadrature_checks"]["rules"])
    check.update(profile_gap_signal="refine", profile_gap_exceeds_limit=True)
    check["rules"][0]["r_P"] = 2e-9
    result = cmp._compare(direct, trial)["quadrature_checks"]
    assert result["decision_changes"]["profile_gap_exceeds_limit"] == {"direct": False, "trial": True}
    assert result["decision_changes"]["profile_gap_signal"]["trial"] == "refine"
    assert result["rules"][0]["decision_changes"]["r_P"] == {"direct": True, "trial": False}


def test_paired_rejects_mixed_incomplete_or_unresolved_runs(tmp_path):
    a, b = _paired(tmp_path/"a"), _paired(tmp_path/"b")
    b.raw["configuration"].pop("field_quadrature")
    with pytest.raises(ValueError, match="different field input"):
        cmp._compare(a, b)
    b.raw["configuration"]["field_quadrature"] = "paired"
    rule = b.field["quadrature_check"]["rules"][0]
    row = rule["samples"].pop()
    with pytest.raises(ValueError, match="incomplete field phase set"):
        cmp._compare(a, b)
    rule["samples"].append(row)
    row["weight"] *= 2
    with pytest.raises(ValueError, match="different quadrature weight"):
        cmp._compare(a, b)
    rule.update(status="unresolved", j=24, reason="singular_gamma")
    with pytest.raises(ValueError, match="unresolved trial field quadrature GL12 sample 24"):
        cmp._compare(a, b)
    with pytest.raises(ValueError, match="unresolved direct field quadrature"):
        cmp._compare(b, b)


def test_channel_threshold_crossing_under_an_unchanged_maximum(tmp_path):
    a, b = _run(tmp_path/"a"), _run(tmp_path/"b", "packed")
    for run, value in ((a, .05), (b, float(np.nextafter(.05, 1.)))):
        run.raw["field"]["history"][1]["used"]["collision_A_cm2"] = [.2, 0., -value, value, -.2]
    report = cmp._compare(a, b)
    assert report["first_decision_difference"] == report["first_violation"] == 2
    assert report["steps"][1]["decision_changes"] == {
        "used_collision_impurity": {"direct": True, "trial": False},
        "used_collision_IFR": {"direct": True, "trial": False},
    }


def test_hash_drift_after_first_direct_output_is_not_numerical_failure(tmp_path):
    a, b = _run(tmp_path/"a"), _run(tmp_path/"b", "packed")
    history = b.raw["field"]["history"]
    history[1]["output_sha256"] = history[2]["input_sha256"] = "c"*64
    report = cmp._compare(a, b)
    assert report["first_difference"] == 2 and report["first_violation"] is None
    assert report["status"] == "within_limits" and report["direct_free_tail_status"] == "violation"
    assert not report["acceleration_authorized"]
    history[0]["output_sha256"] = history[1]["input_sha256"] = "d"*64
    report = cmp._compare(a, b)
    assert report["first_violation"] == 1
    assert report["steps"][0]["violations"] == ["first_direct_output_sha256"]


def test_independent_packed_sides_complex_modes_and_digest(tmp_path):
    a, b = [_run(tmp_path/name, ne=260) for name in ("a", "b")]
    files = b.raw["field"]["files"]
    x = np.zeros((4, 2, 260, 2, 5), "<f8")
    x[3, 1, 257, 1, 2] = 3e-12
    files["field_source_used"] = _write(b.root, "field_source_used", x)
    z = np.ones((2, 2, 260, 2), "<c16")
    z[0, 1, 1, 0] += 6e-12j
    files["field_R"] = _write(b.root, "field_R", z)
    result = cmp._compare(a, b)
    assert result["first_violation"] == result["first_difference"] == 11
    matrices = result["matrices"]
    assert matrices["field_R"]["max_scaled"] == pytest.approx(3e-12, abs=1e-25)
    bad, = [g for g in matrices["field_source_used"]["groups"] if not g["within_limits"]]
    assert bad["channel"] == "impurity" and bad["side"] == "Sp"
    assert bad["peak_indices"] == [257, 1] and bad["gained_nonzero"] == 1
    assert bad["max_scaled"] == pytest.approx(3e-12*np.sqrt(2), abs=1e-25)
    assert bad["max_relative_to_direct"] is None
    files["field_R"]["sha256"] = "f"*64
    with pytest.raises(ValueError, match="SHA-256"):
        cmp._compare(a, b)


def test_zero_and_tiny_blocks_are_not_hidden_by_floor_or_underflow():
    x = np.array([[0.], [1e-300], [2.]])
    stats = cmp._Blocks()
    stats.update(x, np.array([[1e-300], [0.], [2.]]), np.ones(1), 0, 0)
    common = stats.report("II", "Sn", True)
    assert common["lost_nonzero"] == common["gained_nonzero"] == 1
    assert common["direct_small_including_zero"] == 2
    assert common["above_relative_limit"] == 2 and not common["within_limits"]
    assert stats.report("II", "Sn", False)["within_limits"]
    stats = cmp._Blocks()
    stats.update(x[:2], np.zeros_like(x[:2]), np.ones(1), 0, 0)
    missing = stats.report("II", "Sp", False)
    assert missing["whole_side_zero_mismatch"] and not missing["within_limits"]
    assert missing["max_relative_to_direct"] == 1.
    z = np.array([[1e308]])
    assert cmp._node_errors(z, -z, np.ones(1))[0][0] == 2.


def test_mismatched_tasks_and_missing_steps_are_refused(tmp_path):
    a = _run(tmp_path/"base")
    for group, key, value in (("configuration", "phase", .25), ("configuration", "periods", True),
                              ("passport", "lattice_K", 25.),
                              ("toolchain", "manifest_sha256", "d"*64), ("source_identity", "core", {}),
                              ("mode_files", "modes", {}), ("field", "voltage_V", .01),
                              ("field", "measure", "different"), ("field", "initial_sha256", "f"*64)):
        b = copy.deepcopy(a)
        b.raw[group][key] = value
        with pytest.raises(ValueError, match="different"):
            cmp._compare(a, b)
    b = copy.deepcopy(a)
    b.raw["source_identity"]["core"]["source_tree_sha256"] = "1"*64
    with pytest.raises(ValueError, match=r"source_identity\.core\.source_tree_sha256"):
        cmp._compare(a, b)
    b = copy.deepcopy(a)
    b.field["history"].pop()
    with pytest.raises(ValueError):
        cmp._compare(a, b)


def test_archive_is_verified_before_read_and_hash_cannot_change(tmp_path, monkeypatch):
    seen = []

    def verify(card, root):
        seen.append((card, root))
        return {"field": {"last_matrices": {"sources": {}}, "unverified": [],
                          "free_tail": {"source_sha256": "0"*64}}}

    monkeypatch.setattr(cmp, "verify_equilibrium", verify)
    (tmp_path/"summary.toml").write_text("schema='demo'")
    with pytest.raises(ValueError, match="summary changed"):
        cmp.compare_field_trajectories(Path("a"), tmp_path, Path("b"), tmp_path)
    assert seen == [(Path("a"), tmp_path)]
