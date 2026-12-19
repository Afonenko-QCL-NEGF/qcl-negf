"""Шесть измерений нуля БДД. Сохранённые профили и полное повторение опоры."""
from copy import deepcopy
import json
import shutil
import tomllib

import pytest
from test_equilibrium_bdd_export import (
    _files, _read, _resume, _seal, _sha, _toml, _verify, exported, trial,
)

from qcl_negf_results.equilibrium import _measure
from qcl_negf_results.equilibrium_bdd_assess import assess_bdd
from qcl_negf_results.equilibrium_bdd_batch import review_bdd, review_zero_pair
from qcl_negf_results.equilibrium_bdd_free_zero import _decision, _summary, verify_free_zero, zero_rule
from qcl_negf_results.equilibrium_bdd_zero import _bridge


def _set_rows(b, rows):
    count = 0
    for r in rows:
        r.update(_decision(r))
        count = count+1 if r["step"] and r["numerical_passed"] else 0
        r.update(free_count=count)
    b["free_zero"] = dict(initial=rows[0], history=rows[1:], **_summary(rows))


@pytest.fixture(scope="module")
def published(exported, tmp_path_factory):
    root = tmp_path_factory.mktemp("free_zero")
    shutil.copytree(exported, root, dirs_exist_ok=True)
    t = _read(root)
    cfg, f = t["configuration"], t["matsubara"]["continuation"]
    files = _files(root, t)
    f.update(zero_rule="free-zero-v1", window_rule="vertex-window-v1", flux_rule="complex-energy-v1")
    f["bridge"]["zero_audit"] = {}
    anchor = {}
    _, b, _ = _bridge(t, cfg, _measure(cfg, t["passport"]), files, anchor=anchor)
    f["bridge"] = dict(b, passed=True, stage="bridge")
    rows = [anchor]+[dict(deepcopy(anchor), step=i, mode="free", r_green=0., r_l=0., r_u=0.) for i in range(1, 6)]
    _set_rows(f["bridge"], rows)
    # Останавливаем поле по бюджету, чтобы отделить нуль от окна токовой вершины.
    t["discrete_stationary"] = False
    f.update(status="budget", history=f["history"][:6], free_count=4)
    for row in f["history"]:
        row["flux"] = f["currents"]["flux"][0]
    cfg["field_steps"] = 6
    card = root/"input.toml"
    card.write_bytes(_toml(tomllib.loads(card.read_text()) | {"field_steps": 6}))
    t["input_sha256"] = _sha(card.read_bytes())
    n = f["rule"]["length"]
    m = n+2*f["rule"]["pad"]
    z = len(t["matsubara"]["indices"])
    extra = 16*(7*m*m+4*m*z+9*(8*m+z))+4*16*9*2*n+8*3+16*12*3*2*m+8*24*2*m
    store = t["environment"]["field_storage"]
    store["memory"] += extra
    for key in ("memory", "disk"):
        store[key] += 2*(6*(8192+128*3*2)-4*8192)
    _seal(root, t)
    path = root/"bdd_checkpoint.toml"
    path.write_bytes(_toml(dict(tomllib.loads(path.read_text()), window_rule=f["window_rule"], zero_rule=f["zero_rule"])))
    f["checkpoint_sha256"] = _sha(path.read_bytes())
    (root/"summary.toml").write_bytes(_toml(t))
    return root


def _resume_free(published, trial):
    _resume(published, trial)
    t = _read(trial)
    f = t["matsubara"]["continuation"]
    f["history"].append(dict(f["history"][-1], step=6, free_count=5))
    f["free_count"] = 5
    (trial/"summary.toml").write_bytes(_toml(t))
    return t


