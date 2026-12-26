"""Длительная проверка свободного участка через команду Runner и чтение Analysis."""
import hashlib
import os
import shutil
import struct
import subprocess
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from qcl_negf_results.equilibrium import _card, _measure, _read_modes
from qcl_negf_results.equilibrium_bdd_assess import assess_bdd
from qcl_negf_results.equilibrium_bdd_causal import _arrays, _header, _previous, verify_causal_step
from qcl_negf_results.equilibrium_bdd_field import field_options
from qcl_negf_results.equilibrium_bdd_layout import verify_bdd_plan, verify_layout
from qcl_negf_results.equilibrium_bdd_measurement import verify_measurement
from qcl_negf_results.equilibrium_bdd_start import verify_start


@pytest.mark.parametrize("rule", ["fixed", "adaptive", "midpoint", "radial"])
def test_real_bdd_restart(tmp_path, rule):
    script = Path(__file__).with_name("bdd_pair.jl")
    project = os.environ.get("QCL_NEGF_SOLVER_PROJECT", script.parents[2] / "runner")
    subprocess.run(
        ["julia", "--startup-file=no", "--check-bounds=yes", "--threads=2", "-O1",
         f"--project={project}", script, tmp_path, rule],
        env=dict(os.environ, OPENBLAS_NUM_THREADS="1"), check=True,
    )
    _check_readings(tmp_path, rule)
    if rule == "radial":
        _check_causal(tmp_path, tmp_path / "result" / "primary")
        _check_smooth(tmp_path, tmp_path / "result" / "primary")
        _check_area(tmp_path, tmp_path / "result" / "primary")


def _check_causal(root, source):
    card = root / "field.toml"
    initial, free = root / "m2", root / "m2-free"
    plans = [verify_causal_step(card, source, root / f"m{m}.toml") for m in (1, 2, 4)]
    for key in ("required_memory_bytes", "required_disk_bytes"):
        sizes = [plan["storage"][key] for plan in plans]
        assert 0 < sizes[0] < sizes[1] < sizes[2]
    raw = (source / "summary.toml").read_bytes()
    src, digest = tomllib.loads(raw.decode()), hashlib.sha256(raw).hexdigest()
    check = tomllib.loads((root / "m2.toml").read_text())
    for key in ("faces_nm", "interfaces_nm"):
        values = check["passport"][key]
        saved = values[1]
        values[1] += 1.e-5
        with pytest.raises(ValueError, match="passport"):
            _header(check, src, digest, plan=True)
        values[1] = saved
    env = check["environment"]
    env["additional_safe_bytes"] = env["required_memory_bytes"]
    env["available_memory_bytes"] = env["required_memory_bytes"]+env["safety_margin_bytes"]
    env["available_disk_bytes"] = env["required_disk_bytes"]
    _header(check, src, digest, plan=True)
    env["available_memory_bytes"] -= 1
    env["additional_safe_bytes"] -= 1
    with pytest.raises(ValueError, match="memory"):
        _header(check, src, digest, plan=True)
    env["additional_safe_bytes"] += 1
    env["available_memory_bytes"] += 1
    env["available_disk_bytes"] -= 1
    with pytest.raises(ValueError, match="disk"):
        _header(check, src, digest, plan=True)
    first = verify_causal_step(card, source, initial)
    second = verify_causal_step(card, source, free, restart=initial)
    assert check["schema"] == "qcl-bdd-causal/v2" and all("energy_groups" not in p for p in plans)
    groups = first["energy_groups"]
    period = 2*src["bdd_layout"]["axes"]["contour"]["stride"]
    assert groups == second["energy_groups"] and groups["stride"] == 0
    assert groups["period"] == groups["groups"] == period and groups["labels"] == list(range(1, period+1))
    for key in ("missing", "labels", "active"):
        changed = tomllib.loads((initial / "summary.toml").read_text())
        if key == "missing":
            changed.pop("energy_groups")
        elif key == "active":
            changed["energy_groups"]["active"][1] = False
        else:
            changed["energy_groups"]["labels"][-1] = 1
        with pytest.raises(ValueError, match="energy groups"):
            _header(changed, src, digest, plan=False)
    assert first["storage"] == plans[1]["storage"] == second["storage"]
    assert first["used_mu_E0"] == second["used_mu_E0"]
    for row in (first, second):
        assert row["physical_validation"] == "pending" and row["diagnostic_only"]
        assert row["checked_arrays"] == 12
        assert max(row["result"]["measure_errors"].values()) <= 1e-10
        assert max(row["result"]["injection"]["matrix_error"].values()) <= 1e-10
    assert abs(first["result"]["metrics"]["I"]-1.) <= 1e-10
    with pytest.raises(ValueError, match="previous step"):
        verify_causal_step(card, source, free)
    with TemporaryDirectory() as tmp:
        clone = Path(tmp) / "copy"
        shutil.copytree(initial, clone)
        for key in ("n", "p", "U"):
            path = clone / f"bdd_fresh_{key}.bin"
            data = path.read_bytes()
            path.write_bytes(bytes((data[0] ^ 1,))+data[1:])
            with pytest.raises(ValueError, match="SHA-256"):
                verify_causal_step(card, source, free, restart=clone)
            path.write_bytes(data)


