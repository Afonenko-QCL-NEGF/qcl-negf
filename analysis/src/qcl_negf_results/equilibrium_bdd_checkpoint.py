"""Связь исходного нуля, подготовленного входа и повторённого участка БДД."""
from __future__ import annotations

import hashlib
import math
import re
import tomllib

from .commits import safe_path
from .equilibrium import _bdd_basis_options, _impurity_mode, _read_modes, _require, _same
from .equilibrium_bdd_chain import _complex_flux
from .equilibrium_bdd_free_zero import repeated_zero, zero_rule
from .equilibrium_bdd_history import AMPS, BALANCE, check_bridge, field_history
from .equilibrium_bdd_mass import mass_shapes
from .equilibrium_bdd_optical import optical_rule
from .equilibrium_bdd_vertex_window import verify_window, window_rule, window_support

_PACKAGES = {"core": "25d1ffa8-5cfa-41e3-b02e-8fca5bf51027",
             "runner": "5a147728-d76f-4a23-a474-c91379216907"}
_PASSPORT = ("study_sha256", "device_sha256", "resolved_physics", "faces_nm", "interfaces_nm",
             "required_faces_nm", "donor_cells_cm2", "sheet_cm2", "spin", "k_nm_inv", "radial_weights",
             "lo_meV", "E0_eV", "L0_m", "lattice_K", "lo_K", "cells")


def identical(a, b):
    """В частности, True вместо 1 меняет контрольную точку."""
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(identical(v, b[k]) for k, v in a.items())
    if isinstance(a, list):
        return len(a) == len(b) and all(identical(v, w) for v, w in zip(a, b, strict=True))
    if isinstance(a, float):
        return math.isfinite(a) and a.hex() == b.hex()
    return a == b


def _digest(s):
    _require(isinstance(s, str) and re.fullmatch("[0-9a-f]{64}", s), "BDD SHA-256")


def source_identity(t):
    source = t["source_identity"]
    _require(source.keys() == _PACKAGES.keys(), "BDD package set")
    for package, uuid in _PACKAGES.items():
        v = source[package]
        _require(set(v) == {"uuid", "version", "source_tree_sha256"} and v["uuid"] == uuid
                 and isinstance(v["version"], str) and v["version"], "BDD package identity")
        _digest(v["source_tree_sha256"])
    _digest(t["input_sha256"])


def provenance(t):
    source_identity(t)
    resume = t["matsubara"]["continuation"]["resume"]
    _require(("restart_sha256" in t) == resume, "BDD restart digest")
    if resume:
        _digest(t["restart_sha256"])


def _document(root, name, digest):
    path = safe_path(root, name)
    _require(path.is_file(), "BDD missing "+name)
    raw = path.read_bytes()
    _require(hashlib.sha256(raw).hexdigest() == digest, "BDD SHA-256 "+name)
    return tomllib.loads(raw.decode("utf-8"))


def checkpoint_files(files):
    """На рестарте масса вычисляется заново по фактически принятому входу поля."""
    return [k for k in files if not k.startswith(("bdd_used_", "bdd_fresh_", "bdd_mass_"))]


def mass_rule(f):
    new = "mass_rule" in f
    if new:
        _require(f["mass_rule"] == "extended-line-v1" and f.get("window_rule") == "vertex-window-v1"
                 and f.get("zero_rule") == "free-zero-v1" and f.get("optical_rule") == "optical-zero-v1"
                 and f.get("screen_rule") == "bdd-physical-v1", "BDD mass rule")
    terminal = "radial_order" not in f and f["status"] in ("stationary", "unbalanced")
    _require(("mass" in f) == (new and terminal), "BDD mass availability")
    return new


