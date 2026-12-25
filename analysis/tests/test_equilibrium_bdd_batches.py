"""Проверка резервов и подмен в отчёте повтора на двух потоках."""
from copy import deepcopy
from hashlib import sha256

import pytest
from test_equilibrium_bdd_causal_zero import _publish

from qcl_negf_results import equilibrium_bdd_batches as batches
from qcl_negf_results import equilibrium_bdd_width_ring as width
from qcl_negf_results.equilibrium_bdd_area import area_nodes
from qcl_negf_results.equilibrium_bdd_causal_zero import _controls


def test_replay_budget():
    plan = {"dimensions": {"rank": 7, "rings": 4}, "environment": {"julia_threads": 2},
            "bdd_layout": {"settings": {"working_nodes": {"applied": 776}}},
            "zero": {"stages": {"free": {"memory_bytes": 2982628160,
                                          "storage": {"single_matrix": 4867072, "kernels": 2013826320}}}}}
    axes = {"r": 7, "n": 1552, "nk": 4, "batch": 8, "block": 2, "workers": 2,
            "memory_bytes": 1322402416, "disk_bytes": 59453440}
    env = {"required_memory_bytes": axes["memory_bytes"], "required_disk_bytes": axes["disk_bytes"],
           "available_disk_bytes": axes["disk_bytes"], "additional_safe_bytes": axes["memory_bytes"],
           "julia_threads": 2}
    batches._resources(plan, axes, env)
    scratch = 40*7**2*1552*4*8
    disk = axes["disk_bytes"]+scratch
    expected = axes | {"disk_bytes": disk, "scratch_bytes": scratch}
    reserved = env | {"available_disk_bytes": disk, "required_disk_bytes": disk}
    batches._resources(plan, expected, reserved)
    with pytest.raises(ValueError):
        batches._resources(plan, expected | {"scratch_bytes": scratch-1}, reserved)
    with pytest.raises(ValueError):
        batches._resources(plan, expected, env)
    for key in ("r", "nk", "n", "memory_bytes", "disk_bytes", "batch", "workers", "block"):
        with pytest.raises(ValueError):
            batches._resources(plan, axes | {key: axes[key]+1}, env)
    for key, value in env.items():
        with pytest.raises(ValueError):
            batches._resources(plan, axes, env | {key: value-1})


def test_replay_generations(tmp_path, monkeypatch):
    (tmp_path/"free").mkdir()
    values = {f"x{i}": f"{i:064x}" for i in range(12)}
    plan = {"zero": {"stages": {"free": {"previous": "fine"}}}}
    index = {"summaries": {"fine": "a"*64, "free": "b"*64}}
    source = {"mode_files": {k: {"sha256": v} for k, v in values.items()}}
    monkeypatch.setattr(batches, "_document", lambda *_: (source, "b"*64))
    monkeypatch.setattr(batches, "_stage", lambda *_: None)
    row = {"seconds": 1.0, "sha256": values, "summary_sha256": "b"*64, "previous_sha256": "a"*64}
    batches._generation(tmp_path, "free", plan, index, row)
    for update in ({"sha256": values | {"x1": values["x2"]}}, {"seconds": float("nan")},
                   {"summary_sha256": "c"*64}, {"previous_sha256": "b"*64}):
        with pytest.raises(ValueError):
            batches._generation(tmp_path, "free", plan, index, row | update)


