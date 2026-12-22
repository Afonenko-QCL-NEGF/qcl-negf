"""Приёмка на одном входе, независимо от стационарности и наличия рестарта."""
from copy import deepcopy
import json
import shutil
import sys

import pytest
import test_equilibrium_bdd_export as _export
from test_equilibrium_bdd_export import _read, _resume, _toml, _verify
from test_equilibrium_bdd_sensitivity import _record, _seal_test

from qcl_negf_results import cli
from qcl_negf_results.equilibrium_bdd_decision import decide_controls, decide_field
from qcl_negf_results.equilibrium_bdd_record import _hash
from qcl_negf_results.equilibrium_bdd_sensitivity import analyze_bdd_pair


exported, trial = _export.exported, _export.trial


def _field():
    q = dict(number=1., direct_number=1., direct_difference=0.)
    g = dict(r_P=0., mean=0., delta_U=0., r_P_roundoff_bound=1e-11)
    check = dict(r_K_n=0., r_K_p=0., r_identity=0., minimum_psd=[0.])
    b = dict(spread=10., seam_L1=0., continuity_L1=0., collision_used=0., collision_fresh=0.,
             used=-1., fresh=-1., field=1., field_plus_used=0., field_plus_fresh=0.,
             energy_continuity=0., seam_power=0.)
    r = dict(charge=q, gauss=g, balance=b, check=check, r_sigma=0., r_upper=0., r_excess=0.,
             r_n=0., r_p=0., r_width=0.)
    return dict(status="unbalanced", numerical_tail_passed=True, numerical_free_count=8,
                steps=9, last_free_step=dict(agrees=True, numerical_passed=True), replay=r,
                vertex=dict(independent_replay=True, spread=.001),
                vertex_power=dict(independent_replay=True, work_total=1., continuity_L1=0.),
                vertex_window=dict(passed=True))


def test_missing_spectra_and_second_start_cannot_be_authorized_by_flags():
    f = _field()
    f.update(screen=dict(verdict="accepted", failed=[]), accepted=True,
             mass=dict(status="conditional", scope="upper_line_only",
                       rings=[dict(upper={"worst": .0001}, reasons=[])]))
    d = decide_field(f)
    assert d["verdict"] == "unknown" and not d["confirmed"]
    assert d["mass"]["status"] == "conditional" and d["mass"]["maximum"] == .0001
    assert {"tail_mass_and_occupation", "integral_error_bounds", "restart", "second_start",
            "field_intermediate_matrices", "zero_free"} <= set(d["missing"])
    # Размах тока без вершины 10 А/см² сам по себе не отвергает физическую точку.
    assert "spread" not in d["confirmed"]


@pytest.mark.parametrize(("target", "change", "name"), [
    ("charge", dict(direct_difference=.001), "profile_L1"),
    ("charge", dict(direct_number=1.0001, direct_difference=.0001), "direct_number"),
    ("gauss", dict(r_P=2e-8), "poisson"),
    ("balance", dict(seam_L1=.051), "seam_L1"),
    ("balance", dict(field_plus_used=.0001), "field_plus_used"),
    ("check", dict(r_K_n=2e-8), "kinetic"),
])
def test_confirmed_replayed_failures(target, change, name):
    f = _field()
    f["replay"][target].update(change)
    d = decide_field(f)
    assert d["verdict"] == "rejected" and name in d["confirmed"]
    assert d["metrics"][name]["step"] == 9
    f["last_free_step"]["agrees"] = False
    assert decide_field(f)["verdict"] == "unknown"


def test_replay_guards_and_unsaved_intermediate_trajectory():
    f = _field()
    f["replay"]["charge"]["direct_difference"] = 1.01e-10
    f["replay"]["gauss"].update(r_P=1.1e-9, r_P_roundoff_bound=1e-9)
    f["screen"] = dict(verdict="rejected", failed=["profile_L1", "poisson"])
    f["vertex"]["spread"] = .0500001
    assert decide_field(f)["verdict"] == "unknown"
    f["vertex"]["spread"] = .051
    assert decide_field(f)["confirmed"] == ["vertex_spread"]
    f["vertex"]["independent_replay"] = False
    f["vertex_power"].update(work_total=1.0001)
    assert decide_field(f)["confirmed"] == ["vertex_work_fresh", "vertex_work_used"]


