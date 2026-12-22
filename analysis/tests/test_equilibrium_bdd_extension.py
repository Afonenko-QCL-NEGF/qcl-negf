"""Расширенная верхняя линия от последнего used. Архив, повтор и привязка."""
from copy import deepcopy
import math
import shutil
import tomllib

import numpy as np
import pytest
from test_equilibrium_bdd_export import _files, _read, _resume, _save, _sha, _toml, _verify, exported, trial
from test_equilibrium_bdd_free_zero import published
from test_equilibrium_bdd_optical import optical_case
from test_equilibrium_bdd_vertex_window import _direct, _window

from qcl_negf_results.equilibrium_bdd_checkpoint import checked_mass_shapes, checkpoint, mass_rule
from qcl_negf_results.equilibrium_bdd_field import _storage
from qcl_negf_results.equilibrium_bdd_record import _hash, bind_bdd_report
from qcl_negf_results.equilibrium_bdd_screen import evaluate_screen


@pytest.fixture(scope="module")
def extended(exported, optical_case, tmp_path_factory):
    root = tmp_path_factory.mktemp("extended")
    shutil.copytree(exported, root, dirs_exist_ok=True)
    t = _read(root)
    files = _files(root, t)
    t["toolchain"] = dict(julia_version="1.13.5", julia_threads=1)
    f = t["matsubara"]["continuation"]
    old = _read(optical_case)["matsubara"]["continuation"]
    rules = {k: old[k] for k in ("window_rule", "screen_rule", "zero_rule", "optical_rule")}
    rules["mass_rule"] = "extended-line-v1"
    f.update(**rules, bridge=old["bridge"], flux_rule=old["flux_rule"])
    bdd, flux = (f["currents"][k] for k in ("current", "flux"))
    for row in f["history"]:
        row["flux"] = flux[0]
    f["vertex"] = dict(first_end=[0.]*3, second_end=[0.]*3, cells=[0.]*3, correction=[0.]*4,
                       bdd=bdd, current=bdd, spread=max(bdd)-min(bdd), projection_error=0.)
    f["vertex_power"] = dict(first_end=[0.]*3, second_end=[0.]*3, cells=[0.]*3, bath=[0.]*3,
                             correction=[0.]*4, bdd=flux, flux=flux, continuity_L1=0.,
                             work_bdd=0., work_correction=0., work_total=0., hartree_bdd=0.,
                             hartree_correction=0., hartree_total=0., projection_error=0.)
    f["vertex_window"] = _window()["vertex_window"]
    v = _direct(f)
    v["reason"] = "frame"
    b = f["currents"]["balance"]
    v["worst_J"] = max(abs(b[k]) for k in ("seam_L1", "continuity_L1", "collision_used", "collision_fresh"))
    v["work"] = max(abs(b["used"]), abs(b["fresh"]))
    v["worst_E"] = max(v["work"], abs(b["energy_continuity"]), abs(b["seam_power"]))
    f["screen"] = evaluate_screen(f)
    # Тот же аналитический предел локального сплава, что и у исходной задачи.
    rule = f["rule"]
    n, pad, step = rule["length"], rule["pad"], rule["step"]
    reach = abs(f["shift"])*(t["matsubara"]["periods"]//2)
    guard = math.ceil((reach+max(2*pad, 12))/pad)*pad
    first = rule["first"]-guard
    length = n+2*guard
    delta = files["bdd_used_U"]-f["potential"]+f["voltage"]*np.array([1/3, 0., -1/3])
    z = (np.arange(first, first+length)+rule["phase"]+1j*rule["y"])*step-delta[:, None]
    kappa = .01*4e-29/(2e-9)**3*(5./.2)**2*.25*.75
    edge = 2*math.sqrt(kappa)
    g = 2/(z+np.sqrt(z-edge)*np.sqrt(z+edge))
    full = kappa*g[:, None, :, None]*np.eye(3)[:, :, None, None]*np.ones(2)
    y0 = np.diag(-step/np.pi*g[:, guard:-guard].imag.sum(1))[:, :, None]*np.ones(2)
    np.testing.assert_allclose(full[:, :, guard:-guard], files["bdd_used_h"], atol=1e-14)
    _save(root, t, "bdd_mass_h", full)
    _save(root, t, "bdd_mass_Y0", y0.astype(complex))
    f["mass"] = dict(kind=rules["mass_rule"], status="conditional", source="used", guard=guard,
                     first=first, length=length, step=step, y=rule["y"], phase=rule["phase"],
                     thermal_steps=9, thermal_free=8, steps=9, free_count=8,
                     r_sigma=0., r_green=0., r_inner=0., r_inner_weighted=0.,
                     number=f["charge"]["number"], profile_L1=0., minimum_psd=float(-kappa*g.imag.max()),
                     jump_error=0.)
    seal = root/"bdd_checkpoint.toml"
    seal.write_bytes(_toml(dict(tomllib.loads(seal.read_text()), **rules)))
    f["checkpoint_sha256"] = _sha(seal.read_bytes())
    # На малой цепи расчёт вершины остаётся самым большим резервом.
    m = n+2*pad
    z = len(t["matsubara"]["indices"])
    extra = 16*(7*m*m+4*m*z+9*(8*m+z))+4*16*9*2*n+8*3+16*12*3*2*m+8*24*2*m
    store = t["environment"]["field_storage"]
    store["memory"] += extra+12*(8192+128*3*2)
    store["disk"] += 12*(8192+128*3*2)+16*9*2*(length+1)
    (root/"summary.toml").write_bytes(_toml(t))
    return root


def test_replay_extended_and_bind(extended, trial):
    _resume(extended, trial)
    t = _read(trial)
    t["matsubara"]["continuation"]["screen"] = evaluate_screen(t["matsubara"]["continuation"])
    (trial/"summary.toml").write_bytes(_toml(t))
    for root in (extended, trial):
        result = _verify(root, restart=extended if root == trial else None)
        f = result["continuation"]
        assert f["mass_rule"] == "extended-line-v1"
        assert f["mass"]["source"] == "used" and len(f["mass"]["rings"]) == 2
        assert max(r["Y0_error"] for r in f["mass"]["rings"]) <= 1e-9
        assert result["comparison_record"]["reading_sha256"] == _hash(f)
        assert result["physical_decision"]["mass"]["rings"] == 2
        digest = _sha((root/"summary.toml").read_bytes())
        assert bind_bdd_report(root, result, expected_summary_sha256=digest) == result["comparison_record"]
        if root == extended:
            with pytest.raises(ValueError, match="stale record"):
                bind_bdd_report(root, dict(result, comparison_record={}), expected_summary_sha256=digest)
            changed = deepcopy(result)
            changed["continuation"]["mass"]["rings"][0]["Y0_error"] += 1.
            with pytest.raises(ValueError, match="stale record"):
                bind_bdd_report(root, changed, expected_summary_sha256=digest)
        f["mass_input_sha256"] = "0"*64
        with pytest.raises(ValueError, match="mass input"):
            bind_bdd_report(root, result, expected_summary_sha256=digest)


def test_status_rules_and_reservation(extended):
    t = _read(extended)
    cfg, f = t["configuration"], t["matsubara"]["continuation"]
    without = {k: v for k, v in f.items() if k != "mass"}
    for status in ("blocked_zero", "inconsistent_zero", "zero_budget", "prepared", "drift", "budget"):
        assert mass_rule(dict(without, status=status))
        with pytest.raises(ValueError, match="availability"):
            mass_rule(dict(f, status=status))
    for status in ("stationary", "unbalanced"):
        assert mass_rule(dict(f, status=status))
        with pytest.raises(ValueError, match="availability"):
            mass_rule(dict(without, status=status))
    for key in ("mass_rule", "window_rule", "screen_rule", "optical_rule", "zero_rule"):
        with pytest.raises(ValueError, match="BDD mass"):
            mass_rule({k: v for k, v in f.items() if k != key})
    n, pad = f["rule"]["length"], f["rule"]["pad"]
    env = t["environment"]
    with pytest.raises(ValueError, match="mass pad"):
        _storage(env, cfg, n, 0, 3, f["shift"], f)
    env["field_storage"]["disk"] -= 16*9*2*(f["mass"]["length"]+1)
    with pytest.raises(ValueError, match="field storage"):
        _storage(env, cfg, n, pad, 3, f["shift"], f)
    saved = f["mass"]
    for change in (dict(r_sigma=1.1e-12), dict(thermal_steps=73), dict(free_count=9),
                   dict(source="fresh"), dict(steps=83), dict(number=1.+1e-11)):
        f["mass"] = dict(saved, **change)
        with pytest.raises(ValueError, match="BDD mass"):
            checked_mass_shapes(t, cfg)


def test_unresolved_without_files(extended, trial):
    shutil.copytree(extended, trial, dirs_exist_ok=True)
    t = _read(trial)
    f = t["matsubara"]["continuation"]
    keys = "kind source first length phase step y guard".split()
    f["mass"] = dict({k: f["mass"][k] for k in keys}, status="unresolved", reason="thermal")
    with pytest.raises(ValueError, match="data set|binary"):
        _files(trial, t)
    for k in ("bdd_mass_h", "bdd_mass_Y0"):
        del t["mode_files"][k]
        (trial/(k+".bin")).unlink()
    (trial/"summary.toml").write_bytes(_toml(t))
    reading = _verify(trial)
    assert reading["continuation"]["mass"] == dict(status="unresolved", reason="thermal")
    assert reading["physical_decision"]["mass"]["bounded"] == 0
    f["mass"]["reason"] = "accepted"
    with pytest.raises(ValueError, match="mass reason"):
        checked_mass_shapes(t, t["configuration"])


def test_restart_seal_and_source_bytes(extended, trial):
    source, target = trial/"source", trial/"target"
    shutil.copytree(extended, source)
    _resume(source, target)
    t = _read(target)
    f = t["matsubara"]["continuation"]
    files = _files(target, t)
    seal = target/"bdd_checkpoint.toml"
    initial = seal.read_bytes()
    for change in ("mass", "matrix", "rule"):
        data = tomllib.loads(initial.decode())
        if change == "mass":
            data["mass"] = f["mass"]
        elif change == "matrix":
            data["files"]["bdd_mass_h"] = t["mode_files"]["bdd_mass_h"]
        else:
            del data["mass_rule"]
        seal.write_bytes(_toml(data))
        f["checkpoint_sha256"] = _sha(seal.read_bytes())
        with pytest.raises(ValueError, match="checkpoint contents"):
            checkpoint(target, t, t["configuration"], files, source)
    seal.write_bytes(initial)
    f["checkpoint_sha256"] = _sha(initial)
    for name in ("bdd_used_U", "bdd_used_h", "bdd_mass_h", "bdd_mass_Y0"):
        path = source/(name+".bin")
        raw = path.read_bytes()
        path.write_bytes(raw[:-1]+bytes([raw[-1]^1]))
        with pytest.raises(ValueError, match=name+" SHA-256"):
            checkpoint(target, t, t["configuration"], files, source)
        path.write_bytes(raw)
    original = _read(source)
    original.update(process="cancelled", discrete_stationary=False)
    before = original["matsubara"]["continuation"]
    before.update(status="prepared", free_count=0)
    for k in ("history", "charge", "currents", "gauss", "vertex", "vertex_power",
              "vertex_window", "flux_rule", "mass", "screen"):
        del before[k]
    original["mode_files"] = tomllib.loads(initial.decode())["files"]
    original["mode_files"]["bdd_mass_h"] = t["mode_files"]["bdd_mass_h"]
    raw = _toml(original)
    (source/"summary.toml").write_bytes(raw)
    t["restart_sha256"] = _sha(raw)
    with pytest.raises(ValueError, match="mass file set"):
        checkpoint(target, t, t["configuration"], files, source)
    # Опубликован только prepared. Прерванная запись более позднего файла
    # не меняет контрольную точку и не должна участвовать в повторе.
    del original["mode_files"]["bdd_mass_h"]
    (source/"bdd_mass_h.bin").write_bytes(b"partial")
    raw = _toml(original)
    (source/"summary.toml").write_bytes(raw)
    t["restart_sha256"] = _sha(raw)
    result = checkpoint(target, t, t["configuration"], files, source)
    assert result["restart_origin_checked"] and result["repeated_free_steps"] == 0


def test_rehashed_replay_matrix(extended, trial):
    _resume(extended, trial)
    t = _read(trial)
    f = t["matsubara"]["continuation"]
    f["screen"] = evaluate_screen(f)
    changed = _files(trial, t)["bdd_mass_Y0"].copy()
    changed[0, 0, 1] += .01
    _save(trial, t, "bdd_mass_Y0", changed)
    (trial/"summary.toml").write_bytes(_toml(t))
    with pytest.raises(ValueError, match="mass saved Y0"):
        _verify(trial, restart=extended)


def test_small_pad_reserves_twelve_extra_arguments():
    cfg = dict(field_steps=10, max_dress=16, rings=5, rank=10, bdd_periods=21, matsubara_grid="standard")
    f = dict(window_rule="vertex-window-v1", zero_rule="free-zero-v1", mass_rule="extended-line-v1")
    # reach=200, pad=3. Край должен включать ещё 12 узлов на каждом конце.
    # guard=213, n=60, full=66, span=492. Расширение дороже вершины.
    history = 8192*10+1024*16+128*(250+60)+6*(8192+128*250)
    memory = 16*558*5*(2550+2400+400)+16*892*144+2*history+256*2**20
    disk = 16*100*5*(13*60+487)+24*50+2*history
    env = dict(julia_threads=1, field_storage=dict(memory=memory, disk=disk),
               required_memory_bytes=memory, required_disk_bytes=disk)
    _storage(env, cfg, 60, 3, 50, -20, f)
    env["field_storage"]["memory"] -= 1
    with pytest.raises(ValueError, match="field storage"):
        _storage(env, cfg, 60, 3, 50, 20, f)


def test_detailed_field_storage():
    # Малая БДД, две нити, r=7. Сверяем размер каждого блока, даже если
    # он меньше максимума и его подмена не повлияла бы на общий итог.
    cfg = dict(field_steps=2, max_dress=210, rings=2, rank=7, bdd_periods=3, matsubara_grid="standard")
    field = dict(window_rule="vertex-window-v1", zero_rule="free-zero-v1", mass_rule="extended-line-v1")
    parts = dict(memory=452962648, disk=17438920, single_matrix=1179136, factor=2695168,
                 thread_contacts=2042496, work=92725248, vertex=79160480, window=7125048,
                 history=389376, extension=70874752, extended_contacts=2291328)
    env = dict(julia_threads=2, field_storage=parts, required_memory_bytes=parts["memory"],
               required_disk_bytes=parts["disk"])
    _storage(env, cfg, 752, 16, 7, 2, field, detailed=True)
    for k in parts:
        with pytest.raises(ValueError, match="field storage"):
            _storage(dict(env, field_storage={**parts, k: parts[k]-1}), cfg, 752, 16, 7, 2,
                     field, detailed=True)


def test_radial_band_and_reused_workspaces():
    cfg = dict(field_steps=2, max_dress=210, rings=2, rank=7, bdd_periods=3,
               matsubara_grid="standard", bdd_radial_order=2)
    field = dict(window_rule="vertex-window-v1", zero_rule="free-zero-v1", mass_rule="extended-line-v1")
    # N=1504, b=37. Проверяем каждую длину столбца независимо.
    cells = sum(min(1504, j+37)-max(1, j-37)+1 for j in range(1, 1505))
    parts = dict(memory=374534688, refresh=101026016, disk=17438920, single_matrix=1179136, factor=2251968,
                 thread_contacts=2042496, work=91836416, vertex=0, window=0, history=389376,
                 extension=0, extended_contacts=0, original_band=8*(cells+1504),
                 lu_band=1347584, row_work=1200, tile_rows=288)
    env = dict(julia_threads=2, field_storage=parts, la_storage={"kernel": 11760},
               required_memory_bytes=parts["memory"],
               required_disk_bytes=parts["disk"])
    _storage(env, cfg, 752, 16, 7, 2, field, detailed=True)
    for k in parts:
        with pytest.raises(ValueError, match="field storage"):
            _storage(dict(env, field_storage={**parts, k: parts[k]+1}), cfg, 752, 16, 7, 2,
                     field, detailed=True)