@pytest.mark.parametrize("steps", [0, 3])
@pytest.mark.parametrize("count", [1, 5])
def test_batch_route_and_source(tmp_path, monkeypatch, steps, count):
    """Малые сводки с настоящими хешами плана, индекса, поколений и печатей."""
    root, dest = tmp_path/"zero", tmp_path/"batch"
    root.mkdir()
    dest.mkdir()
    zero = dict(prepare_history=3, stages={}, mass_storage={})
    if steps:
        zero["reclose_steps"] = steps
    if count == 5:
        zero["zero_steps"] = count
    plan = dict(versions=dict(tree_verified=True), toolchain={}, zero=zero, configuration={}, passport={})
    index = dict(process="completed", physical_validation="pending", seed_status="causal_seed",
                 stage="replay", first_failure="direct_number", replayed=True, summaries={})
    if count == 5:
        index.update(extra_mass_sha256={}, extra_failures={})
    summaries = index["summaries"]
    seed = dict(matsubara=dict(continuation=dict(status="causal_seed")))
    (root/"seed").mkdir()
    summaries["seed"] = _publish(root/"seed", seed)
    rows = {}
    names = [f"bdd_{scope}_{k}" for scope in ("fresh", "used") for k in ("n", "p", "U")]
    names += ["bdd_T", "bdd_D", "bdd_I", "bdd_FA", "bdd_used_h", "bdd_used_r"]
    for i, (name, prior, positions) in enumerate(batches._route(steps, count), 1):
        opts = batches._options(name, positions, 3, steps)
        zero["stages"][name] = dict(previous=prior, options=opts, storage={}, memory_bytes=1, disk_bytes=1)
        folder = root/name
        folder.mkdir()
        if name.startswith("free") or name == "replay":
            (folder/"mass").mkdir()
            mass = _publish(folder/"mass", dict(test=1))
            if name in ("free", "replay"):
                index["mass_sha256"] = mass
            else:
                index["extra_mass_sha256"][name] = mass
                index["extra_failures"][name] = "direct_number"
        if name not in ("fine", "free", "reclosed"):
            summaries[name] = _publish(folder, dict(name=name))
            continue
        files = {k: dict(sha256=f"{i*100+j:064x}") for j, k in enumerate(names)}
        mu = float(i)
        if name == "fine":
            raw = bytes(16)
            (folder/"bdd_fresh_U.bin").write_bytes(raw)
            files["bdd_fresh_U"] = dict(sha256=sha256(raw).hexdigest(), shape=[2], element="Float64")
        if name == "free":
            source = rows["reclosed" if steps else "fine"]
            mu = source["fresh_mu"]
            for key in ("n", "p", "U"):
                files["bdd_used_"+key] = deepcopy(source["mode_files"]["bdd_fresh_"+key])
        row = dict(causal=_controls(opts), previous_sha256=summaries[prior], mode_endian="little",
                   nodes=[dict(phase=(j+.5)/48-.5, weight=1./48) for j in range(48)],
                   rule=dict(length=50), used_mu=mu, fresh_mu=mu, mode_files=files,
                   versions=plan["versions"], toolchain={},
                   environment=dict(field_storage={}, required_memory_bytes=1, required_disk_bytes=1))
        if name == "reclosed":
            row["preparation"] = dict(initial_mu=rows["fine"]["fresh_mu"], initial_U=[0., 0.])
        row["causal_sha256"] = _publish(folder, {k: row[k] for k in width._SEAL if k in row}, "causal.toml")
        summaries[name] = _publish(folder, row)
        rows[name] = row
    stages = {name: dict(seconds=.25, previous_sha256=rows[name]["previous_sha256"],
                         summary_sha256=summaries[name],
                         sha256={k: v["sha256"] for k, v in rows[name]["mode_files"].items()})
              for name in ("fine", "free")}
    receipt = dict(axes=dict(nk=1), environment={}, process="completed", physical_validation="pending",
                   versions=plan["versions"], maxrss_bytes=1, gamma24=["a"*64], stages=stages,
                   index_sha256=_publish(root, index), plan_sha256=_publish(root, plan, "check.toml"))
    # Проверки сметы, карточки и самих матриц выполняют отдельные тесты.
    monkeypatch.setattr(batches, "_resources", lambda *_: None)
    monkeypatch.setattr(width, "_measure", lambda *args, **kw: None)
    monkeypatch.setattr(width, "_match_seed", lambda *_: None)
    for module in (batches, width):
        monkeypatch.setattr(module, "_header", lambda t, *args, **kw: area_nodes(t))

    def gamma(*args, **kw):
        assert kw["stage"] == "prepared" and kw["source_sha256"] == summaries["prepared"]
        return receipt

    monkeypatch.setattr(batches, "verify_width_ring", gamma)

    def read():
        _publish(dest, receipt)
        return batches.verify_causal_batches(root, dest)

    assert read()["free_steps_added"] == 0
    assert stages["fine"]["previous_sha256"] == summaries["prepared"]
    assert stages["free"]["previous_sha256"] == summaries["reclosed" if steps else "fine"]
    for name in ("fine", "free"):
        previous = stages[name]["previous_sha256"]
        stages[name]["previous_sha256"] = summaries["fine" if steps else "base"]
        with pytest.raises(ValueError, match="generation"):
            read()
        stages[name]["previous_sha256"] = previous
    old = zero["stages"]["free"]["previous"]
    zero["stages"]["free"]["previous"] = "fine" if steps else "prepared"
    with pytest.raises(ValueError, match="batch plan free"):
        batches._batch_route(plan)
    zero["stages"]["free"]["previous"] = old
    for key in ("n", "p", "U"):
        changed = deepcopy(rows["free"])
        changed["mode_files"]["bdd_used_"+key]["sha256"] = "f"*64
        with pytest.raises(ValueError, match="batch source "+key):
            batches._free_source(rows[old], changed)
    for key in ("used_mu", "fresh_mu", "nodes", "radial", "rule"):
        with pytest.raises(ValueError, match="batch source"):
            batches._free_source(rows[old], dict(rows["free"], **{key: 0.}))
    if steps:
        with pytest.raises(ValueError, match="batch source"):
            batches._free_source(rows["fine"], rows["free"])
        altered = deepcopy(rows["reclosed"])
        altered["nodes"][0]["phase"] += 1e-5
        with pytest.raises(ValueError, match="quadrature node"):
            width._lineage(root, "reclosed", index, altered)
        with pytest.raises(ValueError, match="generation"):
            width._lineage(root, "reclosed", index, dict(rows["reclosed"], previous_sha256=summaries["base"]))
        for key, wrong in (("initial_mu", -1.), ("initial_U", [0., 1.])):
            altered = deepcopy(rows["reclosed"])
            altered["preparation"][key] = wrong
            with pytest.raises(ValueError, match="width reclosure"):
                width._lineage(root, "reclosed", index, altered)
        _publish(root/"reclosed", {}, "causal.toml")
        with pytest.raises(ValueError, match="width seal"):
            read()
