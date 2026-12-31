"""Оба члена пары проверяются на одном уровне полноты."""
from copy import deepcopy

import pytest
import test_equilibrium_bdd_export as sample
from test_equilibrium_bdd_assess import _cli, _error, _program
from test_equilibrium_bdd_batch import _write
from test_equilibrium_bdd_evidence import _analytic_tail, _free
from test_equilibrium_bdd_refinement import _compare, _reading
from test_equilibrium_bdd_sensitivity import _seal_test

from qcl_negf_results.equilibrium_bdd_batch import review_bdd
from qcl_negf_results.equilibrium_bdd_decision import decide_field
from qcl_negf_results.equilibrium_bdd_evidence import _refinements
from qcl_negf_results.equilibrium_bdd_record import _hash
from qcl_negf_results.equilibrium_bdd_sensitivity import compare_verified_bdd

exported = sample.exported


def _control(rings, *, full=True, initial=.051):
    report = _reading(rings, 1., seam=.010)
    if not full:
        return report
    f, record = report["continuation"], report["comparison_record"]
    # Синтетический ряд метрик. Путь чтения матриц проверяется отдельно.
    ring = dict(real=[[1.]], imag=[[0.]], minimum_psd=[0.]*7)
    rows = []
    for step in range(2, 10):
        row = deepcopy(f["replay"])
        row.update(step=step, r_green=0., r_l=0., r_u=0., spectral_rings=[ring]*rings)
        row["check"].update(spectral_error_by_ring=[0.]*rings, minimum_psd=[0.]*7)
        rows.append(row)
    rows[0]["balance"]["seam_L1"] = initial
    f["free_chain"] = dict(target=8, rows=rows, rank=1, rings=rings)
    record["reading_sha256"] = _hash(f)
    del record["record_sha256"]
    return dict(report, physical_decision=decide_field(f), comparison_record=_seal_test(record))


@pytest.mark.parametrize("a,b", [(7, 9), (9, 7)])
@pytest.mark.parametrize("left,right", [(False, False), (True, False), (False, True), (True, True)])
def test_same_histories_do_not_create_last_step_crossing(a, b, left, right):
    decision = _compare(_control(a, full=left), _control(b, full=right))
    assert ("seam_L1" in decision["confirmed"]) is left
    assert ("k" in decision["observed_refinements"]) is (a < b)
    consistency = decision["refinement_consistency"]
    assert consistency["verdict"] == "unknown"
    pair, = consistency["pairs"]
    last = pair["thresholds"]
    assert "seam_L1" in last["within_on_both"] and not last["gained"] and not last["lost"]
    assert "r_l" not in last["resolution"]
    chain = pair["free_chain"]
    if left and right:
        assert chain["status"] == "compared"
        assert "seam_L1" in chain["thresholds"]["above_on_both"]
        assert "vertex_spread" not in chain["thresholds"]["resolution"]
    else:
        assert chain["status"] == "incomplete"
        assert "thresholds" not in chain


def test_chain_crossing_is_separate_from_last_step():
    result = _compare(_control(7), _control(9, initial=.010))
    pair, = result["refinement_consistency"]["pairs"]
    assert pair["free_chain"]["thresholds"]["gained"] == ["seam_L1"]
    assert not pair["thresholds"]["gained"]


def test_review_recomputes_control_peaks_even_after_rehash(tmp_path):
    a, b = _control(7), _control(9)
    comparison = compare_verified_bdd([a, b])
    readings = []
    for role, report in (("original", a), ("control", b)):
        record = report["comparison_record"]
        keys = {k: record[k] for k in ("input_sha256", "summary_sha256")}
        chain = dict(report["continuation"]["free_chain"], **keys, index_sha256=_hash(role))
        readings.append(dict(**keys, role=role, results=role, status="unbalanced", free_target=8,
                             numerical_free_count=8, free_count=7, verdict="rejected",
                             free_chain=chain, free_chain_sha256=_hash(chain)))
    trial = readings[-1]
    trial["pair_index"] = 0
    result = dict(kind="bdd_assessment", diagnostic_only=True, physical_validation="pending",
                  readings=readings, comparison=comparison, physical_decision=comparison["physical_decision"])
    path = tmp_path/"pair.json"
    attempt, = review_bdd([_write(path, result)])["attempts"]
    assert attempt["first_peak"]["criterion"] == "seam_L1"
    trial["free_chain"]["rows"][0]["balance"]["seam_L1"] = .010
    trial["free_chain_sha256"] = _hash(trial["free_chain"])
    with pytest.raises(ValueError, match="free control thresholds"):
        review_bdd([_write(path, result)])