def test_public_free_zero_and_restart(published, trial):
    checked = _verify(published)
    result = checked["continuation"]
    probe = checked["fermi_measure"]["anchor"]
    assert probe["status"] == "conditional" and probe["residual_L1"] < 1e-10
    assert probe["direct_L1"] > 1e-10 and "gauss" in probe
    z = result["free_zero"]
    cells = result["zero_replay"]["spectral_cell_mass"]
    assert cells["diagnostic_only"] and cells["step"] == 0
    assert len(cells["rings"]) == _read(published)["configuration"]["rings"]
    assert z["reported_status"] == z["status"] == "charge_disagreement"
    assert z["anchor_agrees"] and z["integral_agrees"] and z["replayed_steps"] == 0
    assert z["numerical_passed"] and not z["charge_passed"]
    assert z["free_count"] == z["measured_count"] == z["passed_count"] == 5
    assert z["first_failed_step"] == 0 and z["first_failure"] == "direct_number"
    assert z["field_start"] == "anchor" and not z["passed"] and z["physical_validation"] == "pending"
    t = _resume_free(published, trial)
    restarted = _verify(trial, restart=published)
    assert restarted["fermi_measure"]["anchor"] == probe
    out = restarted["continuation"]
    assert out["repeated_zero_agrees"] and out["free_zero"] == z
    assert out["zero_replay"]["spectral_cell_mass"] == cells
    quick = review_zero_pair(published/"summary.toml", trial/"summary.toml")
    assert quick["diagnostic_only"] and quick["rows"] == 6
    assert quick["first_charge_failure"] == z["first_charge_failure"]
    assert quick["initial"] == z["checked_integrals"][0]
    assert quick["thermal_window"] == z["thermal_window"]
    assert quick["thermal_window"]["diagnostic_only"]
    for key, error in (("y", "BDD contour reference"), ("kT", "contour thermal energy"),
                       ("source", "BDD zero pair reference")):
        altered = deepcopy(t)
        if key == "source":
            altered["source_identity"]["core"]["source_tree_sha256"] = "1" * 64
        elif key == "kT":
            altered["matsubara"]["kT"] *= 1.01
        else:
            altered["matsubara"]["continuation"]["rule"][key] += .1
        (trial/"summary.toml").write_bytes(_toml(altered))
        with pytest.raises(ValueError, match=error):
            review_zero_pair(published/"summary.toml", trial/"summary.toml")
    # На исходном шаге 4 подменяем только поток, обновив внешний SHA.
    source = trial/"origin"
    shutil.copytree(published, source)
    old = _read(source)
    old["matsubara"]["continuation"]["bridge"]["free_zero"]["history"][3]["flux"] += 1e-5
    raw = _toml(old)
    (source/"summary.toml").write_bytes(raw)
    t["restart_sha256"] = _sha(raw)
    (trial/"summary.toml").write_bytes(_toml(t))
    with pytest.raises(ValueError, match="restart source"):
        review_zero_pair(published/"summary.toml", trial/"summary.toml")
    with pytest.raises(ValueError, match="zero flux"):
        _verify(trial, restart=source)


def test_paired_history_checks_archived_peaks(published, trial, tmp_path):
    _resume_free(published, trial)
    assessment = assess_bdd(published/"input.toml", published, restart=trial)
    path = tmp_path/"assessment.json"
    path.write_text(json.dumps(assessment))
    a, b = published/"summary.toml", trial/"summary.toml"
    single, = review_bdd([path, a])["attempts"]
    assert single["first_violation"] == single["first_peak"]
    assert "zero_history" not in single
    pair, = review_bdd([path, a, b])["attempts"]
    assert pair["first_peak"] == single["first_peak"]
    assert pair["zero_history"] == dict(rows=6, first_charge_failure=dict(step=0, reason="direct_number"))
    assert pair["first_violation"]["source"] == "free_zero.checked_integrals"
    assert pair["first_violation"]["criterion"] == "zero_direct_number"
    assert pair["physical"] == single["physical"] == "rejected"
    # Меняем шаг максимума без изменения вердикта.
    assessment["physical_decision"]["metrics"]["zero_direct_number"]["step"] = 5
    if assessment["comparison"] is not None:
        assessment["comparison"]["physical_decision"] = assessment["physical_decision"]
    path.write_text(json.dumps(assessment))
    with pytest.raises(ValueError, match="zero metrics disagree"):
        review_bdd([path, a, b])


def test_decisions(published):
    t = _read(published)
    cfg, f = t["configuration"], t["matsubara"]["continuation"]
    b = f["bridge"]
    v = b["free_zero"]
    rows = [v["initial"], *v["history"]]
    r = rows[3]
    r["upper"].update(r_Y=1.1e-8, minimum_psd=-2e-10)
    r["r_p"] = 1.1e-8
    r["collision_fresh"] = -.051
    _set_rows(b, rows)
    z = verify_free_zero(t, cfg)
    assert z["status"] == "zero_drift" and z["passed_count"] == 4 and z["free_count"] == 2
    assert z["first_numerical_failure"] == dict(step=3, reason="upper_psd")
    assert z["first_failed_step"] == 0 and z["first_failure"] == "direct_number"
    r["causes"]["numerical"].reverse()
    with pytest.raises(ValueError, match="decisions"):
        verify_free_zero(t, cfg)
    b["passed"] = False
    _set_rows(b, rows[:1])
    assert verify_free_zero(t, cfg)["status"] == "incomplete"
    b["passed"] = True
    with pytest.raises(ValueError, match="length"):
        verify_free_zero(t, cfg)