def test_free_zero_uses_all_integrals_and_missing_replay_is_unknown():
    f = _field()
    series = [deepcopy(f["replay"]["charge"]) for _ in range(6)]
    series[2]["direct_difference"] = .002
    f["free_zero"] = dict(integral_agrees=True, anchor_agrees=True, measured_count=5,
                          numerical_passed=True, replayed_steps=0, checked_integrals=series)
    assert decide_field(f)["metrics"]["zero_profile_L1"]["step"] == 2
    assert decide_field(f)["confirmed"] == ["zero_profile_L1"]
    f["free_zero"]["integral_agrees"] = False
    assert decide_field(f)["verdict"] == "unknown"


def _report(name, *, origin=None, card="base", seed=.5, anchor=None, angles=64, diff=0.):
    f = _field()
    f.update(resume=bool(origin), restart_origin_checked=bool(origin), repeated_free_steps=8,
             replay_row_compared=bool(origin))
    a = _record(name, origin=origin, settings=card)
    a.update(reading_sha256=_hash(f), anchor_sha256=_hash(anchor) if anchor else None,
             frame_sha256=_hash("frame"))
    a["cfg"].update(seed_meV=seed, angles=angles, free_steps=8)
    a["axes"]["E0_eV"] = .1
    a["observation"]["current"]["current"][1] += diff
    return dict(continuation=f, physical_decision=decide_field(f), comparison_record=_seal_test(a))


def _batch(base, *trials):
    pairs = [analyze_bdd_pair(base["comparison_record"], data["comparison_record"]) for data in trials]
    return decide_controls(base, trials, pairs)


def test_restart_is_not_a_second_start_and_foreign_control_cannot_transfer():
    a, b = _report("primary", anchor="x"), _report("replay", origin="primary")
    c = _report("other", card="other", angles=128)
    old = _report("coarse", card="coarse", angles=32)
    result = _batch(a, b, c, _report("new"), old, c)
    assert result["verdict"] == "unknown"
    assert "restart" not in result["missing"] and "second_start" in result["missing"]
    assert result["observed_refinements"] == ["angles"]
    assert [v["measured"] for v in result["controls"]] == [True, True, False, False, False]
    mismatch = _report("mismatch", origin="primary", diff=1e-4)
    d = _batch(a, b, mismatch)
    assert d["restart_conflicts"] and "restart" in d["missing"]
    assert "restart" in _batch(a, _report("other", origin="stranger"))["missing"]
    assert "second_start" in _batch(a, _report("seed", card="seed", seed=1.))["missing"]
    different = _report("seed", card="seed", seed=1., anchor="y")
    # Даже два различных исторических хеша опоры не подтверждают вход поля.
    assert "second_start" in _batch(a, different)["missing"]
    assert "second_start" in _batch(b, different)["missing"]


def test_verified_cli_reports_are_bound_to_their_own_decisions(exported, trial, monkeypatch, capsys):
    p, q = trial/"cold", trial/"warm"
    shutil.copytree(exported, p)
    t = _read(p)
    t["toolchain"] = dict(julia_version="1.13.5", julia_threads=1)
    (p/"summary.toml").write_bytes(_toml(t))
    _resume(p, q)
    left, right = _verify(p), _verify(q, restart=p)
    assert left["discrete_stationary"] and left["physical_decision"]["verdict"] == "rejected"
    assert "profile_L1" in left["physical_decision"]["confirmed"]
    first, second = trial/"first.json", trial/"second.json"
    first.write_text(json.dumps(left))
    second.write_text(json.dumps(right))
    monkeypatch.setattr(sys, "argv", ["results", "compare-bdd", str(first), str(second), str(first)])
    cli.main()
    answer = json.loads(capsys.readouterr().out)
    assert answer["kind"] == "controls"
    assert answer["physical_decision"]["verdict"] == "rejected"
    assert "restart" not in answer["physical_decision"]["missing"]
    for key in ("continuation", "physical_decision"):
        changed = deepcopy(right)
        changed[key]["verdict"] = "accepted"
        second.write_text(json.dumps(changed))
        with pytest.raises(SystemExit) as exc:
            cli.main()
        assert exc.value.code == 2 and "changed" in capsys.readouterr().err
