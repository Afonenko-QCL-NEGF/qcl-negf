"""Проверка общей сводки по архиву и через вход с карточками."""
import json

import pytest
import test_equilibrium_bdd_export as sample
from test_equilibrium_bdd_assess import _cli, _program

from qcl_negf_results.equilibrium_bdd_batch import review_bdd
from qcl_negf_results.equilibrium_bdd_decision import decide_field, zero_charge_metrics


exported = sample.exported


def _write(path, value):
    path.write_text(json.dumps(value))
    return path


def test_manifest_reads_primary_restart_and_control(exported, tmp_path, monkeypatch, capsys):
    source = _program(exported, tmp_path/"source", "1.13.4")
    sample._resume(source, tmp_path/"restart")
    _program(exported, tmp_path/"control", "1.13.5")
    case = dict(card="source/input.toml", original="source", restart="restart",
                controls=[["control/input.toml", "control"]])
    batch = _write(tmp_path/"batch.json", dict(schema="qcl-bdd-batch/v1", cases=[case]))
    before = set(tmp_path.rglob("*"))
    with pytest.raises(ValueError, match="read-matrices"):
        review_bdd([batch], allow_matrices=False)
    report = _cli(monkeypatch, capsys, "review-bdd", batch)
    assert set(tmp_path.rglob("*")) == before
    attempt, = report["attempts"]
    assert report["accepted"] == 0 and report["total"] is None
    assert report["diagnostic_only"] and not report["acceptance"]["supported"]
    assert "integral_error_bounds" in report["acceptance"]["missing_by_contract"]
    assert report["counts"]["balanced_pairs"] == 1
    assert attempt["files"] == "not_reported" and attempt["assessment"] == "matrices"
    assert attempt["physical"] == "rejected" and attempt["first_violation"]["unit"] == "N0"
    assert attempt["first_violation"] == attempt["first_peak"]
    assert [c["kind"] for c in attempt["controls"]] == ["restart", "incomparable"]
    assert not attempt["restart_conflicts"] and "restart" not in attempt["uncertainty"]["missing"]
    assert attempt["uncertainty"]["missing_refinements"] and not attempt["observed_refinements"]
    (source/"bdd_used_U.bin").write_bytes(b"broken")
    with pytest.raises(SystemExit) as exc:
        _cli(monkeypatch, capsys, "review-bdd", batch)
    assert exc.value.code == 2 and "bdd_used_U" in capsys.readouterr().err


def _archive():
    files = dict(sha_verified=1, skipped_sha=0)
    checks = dict(sha_scope="full", receipt_in_job_out=True, history_exit=True, inputs=files, outputs=files)
    job = dict(id="42.0", state="completed", exit_confirmed=True, exit_code=0, exit_by_signal=False)
    card = dict(card_sha256="c"*64, runner_tree="d"*64, core_tree="e"*64, core_revision="f"*40, stride=1)
    primary = dict(summary_sha256="a"*64, restart_sha256=None, checkpoint_sha256="9"*64,
                   solver_status="unbalanced", free_target=8, numerical_free_count=8, free_count=0,
                   zero=dict(charge_passed=False), current_A_cm2=dict(left=5.))
    replay = dict(primary, summary_sha256="b"*64, restart_sha256="a"*64)
    row = dict(status="verified", attempt="test", errors=[], warnings=[], scheduler=job, checks=checks,
               receipt_sha256="8"*64, input=card, primary=primary, replay=replay, comparison=dict(link="verified"))
    receipt = dict(schema="qcl-weekend-pass1/v1", physical_assessment="not_performed", metadata_only=False,
                   attempts=1, statuses=dict(verified=1), results=[row])
    gate = dict(field="p", reference="grid", ids=["grid"], missing=["zoom"], verdict="incomplete")
    record = dict(id="grid", primary="a"*64, receipt="8"*64, cluster=42, reader_tree="d"*64,
                  source_tree="e"*64, stride=1, J=5.)
    plan = dict(schema="v843-weekend-comparisons/v1", physical_acceptance="not_assessed",
                absolute_error_bound=None, records=[record], prospective=[gate], pairs=[])
    reading = dict(role="original", summary_sha256="a"*64, input_sha256="c"*64,
                   results="archived", status="unbalanced", verdict="unknown")
    assessment = dict(kind="bdd_assessment", diagnostic_only=True, physical_validation="pending",
                      readings=[reading], comparison=None, physical_decision=decide_field({}))
    return receipt, plan, assessment


def test_partial_archive_does_not_transfer_solver_verdict(tmp_path):
    receipt, plan, assessment = _archive()
    checks, report, saved = [_write(tmp_path/name, value) for name, value in
                             zip(("pass1", "pass2", "saved"), (receipt, plan, assessment), strict=True)]
    first = review_bdd([checks, checks, report])
    assert first["counts"]["attempts"] == 1
    assert first["attempts"][0]["first_violation"] == dict(source="pass1", criterion="zero_charge", step=None)
    assert first["attempts"][0]["first_peak"] is None
    summary = review_bdd([report, saved, checks])
    assert summary["accepted"] == 0 and summary["total"] == 1
    assert summary["fields"]["p"]["linked"] and summary["fields"]["p"]["physical"] == "unknown"
    assert summary["counts"]["numerical_pairs"] == 1 and summary["counts"]["balanced_pairs"] == 0
    assert summary["counts"]["incomplete_controls"] == 1 and summary["counts"]["unknown"] == 1
    item, = summary["attempts"]
    assert item["first_violation"] is None and item["uncertainty"]["continuum_error_bounds"] is None
    assert "restart" in item["uncertainty"]["missing"]
    assert review_bdd([report])["sensitivity"]["unlinked"] == ["grid"]


def test_zero_charge_first_step_uses_guard_and_keeps_later_peak():
    def row(value):
        return dict(number=1., direct_number=1.+value, direct_difference=value)

    near = row(1.5e-10)
    assert zero_charge_metrics([near])[1] is None
    peaks, first = zero_charge_metrics([near, row(3e-6), near, near, near, row(7e-6)])
    assert first["criterion"] == "zero_direct_number" and first["step"] == 1
    assert first["value"] == abs(1.-row(3e-6)["direct_number"])
    assert first["limit"] == first["replay_guard"] == 1e-10 and first["unit"] == "N0"
    assert peaks["zero_direct_number"]["step"] == 5
    assert peaks["zero_number_difference"]["replay_guard"] == 2e-10
    assert peaks["zero_profile_L1"]["value"] == 7e-6


@pytest.mark.parametrize(("damage", "message"), [
    (lambda a, b, c: a.update(metadata_only=True), "partial receipt"),
    (lambda a, b, c: a["results"][0]["replay"].update(restart_sha256="f"*64), "restart link"),
    (lambda a, b, c: b["records"][0].update(receipt="7"*64), "sensitivity record"),
    (lambda a, b, c: c["readings"][0].update(input_sha256="f"*64), "card or solver"),
    (lambda a, b, c: c["physical_decision"].update(verdict="accepted"), "diagnostic verdict"),
])
def test_conflicting_evidence_fails_closed(tmp_path, damage, message):
    data = _archive()
    damage(*data)
    with pytest.raises(ValueError, match=message):
        review_bdd([_write(tmp_path/str(i), value) for i, value in enumerate(data)])
