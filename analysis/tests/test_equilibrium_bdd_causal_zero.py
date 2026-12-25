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
from qcl_negf_results.equilibrium_bdd_causal import _radial_rule
from qcl_negf_results.equilibrium_bdd_chain import _live_pair
from qcl_negf_results.equilibrium_bdd_layout import verify_bdd_plan
from qcl_negf_results.equilibrium_bdd_screen import evaluate_screen
from qcl_negf_results.equilibrium_bdd_storage import _causal_storage

exported = sample.exported


def test_causal_radial_rule():
    cfg = dict(bdd_radial_order=2, rings=2)
    faces = [0., .25, 1.]
    nodes = [(np.array(faces[:-1])+w*np.diff(faces)).tolist()
             for w in (.5-.5/np.sqrt(3), .5+.5/np.sqrt(3))]
    radial = dict(order=2, weights=[.5, .5], faces=[0., .5, 1.], nodes=nodes)
    t = dict(causal=dict(area_order=12), bdd_layout=dict(axes=dict(k=dict(faces_t=faces))),
             bdd_applied=dict(radial=dict(faces=faces)), radial=radial)
    _radial_rule(t, cfg)
    for key, bad in (("order", 2.), ("nodes", nodes[::-1]), ("weights", [.6, .4]),
                     ("faces", faces), ("nodes", np.sqrt(nodes).tolist())):
        with pytest.raises(ValueError, match="BDD causal radial"):
            _radial_rule(dict(t, radial=radial | {key: bad}), cfg)
    with pytest.raises(ValueError, match="presence"):
        _radial_rule(dict(t, causal={}), cfg)
    del t["radial"]
    with pytest.raises(ValueError, match="presence"):
        _radial_rule(t, cfg)
    _radial_rule(dict(t, causal={}), cfg)


def test_causal_radial_storage():
    layout = dict(dimensions=dict(rank=7, cells=7, rings=4), working_nodes=776, pad=8)
    step = dict(passport=dict(acoustic=dict(shifts=5)), causal=dict(area_order=2, interpolation="hermite5"))
    plain = _causal_storage(step, layout, 2, 2)
    gl2 = _causal_storage(dict(step, configuration=dict(bdd_radial_order=2)), layout, 2, 2)
    assert gl2["radial_buffers"] == 8*4*(7+2+7*2)*2+16*1584*4*(4*49+6*7+1)
    assert gl2["memory"] == plain["memory"]+gl2["radial_buffers"]
    assert gl2["disk"] == plain["disk"]


def test_causal_radial_response():
    # Одна изолированная ячейка. Аналитические G, Y, L и P на двух
    # радиусах отличаются от решения при среднем гамильтониане.
    t = dict(causal=dict(area_order=2), radial=dict(order=2),
             bdd_applied=dict(radial=dict(nodes=[np.sqrt(.5)], faces=[0., 1.], slope=[1.])))
    z = np.array([-.4, .6, 1.6], complex)
    y = z+.25j
    a = {key: np.array([[[value]]], complex)
         for key, value in dict(r=0., n=.1, p=.3, h=-.1j).items()}
    g = {key: np.empty((3, 1, 1), complex) for key in ("Y", "G", "L", "P")}
    source, spectral = np.empty((2, 1, 1), complex), np.empty((3, 1))

    def run(row):
        return _live_pair(row, 0, z, y, np.array([[.5]]), np.eye(1), (0., 0., 0.), 1,
                          0, 1., a, a, g, source=source, spectral=spectral)

    upper, _, diag, *_ = run(t)
    nodes = .5+np.array([-1., 1.])/(2*np.sqrt(3))
    lo = 1/(z[:, None]-nodes+np.array([0., .2j, 0.])[:, None])
    hi = 1/(y[:, None]-nodes+np.array([0., .1j, 0.])[:, None])
    np.testing.assert_allclose(upper[:, 0], hi.mean(1))
    np.testing.assert_allclose(g["Y"][:, 0, 0], hi.mean(1))
    np.testing.assert_allclose(g["G"][:, 0, 0], lo.mean(1))
    np.testing.assert_allclose(spectral[:, 0], -2*lo.imag.mean(1))
    for i, weight in enumerate((.1, .3)):
        expected = weight*np.mean(abs(lo[1])**2)
        np.testing.assert_allclose(diag[i, 1, 0], expected)
        np.testing.assert_allclose(g[("L", "P")[i]][1, 0, 0], expected)
    np.testing.assert_allclose(source, 0., atol=1e-14)
    _, _, midpoint, *_ = run(dict(causal={}))
    assert abs(midpoint[0, 1, 0]-diag[0, 1, 0]) > .1


