"""Заявка БДД v2. Бюджет одной роли, последовательной пары и свободных матриц."""
from copy import deepcopy
import tomllib

import pytest
import test_equilibrium_bdd_export as sample
from test_equilibrium_bdd_assess import _cli
from test_equilibrium_bdd_layout import _case

from qcl_negf_results.equilibrium_bdd_layout import _extended_settings, verify_bdd_plan
from qcl_negf_results.equilibrium_bdd_storage import _trajectory, verify_plan_storage

exported = sample.exported


@pytest.fixture(scope="module")
def plans(exported, tmp_path_factory):
    root, t, given, _, _ = _case(exported, tmp_path_factory.mktemp("plans"))
    t["process"] = "checked"
    for key in ("bdd_applied", "matsubara", "mode_files"):
        del t[key]
    p = t["passport"]
    del p["projection_loss"]
    for key in ("emission", "absorption", "active"):
        del p["acoustic"][key]
    archived = deepcopy(t)
    p["acoustic"]["workers"] = 1
    _extended_settings(t["bdd_layout"], t["configuration"], given, p)
    t["bdd_layout"].update(centres_L0=[.5, 1.5, 2.5], widths_L0=[1., 1., 1.])
    # Известные размеры модели из трёх ячеек. 882 рабочих узла, 6 с
    # каждой стороны, два кольца и один поток. Одна матрица 3×3×882×2.
    t["environment"] = dict(
        julia_threads=1, source_dump_bytes=305280, resolution_bytes=0, packed_vertices_bytes=0,
        thermal_hamiltonian_bytes=0, required_memory_bytes=1086833360, required_disk_bytes=14826944,
        available_disk_bytes=75385376, safety_margin_bytes=2**28, effective_memory_bytes=2**31,
        available_memory_bytes=1086833360+2**28, additional_safe_bytes=1086833360,
        la_storage=dict(kernel=432, workspace=4392, peak=6936),
        matsubara_storage=dict(bare=3960, dump=1586136, extra=7349632, history=219904, memory=149787080,
                               sources=305280),
        field_storage=dict(single_matrix=254016, factor=1467648, thread_contacts=359200, work=19911168,
                           vertex=96624480, window=2389272, history=265728, extended_contacts=373600,
                           extension=15082336, memory=389718680, disk=4098408))
    return root/"input.toml", archived, t


def _pair(t, *, profile=False, evidence=True):
    t = deepcopy(t)
    if profile:
        t["restart_sha256"] = "a"*64
    copies = 1 if profile else 2
    extra = 22865744*copies if evidence else 0
    pair = dict(primary_bytes=0 if profile else 14826944, replay_bytes=14826944,
                concurrent_runs=1, memory_bytes=1086833360, evidence_bytes=extra)
    t.update(pair_storage=pair, free_evidence=evidence, evidence_disk_bytes=extra,
             pair_disk_bytes=14826944*copies+extra)
    return t


def _check(tmp_path, card, t):
    plan = tmp_path/"check.toml"
    plan.write_bytes(sample._toml(t))
    return verify_bdd_plan(card, plan)


def test_v1_archive_and_v2_single(plans, tmp_path):
    card, archived, single = plans
    assert "storage" not in _check(tmp_path, card, archived)
    out = _check(tmp_path, card, single)["storage"]
    assert out["field_storage"]["single_matrix"] == 254016
    assert "pair_storage" not in out
    # Контур без последующего поля не резервирует продолжение.
    plain = deepcopy(single)
    del plain["configuration"]["field_steps"]
    env = plain["environment"]
    costs = env.pop("field_storage")
    env["required_memory_bytes"] -= costs["memory"]
    env["required_disk_bytes"] -= costs["disk"]
    layout = _check(tmp_path, card, single)["bdd_layout"]
    assert "field_storage" not in verify_plan_storage(plain, layout)


