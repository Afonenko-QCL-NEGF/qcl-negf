"""Полная диагностическая мера на малой задаче, отдельно от полевой пары."""
import hashlib
import json
import os
import subprocess
import tomllib
from pathlib import Path

import pytest

from qcl_negf_results.equilibrium_bdd_causal import verify_causal_step
from qcl_negf_results.equilibrium_bdd_causal_zero import verify_causal_zero


def check_transport(project, card, seed, parent, prior, expected, out, reference):
    """Повтор одного шага из пакета. Исходная проверенная ветвь остаётся целой."""
    from qcl_negf_results.equilibrium_bdd_causal_mass import verify_mass_step
    from qcl_negf_results.equilibrium_bdd_transport import pack_causal_transport

    def digest(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def read(path):
        return tomllib.loads((path / "summary.toml").read_text(encoding="utf-8"))

    packet, dest = out / "transport", out / "transported"
    signature = pack_causal_transport(card, seed, parent, packet, restart=prior)
    assert signature == digest(packet / "transport.toml")
    assert digest(packet / "summary.toml") == digest(parent / "summary.toml")
    script = Path(__file__).with_name("bdd_transport.jl")
    subprocess.run(["julia", "--startup-file=no", "--check-bounds=yes", "--threads=2", "-O1",
                    f"--project={project}", script, card, seed, packet, signature, dest],
                   env=dict(os.environ, OPENBLAS_NUM_THREADS="1"), check=True)
    full, replay = read(expected), read(dest)
    for key in ("causal_sha256", "previous_sha256", "restart_sha256", "mode_files", "radial", "nodes",
                "transfer", "currents", "metrics", "used_mu", "fresh_mu", "versions", "toolchain"):
        assert full[key] == replay[key], key
    mass = digest(expected / "mass/summary.toml")
    assert digest(dest / "mass/summary.toml") == mass
    checked = verify_causal_step(card, seed, dest, restart=parent)
    assert checked["result"] == reference["result"] and checked["transfer"] == reference["transfer"]
    status = verify_mass_step(dest, full, step_sha256=checked["summary_sha256"], mass_sha256=mass)
    assert status["matrices_per_run"] == 7 and status["reason"] == "ok"
    return dict(transport_sha256=signature, previous_sha256=replay["previous_sha256"],
                original_sha256=digest(expected / "summary.toml"), replay_sha256=checked["summary_sha256"],
                mass=status, arrays=checked["checked_arrays"], metrics=checked["result"]["metrics"],
                physical_validation=checked["physical_validation"], diagnostic_only=checked["diagnostic_only"])


@pytest.mark.parametrize("interface,depth,radial", [
    ("local_product", 0, None), ("local_product", 3, None), ("amplitude", 0, None),
    pytest.param("local_product", 3, 2, id="gl2"),
])
def test_causal_zero(tmp_path, interface, depth, radial):
    script = Path(__file__).with_name("bdd_zero.jl")
    project = os.environ.get("QCL_NEGF_SOLVER_PROJECT", script.parents[2] / "runner")
    subprocess.run(["julia", "--startup-file=no", "--check-bounds=yes", "--threads=2", "-O1",
                    f"--project={project}", script, tmp_path, interface, str(depth),
                    *([] if radial is None else [str(radial)])],
                   env=dict(os.environ, OPENBLAS_NUM_THREADS="1"), check=True)
    root = tmp_path / "zero"
    card, seed = tmp_path / "field.toml", root / "seed"
    report = verify_causal_zero(card, root)
    assert report["replayed"] and report["free_steps"] == 1 and report["failure_agrees"]
    assert report["seed_status"] == "causal_seed"
    assert report["diagnostic_only"] and report["mass"]["matrices_per_run"] == 7
    prepared = report["stages"]["prepared"]
    if radial is not None:
        assert "radial" not in report["stages"]["centre"]
        rule = prepared["radial"]
        assert rule["order"] == radial
        assert rule == report["stages"]["free"]["radial"] == report["stages"]["replay"]["radial"]
    assert prepared["controls"]["prepare_history"] == depth
    assert len(prepared["preparation"]["log"]) == 6
    direct = report["stages"]["free"]["result"]
    (tmp_path / "verified.json").write_text(json.dumps(report, allow_nan=False))
    full = verify_causal_step(card, seed, tmp_path / "dense", restart=root / "fine")
    assert full["result"] == direct
    if radial is not None:
        check_transport(project, card, seed, root / "fine", root / "prepared", root / "free",
                        tmp_path, report["stages"]["free"])
    check_blocks = depth == 0 or radial is not None
    if interface == "local_product" and check_blocks:
        from qcl_negf_results.equilibrium_bdd_batches import verify_causal_batches

        batches = verify_causal_batches(root, tmp_path / "batches")
        assert batches["index_sha256"] == report["summary_sha256"] and batches["free_steps_added"] == 0
        assert batches["axes"]["batch"] == 10 and len(batches["gamma24"]) == 4
    if check_blocks:
        from qcl_negf_results.equilibrium_bdd_batches import verify_causal_batches

        with pytest.raises((OSError, ValueError)):
            verify_causal_batches(root, tmp_path / "partial")
        checked = verify_causal_batches(root, tmp_path / "strips")
        assert checked["index_sha256"] == report["summary_sha256"] and checked["free_steps_added"] == 0
        assert checked["strips"]["tile"] == 127
        if interface == "local_product":
            assert checked["axes"]["position_bytes"] == 16*7**2*1552*4
            assert checked["axes"]["scratch_bytes"] == 40*7**2*1552*4*10
            for stage in ("fine", "free"):
                assert checked["stages"][stage]["sha256"] == batches["stages"][stage]["sha256"]