def _publish(root, value, name="summary.toml"):
    raw = sample._toml(value)
    (root/name).write_bytes(raw)
    return sample._sha(raw)


def _plan(single, depth=0, *, reclose=False):
    p = deepcopy(single)
    p["versions"] = dict(core_revision="1"*40, core_git_tree_sha1="2"*40, tree_verified=True,
                         julia="1.13.4", runner=p["source_identity"]["runner"])
    p["toolchain"].update(manifest_sha256="3"*64, project_sha256="4"*64)
    env = p["environment"]
    env.update(available_disk_bytes=2**34, effective_memory_bytes=2**33, available_memory_bytes=2**33,
               safety_margin_bytes=2**33//20, additional_safe_bytes=2**33-2**33//20)
    ram, disk = env["required_memory_bytes"], env["required_disk_bytes"]
    stages = {}
    route = [("centre", "", 0), ("base", "centre", 12), ("prepared", "base", 12), ("fine", "prepared", 24)]
    if reclose:
        route.append(("reclosed", "fine", 24))
    origin = route[-1][0]
    for name, old, order in (*route, ("free", origin, 24), ("replay", origin, 24)):
        prepare = name in ("prepared", "reclosed")
        options = dict(subdivisions=2, interpolation="hermite5", limiter="continuous", area_order=order,
                       area_rule="midpoint" if order else "gauss", area_stencil=7 if order else 5,
                       area_refine=name == "fine", packed_area=order > 0, thermal_scattering="direct",
                       mode="free" if old == origin else "neutral", prepare_steps=6 if prepare else 0,
                       prepare_history=depth if prepare else 0)
        if reclose and prepare:
            options.update(prepare_metric="root")
        if reclose and name == "fine":
            options.update(compare_refinement=True)
        layout = dict(dimensions=p["dimensions"], working_nodes=882, pad=6)
        op = dict(interpolation="hermite5")
        if order:
            op.update(area_format="hermitian-v1", area_order=order)
        if prepare:
            op.update(prepare_steps=6, prepare_history=depth)
        if old == origin:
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
    if reclose:
        p["zero"]["reclose_steps"] = 6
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


def _mass(path, causal="a"*64, mismatch=0.):
    matrices = {}
    values = dict(node=.6, inner=.6, left=.15, right=.25, coarse_inner=.6, coarse_left=.15, coarse_right=.25)
    for key, value in values.items():
        raw = np.repeat((value*np.eye(3))[:, :, None], 2, axis=2).astype("<c16").tobytes(order="F")
        (path/(key+".bin")).write_bytes(raw)
        matrices[key] = dict(element="ComplexF64", shape=[3, 3, 2], sha256=sample._sha(raw))
    reason = "operator" if mismatch else "ok"
    rows = [dict(k=k, limited=0, radius=2., mismatch=mismatch, window=.4, spectral=0., closure=0.,
                 quadrature=0., uncertainty=0., minimum_psd=.15, reason=reason) for k in (1, 2)]
    report = dict(kind="causal-midpoint-mass-v1", source_positions=48, positions=48,
                  origin=-1., step=.125/48, bound=4., reason=reason,
                  status="unresolved" if mismatch else "conditional", rows=rows)
    return _publish(path, dict(causal_sha256=causal, mode_endian="little", physical_validation="pending",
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
    _publish(tmp_path, _five_plan(plan), "check.toml")
    stopped = zero.verify_causal_zero(card, tmp_path)
    assert stopped["zero_steps"] == 5 and stopped["free_steps"] == 0 and stopped["stages"] == {}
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


def _five_plan(plan):
    p = _with_mass(plan)
    z = p["zero"]
    z["zero_steps"] = 5
    free = z["stages"]["free"]
    previous = "free"
    for name in ("free2", "free3", "free4", "free5"):
        z["stages"][name] = dict(deepcopy(free), previous=previous)
        z["required_disk_bytes"] += free["disk_bytes"]+z["mass_storage"]["disk_bytes"]
        previous = name
    return p


@pytest.mark.parametrize("reclose", [False, True])
def test_five_step_plan(plans, tmp_path, reclose):
    card, _, p = plans
    plan = _five_plan(_plan(p, 3, reclose=reclose))

    def read(data):
        _publish(tmp_path, data, "check.toml")
        return verify_bdd_plan(card, tmp_path/"check.toml")["storage"]["zero"]

    assert read(plan) == plan["zero"]
    assert zero._route(6, 5)[4:] == (("reclosed", "fine", 48), ("free", "reclosed", 48),
                                     ("free2", "free", 48), ("free3", "free2", 48),
                                     ("free4", "free3", 48), ("free5", "free4", 48),
                                     ("replay", "reclosed", 48))
    for n in (False, True, 0, 1, 2, 4, 5., 6):
        with pytest.raises(ValueError, match="BDD zero"):
            read(dict(plan, zero=dict(plan["zero"], zero_steps=n)))
    for field in ("mass_storage", "zero_steps"):
        bad = deepcopy(plan)
        del bad["zero"][field]
        with pytest.raises(ValueError, match="BDD zero"):
            read(bad)
    bad = deepcopy(plan)
    bad["zero"]["required_disk_bytes"] -= 4*bad["zero"]["mass_storage"]["disk_bytes"]
    with pytest.raises(ValueError, match="BDD zero stages or resources"):
        read(bad)
    for name, previous in (("free4", "free"), ("replay", "free5")):
        bad = deepcopy(plan)
        bad["zero"]["stages"][name]["previous"] = previous
        with pytest.raises(ValueError, match="BDD zero stages or resources"):
            read(bad)


def test_five_step_drift(exported, plans, tmp_path, monkeypatch):
    card, _, index = _seed(exported, plans, tmp_path, stopped=False)
    plan = _five_plan(_plan(plans[-1], 3, reclose=True))
    _publish(tmp_path, plan, "check.toml")
    index.update(process="completed", stage="replay", replayed=True, first_failure="pending",
                 extra_failures={}, extra_mass_sha256={})
    rows = {}
    for j, (name, prior, _) in enumerate(zero._route(6, 5)):
        stage = plan["zero"]["stages"][name]
        folder = tmp_path/name
        folder.mkdir()
        row = dict(causal=zero._controls(stage["options"]), versions=plan["versions"], toolchain=plan["toolchain"],
                   environment=dict(field_storage=stage["storage"], required_memory_bytes=stage["memory_bytes"],
                                    required_disk_bytes=stage["disk_bytes"]), fresh_mu=.125)
        if prior:
            row["previous_sha256"] = index["summaries"][prior]
        files = row["mode_files"] = {}
        for key in ("U", "n", "p"):
            files["bdd_fresh_"+key] = dict(sha256=sample._sha((key+str(j)).encode()))
        if row["causal"]["mode"] == "free":
            for key in ("U", "n", "p"):
                files["bdd_used_"+key] = rows[prior]["mode_files"]["bdd_fresh_"+key]
            row.update(metrics=dict(I=1.+(1e-8 if name == "free3" else 0.), L1=0., kms=0., psd=0., rP=0., roots=0),
                       transfer=dict(passed=name != "free5"), used_mu=.125, discrete_stationary=False,
                       causal_sha256=sample._sha(name.encode()), currents={}, mode_endian="little",
                       rule=dict(step=.125, first=-8, length=1764))
            if name == "replay":
                row = deepcopy(rows["free"])
            (folder/"mass").mkdir()
            mass_sha = _mass(folder/"mass", row["causal_sha256"], mismatch=1e-8 if name == "free4" else 0.)
            if name in ("free", "replay"):
                index["mass_sha256"] = mass_sha
            else:
                index["extra_mass_sha256"][name] = mass_sha
                index["extra_failures"][name] = {"free3": "direct_number", "free5": "transfer"}.get(name, "pending")
        rows[name] = row
        index["summaries"][name] = _publish(folder, row)
    _publish(tmp_path, index)
    calls = []

    # Подменяем только тяжёлую проверку уравнений. Индекс, файлы
    # спектральной массы и контроль предшественника читаются с диска.
    def step(card, source, directory, restart, *, verified_source):
        calls.append((directory.name, restart.name if restart else ""))
        row, digest = zero._document(directory, "summary.toml")
        metrics = row.get("metrics", {})
        metrics.pop("roots", None)
        return dict(summary_sha256=digest, result=dict(metrics=metrics), transfer=row.get("transfer"))

    monkeypatch.setattr(zero, "_verify", step)
    result = zero.verify_causal_zero(card, tmp_path)
    assert calls == [(name, prior) for name, prior, _ in zero._route(6, 5)]
    assert result["diagnostic_only"] and result["free_steps"] == 5 and result["replayed"]
    assert result["first_failure"] == "pending" and result["chain_first_failure"] == "direct_number"
    assert result["chain_first_failure_step"] == 3 and result["chain_failure_agrees"]
    assert result["chain_first_mass_failure_step"] == 4 and result["chain_first_mass_failure"] == "operator"
    assert result["steps"][-1]["independent_failure"] == "transfer"
    assert all(s["mass"]["matrices_per_run"] == 7 for s in result["steps"])
    cached = dict(continuation=result["seed"], summary_sha256=index["summaries"]["seed"])
    monkeypatch.setattr(zero, "verify_equilibrium", lambda *_: cached)
    for key in ("extra_failures", "extra_mass_sha256"):
        bad = deepcopy(index)
        del bad[key]
        _publish(tmp_path, bad)
        with pytest.raises(ValueError, match=key):
            zero.verify_causal_zero(card, tmp_path)
        for name in ("free", "free2"):
            bad = deepcopy(index)
            bad[key][name] = bad[key].pop("free4")
            _publish(tmp_path, bad)
            with pytest.raises(ValueError, match="extra steps"):
                zero.verify_causal_zero(card, tmp_path)
    for key, value, reason in (("extra_mass_sha256", index["mass_sha256"], "mass free3"),
                               ("extra_failures", "pending", "failure free3")):
        bad = deepcopy(index)
        bad[key]["free3"] = value
        _publish(tmp_path, bad)
        with pytest.raises(ValueError, match=reason):
            zero.verify_causal_zero(card, tmp_path)
    for key in ("roots", "fresh_mu", "used_mu", "U", "n", "p", "previous_sha256"):
        bad = deepcopy(rows["free5"])
        if key == "roots":
            bad["metrics"][key] = 1
        elif key in ("U", "n", "p"):
            bad["mode_files"]["bdd_used_"+key]["sha256"] = "0"*64
        else:
            bad[key] = "0"*64 if key == "previous_sha256" else .25
        changed = deepcopy(index)
        changed["summaries"]["free5"] = _publish(tmp_path/"free5", bad)
        _publish(tmp_path, changed)
        with pytest.raises(ValueError, match="generation|chemical potential|free input"):
            zero.verify_causal_zero(card, tmp_path)
    _publish(tmp_path/"free5", rows["free5"])
    _publish(tmp_path, index)
    (tmp_path/"free4"/"mass"/"left.bin").write_bytes(bytes(16*9*2))
    with pytest.raises(ValueError, match="SHA-256 left"):
        zero.verify_causal_zero(card, tmp_path)