def _check_smooth(root, source):
    card = root / "field.toml"
    initial, free = root / "h2", root / "h2-free"
    raw = (source / "summary.toml").read_bytes()
    src, digest = tomllib.loads(raw.decode()), hashlib.sha256(raw).hexdigest()
    for m in (1, 2, 4):
        t = tomllib.loads((root / f"h{m}.toml").read_text())
        assert t["causal"]["interpolation"] == "hermite5"
        storage = _header(t, src, digest, plan=True)
        for key in ("seed_kernels", "smooth_buffers"):
            t["environment"]["field_storage"][key] += 1
            with pytest.raises(ValueError, match="storage"):
                _header(t, src, digest, plan=True)
            t["environment"]["field_storage"][key] -= 1
        if m == 2:
            plan = storage
    first = verify_causal_step(card, source, initial)
    second = verify_causal_step(card, source, free, restart=initial)
    assert first["storage"] == plan == second["storage"]
    assert first["used_mu_E0"] == second["used_mu_E0"]
    assert "currents" in first["result"] and "currents" in second["result"]
    assert "hermite_factors_by_ring" not in first["result"]
    counts = second["result"]["hermite_factors_by_ring"]
    assert len(counts) == src["configuration"]["rings"]
    assert all(sum(c.values()) == second["rule"]["length"] for c in counts)
    for prefix, other in (("m", "h"), ("h", "m")):
        current = root / f"{prefix}2-free"
        with pytest.raises(ValueError, match="previous SHA-256"):
            verify_causal_step(card, source, current, restart=root / f"{other}2")
        row = tomllib.loads((current / "summary.toml").read_text())
        row["causal"]["interpolation"] = "linear" if prefix == "h" else "hermite5"
        with pytest.raises(ValueError, match="changed interpolation"):
            _previous(root / f"{prefix}2", row, src, digest)
        with pytest.raises(ValueError, match="causal seal"):
            _arrays(current, row)