def mass_guard(reach, pad):
    _require(type(pad) is int and pad > 0, "BDD mass pad")
    return ((reach+max(2*pad, 12)+pad-1)//pad)*pad


def checked_mass_shapes(t, cfg):
    f = t["matsubara"]["continuation"]
    if not mass_rule(f) or "mass" not in f:
        return {}
    shapes = mass_shapes(t, cfg)
    m = f["mass"]
    reach = (cfg["bdd_periods"]//2)*abs(f["shift"])
    _require(m["guard"] == mass_guard(reach, f["rule"]["pad"]), "BDD mass grid extent")
    if shapes:
        _require(m["thermal_free"] < m["thermal_steps"] <= 72 and m["free_count"] < m["steps"] <= 82
                 and max(m["r_sigma"], m["r_green"]) <= 1e-12, "BDD mass stop")
        _require(abs(m["number"]-f["charge"]["number"]) <= m["profile_L1"]+1e-13, "BDD mass sheet")
    else:
        _require(m["reason"] in ("thermal", "upper", "inner", "psd", "jump", "density"), "BDD mass reason")
    return shapes


def check_mass_files(root, t, cfg):
    """При повторной привязке нет общего чтения всей таблицы бинарных файлов."""
    shapes = checked_mass_shapes(t, cfg)
    f = t["matsubara"]["continuation"]
    declared = {k for k in t["mode_files"] if k.startswith("bdd_mass_")}
    _require(declared == shapes.keys(), "BDD mass file set")
    # Прерванная запись могла оставить файлы после последней публикации.
    # На стадии prepared они не входят в печать и не участвуют в повторе.
    if f["status"] != "prepared" or t["process"] == "completed":
        present = {p.stem for p in root.glob("bdd_mass_*.bin")}
        _require(declared == present, "BDD mass file set")
    if "mass" in f:
        shape = (cfg["rank"], cfg["rank"], f["rule"]["length"], cfg["rings"])
        shapes.update({"bdd_used_"+k: shape for k in "rnph"})
        shapes["bdd_used_U"] = (sum(cfg["cells"]),)
    for k, shape in shapes.items():
        meta = t["mode_files"][k]
        _require(set(meta) == {"element", "shape", "sha256"} and identical(meta["shape"], list(shape)),
                 "BDD mass file metadata")
        _read_modes(root, t, k, shape, real=k == "bdd_used_U")


def _seal(root, t, names, *, diagnostic=False):
    m = t["matsubara"]
    b = m["continuation"]
    kind = "diagnostic" if diagnostic else "checkpoint"
    saved = _document(root, f"bdd_{kind}.toml", b[kind+"_sha256"])
    expected = {k: b[k] for k in ("mu", "potential", "rule", "shift", "stride", "closure", "lower")}
    if "mass_rule" in b:
        expected["mass_rule"] = b["mass_rule"]
    if "radial_order" in b:
        expected["radial_order"] = b["radial_order"]
    if "window_rule" in b:
        expected["window_rule"] = b["window_rule"]
    if "optical_rule" in b:
        expected["optical_rule"] = b["optical_rule"]
    if "zero_rule" in b:
        expected["zero_rule"] = b["zero_rule"]
    if "screen_rule" in b:
        expected["screen_rule"] = b["screen_rule"]
    if "start_rule" in b:
        expected["start_rule"] = b["start_rule"]
        if b["status"] != "causal_seed":
            expected["start_origin_sha256"] = b["start_origin_sha256"]
    expected["files"] = {name: t["mode_files"][name] for name in names}
    expected["thermal"] = {k: v for k, v in m.items() if k != "continuation"}
    expected.update(input=t["input_sha256"], source=t["source_identity"])
    if diagnostic:
        expected["scope"] = "measurement_only"
    expected.update({k: t[k] for k in ("bdd_layout", "bdd_applied", "identities") if k in t})
    _require(identical(saved, expected), f"BDD {kind} contents")


def _compare(a, b):
    """Первый шаг после загрузки измеряет вход, свободные шаги начинаются со следующего."""
    _require(a.keys() == b.keys(), "BDD restart row keys")
    for key, v in a.items():
        if key == "step":
            continue
        if key in ("mode", "free_count"):
            _require(identical(v, b[key]), "BDD restart "+key)
        elif isinstance(v, dict):
            _compare(v, b[key])
        else:
            tol = (1e-6 if key in (*AMPS, "current", "removed_current") else
                   1e-9 if key in (*BALANCE, "flux") else 1e-10)
            _same(v, b[key], "BDD repeated "+key, atol=tol, rtol=0.)


def _compare_prepared(prepared, replay):
    omit = {"step", "mode", "before", "amount", "r_green", "r_l", "r_u"}
    events = {"halving", "occupied_transfer"}
    _compare({k: v for k, v in prepared.items() if k not in omit | events},
             {k: v for k, v in replay.items() if k not in omit})


def _repeated(source, result, cfg, energy_eV):
    before = source["matsubara"]["continuation"]
    _require(identical(before.get("radial_order"), result.get("radial_order")), "BDD restart radial order")
    _require(mass_rule(before) == mass_rule(result), "BDD restart mass rule")
    _require(window_rule(before) == window_rule(result), "BDD restart window rule")
    _require(zero_rule(before) == zero_rule(result), "BDD restart zero rule")
    _require(optical_rule(before) == optical_rule(result), "BDD restart optical rule")
    _require(before.get("screen_rule") == result.get("screen_rule"), "BDD restart screen rule")
    _require(not _complex_flux(before) or "currents" in before, "BDD origin premature flux_rule")
    for key in ("physical_validation", "axes", "measure", "closure", "stride"):
        _require(identical(before[key], result[key]), "BDD origin "+key)
    if source["process"] != "completed":
        _require(source["process"] in ("started", "cancelled", "failed")
                 and before["status"] == "prepared", "BDD restart source status")
        if "zero_rule" in before:
            # У первичной подготовки уже измерена опора. Рестарт сохраняет
            # загруженный вход раньше повторного измерения.
            _require(before["resume"] is True or "bridge" in before, "BDD prepared zero absent")
            if "bridge" in before:
                check_bridge(before["bridge"])
                _require(before["bridge"]["passed"], "BDD prepared zero gate")
        return False, 0
    from .equilibrium_bdd_screen import verify_screen

    check_bridge(before["bridge"])
    _require(("zero_audit" in before["bridge"]) == ("zero_audit" in result["bridge"]),
             "BDD restart zero audit")
    if not before["bridge"]["passed"]:
        _require(before["resume"] is True and before["status"] == result["status"] == "inconsistent_zero",
                 "BDD origin zero bridge")
        return False, 0
    _require(_complex_flux(before) == _complex_flux(result), "BDD restart flux_rule")
    field_history(before, cfg, energy_eV)
    verify_screen(before)
    old = [row for row in before["history"] if row["mode"] == "free"]
    # Сохранён used после переноса числа. В первом replay сравнимы
    # все измерения, кроме самого переноса и изменений относительно
    # предыдущей итерации. Это ещё не первая свободная подстановка.
    prepared = before["history"][len(before["history"])-len(old)-1]
    _compare_prepared(prepared, result["history"][0])
    new = result["history"][1:]
    # У повтора тот же бюджет и ровно один шаг до первого свободного.
    _require(len(new) >= len(old), "BDD shortened replay")
    for a, b in zip(old, new[:len(old)], strict=True):
        _compare(a, b)
    if before["status"] != "budget":
        _require(result["status"] == before["status"], "BDD restart verdict")
    return True, len(old)


def checkpoint(root, t, cfg, files, restart):
    """Восстанавливаем состав по уже проверенным формам, имена из оригинала не открываем."""
    b = t["matsubara"]["continuation"]
    _require(restart is None or b["resume"], "BDD unexpected restart directory")
    diagnostic = "diagnostic_sha256" in b
    if b["status"] == "causal_seed":
        _require(diagnostic and b["checkpoint"] is False and b["resume"] is False
                 and not any(k.startswith(("bdd_fresh_", "bdd_prepared_", "bdd_used_")) for k in files),
                 "BDD causal seed scope")
    _require(safe_path(root, "bdd_diagnostic.toml").is_file() == diagnostic, "BDD diagnostic file")
    if diagnostic:
        _require("bdd_layout" in t and b["status"] in ("budget", "causal_seed") and not b["resume"]
                 and not b["checkpoint"], "BDD diagnostic scope")
    if not b["checkpoint"]:
        _require(not safe_path(root, "bdd_checkpoint.toml").exists(), "BDD unexpected checkpoint")
        if diagnostic:
            _seal(root, t, [k for k in files if not k.startswith("bdd_fresh_")], diagnostic=True)
            return dict(diagnostic_sha256=b["diagnostic_sha256"], scope="measurement_only")
        return {}
    names = checkpoint_files(files)
    _seal(root, t, names)
    out = {"checkpoint_sha256": b["checkpoint_sha256"]}
    if not b["resume"]:
        return out
    out.update(restart_sha256=t["restart_sha256"], restart_origin_checked=False)
    if restart is None:
        return out
    _require(not restart.is_symlink() and restart.resolve() != root.resolve(), "BDD restart origin")
    source = _document(restart, "summary.toml", t["restart_sha256"])
    for key in ("bdd_layout", "bdd_applied", "identities"):
        _require(identical(source.get(key), t.get(key)), "BDD restart "+key)
    for key in ("input_sha256", "configuration", "channels", "source_identity", "execution_options",
                "mode_endian", "construction_converged", "physical_validation", "hartree_meV",
                "mu_meV", "mu_absolute_meV"):
        _require(identical(source[key], t[key]), "BDD restart "+key)
    for key in _PASSPORT:
        _require(identical(source["passport"][key], t["passport"][key]), "BDD restart "+key)
    _impurity_mode(cfg, source["passport"])
    _bdd_basis_options(cfg, source["passport"])
    before = source["matsubara"]["continuation"]
    _require(before["checkpoint"] is True and before["checkpoint_sha256"] == b["checkpoint_sha256"],
             "BDD restart checkpoint")
    _require(before.get("start_rule") == b.get("start_rule")
             and before.get("start_origin_sha256") == b.get("start_origin_sha256"), "BDD start lineage")
    if "start_rule" in before and source["process"] == "completed":
        from .equilibrium_bdd_start import start_keys, verify_start
        from .equilibrium import _measure

        start_keys(before, True)
        verify_start(restart, source, cfg, _measure(cfg, source["passport"]), files)
    _seal(restart, source, names)
    check_mass_files(restart, source, cfg)
    for name in names:
        _read_modes(restart, source, name, files[name].shape, real=files[name].dtype.kind == "f")
    compared, repeated = _repeated(source, b, cfg, t["passport"]["E0_eV"])
    out.update(restart_origin_checked=True, replay_row_compared=compared, repeated_free_steps=repeated)
    if "zero_rule" in before and "bridge" in before:
        out.update(repeated_zero(source, b, cfg))
    if (compared and before["status"] in ("stationary", "unbalanced")
            and ("vertex" in before or "vertex" in b)):
        from .equilibrium_bdd_vertex import compare_vertex
        out["repeated_vertex_errors_A_cm2"] = compare_vertex(before, b, sum(cfg["cells"]))
    if (compared and before["status"] in ("stationary", "unbalanced")
            and ("vertex_power" in before or "vertex_power" in b)):
        from .equilibrium_bdd_vertex_power import compare_repeated_power
        potential = _read_modes(restart, source, "bdd_used_U", (sum(cfg["cells"]),), real=True)
        out["repeated_power_errors_W_cm2"] = compare_repeated_power(before, b, source["passport"], potential)
        if "vertex_window" in before:
            out["origin_vertex_window"] = verify_window(before, cfg["free_steps"],
                                                       source["passport"]["E0_eV"], potential)
            window_support(before, source["passport"]["faces_nm"], files, potential)
    return out