def test_corrupt_rows(published):
    original = _read(published)
    changes = (
        lambda v, r: v.update(field_start="fresh"), lambda v, r: v.update(first_failed_step=False),
        lambda v, r: v.update(status="window_passed"), lambda v, r: v.update(passed_count=4),
        lambda v, r: v["first_charge_failure"].update(reason="number"),
        lambda v, r: v["history"].pop(), lambda v, r: v["history"].reverse(),
        lambda v, r: v["initial"].update(kms=1e-11), lambda v, r: r.pop("flux"),
        lambda v, r: r.update(amount=1e-20), lambda v, r: r.update(mu=1e-20),
        lambda v, r: r.update(passed=True), lambda v, r: r.update(free_count=0),
        lambda v, r: r.update(linear=1e-4), lambda v, r: r["check"]["spectral_error_by_ring"].pop(),
        lambda v, r: r["zero_audit"]["channel_kms"].__setitem__(2, 2e-10),
        lambda v, r: r["boundary"].update(n=1e-20), lambda v, r: r["upper"].update(reciprocity=2e-10),
        lambda v, r: r["integrals"].update(closure_L1=1e-5), lambda v, r: r["integrals"].update(direct_r_P=0.),
        lambda v, r: r["integrals"]["T"].reverse(), lambda v, r: r["integrals"]["I"].pop(),
        lambda v, r: r["integrals"]["FA"].__setitem__(1, False), lambda v, r: r["integrals"]["D"].pop(),
    )
    for change in changes:
        t = deepcopy(original)
        v = t["matsubara"]["continuation"]["bridge"]["free_zero"]
        change(v, v["history"][3])
        with pytest.raises(ValueError):
            verify_free_zero(t, t["configuration"])


def test_replay_checks_ring_before_sum(published, trial):
    shutil.copytree(published, trial, dirs_exist_ok=True)
    t = _read(trial)
    f = t["matsubara"]["continuation"]
    q = f["bridge"]["free_zero"]["initial"]["integrals"]
    # Суммы по кольцам, номер, профиль L1 и оба r_P остаются прежними.
    for k in ("I", "FA"):
        q[k][0] += 1e-7
        q[k][3] -= 1e-7
    assert verify_free_zero(t, t["configuration"])["integral_agrees"]
    (trial/"summary.toml").write_bytes(_toml(t))
    with pytest.raises(ValueError, match="zero I"):
        _verify(trial)


def test_decision_boundary_is_unknown(published, trial):
    import numpy as np
    from qcl_negf_results.equilibrium_bdd_free_zero import _measure as integrals

    shutil.copytree(published, trial, dirs_exist_ok=True)
    t = _read(trial)
    f = t["matsubara"]["continuation"]
    b = f["bridge"]
    rows = [b["free_zero"]["initial"], *b["free_zero"]["history"]]
    r = rows[-1]
    q = r["integrals"]
    for k in ("I", "FA"):
        q[k] = list(q["T"])
        q[k][0] += 5e-11
        q[k][3] -= 5e-11
    r.update(integrals(t, np.asarray(f["potential"]), q)[0])
    r["before"] = r["number"]-1
    r["direct_difference"] = 1e-10+(1e-15 if r["direct_difference"] <= 1e-10 else -1e-15)
    _set_rows(b, rows)
    (trial/"summary.toml").write_bytes(_toml(t))
    z = _verify(trial)["continuation"]["free_zero"]
    assert z["anchor_agrees"] and not z["integral_agrees"] and z["status"] == "unknown" and not z["passed"]


def test_rule_storage_and_seal(published, trial):
    assert not zero_rule({"bridge": {}})
    f = dict(window_rule="vertex-window-v1", zero_rule="free-zero-v1")
    assert zero_rule(f)
    for bad in (dict(f, zero_rule=True), dict(f, bridge={}), dict(bridge={"free_zero": {}})):
        with pytest.raises(ValueError):
            zero_rule(bad)
    shutil.copytree(published, trial, dirs_exist_ok=True)
    t = _read(trial)
    f = t["matsubara"]["continuation"]
    seal = trial/"bdd_checkpoint.toml"
    content = tomllib.loads(seal.read_text())
    del content["zero_rule"]
    seal.write_bytes(_toml(content))
    f["checkpoint_sha256"] = _sha(seal.read_bytes())
    (trial/"summary.toml").write_bytes(_toml(t))
    with pytest.raises(ValueError, match="checkpoint contents"):
        _verify(trial)
    del f["zero_rule"], f["bridge"]["free_zero"]
    (trial/"summary.toml").write_bytes(_toml(t))
    with pytest.raises(ValueError, match="field storage"):
        _verify(trial)


def test_interrupted_before_or_after_anchor(published):
    from qcl_negf_results.equilibrium_bdd_checkpoint import _repeated

    source = _read(published)
    source["process"] = "cancelled"
    f = source["matsubara"]["continuation"]
    target = deepcopy(f)
    f.update(status="prepared", free_count=0)
    for k in ("flux_rule", "currents", "history", "gauss", "charge"):
        del f[k]
    args = (source, target, source["configuration"], source["passport"]["E0_eV"])
    assert _repeated(*args) == (False, 0)
    f["bridge"]["stage"] = "field"
    with pytest.raises(ValueError, match="bridge keys"):
        _repeated(*args)
    del f["bridge"]
    with pytest.raises(ValueError, match="prepared zero absent"):
        _repeated(*args)
    f["resume"] = True
    assert _repeated(*args) == (False, 0)
