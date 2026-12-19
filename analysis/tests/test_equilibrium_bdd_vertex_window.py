"""Доступный по сохранённым данным контроль полного тока на свободном участке."""
import math
import shutil
import tomllib

import pytest
from test_equilibrium_bdd_export import _files, _read, _resume, _sha, _toml, _verify, exported, trial
from test_equilibrium_bdd_history import _tail

from qcl_negf_results.equilibrium import _measure
from qcl_negf_results.equilibrium_bdd_history import field_history
from qcl_negf_results.equilibrium_bdd_vertex_window import verify_window, window_rule
from qcl_negf_results.equilibrium_bdd_zero import _bridge


def _window():
    f, cfg, scale = _tail()
    for r in f["history"]:
        r.update(flux=1., collision_used=0., seam_L1=0.)
    f.update(flux_rule="complex-energy-v1", window_rule="vertex-window-v1", currents={},
             vertex=dict(current=[10.]*4, bdd=[10.]*4, spread=0., correction=[0.]*4,
                         first_end=[0.]*3, second_end=[0.]*3),
             vertex_power=dict(flux=[1., 1., 1., .98], bdd=[1., 1., 1., .98], work_total=.02,
                               hartree_total=0., continuity_L1=0., correction=[0.]*4),
             vertex_window=dict(count=8, direct_count=1, guard_J=1e-6, guard_E=1e-9, passed=True,
                                status="bounded", reason="enclosed", L1_J=1e-6, L1_E=1e-9,
                                work=2e-9, hartree=0., J_change=1e-6, flux_change=1e-9,
                                worst_J=1e-6, worst_E=2e-9))
    assert field_history(f, cfg, scale)["numerical_free_count"] == 8
    return f


def _read_window(f):
    return verify_window(f, 8, .2, [0.]*3)


def _direct(f, energy=0.):
    v = f["vertex_window"]
    v.update(status="direct", reason="wide", direct_count=8, L1_J=0., L1_E=energy,
             worst_J=0., worst_E=energy, J_change=0., flux_change=0., work=0.,
             passed=energy+1e-9 <= 5e-5)
    return v


def test_window_verdict_and_missing_intermediate_matrices():
    f = _window()
    assert _read_window(f)["passed"] and not _read_window(f)["independent_replay"]
    v = _direct(f)
    for reason in ("wide", "frame", "pole", "bdd"):
        v.update(reason=reason)
        assert _read_window(f)["passed"]
    _direct(f, .0001)
    assert not _read_window(f)["passed"]
    _direct(f, 5e-5-5e-10)
    with pytest.raises(ValueError, match="verdict"):
        _read_window(f)
    v.update(status="unknown", reason="guard")
    assert not _read_window(f)["passed"]
    for reason, count in (("mismatch", 3), ("incomplete", 1), ("nonfinite", 8)):
        f["vertex_window"] = dict(guard_J=1e-6, guard_E=1e-9, count=8, direct_count=count,
                                  reason=reason, status="unknown", passed=False)
        assert not _read_window(f)["passed"]
        f["vertex_window"]["work"] = 0.
        with pytest.raises(ValueError):
            _read_window(f)


@pytest.mark.parametrize("key,bad", [
    ("status", "direct"), ("reason", "pole"), ("count", 7), ("count", 8.), ("passed", 1),
    ("direct_count", True), ("direct_count", 8), ("guard_J", 1e-8), ("guard_E", 0.),
    ("worst_J", .001), ("worst_E", 2.e-8), ("L1_E", -1e-10), ("J_change", 0.),
    ("flux_change", 0.), ("work", 1e-9), ("hartree", 1e-6), ("work", math.nan), ("extra", True)])
def test_bad_bounded_value(key, bad):
    f = _window()
    f["vertex_window"][key] = bad
    with pytest.raises(ValueError, match="window"):
        _read_window(f)


@pytest.mark.parametrize("kind", ["current", "flux", "energy_continuity", "collision_used",
                                  "r_sigma", "last_J", "last_E", "power", "work", "flux_change", "J_change"])
def test_direct_misses_an_end(kind):
    f = _window()
    v = _direct(f)
    if kind == "last_J":
        f["vertex"]["current"][1] += .005
    elif kind == "last_E":
        f["vertex_power"]["continuity_L1"] = 5e-7
    elif kind == "power":
        f["vertex_power"]["work_total"] = .01
    elif kind == "work":
        v.update(work=1e-5, worst_E=1e-5)
    elif kind == "J_change":
        v["J_change"] = .1
    elif kind == "flux_change":
        f["history"][2]["flux"] -= .1
        v["flux_change"] = .09
    else:
        f["history"][4][kind] += .005
    with pytest.raises(ValueError, match="window"):
        _read_window(f)


@pytest.mark.parametrize("status", ["blocked_zero", "zero_budget", "inconsistent_zero", "budget", "drift"])
def test_unfinished_state_has_rule_without_window(status):
    f = _window()
    f["status"] = status
    with pytest.raises(ValueError, match="availability"):
        window_rule(f)
    for key in ("vertex", "vertex_power", "vertex_window"):
        del f[key]
    assert window_rule(f)