def test_causal_seed_without_field(exported, plans, tmp_path):
    from qcl_negf_results.equilibrium_bdd_causal import _rule, verify_causal_step
    from qcl_negf_results.equilibrium_bdd_screen import evaluate_screen
    from qcl_negf_results.equilibrium_bdd_storage import _causal_storage

    root, t, _, _, _ = _case(exported, tmp_path)
    _, _, full = plans
    t["environment"] = deepcopy(full["environment"])
    t["passport"]["acoustic"]["workers"] = 1
    t["discrete_stationary"] = False
    f = t["matsubara"]["continuation"]
    rules = dict(zero_rule="free-zero-v1", mass_rule="extended-line-v1", window_rule="vertex-window-v1",
                 optical_rule="optical-zero-v1", screen_rule="bdd-physical-v1")
    f.update(status="causal_seed", checkpoint=False, free_count=0, history=[], **rules)
    for key in ("bridge", "currents", "gauss", "charge", "checkpoint_sha256"):
        del f[key]
    f["screen"] = evaluate_screen(f)
    for name in list(t["mode_files"]):
        if name.startswith(("bdd_used_", "bdd_fresh_", "bdd_prepared_")):
            del t["mode_files"][name]
            (root/(name+".bin")).unlink()
    path = root/"bdd_checkpoint.toml"
    seal = tomllib.loads(path.read_text())
    path.unlink()
    raw = sample._toml(dict(seal, files=t["mode_files"], scope="measurement_only", **rules))
    (root/"bdd_diagnostic.toml").write_bytes(raw)
    f["diagnostic_sha256"] = sample._sha(raw)
    summary = sample._toml(t)
    (root/"summary.toml").write_bytes(summary)
    verified = sample._verify(root)
    out = verified["continuation"]
    assert out["scope"] == "measurement_only" and not out["checkpoint"] and not out["steps"]
    assert out["zero_replay"]["agrees"] and out["zero_replay"]["bridge"] is None
    assert out["screen"]["verdict"] == "unknown" and not verified["discrete_stationary"]

    plan = deepcopy(t)
    del plan["mode_files"], plan["matsubara"]
    plan.update(schema="qcl-bdd-causal/v1", process="checked", restart_sha256=sample._sha(summary),
                rule=_rule(f["rule"], 1), causal=dict(mode="neutral", interpolation="linear", subdivisions=1),
                versions=dict(core_revision="1"*40, core_git_tree_sha1="2"*40, tree_verified=True, julia="1.13.4",
                              runner=t["source_identity"]["runner"]))
    layout = dict(dimensions=t["dimensions"], working_nodes=f["rule"]["length"], pad=f["rule"]["pad"])
    env = plan["environment"]
    old = env["field_storage"]
    env["field_storage"] = _causal_storage(plan, layout, 1, 1)
    for key in ("memory", "disk"):
        env["required_"+key+"_bytes"] += env["field_storage"][key]-old[key]
    target = tmp_path/"causal.toml"
    target.write_bytes(sample._toml(plan))
    assert verify_causal_step(root/"input.toml", root, target)["source_status"] == "causal_seed"
    link = tmp_path/"linked"
    link.symlink_to(root, target_is_directory=True)
    with pytest.raises(ValueError, match="symbolic link"):
        verify_causal_step(root/"input.toml", link, target)
    op = dict(mode="free", interpolation="hermite5", subdivisions=1, area_order=2,
              area_rule="midpoint", area_stencil=7)
    nodes = [dict(phase=(j+.5)/4-.5, weight=.25) for j in range(4)]
    target.write_bytes(sample._toml(dict(plan, causal=op, nodes=nodes, previous_sha256="1"*64)))
    with pytest.raises(ValueError, match="requires transfer"):
        verify_causal_step(root/"input.toml", root, target)
    target.write_bytes(sample._toml(dict(plan, toolchain=dict(plan["toolchain"], manifest_sha256="b"*64))))
    with pytest.raises(ValueError, match="toolchain"):
        verify_causal_step(root/"input.toml", root, target)
    with pytest.raises(ValueError, match="free field"):
        sample._verify(root, free=root)
    with pytest.raises(ValueError, match="restart"):
        sample._verify(root, restart=root)
    for key, value in (("checkpoint", True), ("start_origin_sha256", "a"*64), ("history", [{}]),
                       ("diagnostic_sha256", "b"*64), ("free_count", 1), ("zero_transfer", {})):
        altered = deepcopy(t)
        altered["matsubara"]["continuation"][key] = value
        (root/"summary.toml").write_bytes(sample._toml(altered))
        with pytest.raises(ValueError):
            sample._verify(root)


@pytest.mark.parametrize("profile", [False, True])
@pytest.mark.parametrize("evidence", [False, True])
def test_pair_or_existing_primary(plans, tmp_path, profile, evidence):
    card, _, single = plans
    t = _pair(single, profile=profile, evidence=evidence)
    out = _check(tmp_path, card, t)["storage"]
    assert out["pair_storage"] == t["pair_storage"]
    assert out["pair_disk_bytes"] == t["pair_disk_bytes"]
    assert out["free_evidence"] is evidence
    if evidence:
        assert out["evidence_per_role"] == dict(steps=8, arrays=102, payload_bytes=22353744,
                                               metadata_bytes=512000, required_bytes=22865744)
    else:
        assert out["evidence_disk_bytes"] == 0 and "evidence_per_role" not in out


def test_planned_slot_and_missing_pair(plans, tmp_path, monkeypatch, capsys):
    card, _, single = plans
    t = _pair(single)
    env = t["environment"]
    for k in ("effective_memory_bytes", "available_memory_bytes", "additional_safe_bytes"):
        del env[k]
    env.update(source="planned_slot", memory_budget_bytes=1086833360+2**28)
    t["toolchain"]["julia_threads"] = 2
    plan = tmp_path/"check.toml"
    plan.write_bytes(sample._toml(t))
    out = _cli(monkeypatch, capsys, "verify-bdd-plan", card, plan)
    assert out["physical_validation"] == "pending" and out["storage"]["julia_threads"] == 1
    env["memory_budget_bytes"] -= 1
    with pytest.raises(ValueError, match="plan memory"):
        _check(tmp_path, card, t)
    env["memory_budget_bytes"] += 1
    for key in ("free_evidence", "pair_storage", "pair_disk_bytes", "evidence_disk_bytes"):
        del t[key]
    with pytest.raises(ValueError, match="pair storage fields"):
        _check(tmp_path, card, t)