def _check_area(root, source):
    card = root / "field.toml"
    raw = (source / "summary.toml").read_bytes()
    src, digest = tomllib.loads(raw.decode()), hashlib.sha256(raw).hexdigest()
    centered = verify_causal_step(card, source, root / "c2")
    assert centered["controls"]["limiter"] == "continuous"
    for name, old in (("a2", "h2"), ("a2-free", "a2"), ("u2", "c2"), ("u2-free", "u2"),
                      ("u2-mix", "u2"), ("u2-resume", "u2-mix"),
                      ("u2-double", "u2"), ("u2-next", "u2-double"),
                      ("u2-plain", "u2"), ("u2-history", "u2"), ("u2-direct", "u2-history")):
        current, previous = root / name, root / old
        t = tomllib.loads((root / (name+".toml")).read_text())
        plan = _header(t, src, digest, plan=True)
        for key in ("lattice_buffers", "root_buffers", "area_positions", "retained_inputs"):
            t["environment"]["field_storage"][key] += 1
            with pytest.raises(ValueError, match="storage"):
                _header(t, src, digest, plan=True)
            t["environment"]["field_storage"][key] -= 1
        check = verify_causal_step(card, source, current, restart=previous)
        assert check["energy_groups"] == centered["energy_groups"]
        prepared = name in ("u2-plain", "u2-history")
        assert check["storage"] == plan and check["checked_arrays"] == 12+prepared
        assert ("preparation" in check) == prepared
        if prepared:
            log = check["preparation"]["log"]
            assert len(log) == check["controls"]["prepare_steps"] == 3
            assert check["controls"]["prepare_history"] == (0 if name == "u2-plain" else 3)
            assert [len(row["c"]) for row in log] == ([1, 1, 1] if name == "u2-plain" else [1, 2, 3])
            assert "intermediate_width_updates" in check["result"]["unverified"]
            record = tomllib.loads((current / "summary.toml").read_text())
            record["preparation"]["log"][0]["residual"] += .001
            with pytest.raises(ValueError, match="causal seal"):
                _arrays(current, record)
        assert check["controls"]["area_order"] == (4 if name in ("u2-double", "u2-next") else 2)
        assert check["controls"].get("area_refine", False) == (name == "u2-double")
        assert "currents" in check["result"] and plan["field_storage"]["flow_buffers"] > 0
        record = tomllib.loads((current / "summary.toml").read_text())
        record["currents"]["direct"][0] += 1.
        with pytest.raises(ValueError, match="causal seal"):
            _arrays(current, record)
        del record["currents"]
        with pytest.raises(ValueError, match="flow presence"):
            _header(record, src, digest, plan=False)
        assert check["controls"].get("width_mix", 1.) == (.5 if name == "u2-mix" else 1.)
        assert check["controls"].get("thermal_scattering", "direct") == ("real" if name == "u2-mix" else "direct")
        if name == "u2-mix":
            assert plan["field_storage"]["real_buffers"] > 0
            t["causal"]["mode"] = "free"
            with pytest.raises(ValueError, match="thermal scattering"):
                _header(t, src, digest, plan=True)
        if name.startswith("u"):
            assert check["controls"]["limiter"] == "continuous"
            assert check["controls"]["area_rule"] == "midpoint" and check["controls"]["area_stencil"] == 7
        else:
            assert "area_rule" not in check["controls"] and "area_stencil" not in check["controls"]
        assert len(check["result"]["limited_by_ring"]) == src["configuration"]["rings"]
        assert check["physical_validation"] == "pending"
        row = tomllib.loads((current / "summary.toml").read_text())
        row["nodes"][0]["phase"] += 1e-8
        with pytest.raises(ValueError, match="quadrature node"):
            _header(row, src, digest, plan=False)
        with pytest.raises(ValueError, match="causal seal"):
            _arrays(current, row)
    t = tomllib.loads((root / "u2-free" / "summary.toml").read_text())
    t["causal"].pop("limiter")
    with pytest.raises(ValueError, match="changed limiter"):
        _previous(root / "u2", t, src, digest)
    t["causal"]["limiter"] = "continuous"
    t["causal"]["area_stencil"] = 5
    with pytest.raises(ValueError, match="changed quadrature options"):
        _previous(root / "u2", t, src, digest)
    with pytest.raises(ValueError, match="causal seal"):
        _arrays(root / "u2-free", t)
    t = tomllib.loads((root / "a2" / "summary.toml").read_text())
    t["causal"]["mode"] = "free"
    with pytest.raises(ValueError, match="changed quadrature"):
        _previous(root / "h2", t, src, digest)


def _check_readings(tmp_path, rule):
    card, root = tmp_path / "field.toml", tmp_path / "result"
    plan = verify_bdd_plan(card, root / "check.toml")
    pair = tomllib.loads((root / "pair.toml").read_text())
    assert pair["versions"]["tree_verified"]
    assert pair["comparison"]["verdict"] == "matched"
    assert pair["comparison"]["free_steps_compared"] == 8
    report = assess_bdd(card, root / "primary", restart=root / "replay",
                        free=root / "primary_free", restart_free=root / "replay_free")
    free = report["free_pair"]
    assert free["status"] == "compared" and len(free["rows"]) == 8
    assert free["files_per_step"] == 14 and free["matrix_limit"] == 1e-10
    assert all(max(row["different_bytes"].values(), default=0.) <= free["matrix_limit"]
               for row in free["rows"])
    assert report["comparison"]["comparable"]
    field_storage = plan["storage"]["field_storage"]
    enabled = rule in ("fixed", "midpoint", "radial")
    assert ("start_work" in field_storage) == ("start_disk" in field_storage) == enabled
    if enabled:
        first, replay = (r["field_input"] for r in report["readings"])
        assert first["rule"] == replay["rule"] == "first-map-v2"
        assert first["source"] in ("anchor", "fresh")
        assert replay["source"] == "prepared"
        assert first["index_sha256"] == first["origin_sha256"] == replay["origin_sha256"]
        assert first["index_sha256"] != replay["index_sha256"]
        assert "second_start" in report["physical_decision"]["missing"]
        if rule in ("midpoint", "radial"):
            _check_initial_density(root / "primary")
            for role in ("primary", "replay"):
                _check_geometry(card, root / role)
    else:
        assert all("field_input" not in row for row in report["readings"])
    assert report["physical_validation"] == "pending"
    assert report["physical_decision"]["verdict"] == "rejected"
    assert "direct_number" in report["physical_decision"]["confirmed"]
    check = verify_measurement(card, root / "primary", tmp_path / "measurement")
    assert check["physical_validation"] == "pending"
    if rule == "radial":
        assert pair["primary"]["radial_order"] == pair["replay"]["radial_order"] == 2
        for role in ("primary", "replay"):
            result = tomllib.loads((root / role / "summary.toml").read_text())
            field = result["matsubara"]["continuation"]
            assert field["radial_order"] == 2
            assert not {"vertex", "mass", "vertex_window"} & field.keys()
            assert "current_power" in field["screen"]["missing"]
            field["radial_order"] = 1
            with pytest.raises(ValueError, match="BDD applied radial order"):
                field_options(result, result["configuration"])
            field["radial_order"] = 2
            field["mass"] = {}
            with pytest.raises(ValueError, match="BDD nodal measurements"):
                field_options(result, result["configuration"])
        assert check["result"]["charge_error"] <= 1e-10
        assert check["result"]["current_error_A_cm2"] <= 1e-6
    elif rule == "fixed":
        assert check["result"]["k_prime_grid"]["inner_nodes"] == 7
        assert check["result"]["status"] == "conditional"
    else:
        comparison = check["result"]["resonances"]["comparison"]
        assert comparison["injections"]["cells"] == 10
        assert len(comparison["changes"]) == 2
        for change in comparison["changes"]:
            assert change["source_error"] <= 1e-10
            assert "measurement_change" in change and "solution_change" in change


