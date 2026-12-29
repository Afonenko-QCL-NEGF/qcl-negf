"""Проверка настоящих матриц малой цепи, в том числе после согласованной подмены SHA."""
from copy import deepcopy
import numpy as np
import pytest
import test_equilibrium_bdd_export as sample
from test_equilibrium_bdd_assess import _cli
from test_equilibrium_bdd_layout import _case

from qcl_negf_results import equilibrium_bdd_measurement as measurement
from qcl_negf_results.equilibrium_bdd_measurement import _expand, verify_measurement

exported = sample.exported


@pytest.mark.parametrize("mode", ["dyson", "integrate", "step"])
def test_native_shared_boundary(exported, tmp_path, monkeypatch, mode):
    source, src, _, measure, _ = _case(exported, tmp_path)
    root = tmp_path/mode
    root.mkdir()
    files = sample._files(source, src)
    field = src["matsubara"]["continuation"]
    t = {k: src[k] for k in ("input_sha256", "identities", "configuration", "channels", "dimensions",
                            "bdd_layout", "passport", "bdd_applied", "mode_endian", "source_identity",
                            "execution_options")}
    t.update(schema="qcl-bdd-measurement/v1", physical_validation="pending", process="completed",
             restart_sha256=sample._sha((source/"summary.toml").read_bytes()),
             replay={"mode": mode, "state": "used", "drive_boundary": "shared_paired"},
             method_usage={"replay": dict(drive_boundary="shared_paired", state_source="used",
                                          radial_order=src["configuration"].get("bdd_radial_order", 0))},
             drive_boundary="shared_paired", versions={"tree_verified": True},
             mode_files={}, source_role="primary", diagnostic_source=False,
             shift=field["shift"], rule=field["rule"], mu=field["mu"])

    used = {k: files["bdd_used_"+k] for k in "rnphU"}
    for key, value in used.items():
        sample._save(root, t, "bdd_used_"+key, value)
    green, report = sample.field_chain(src, src["configuration"], measure, files, lower=files["bdd_lower"],
                                       used=used, fresh=used, references=mode == "step", shared=True)
    pad = field["rule"]["pad"]
    for key in "GLPY":
        sample._save(root, t, "bdd_"+key, green[key][:, pad:-pad].transpose(2, 3, 1, 0))
    sample._save(root, t, "bdd_S", used["r"]-.5j*(used["n"]+used["p"]))
    if mode != "dyson":
        t["charge"] = report["charge"]
    if mode == "step":
        actual = sample.field_fresh(src, src["configuration"], measure, files, **green)
        fresh = {k: actual[k].transpose(2, 3, 1, 0) for k in "rnph"}
        fresh["U"] = used["U"]+sample.m._poisson(src["passport"], used["U"], t["charge"]["profile"])[0]
        for key, value in fresh.items():
            sample._save(root, t, "bdd_fresh_"+key, value)
        _, report = sample.field_chain(src, src["configuration"], measure, files, lower=files["bdd_lower"],
                                       used=used, fresh=fresh, shared=True)
        t.update(changed="none", transfer={"amount": 0.}, currents=report["currents"], gauss=field["gauss"],
                 jump_error=actual["jump_error"], boundary=actual["boundary"])
    # У изолированных уровней окна дают те же матрицы. Проверяем передачу
    # параметра отдельно от проверки контактов на связанной цепи.
    calls = []

    def chain(*args, **kwargs):
        calls.append(kwargs["shared"])
        return sample.field_chain(*args, **kwargs)

    monkeypatch.setattr(measurement, "field_chain", chain)
    args = source/"input.toml", source, root
    summary = root/"summary.toml"
    summary.write_bytes(sample._toml(t))
    result = verify_measurement(*args)
    assert result["result"]["drive_boundary"] == "shared_paired" and calls == [True]
    with pytest.raises(ValueError, match="cell selector"):
        verify_measurement(*args, cell_restart=source)
    wrong = dict(t["method_usage"]["replay"], drive_boundary="window_paired")
    summary.write_bytes(sample._toml(dict(t, method_usage={"replay": wrong})))
    with pytest.raises(ValueError, match="boundary usage"):
        verify_measurement(*args)
    for bad in (dict(t, drive_boundary="window_paired"), dict(t, cache={}), dict(t, replacement={}),
                dict(t, replay=dict(t["replay"], cache_bytes=32)), dict(t, versions={"tree_verified": False})):
        summary.write_bytes(sample._toml(bad))
        with pytest.raises(ValueError, match="native shared boundary"):
            verify_measurement(*args)