def test_public_window_saved_and_repeated(exported, trial):
    source, target = trial/"source", trial/"target"
    shutil.copytree(exported, source)
    t = _read(source)
    f = t["matsubara"]["continuation"]
    files = _files(source, t)
    f["bridge"]["zero_audit"] = {}
    _, bridge, _ = _bridge(t, t["configuration"], _measure(t["configuration"], t["passport"]), files)
    f["bridge"]["zero_audit"] = bridge["zero_audit"]
    bdd, flux = (f["currents"][k] for k in ("current", "flux"))
    for row in f["history"]:
        row["flux"] = flux[0]
    f.update(window_rule="vertex-window-v1", flux_rule="complex-energy-v1")
    f["vertex"] = dict(first_end=[0.]*3, second_end=[0.]*3, cells=[0.]*3, correction=[0.]*4,
                       bdd=bdd, current=bdd, spread=max(bdd)-min(bdd), projection_error=0.)
    f["vertex_power"] = dict(first_end=[0.]*3, second_end=[0.]*3, cells=[0.]*3, bath=[0.]*3,
                             correction=[0.]*4, bdd=flux, flux=flux, continuity_L1=0.,
                             work_bdd=0., work_correction=0., work_total=0., hartree_bdd=0.,
                             hartree_correction=0., hartree_total=0., projection_error=0.)
    n = f["rule"]["length"]
    m = n+2*f["rule"]["pad"]
    z = len(t["matsubara"]["indices"])
    extra = 16*(7*m*m+4*m*z+9*(8*m+z))+4*16*9*2*n+8*3+16*12*3*2*m+8*24*2*m
    t["environment"]["field_storage"]["memory"] += extra
    f["vertex_window"] = _window()["vertex_window"]
    v = _direct(f)
    v["reason"] = "frame"
    b = f["currents"]["balance"]
    v["worst_J"] = max(abs(b[k]) for k in ("seam_L1", "continuity_L1", "collision_used", "collision_fresh"))
    v["work"] = max(abs(b["used"]), abs(b["fresh"]))
    v["worst_E"] = max(v["work"], abs(b["energy_continuity"]), abs(b["seam_power"]))
    seal = source/"bdd_checkpoint.toml"
    seal.write_bytes(_toml(dict(tomllib.loads(seal.read_text()), window_rule=f["window_rule"])))
    f["checkpoint_sha256"] = _sha(seal.read_bytes())
    (source/"summary.toml").write_bytes(_toml(t))
    assert _verify(source)["continuation"]["vertex_window"]["passed"]
    _resume(source, target)
    original = _read(target)
    field = _verify(target, restart=source)["continuation"]
    assert field["vertex_power"]["independent_replay"]
    assert field["vertex_window"]["passed"] and not field["vertex_window"]["independent_replay"]
    assert field["origin_vertex_window"] == field["vertex_window"]
    assert field["physical_validation"] == "pending"
    for key in ("window_rule", "vertex_window", "vertex_power", "zero_audit", "flux"):
        (target/"summary.toml").write_bytes(_toml(original))
        bad = _read(target)
        q = bad["matsubara"]["continuation"]
        node = q["bridge"] if key == "zero_audit" else q["history"][2] if key == "flux" else q
        del node[key]
        (target/"summary.toml").write_bytes(_toml(bad))
        with pytest.raises(ValueError):
            _verify(target, restart=source)
    old = _read(source)
    old["matsubara"]["continuation"]["history"][4]["flux"] += 1e-4
    raw = _toml(old)
    (source/"summary.toml").write_bytes(raw)
    (target/"summary.toml").write_bytes(_toml(original | dict(restart_sha256=_sha(raw))))
    with pytest.raises(ValueError, match="repeated flux"):
        _verify(target, restart=source)
    old["matsubara"]["continuation"]["history"][4]["flux"] = flux[0]
    old["matsubara"]["continuation"]["vertex_window"]["count"] -= 1
    raw = _toml(old)
    (source/"summary.toml").write_bytes(raw)
    (target/"summary.toml").write_bytes(_toml(original | dict(restart_sha256=_sha(raw))))
    with pytest.raises(ValueError, match="window metadata"):
        _verify(target, restart=source)


def test_numerical_replay_invalidates_window(monkeypatch):
    from qcl_negf_results import equilibrium_bdd_field as reader

    f = _window()
    f.update(stride=1, shift=1, voltage_mV=2., lower=dict(history=[], free_count=8))
    monkeypatch.setattr(reader, "replay_zero", lambda *args: {})
    monkeypatch.setattr(reader, "replay_field", lambda *args: {"vertex": {"vertex_power": {}}})
    monkeypatch.setattr(reader, "last_free_step", lambda *args: {"numerical_passed": False})
    with pytest.raises(ValueError, match="window numerical replay"):
        reader.field_replay({"matsubara": {"continuation": f}}, {}, (), {}, {"vertex": {}, "vertex_power": {}})


def test_frame_and_omitted_space():
    import numpy as np
    from qcl_negf_results.equilibrium_bdd_vertex_window import window_support

    field = _window()
    field["rule"].update(length=5, step=.1, first=-2, phase=.5, pad=1)
    diag = np.array([[.2, .3], [1., 1.1], [.2, .1]])
    files = dict(bdd_frame=np.eye(3)[:, :1], bdd_diagonal=diag, bdd_links=np.array([.1, .2]))

    def check():
        window_support(field, [0., 1., 2., 3.], files, np.zeros(3))

    check()
    v = _direct(field)
    v["reason"] = "pole"
    with pytest.raises(ValueError, match="spurious pole"):
        check()
    diag[1, 1] = .3  # второй круг, верхняя внешняя полоса
    check()
    v["reason"] = "wide"
    with pytest.raises(ValueError, match="unresolved pole"):
        check()
    files["bdd_frame"] = np.eye(3)
    with pytest.raises(ValueError, match="contact frame"):
        check()
    v["reason"] = "frame"
    check()
    files["bdd_frame"] = np.eye(3)[:, :2]
    v["reason"] = "pole"
    check()
