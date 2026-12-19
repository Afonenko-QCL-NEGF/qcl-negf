"""Проверка настоящих матриц малой цепи, в том числе после согласованной подмены SHA."""
from copy import deepcopy
import numpy as np
import pytest
import test_equilibrium_bdd_export as sample
from test_equilibrium_bdd_assess import _cli
from test_equilibrium_bdd_layout import _case

from qcl_negf_results.equilibrium_bdd_measurement import _expand, verify_measurement

exported = sample.exported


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