def test_full_chain_refinement_bounds_require_complete_residuals():
    decision = _compare(_control(7), _control(9))
    metrics = decision["metrics"]
    consistency = decision["refinement_consistency"]
    pair, = consistency["pairs"]
    base, trial = pair["summaries"]
    item = dict(primary_sha256=base, uncertainty=dict(refinement_consistency=consistency),
                controls=[dict(kind="single", measured=True, summary_sha256=trial, axes=["k"])])
    bounds = {k: dict(unit=v["unit"], absolute=0.) for k, v in metrics.items()}
    row = dict(axis="k", summary_sha256=trial, bounds=bounds)
    assert "k" not in _refinements([row], item, metrics)["missing_axes"]
    for name in ("r_green", "r_l", "r_u"):
        damaged = _control(7)["continuation"]
        del damaged["free_chain"]["rows"][3][name]
        with pytest.raises(ValueError, match=f"missing free residual {name} at step 5"):
            decide_field(damaged)
        incomplete = deepcopy(row)
        del incomplete["bounds"][name]
        with pytest.raises(ValueError, match="coverage"):
            _refinements([incomplete], item, metrics)
        broken = deepcopy(item)
        del broken["uncertainty"]["refinement_consistency"]["pairs"][0]["free_chain"]["thresholds"]["resolution"][name]
        with pytest.raises(ValueError, match="coverage"):
            _refinements([row], broken, metrics)
    incomplete = _compare(_control(7), _control(9, full=False))
    item["uncertainty"]["refinement_consistency"] = incomplete["refinement_consistency"]
    with pytest.raises(ValueError, match="coverage"):
        _refinements([row], item, metrics)


def test_control_folder_in_cli_and_batch(exported, tmp_path, monkeypatch, capsys):
    for name in ("a", "b"):
        root = _program(exported, tmp_path/name, "1.13.4" if name == "a" else "1.13.5")
        _free(root, tmp_path/(name+"_free"), _analytic_tail(root))
    a, b = tmp_path/"a", tmp_path/"b"
    card, other = a/"input.toml", b/"input.toml"
    extra = ("--control-free", other, b, tmp_path/"b_free")
    result = _cli(monkeypatch, capsys, "assess-bdd", card, a, "--free", tmp_path/"a_free", *extra, *extra)
    assert result["readings"][2]["reused_from"] == 1
    reading = result["readings"][1]
    assert len(reading["free_chain"]["rows"]) == 8
    control = ["b/input.toml", "b", "b_free"]
    case = dict(card="a/input.toml", original="a", free="a_free", controls=[control])
    batch = _write(tmp_path/"batch.json", dict(schema="qcl-bdd-batch/v1", cases=[case]))
    attempt, = review_bdd([batch])["attempts"]
    assert attempt["evidence"]["matrix_replay"]["controls"][0]["index_sha256"] == reading["free_chain"]["index_sha256"]
    reading["free_chain_sha256"] = "0"*64
    with pytest.raises(ValueError, match="changed free chain"):
        review_bdd([_write(tmp_path/"bad.json", result)])
    assert "conflicting" in _error(monkeypatch, capsys, card, a, *extra, "--control", other, b)
    assert "missing index" in _error(monkeypatch, capsys, card, a, "--control-free", other, b, tmp_path/"missing")
    assert "expected 3 arguments" in _error(monkeypatch, capsys, card, a, "--control-free", other, b)
    assert "free source" in _error(monkeypatch, capsys, card, a, "--control-free", other, b, tmp_path/"a_free")
    case["controls"] = [["b/input.toml"]]
    with pytest.raises(ValueError, match="batch controls"):
        review_bdd([_write(batch, dict(schema="qcl-bdd-batch/v1", cases=[case]))])