def test_last_step_uses_existing_pair():
    cfg = dict(free_steps=8, field_steps=1)
    assert _trajectory(cfg, 254016, 3) == dict(steps=1, arrays=4, payload_bytes=1016064,
                                             metadata_bytes=24576, required_bytes=1040640)
    cfg["field_steps"] = 2
    two = _trajectory(cfg, 254016, 3)
    assert two["arrays"] == 18 and two["payload_bytes"] == 16*254016+2*3*8


def test_storage_components(plans, tmp_path):
    card, _, single = plans
    t = _pair(single)
    layout = _check(tmp_path, card, t)["bdd_layout"]
    for key, label in (("field_storage", "field storage"), ("matsubara_storage", "thermal storage"),
                       ("la_storage", "LA storage"), ("pair_storage", "pair storage")):
        row = t["pair_storage"] if key == "pair_storage" else t["environment"][key]
        for name in row:
            row[name] -= 1
            with pytest.raises(ValueError, match=label):
                verify_plan_storage(t, layout)
            row[name] += 1
    field = t["environment"]["field_storage"]
    t["environment"]["field_storage"] = dict(memory=field["memory"], disk=field["disk"])
    with pytest.raises(ValueError, match="field storage"):
        _check(tmp_path, card, t)


@pytest.mark.parametrize("change, message", [
    ("matrices", "evidence storage"), ("totals", "single run storage"),
    ("workers", "operator workers"), ("pair", "pair storage"), ("partial", "pair storage fields"),
    ("disk", "plan disk"), ("headroom", "plan memory"), ("restart", "evidence storage"),
    ("single", "field storage presence"), ("option", "evidence option"), ("type", "pair storage"),
    ("capacity", "plan capacity"), ("toolchain", "local threads"),
])
def test_corrupt_plan(plans, tmp_path, change, message):
    card, _, single = plans
    t = _pair(single)
    env, pair = t["environment"], t["pair_storage"]
    if change == "matrices":
        # Убраны все свежие состояния. Все опубликованные итоги согласованы.
        missed = 2*7*(4*254016+24+6*4096)
        pair["evidence_bytes"] -= missed
        t["evidence_disk_bytes"] -= missed
        t["pair_disk_bytes"] -= missed
    elif change == "totals":
        env["required_disk_bytes"] -= 1
        pair["primary_bytes"] -= 1
        pair["replay_bytes"] -= 1
        t["pair_disk_bytes"] -= 2
    elif change == "workers":
        env["julia_threads"] += 1
    elif change == "pair":
        t["pair_disk_bytes"] -= 1
    elif change == "partial":
        del t["free_evidence"]
    elif change == "disk":
        env["available_disk_bytes"] -= 1
    elif change == "headroom":
        env["available_memory_bytes"] -= 1
        env["additional_safe_bytes"] -= 1
    elif change == "restart":
        t["restart_sha256"] = "a"*64
    elif change == "single":
        del env["field_storage"]
    elif change == "option":
        t["free_evidence"] = 1
    elif change == "type":
        pair["concurrent_runs"] = True
    elif change == "capacity":
        env["effective_memory_bytes"] = env["available_memory_bytes"]-1
    elif change == "toolchain":
        t["toolchain"]["julia_threads"] = 2
    with pytest.raises(ValueError, match=message):
        _check(tmp_path, card, t)


def test_adaptive_storage_uses_limits_and_both_disk_copies(plans, tmp_path):
    card, _, single = plans
    layout = _check(tmp_path, card, single)["bdd_layout"]
    t = deepcopy(single)
    t["configuration"]["bdd_quadrature"] = {}
    sizes = dict(static=596288, acoustic=8232, imaginary=27664256, required_bytes=28268776)
    plan = t["bdd_layout"]["quadrature"] = dict(
        controls=dict(lo_qz=dict(maximum=0), impurity=dict(maximum=96)),
        bytes=sizes, required_bytes=28268776)
    env = t["environment"]
    env["quadrature_memory_bytes"] = 28268776
    env["required_disk_bytes"] += 2*28268776
    for k in ("required_memory_bytes", "available_memory_bytes", "additional_safe_bytes"):
        env[k] += 28268776
    assert verify_plan_storage(t, layout)["quadrature_memory_bytes"] == 28268776
    plan["bytes"]["static"] -= 1
    plan["bytes"]["imaginary"] += 1
    with pytest.raises(ValueError, match="quadrature storage"):
        verify_plan_storage(t, layout)
