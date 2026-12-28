"""Проверка передачи инжекций на настоящих файлах Julia."""
import os
from pathlib import Path
import subprocess
import tomllib

from qcl_negf_results.modular_phase_run import _digest, verify_modular_phases


def check_transfers(root):
    zero = verify_modular_phases(root/"zero.toml", root/"Z")
    parent = (root/"Z", _digest(root/"Z"/"summary.toml"))
    repeat = verify_modular_phases(root/"replay.toml", root/"R", restart=parent[0],
                                   digest=parent[1], replay=[(*parent, 2)])
    assert repeat["steps"][0] == zero["steps"][-1]
    for mode in ("fixed_width", "mean"):
        result = verify_modular_phases(root/(mode+".toml"), root/(mode+"_steps"))
        assert len(result["steps"]) == 2
        first, second = result["steps"]
        assert first["balances"] == zero["steps"][0]["balances"]
        assert first["power_split"] == zero["steps"][0]["power_split"]
        assert second["number"] != zero["steps"][1]["number"]
    verify_modular_phases(root/"field.toml", root/"F", restart=parent[0], digest=parent[1])
    for card, directory, counter in (("negative", "N", "common_la_calls"),
                                     ("blocked", "B", "blocked_la_calls"),
                                     ("shared", "shared_out", "reused_pairs")):
        verify_modular_phases(root/(card+".toml"), root/directory, restart=root/"F",
                              digest=_digest(root/"F"/"summary.toml"))
        raw = tomllib.loads((root/directory/"summary.toml").read_text())
        assert raw["method_usage"]["phase"][counter] > 0


def test_transfers(tmp_path):
    runner = Path(__file__).resolve().parents[2]/"runner"
    fixture = runner/"test"/"integration"/"equilibrium_modular_phase_card.jl"
    project = os.environ.get("QCL_NEGF_SOLVER_PROJECT", str(runner))
    dest = tmp_path/"measures"
    subprocess.run([os.environ.get("JULIA", "julia"), "--startup-file=no", "--check-bounds=yes",
                    "--threads=2", "--project="+project, str(fixture)], check=True,
                   env={**os.environ, "QCL_PHASE_TEST_OUTPUT": str(dest)})
    check_transfers(dest)


if __name__ == "__main__":
    check_transfers(Path(os.environ["QCL_PHASE_TEST_OUTPUT"]))
