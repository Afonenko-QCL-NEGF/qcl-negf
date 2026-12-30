"""Паспорт, масштаб напряжения и разделение проверок на пяти опорах V843."""
import hashlib
from pathlib import Path
import os
import subprocess
import tomllib

import pytest

from qcl_negf_results.modular_phase_run import _series_card, _series_entry, _series_settings


ROOT = Path(__file__).resolve().parents[2]


def _digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _load(p):
    return tomllib.loads(p.read_text())


@pytest.fixture(scope="module")
def prepared(tmp_path_factory):
    dest = tmp_path_factory.mktemp("example")/"inputs"
    source = ROOT/"examples/v843-spectrum/phases-140K.toml"
    run = [os.environ.get("JULIA", "julia"), "--startup-file=no", "--history-file=no",
           str(ROOT/"runner/examples/13_v843_phase_inputs.jl"), str(source), str(dest)]
    subprocess.run(run, check=True)
    again = subprocess.run(run, capture_output=True)
    assert again.returncode and b"expected a new directory" in again.stderr
    return dest, source


@pytest.mark.parametrize("model,n,a,depth", [("S3", 192, 12, 16), ("M6", 256, 9, 20)])
def test_v843_phase_profiles(prepared, model, n, a, depth):
    dest, source = prepared
    spec = _load(ROOT/"research/program/modular27.toml")
    profile = _load(source)
    assert spec["first"] == profile["points"] == [0, -1, 1, 27, 35]
    assert profile["unit_mV"] == spec["voltage_unit_mV"] == spec["lo_meV"]/64
    directory = dest/model/"examples/v843-spectrum"
    index, base = (_load(directory/name) for name in ("index.toml", "expanded.toml"))
    assert index["model"] == model and index["profile_sha256"] == _digest(source)
    assert index["series_version"] == 1
    assert index["preview"] is False
    assert index["base_sha256"] == _digest(directory/"expanded.toml")
    old = _load(source.parent/profile["base"])
    assert base == dict(old, energy_lo_max=36, lo_steps=n)
    assert base["energy_lo_min"] == -8
    for name in ("zero-140K.yaml", "devices.yaml", "dupont-v843.yaml",
                 "../../runner/examples/config/reference-2019-70k.yaml"):
        assert _digest(directory/name) == _digest(source.parent/name)
    manifest = index["cards"]
    assert len(manifest) == 34
    assert {v["index"] for v in manifest.values()} == set(spec["first"])
    assert manifest["p01-H"]["sha256"] != manifest["p01-C"]["sha256"]
    summaries = {}
    stamp = {k: index[k] for k in ("profile_sha256", "settings", "preview")}
    faces = [0., 4.4, 10.65, 11.74, 18.39, 20.67, 29.15, 30.06, 36.16]
    passport = dict(lattice_K=140., lo_K=140., lo_meV=36.7, lo_steps=n, device="dupont-v843",
                    spin=2., sheet_cm2=3.25e10, donor_center_nm=2.2, voltage_per_period_V=0.,
                    cells=base["cells"], required_faces_nm=faces, interfaces_nm=faces[:-1],
                    faces_nm=[0., 4.4, 7.525, 10.65, 11.74, 18.39, 20.67, 24.91, 29.15, 30.06, 33.11, 36.16])
    for key, entry in manifest.items():
        path = directory/(key+".toml")
        assert entry["sha256"] == _digest(path)
        v = _load(path)
        assert v["series_stage"] == key
        assert v["model"] == model and v["schema"] == "qcl-modular-phase-input/v1" and v["check_pairs"]
        assert v["shift"] == entry["shift"] == entry["index"]*(n//64)
        assert entry["mV"] == pytest.approx(v["shift"]*spec["lo_meV"]/n)
        r = v["phase_rule"]
        # Обход всех этапов генератора без решения уравнений.
        summary = dict(request=v, input_sha256=entry["sha256"], configuration=base, checks=[{}]*v["free"],
                       base_sha256=index["base_sha256"], series=stamp, model=dict(id=model), passport=passport,
                       shift=v["shift"]*v["offgrid"], axes=dict(energy_scale_eV=1.),
                       voltage=v["shift"]*spec["lo_meV"]/n*1.e-3)
        summaries[key] = summary
        if entry["parent"]:
            summary["restart_mode"] = entry["from"]
        if "exchange" in r:
            summary["exchange"] = dict(fraction=r["exchange"])
        if entry["repeat"]:
            summary["replay"] = []
        assert _series_entry(manifest, key, summary, marked=True) == (entry["parent"], entry["repeat"])
        _series_settings(index, summary)
        assert r["gamma_degree"] == 7 and r["transfer"] == "resolved" and r["phase_la"] == "aligned"
        assert r["nodes"] == [(j+.5)/a-.5 for j in range(a)] and r["weights"] == [1./a]*a
        assert n*v["offgrid"]*len(r["nodes"]) == 6912
        assert r["flux_steps"] == (16 if v["shift"] > 0 and v["prepare"] == "transfer" else 0)
        if entry["repeat"]:
            assert v["free"] == 1 and v["steps"] == 0 and entry["from"] == "used"
            assert manifest[entry["parent"]]["shift"] == entry["shift"]
        if key == "Z":
            assert not entry["parent"] and v["prepare"] == "thermal" and v["free"] == 5
        elif key.endswith("-F"):
            assert entry["parent"] == "Z" and entry["from"] == "fresh" and v["free"] == 1
        elif key.endswith("-D2"):
            assert entry["parent"] == key[:-2]+"F" and entry["from"] == "fresh"
            assert v["steps"] == 0 and v["free"] == 2
        elif key.endswith("-C0"):
            assert entry["from"] == "used" and r["exchange"] == .01 and entry["parent"] == key[:-2]+"F"
        elif not entry["repeat"]:
            assert v["history"] == depth and v["prepare"] == "transfer"
            assert v["free"] == spec["direct_free_steps"] == 8
            assert v["steps"]+v["free"]+2 <= spec["field_step_limit"]
            assert entry["parent"] == key[:-1]+("C0" if key.endswith("C") else "F")
            assert entry["from"] == "used"
    signature = _digest(directory/"index.toml")
    for key, entry in manifest.items():
        parent = summaries.get(entry["parent"])
        if entry["repeat"]:
            summaries[key].update(previous_sha256="b"*64,
                                  replay=[dict(summary_sha256="b"*64, step=len(parent["checks"]))])
        assert _series_card(directory/(key+".toml"), summaries[key], parent) == signature
