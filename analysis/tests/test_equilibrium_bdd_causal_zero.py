"""План нуля, оборванный маршрут и привязка обоих свободных шагов к fine."""
from copy import deepcopy
import tomllib

import numpy as np
import pytest
import test_equilibrium_bdd_export as sample
from test_equilibrium_bdd_assess import _cli
from test_equilibrium_bdd_layout import _case
from test_equilibrium_bdd_storage import plans

from qcl_negf_results import equilibrium_bdd_causal_zero as zero
from qcl_negf_results.equilibrium_bdd_layout import verify_bdd_plan
from qcl_negf_results.equilibrium_bdd_screen import evaluate_screen
from qcl_negf_results.equilibrium_bdd_storage import _causal_storage

exported = sample.exported


def _publish(root, value, name="summary.toml"):
    raw = sample._toml(value)
    (root/name).write_bytes(raw)
    return sample._sha(raw)


def _plan(single, depth=0):
    p = deepcopy(single)
    p["versions"] = dict(core_revision="1"*40, core_git_tree_sha1="2"*40, tree_verified=True,
                         julia="1.13.4", runner=p["source_identity"]["runner"])
    p["toolchain"].update(manifest_sha256="3"*64, project_sha256="4"*64)
    env = p["environment"]
    env.update(available_disk_bytes=2**34, effective_memory_bytes=2**33, available_memory_bytes=2**33,
               safety_margin_bytes=2**33//20, additional_safe_bytes=2**33-2**33//20)
    ram, disk = env["required_memory_bytes"], env["required_disk_bytes"]
    stages = {}
    for name, old, order in (("centre", "", 0), ("base", "centre", 12), ("prepared", "base", 12),
                             ("fine", "prepared", 24), ("free", "fine", 24), ("replay", "fine", 24)):
        options = dict(subdivisions=2, interpolation="hermite5", limiter="continuous", area_order=order,
                       area_rule="midpoint" if order else "gauss", area_stencil=7 if order else 5,
                       area_refine=name == "fine", packed_area=order > 0, thermal_scattering="direct",
                       mode="free" if old == "fine" else "neutral", prepare_steps=6 if name == "prepared" else 0,
                       prepare_history=depth if name == "prepared" else 0)
        layout = dict(dimensions=p["dimensions"], working_nodes=882, pad=6)
        op = dict(interpolation="hermite5")
        if order:
            op.update(area_format="hermitian-v1", area_order=order)
        if name == "prepared":
            op.update(prepare_steps=6, prepare_history=depth)
        if old == "fine":
            op.update(verify_transfer=True)
        spec = dict(p, causal=op, environment=dict(field_storage=dict(flow_buffers=0)))
        storage = _causal_storage(spec, layout, 2, 1)
        stage = dict(previous=old, options=options, storage=storage,
                     memory_bytes=1086833360-389718680+storage["memory"],
                     disk_bytes=14826944-4098408+storage["disk"])
        stages[name] = stage
        ram = max(ram, stage["memory_bytes"])
        disk += stage["disk_bytes"]
    p["zero"] = dict(prepare_history=depth, required_memory_bytes=ram, required_disk_bytes=disk,
                     stages=stages, physical_validation="pending")
    return p


def _with_mass(plan):
    p = deepcopy(plan)
    z = p["zero"]
    # 3×3, два кольца и две части каждого из 882 исходных узлов.
    z["mass_storage"] = dict(memory_bytes=640*2**20+16*882*2*48*(8*9+120),
                             disk_bytes=2**20+7*16*9*2)
    z["required_memory_bytes"] = max(z["required_memory_bytes"],
                                     z["stages"]["free"]["memory_bytes"]+z["mass_storage"]["memory_bytes"])
    z["required_disk_bytes"] += 2*z["mass_storage"]["disk_bytes"]
    return p


def _mass(path):
    matrices = {}
    values = dict(node=.6, inner=.6, left=.15, right=.25, coarse_inner=.6, coarse_left=.15, coarse_right=.25)
    for key, value in values.items():
        raw = np.repeat((value*np.eye(3))[:, :, None], 2, axis=2).astype("<c16").tobytes(order="F")
        (path/(key+".bin")).write_bytes(raw)
        matrices[key] = dict(element="ComplexF64", shape=[3, 3, 2], sha256=sample._sha(raw))
    rows = [dict(k=k, limited=0, radius=2., mismatch=0., window=.4, spectral=0., closure=0.,
                 quadrature=0., uncertainty=0., minimum_psd=.15, reason="ok") for k in (1, 2)]
    report = dict(kind="causal-midpoint-mass-v1", source_positions=48, positions=48,
                  origin=-1., step=.125/48, bound=4., reason="ok", status="conditional", rows=rows)
    return _publish(path, dict(causal_sha256="a"*64, mode_endian="little", physical_validation="pending",
                               matrices=matrices, report=report))


def test_single_step_mass(tmp_path):
    from qcl_negf_results.equilibrium_bdd_causal_mass import verify_mass_step

    plan = {"configuration": {"rank": 3, "rings": 2}}
    step = _publish(tmp_path, dict(causal_sha256="a"*64, mode_endian="little",
                                  rule=dict(step=.125, first=-8, length=16)))
    directory = tmp_path/"mass"
    directory.mkdir()
    mass = _mass(directory)
    result = verify_mass_step(tmp_path, plan, step_sha256=step, mass_sha256=mass)
    assert result["status"] == "conditional" and result["tail_occupation"] == "pending"
    for a, b in ((step, "0"*64), ("1"*64, mass)):
        with pytest.raises(ValueError, match="mass source"):
            verify_mass_step(tmp_path, plan, step_sha256=a, mass_sha256=b)
    (directory/"node.bin").write_bytes(bytes(16*9*2))
    with pytest.raises(ValueError, match="SHA-256 node"):
        verify_mass_step(tmp_path, plan, step_sha256=step, mass_sha256=mass)


@pytest.mark.parametrize("depth", [0, 3])
def test_zero_plan(plans, tmp_path, depth):
    card, _, single = plans
    plan = _plan(single, depth)
    check = tmp_path/"check.toml"
    _publish(tmp_path, plan, "check.toml")
    actual = verify_bdd_plan(card, check)["storage"]["zero"]
    assert actual == plan["zero"]
    for keys, value in ((("zero", "prepare_history"), False), (("versions", "tree_verified"), False),
                        (("zero", "stages", "replay", "previous"), "free"),
                        (("zero", "stages", "prepared", "options", "prepare_steps"), 5),
                        (("zero", "stages", "fine", "options", "area_refine"), 1),
                        (("zero", "stages", "free", "storage", "transfer"), 0),
                        (("zero", "required_memory_bytes"), 1),
                        (("environment", "available_disk_bytes"), actual["required_disk_bytes"]-1)):
        bad = deepcopy(plan)
        node = bad
        for key in keys[:-1]:
            node = node[key]
        node[keys[-1]] = value
        _publish(tmp_path, bad, "check.toml")
        with pytest.raises(ValueError, match="BDD zero"):
            verify_bdd_plan(card, check)
    extended = _with_mass(plan)
    _publish(tmp_path, extended, "check.toml")
    assert verify_bdd_plan(card, check)["storage"]["zero"] == extended["zero"]
    extended["zero"]["mass_storage"]["memory_bytes"] -= 1
    _publish(tmp_path, extended, "check.toml")
    with pytest.raises(ValueError, match="BDD zero stages or resources"):
        verify_bdd_plan(card, check)


def _seed(exported, plans, root, *, stopped):
    path, t, _, _, _ = _case(exported, root)
    path.rename(root/"seed")
    path = root/"seed"
    plan = _plan(plans[-1])
    _publish(root, plan, "check.toml")
    for k in ("environment", "toolchain", "bdd_layout"):
        t[k] = deepcopy(plan[k])
    t["passport"]["acoustic"]["workers"] = 1
    t["discrete_stationary"] = False
    f = t["matsubara"]["continuation"]
    rules = dict(zero_rule="free-zero-v1", mass_rule="extended-line-v1", window_rule="vertex-window-v1",
                 optical_rule="optical-zero-v1", screen_rule="bdd-physical-v1")
    f.update(status="zero_budget" if stopped else "causal_seed", checkpoint=False, free_count=0, history=[], **rules)
    for key in ("bridge", "currents", "gauss", "charge", "checkpoint_sha256"):
        del f[key]
    f["screen"] = evaluate_screen(f)
    for name in list(t["mode_files"]):
        if name.startswith(("bdd_used_", "bdd_fresh_", "bdd_prepared_")):
            del t["mode_files"][name]
            (path/(name+".bin")).unlink()
    seal = tomllib.loads((path/"bdd_checkpoint.toml").read_text())
    (path/"bdd_checkpoint.toml").unlink()
    if stopped:
        rows = [dict(f["lower"]["history"][0], step=i, r_sigma=.1, r_green=.1 if i > 1 else 1.)
                for i in range(1, 17)]
        rows[-1]["r_sigma"] = 0.
        f["lower"].update(history=rows, passed=False, free_count=0)
    else:
        data = dict(seal, files=t["mode_files"], bdd_layout=t["bdd_layout"], scope="measurement_only", **rules)
        f["diagnostic_sha256"] = _publish(path, data, "bdd_diagnostic.toml")
    index = dict(process="stopped", physical_validation="pending", seed_status=f["status"],
                 summaries=dict(seed=_publish(path, t)))
    _publish(root, index)
    return path/"input.toml", plan, index


def test_zero_budget_cli(exported, plans, tmp_path, monkeypatch, capsys):
    card, plan, index = _seed(exported, plans, tmp_path, stopped=True)
    _publish(tmp_path, _with_mass(plan), "check.toml")
    report = _cli(monkeypatch, capsys, "verify-bdd-causal-zero", card, tmp_path)
    assert report["process"] == "stopped" and report["seed_status"] == "zero_budget"
    assert not report["stages"] and not report["replayed"] and report["free_steps"] == 0
    for bad in (dict(index, replayed=False), dict(index, stage="centre"), dict(index, process="started"),
                dict(index, mass_sha256="b"*64), dict(index, seed_status="blocked_zero"),
                dict(index, seed_status="causal_seed"), dict(index, summaries=dict(seed="a"*64))):
        _publish(tmp_path, bad)
        with pytest.raises(ValueError, match="BDD zero"):
            zero.verify_causal_zero(card, tmp_path)
    _publish(tmp_path, index)
    (tmp_path/"centre").mkdir()
    with pytest.raises(ValueError, match="BDD zero stage"):
        zero.verify_causal_zero(card, tmp_path)


def test_zero_route_and_replay(exported, plans, tmp_path, monkeypatch):
    card, plan, index = _seed(exported, plans, tmp_path, stopped=False)
    index.update(process="completed", stage="replay", replayed=True, first_failure="direct_number")
    steps = {}
    for name, stage in plan["zero"]["stages"].items():
        row = dict(causal=zero._controls(stage["options"]), versions=plan["versions"], toolchain=plan["toolchain"],
                   environment=dict(field_storage=stage["storage"], required_memory_bytes=stage["memory_bytes"],
                                    required_disk_bytes=stage["disk_bytes"]), elapsed_seconds=float(len(steps)+1))
        if stage["previous"]:
            row["previous_sha256"] = index["summaries"][stage["previous"]]
        if name in ("free", "replay"):
            row.update(metrics=dict(I=1.+1e-8, L1=1e-7, kms=0., psd=0., rP=0.), transfer=dict(passed=True),
                       causal_sha256="a"*64, currents={}, mode_files={}, mode_endian="little",
                       rule=dict(step=.125, first=-8, length=1764))
        steps[name] = row
        (tmp_path/name).mkdir()
        index["summaries"][name] = _publish(tmp_path/name, row)
    _publish(tmp_path, index)

    # Матричные подстановки покрыты серверной регрессией. Здесь сохраняем
    # реальное чтение нижней опоры и проверяем связи поколений без решения.
    calls = []

    def step(card, source, directory, restart, *, verified_source):
        calls.append((directory.name, restart.name if restart else ""))
        row, digest = zero._document(directory, "summary.toml")
        return dict(summary_sha256=digest, result=dict(metrics=row.get("metrics")), transfer=row.get("transfer"))

    monkeypatch.setattr(zero, "_verify", step)
    verified = zero.verify_causal_zero(card, tmp_path)
    assert calls == [(name, prior) for name, prior, _ in zero._ROUTE]
    assert verified["replayed"] and verified["free_steps"] == 1 and verified["failure_agrees"]
    assert verified["applied"]["bdd_interface"] == "amplitude" and len(verified["applied"]["channels"]) == 5
    assert verified["independent_first_failure"] == "direct_number"
    # После первого чтения достаточно уже проверенной опоры.
    cached = dict(continuation=verified["seed"], summary_sha256=index["summaries"]["seed"])
    monkeypatch.setattr(zero, "verify_equilibrium", lambda *_: cached)
    _publish(tmp_path, dict(index, first_failure="profile"))
    with pytest.raises(ValueError, match="first failure"):
        zero.verify_causal_zero(card, tmp_path)
    for key, value, label in (("previous_sha256", index["summaries"]["free"], "generation"),
                              ("causal", steps["fine"]["causal"], "controls"),
                              ("versions", dict(plan["versions"], julia="changed"), "versions"),
                              ("currents", dict(source=[.1]), "restart")):
        index["summaries"]["replay"] = _publish(tmp_path/"replay", dict(steps["replay"], **{key: value}))
        _publish(tmp_path, index)
        with pytest.raises(ValueError, match=label):
            zero.verify_causal_zero(card, tmp_path)
    index["summaries"]["replay"] = _publish(tmp_path/"replay", steps["replay"])
    _publish(tmp_path, index)
    extended = _with_mass(plan)
    _publish(tmp_path, extended, "check.toml")
    with pytest.raises(ValueError, match="mass_sha256"):
        zero.verify_causal_zero(card, tmp_path)
    for name in ("free", "replay"):
        path = tmp_path/name/"mass"
        path.mkdir()
        index["mass_sha256"] = _mass(path)
    _publish(tmp_path, index)
    checked = zero.verify_causal_zero(card, tmp_path)
    assert checked["mass"]["matrices_per_run"] == 7 and checked["mass_sha256"] == index["mass_sha256"]
    (tmp_path/"replay"/"mass"/"left.bin").write_bytes(bytes(16*9*2))
    with pytest.raises(ValueError, match="SHA-256 left"):
        zero.verify_causal_zero(card, tmp_path)
    _publish(tmp_path/"replay"/"mass", dict(causal_sha256="b"*64))
    with pytest.raises(ValueError, match="mass replay"):
        zero.verify_causal_zero(card, tmp_path)
    _publish(tmp_path, plan, "check.toml")
    del index["mass_sha256"]
    _publish(tmp_path, index)
    with pytest.raises(ValueError, match="unexpected mass"):
        zero.verify_causal_zero(card, tmp_path)
