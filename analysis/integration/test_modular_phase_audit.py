"""От CLI Runner до независимого чтения цепочки при отрицательном падении."""
import os
from pathlib import Path
import subprocess

import pytest

from qcl_negf_results.modular_phase_audit import audit_modular_phases
from qcl_negf_results.modular_phase_run import _digest, verify_modular_phases
from qcl_negf_results.modular_phase_evolution import phase_start_report


def test_live_phase_card_and_repeats(tmp_path):
    runner = Path(__file__).resolve().parents[2]/"runner"
    fixture = Path(__file__).with_name("modular_phase_fixture.jl")
    project = os.environ.get("QCL_NEGF_SOLVER_PROJECT", str(runner))
    dest = tmp_path/"phase"
    subprocess.run([os.environ.get("JULIA", "julia"), "--startup-file=no", "--check-bounds=yes",
                    "--threads=2", "--project="+project, str(fixture), str(dest)], check=True)
    check_phase_series(dest)


def check_phase_series(dest):
    data = {}
    for key, parent in (("Z", None), ("R", "Z"), ("F", "Z"), ("H", "F"), ("T", "H"),
                        ("C0", "F"), ("C", "C0"), ("V", "C")):
        args = {} if not parent else dict(restart=dest/parent, digest=_digest(dest/parent/"summary.toml"))
        result = audit_modular_phases(dest/(key+".toml"), dest/key, **args, repeat=key in ("R", "T", "V"))
        assert result["diagnostic_only"] and result["verification"]["summary_sha256"] == _digest(dest/key/"summary.toml")
        assert len(result["free"]) == {"Z": 2, "F": 1, "H": 2, "C": 2}.get(key, 0)
        if key == "C0":
            assert result["kind"] == "exchange" and not result["free"]
        elif key in ("R", "T", "V"):
            assert result["kind"] == "repeat" and result["verification"]["steps"][0] == data[parent]["verification"]["steps"][-1]
        else:
            assert all(p["contour"]["rings"] for p in result["free"])
            assert all((p["equilibrium"] is None) == bool(result["shift"]) for p in result["free"])
        data[key] = result
    def source(name):
        return dest/name, data[name]["verification"]["summary_sha256"]

    field, swapped, h, c = map(source, ("F", "C0", "H", "C"))
    if (dest/"Xanderson").is_dir():
        methods = ["anderson", "metric", "constrained", "krylov", "filling"]
        if (dest/"Xdrift_krylov").is_dir():
            methods.append("drift_krylov")
        for method in methods:
            name = "X"+method
            report = verify_modular_phases(dest/(name+".toml"), dest/name, restart=field[0], digest=field[1])
            charge = report["charge"]
            assert charge["method"] == method and charge["drift_verified"]
            assert len(charge["Q"]) == 2 and len(charge["D"]) == 1
            assert charge["attempts"] == charge["rejected"]+charge["applied"] > 0
            assert charge["exhausted"] or charge["ready"] or charge["legacy_stop"]
            if method == "drift_krylov":
                assert 1 <= len(charge["trials"]) == charge["attempts"] <= 2
                assert charge["trials"][-1]["reason"] == charge["reason"]
            repeated = audit_modular_phases(dest/(name+"r.toml"), dest/(name+"r"), restart=dest/name,
                                            digest=report["summary_sha256"], repeat=True)["verification"]
            assert repeated["charge_origin"] == method and "charge" not in repeated
            assert repeated["steps"][0] == report["steps"][-1]
        summary = dest/"Xconstrained"/"summary.toml"
        original = summary.read_bytes()
        try:
            summary.write_bytes(original.replace(b'charge_method = "constrained"', b'charge_method = "metric"', 1))
            assert summary.read_bytes() != original
            with pytest.raises(ValueError):
                verify_modular_phases(dest/"Xconstrained.toml", dest/"Xconstrained",
                                      restart=field[0], digest=field[1])
        finally:
            summary.write_bytes(original)
    pair = phase_start_report(field, swapped, [h], [c])
    assert pair["diagnostic_only"] and len(pair["free"]) == 2
    assert pair["initial"]["potential_max"]["used"] == 0.
    assert pair["initial"]["lines"]["used_width"]["relative"] == 0.
    assert pair["initial"]["lines"]["used_n"]["relative"] > 0.
    assert abs(pair["initial"]["number"]) < 1.e-10
    for bad in (([c], [h]), ([h], [source("V")]), ([h], []), ([h, h], [c])):
        with pytest.raises(ValueError):
            phase_start_report(field, swapped, *bad)
    # Верные подписи двух разных способов подготовки не делают их парой.
    summary = dest/"C"/"summary.toml"
    original = summary.read_bytes()
    try:
        # Изменён только исполнявшийся режим. Запрос и число шагов прежние.
        raw = original.replace(b'number_transfer = "odds"', b'number_transfer = "original"', 1)
        assert raw != original
        summary.write_bytes(raw)
        with pytest.raises(ValueError, match="different phase preparation"):
            phase_start_report(field, swapped, [h], [(dest/"C", _digest(summary))])
    finally:
        summary.write_bytes(original)
    assert data["H"]["shift"] == data["C"]["shift"] == data["F"]["shift"] == -3
    assert data["H"]["mu"] == data["F"]["mu"] == data["Z"]["mu"]
    with pytest.raises(ValueError):
        audit_modular_phases(dest/"R.toml", dest/"R", restart=dest/"Z", digest="0"*64, repeat=True)
    repeated = audit_modular_phases(dest/"H.toml", dest/"H", restart=field[0],
                                    digest=field[1], reuse_pairs=True, blocked_pair=True)
    assert repeated["verification"]["pair_reuse"] == "bitwise"
    assert repeated["verification"]["steps"] == data["H"]["verification"]["steps"]
    for row, expected in zip(repeated["free"], data["H"]["free"], strict=True):
        assert row["refinement"]["trials"] == expected["refinement"]["trials"]
        assert row["changes"] == expected["changes"]
    fast = audit_modular_phases(dest/"Z.toml", dest/"Z", convolve_la=True)["verification"]
    assert fast["la_check"] == "convolution" and data["Z"]["verification"]["la_check"] == "direct"
    assert fast["summary_sha256"] == data["Z"]["verification"]["summary_sha256"]
    for raw, check in zip(data["Z"]["verification"]["steps"], fast["steps"], strict=True):
        assert raw["failures"] == check["failures"]
        for key in ("number", "current", "wn", "wp"):
            assert check[key] == pytest.approx(raw[key], rel=1e-10, abs=1e-12)
        for channel in raw["channels"]:
            assert check["channels"][channel] == pytest.approx(raw["channels"][channel], rel=1e-10, abs=1e-12)
    # После подготовки H.used уже не совпадает с F.used. Проверка исходных
    # файлов обязательна и для этого пути, даже при неизменной сводке F.
    for key in ("n", "p", "U"):
        path = dest/"F"/"step_1"/("used_"+key+".bin")
        raw = path.read_bytes()
        try:
            path.write_bytes(bytes([raw[0] ^ 1])+raw[1:])
            with pytest.raises(ValueError, match="SHA-256 used_"+key):
                audit_modular_phases(dest/"H.toml", dest/"H", restart=dest/"F",
                                     digest=_digest(dest/"F"/"summary.toml"))
        finally:
            path.write_bytes(raw)
    p = dest/"Z"/"step_1"/"used_p.bin"
    p.write_bytes(p.read_bytes()[1:])
    with pytest.raises(ValueError):
        audit_modular_phases(dest/"Z.toml", dest/"Z")