def test_replay_poisson(exported, tmp_path, monkeypatch, capsys):
    source, src, _, _, _ = _case(exported, tmp_path)
    root = tmp_path/"poisson"
    root.mkdir()
    f = src["matsubara"]["continuation"]
    files = sample._files(source, src)
    t = {k: src[k] for k in ("input_sha256", "identities", "configuration", "channels", "dimensions",
                            "bdd_layout", "passport", "bdd_applied", "mode_endian", "source_identity",
                            "execution_options")}
    t.update(schema="qcl-bdd-measurement/v1", physical_validation="pending", process="completed",
             restart_sha256=sample._sha((source/"summary.toml").read_bytes()),
             replay=dict(mode="poisson", state="used"), mode_files={}, source_role="primary",
             diagnostic_source=False, shift=f["shift"], rule=f["rule"], mu=f["mu"],
             U=files["bdd_fresh_U"].tolist(), profile=f["charge"]["profile"], gauss=f["gauss"])
    for key in "rnphU":
        name = "bdd_used_"+key
        sample._save(root, t, name, files[name])
    summary = root/"summary.toml"
    summary.write_bytes(sample._toml(t))
    args = source/"input.toml", source, root
    result = _cli(monkeypatch, capsys, "verify-bdd-measurement", *args)
    assert result["checked_arrays"] == 5 and result["physical_validation"] == "pending"
    assert result["result"]["potential_error_E0"] <= 1e-10
    assert result["result"]["external_input_matched"] is False
    t["replay"]["profile"] = t["profile"]
    t["method_usage"] = dict(replay=dict(radial_order=0, state_source="used"))
    summary.write_bytes(sample._toml(t))
    assert verify_measurement(*args)["result"]["external_input_matched"] is True
    for field in (dict(radial_order=False), dict(state_source="prepared")):
        summary.write_bytes(sample._toml(dict(t, method_usage=dict(replay=t["method_usage"]["replay"] | field))))
        with pytest.raises(ValueError, match="state or radial measure"):
            verify_measurement(*args)
    bad = dict(t, replay=dict(t["replay"], profile=[x+.001 for x in t["profile"]]))
    summary.write_bytes(sample._toml(bad))
    with pytest.raises(ValueError, match="requested profile"):
        verify_measurement(*args)
    for key, value, reason in (("restart_sha256", "a"*64, "origin"), ("mu", t["mu"]+.1, "field"),
                               ("U", np.array(t["U"])+.1, "fresh U"), ("process", "failed", "origin")):
        summary.write_bytes(sample._toml(dict(t, **{key: value})))
        with pytest.raises(ValueError, match=reason):
            verify_measurement(*args)
    bad = deepcopy(t)
    sample._save(root, bad, "bdd_used_n", files["bdd_used_n"]+.1)
    summary.write_bytes(sample._toml(bad))
    with pytest.raises(ValueError, match="measurement used n"):
        verify_measurement(*args)
    summary.write_bytes(sample._toml(t))
    with pytest.raises(ValueError, match="SHA-256"):
        verify_measurement(*args)


def test_cannot_exchange_audit_arrays():
    x = {"rows": [{"U": {"array": "joint_rows_2_U"}}]}
    with pytest.raises(ValueError, match="joint_rows_1_U"):
        _expand(x, {"joint_rows_2_U": np.ones(2)}, "joint")


def test_external_operator_change():
    from qcl_negf_results.equilibrium_bdd_measurement import _external_input
    t = dict(replay=dict(mode="step", operator="alloy", replacement_sha256="b"*64),
             changed="alloy", replacement=dict(sha256="b"*64))
    assert _external_input(t) is True
    for fields in (dict(changed="interfaces"), dict(replacement=dict(sha256="a"*64))):
        with pytest.raises(ValueError, match="requested replacement"):
            _external_input(t | fields)