def _check_geometry(card, root):
    """Коэффициенты H и грани восстанавливаются независимо для каждой роли."""
    _, given, _ = _card(card)
    t = tomllib.loads((root / "summary.toml").read_text())
    measure = _measure(t["configuration"], t["passport"])
    size = len(t["bdd_applied"]["moment"])
    files = {"matsubara_moment": _read_modes(root, t, "matsubara_moment", (size,), real=True)}
    verify_layout(t, given, measure, files)
    for key in ("base", "slope", "faces", "nodes", "weights"):
        values = t["bdd_applied"]["radial"][key]
        original = values[1]
        values[1] += 1.e-5
        with pytest.raises(ValueError, match="bdd_applied.radial." + key):
            verify_layout(t, given, measure, files)
        values[1] = original


def _check_initial_density(root):
    """Даже при согласованных SHA вход должен воспроизводить обе плотности."""
    t = tomllib.loads((root / "summary.toml").read_text())
    cfg = t["configuration"]
    f = t["matsubara"]["continuation"]
    measure = _measure(cfg, t["passport"])
    z, r, k = len(measure[1]), cfg["rank"], cfg["rings"]
    shape = r, r, f["rule"]["length"], k
    dims = {"bdd_frame": (z, r), "bdd_links": (z - 1,), "bdd_diagonal": (z, k),
            "bdd_lower": shape, "contour_1_used": shape}
    files = {key: _read_modes(root, t, key, size, real=len(size) < 4) for key, size in dims.items()}
    start = verify_start(root, t, cfg, measure, files)
    checks = {"occupied": "BDD initial densities", "U": "BDD zero to field potential"}
    if start["source"] == "anchor":
        checks["n"] = "BDD anchor source n"
    for key, reason in checks.items():
        t = tomllib.loads((root / "summary.toml").read_text())
        f = t["matsubara"]["continuation"]
        with TemporaryDirectory() as tmp:
            target = Path(tmp)
            for file in root.glob("bdd_start*"):
                shutil.copyfile(file, target / file.name)
            blob = target / f"bdd_start_{key}.bin"
            data = bytearray(blob.read_bytes())
            expected = hashlib.sha256(data).hexdigest()
            scalar = struct.Struct("<d" if t["mode_endian"] == "little" else ">d")
            scalar.pack_into(data, 0, scalar.unpack_from(data)[0] + 1.)
            blob.write_bytes(data)
            index = target / "bdd_start.toml"
            index.write_text(index.read_text().replace(expected, hashlib.sha256(data).hexdigest()))
            f["start_sha256"] = f["start_origin_sha256"] = hashlib.sha256(index.read_bytes()).hexdigest()
            f["zero_transfer"] = tomllib.loads(index.read_text())["zero_transfer"]
            with pytest.raises(ValueError, match=reason):
                verify_start(target, t, cfg, measure, files)
