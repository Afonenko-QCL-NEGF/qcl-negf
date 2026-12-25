"""Нуль БДД от чистого входа до свободных шагов и повтора первого."""
from __future__ import annotations

import hashlib
from itertools import pairwise
from pathlib import Path
import re

import numpy as np

from .commits import safe_path
from .equilibrium import _CHANNELS, _require, verify_equilibrium
from .equilibrium_bdd_causal import _verify
from .equilibrium_bdd_charge import _document
from .equilibrium_bdd_checkpoint import _digest, identical, mass_rule
from .equilibrium_bdd_layout import verify_bdd_plan
from .equilibrium_bdd_storage import _causal_storage, verify_plan_storage

# Имя каталога, источник обеих инжекций, число позиций на ячейку.
# Повтор и первая свободная подстановка начинаются с одного поколения.
_ROUTE = (("centre", "", 0), ("base", "centre", 24), ("prepared", "base", 24),
          ("fine", "prepared", 48), ("free", "fine", 48), ("replay", "fine", 48))
_STOPS = {"blocked_quadrature", "blocked_zero", "zero_budget"}
_EXTRA = ("free2", "free3", "free4", "free5")
_FREE = ("free", *_EXTRA, "replay")


def _route(steps, zero_steps=1):
    _require(type(zero_steps) is int and zero_steps in (1, 5), "BDD zero free steps")
    route = _ROUTE
    if steps:
        route = _ROUTE[:4] + (("reclosed", "fine", 48), ("free", "reclosed", 48), ("replay", "reclosed", 48))
    if zero_steps == 1:
        return route
    extra = tuple((name, prior, 48) for prior, name in pairwise(_FREE[:-1]))
    return route[:-1] + extra + route[-1:]


def _options(name, count, depth, steps=0):
    prepare = name in ("prepared", "reclosed")
    options = dict(subdivisions=2, interpolation="hermite5", limiter="continuous",
                   area_order=count//2, area_rule="midpoint" if count else "gauss",
                   area_stencil=7 if count else 5, area_refine=name == "fine",
                   mode="free" if name in _FREE else "neutral",
                   prepare_steps=(steps or 6) if prepare else 0, prepare_history=depth if prepare else 0,
                   packed_area=bool(count), thermal_scattering="direct")
    if steps and name == "fine":
        options["compare_refinement"] = True
    if steps and prepare:
        options["prepare_metric"] = "root"
    return options


def _controls(options):
    """В журнале исполнения необязательные параметры с исходными значениями опущены."""
    op = {k: options[k] for k in ("subdivisions", "interpolation", "limiter", "mode")}
    if options["area_order"]:
        op.update({k: options[k] for k in ("area_order", "area_rule", "area_stencil")})
        op["area_format"] = "hermitian-v1"
    if options["prepare_steps"]:
        op.update(prepare_steps=options["prepare_steps"], prepare_history=options["prepare_history"])
    if "prepare_metric" in options:
        op["prepare_metric"] = options["prepare_metric"]
    if "compare_refinement" in options:
        op["compare_refinement"] = True
    if options["area_refine"]:
        op["area_refine"] = True
    if options["mode"] == "free":
        op["verify_transfer"] = True
    return op


def zero_storage(plan, layout, seed):
    """Сверить полный план. Память занята по очереди, каталоги остаются на диске."""
    cfg, versions = plan["configuration"], plan["versions"]
    _require(plan["channels"] == _CHANNELS and "field_steps" in cfg
             and cfg.get("matsubara_contour") is True and cfg.get("field_kinetics") == "direct",
             "BDD zero plan measure")
    _require(versions["tree_verified"] is True and versions["julia"] == plan["toolchain"]["julia_version"]
             and all(re.fullmatch("[0-9a-f]{40}", versions[k]) for k in ("core_revision", "core_git_tree_sha1"))
             and all(versions["runner"][k] == plan["source_identity"]["runner"][k] for k in ("uuid", "version")),
             "BDD zero plan versions")
    for key in ("project_sha256", "manifest_sha256"):
        _digest(plan["toolchain"][key])
    depth = plan["zero"]["prepare_history"]
    _require(type(depth) is int and depth in (0, 3), "BDD zero history")
    steps = plan["zero"].get("reclose_steps", 0)
    zero_steps = plan["zero"].get("zero_steps", 1)
    _require("reclose_steps" not in plan["zero"] or type(steps) is int and steps >= 3 and depth == 3,
             "BDD zero root steps")
    initial = seed["field_storage"]
    memory, disk = seed["required_memory_bytes"], seed["required_disk_bytes"]
    # Поле с ленточным решением делит буферы с тепловой задачей,
    # а при причинном повторе их размеры складываются.
    peak = initial["memory"]
    if "original_band" in initial:
        env = plan["environment"]
        peak = max(0, peak + env["bdd_field_carry_bytes"] - env["matsubara_storage"]["memory"])
    stages = {}
    for name, previous, count in _route(steps, zero_steps):
        options = _options(name, count, depth, steps)
        # У этого маршрута измерение тока обязательно даже в центрах.
        spec = dict(plan, causal=_controls(options), environment=dict(field_storage=dict(flow_buffers=0)))
        storage = _causal_storage(spec, layout, options["subdivisions"], seed["julia_threads"])
        ram = seed["required_memory_bytes"]-peak+storage["memory"]
        space = seed["required_disk_bytes"]-initial["disk"]+storage["disk"]
        stages[name] = dict(options=options, previous=previous, storage=storage, memory_bytes=ram, disk_bytes=space)
        memory, disk = max(memory, ram), disk+space
    expected = dict(stages=stages, prepare_history=depth, physical_validation="pending")
    if steps:
        expected["reclose_steps"] = steps
    if zero_steps == 5:
        _require("mass_storage" in plan["zero"], "BDD zero missing mass storage")
        expected["zero_steps"] = zero_steps
    if "mass_storage" in plan["zero"]:
        r, k = layout["dimensions"]["rank"], layout["dimensions"]["rings"]
        free = stages["free"]
        n = free["storage"]["single_matrix"]//(16*r*r*k)*48
        mass = dict(memory_bytes=640*2**20+16*n*(8*r*r+120), disk_bytes=2**20+7*16*r*r*k)
        expected["mass_storage"] = mass
        memory = max(memory, free["memory_bytes"]+mass["memory_bytes"])
        disk += (zero_steps+1)*mass["disk_bytes"]
    expected.update(required_memory_bytes=memory, required_disk_bytes=disk)
    _require(identical(plan["zero"], expected), "BDD zero stages or resources")
    return expected


def _failure(metrics, transfer):
    if not transfer["passed"]:
        return "transfer"
    for name, residual, limit in (("direct_number", abs(metrics["I"]-1), 1e-10),
                                  ("profile", metrics["L1"], 1e-10), ("poisson", abs(metrics["rP"]), 1e-9),
                                  ("psd", -metrics["psd"], 1e-10), ("kms", metrics["kms"], 1e-10)):
        if residual > limit:
            return name
    return "pending"


def _index(root, index, *, mass, route=_ROUTE):
    completed = index["process"] == "completed"
    fields = {"process", "physical_validation", "seed_status", "summaries"}
    stages = {"seed"}
    extra = {name for name, _, _ in route if name in _EXTRA}
    if completed:
        fields.update(("stage", "first_failure", "replayed"))
        if mass:
            fields.add("mass_sha256")
            _digest(index["mass_sha256"])
        if extra:
            fields.update(("extra_mass_sha256", "extra_failures"))
            _require(mass and extra == set(_EXTRA) and index["extra_mass_sha256"].keys() == extra
                     and index["extra_failures"].keys() == extra, "BDD zero extra steps")
            for name in extra:
                _digest(index["extra_mass_sha256"][name])
        stages.update(name for name, _, _ in route)
        _require(index["seed_status"] == "causal_seed" and index["stage"] == "replay"
                 and index["replayed"] is True, "BDD zero completion")
    else:
        _require(index["process"] == "stopped" and index["seed_status"] in _STOPS,
                 "BDD zero early stop")
    _require(index.keys() == fields and index["physical_validation"] == "pending"
             and index["summaries"].keys() == stages, "BDD zero index")
    for name, _, _ in route:
        path = safe_path(root, name)
        _require(path.is_dir() if completed else not path.exists(), "BDD zero stage "+name)
        if completed:
            measurement = safe_path(path, "mass")
            if mass and name in _FREE:
                expected = index["extra_mass_sha256"][name] if name in extra else index["mass_sha256"]
                _require(measurement.is_dir() and _document(measurement, "summary.toml")[1] == expected,
                         "BDD zero mass "+name)
            else:
                _require(not measurement.exists(), "BDD zero unexpected mass "+name)
    for name in stages:
        _digest(index["summaries"][name])
        _require(_document(safe_path(root, name), "summary.toml")[1] == index["summaries"][name],
                 "BDD zero summary "+name)
    return completed


def _match_seed(plan, seed):
    for key in ("input_sha256", "configuration", "source_identity", "channels", "dimensions",
                "execution_options", "bdd_layout", "identities", "toolchain"):
        _require(identical(seed[key], plan[key]), "BDD zero seed "+key)
    for key in ("faces_nm", "interfaces_nm", "required_faces_nm", "error_nm", "tolerance_nm",
                "device_sha256", "study_sha256", "resolved_physics", "donor_cells_cm2", "cells",
                "sheet_cm2", "k_nm_inv", "radial_weights", "E0_eV", "L0_m", "energy_meV",
                "radial_method", "angular_method", "lo_longitudinal"):
        _require(identical(seed["passport"][key], plan["passport"][key]), "BDD zero seed "+key)
    _require("restart_sha256" not in seed and seed["environment"].get("source") != "planned_slot"
             and plan["environment"].get("source") != "planned_slot", "BDD zero seed origin")
    f = seed["matsubara"]["continuation"]
    _require(mass_rule(f), "BDD zero continuation rules")
    if f["status"] == "blocked_quadrature":
        _require(set(f) == {"status", "resume", "checkpoint", "free_count", "stride", "physical_validation",
                            "screen", "zero_rule", "screen_rule", "mass_rule", "optical_rule", "window_rule"}
                 and type(f["stride"]) is int and identical(f["free_count"], 0),
                 "BDD zero unresolved quadrature")
    else:
        _require(f.get("start_rule") == plan["configuration"].get("bdd_start"), "BDD zero start rule")


def _stage(plan, name, summary, expected, digest):
    _require(identical(plan["versions"], summary["versions"]) and identical(plan["toolchain"], summary["toolchain"]),
             "BDD zero versions "+name)
    _require(identical(summary["causal"], _controls(expected["options"])), "BDD zero applied controls "+name)
    _require(summary.get("previous_sha256") == digest and ("previous_sha256" in summary) == bool(digest),
             "BDD zero generation "+name)
    env = summary["environment"]
    for key, source in (("field_storage", "storage"), ("required_memory_bytes", "memory_bytes"),
                        ("required_disk_bytes", "disk_bytes")):
        _require(identical(env[key], expected[source]), "BDD zero resources "+name)


def _free_input(row, prior):
    """Сверка подписей дополняет поэлементную проверку в _verify."""
    _require(identical(row["metrics"]["roots"], 0) and "preparation" not in row
             and identical(row["used_mu"], prior["fresh_mu"]) and identical(row["fresh_mu"], row["used_mu"]),
             "BDD zero free chemical potential")
    for key in ("U", "n", "p"):
        used = row["mode_files"]["bdd_used_"+key]
        _digest(used["sha256"])
        _require(identical(used, prior["mode_files"]["bdd_fresh_"+key]), "BDD zero free input "+key)


def _chain(root, plan, index, rows, out):
    """Учитывать все пять подстановок, включая участок после первого отказа."""
    from .equilibrium_bdd_causal_mass import verify_mass_step

    steps = []
    for j, name in enumerate(("free", *_EXTRA), 1):
        row, report = rows[name], out["stages"][name]
        digest = index["summaries"][name]
        if j == 1:
            mass_sha, mass = index["mass_sha256"], out["mass"]
        else:
            mass_sha = index["extra_mass_sha256"][name]
            mass = verify_mass_step(root/name, plan, step_sha256=digest, mass_sha256=mass_sha)
        failure = _failure(row["metrics"], row["transfer"])
        if j > 1:
            _require(failure == index["extra_failures"][name], "BDD zero failure "+name)
        metrics = report["result"]["metrics"]
        independent = _failure(metrics, report["transfer"])
        steps.append(dict(step=j, summary_sha256=digest, mass_sha256=mass_sha, mass=mass,
                          independent_metrics=metrics, failure=failure, independent_failure=independent,
                          stationary=row["discrete_stationary"]))
    first = next((s for s in steps if s["independent_failure"] != "pending"), None)
    mass_failure = next((s for s in steps if s["mass"]["reason"] != "ok"), None)
    out.update(steps=steps, free_steps=len(steps),
               chain_first_failure=first["independent_failure"] if first else "pending",
               chain_first_failure_step=first["step"] if first else None,
               chain_first_mass_failure=mass_failure["mass"]["reason"] if mass_failure else "ok",
               chain_first_mass_failure_step=mass_failure["step"] if mass_failure else None,
               chain_failure_agrees=all(s["failure"] == s["independent_failure"] for s in steps))


def _read(card, root):
    _require(root.is_dir() and not root.is_symlink(), "BDD zero directory")
    index, index_sha = _document(root, "summary.toml")
    plan, plan_sha = _document(root, "check.toml")
    mass = "mass_storage" in plan["zero"]
    route = _route(plan["zero"].get("reclose_steps", 0), plan["zero"].get("zero_steps", 1))
    complete = _index(root, index, mass=mass, route=route)
    checked = verify_bdd_plan(card, root/"check.toml")
    zero = checked["storage"]["zero"]
    source = safe_path(root, "seed")
    seed, seed_sha = _document(source, "summary.toml")
    _match_seed(plan, seed)
    if index["seed_status"] == "blocked_quadrature":
        _require(not safe_path(source, "bdd_diagnostic.toml").exists(), "BDD zero unexpected diagnostic seal")
    seed_storage = verify_plan_storage(seed, checked["bdd_layout"])
    _require(identical(seed_storage, {k: v for k, v in checked["storage"].items() if k != "zero"}),
             "BDD zero seed storage")
    old = verify_equilibrium(card, source)
    origin = old["continuation"]
    _require(seed_sha == index["summaries"]["seed"] == old["summary_sha256"] and not origin["checkpoint"]
             and not origin["resume"] and origin["status"] == index["seed_status"], "BDD zero seed status")
    stages = {}
    out = dict(kind="bdd_causal_zero", physical_validation="pending", diagnostic_only=True,
               process=index["process"], seed_status=origin["status"], summary_sha256=index_sha,
               plan_sha256=plan_sha, input_sha256=plan["input_sha256"], identities=plan["identities"],
               versions=plan["versions"], summaries=index["summaries"], prepare_history=zero["prepare_history"],
               required_memory_bytes=zero["required_memory_bytes"], required_disk_bytes=zero["required_disk_bytes"],
               seed=origin, stages=stages, replayed=False, free_steps=0)
    if "reclose_steps" in zero:
        out["reclose_steps"] = zero["reclose_steps"]
    if "zero_steps" in zero:
        out["zero_steps"] = zero["zero_steps"]
    if complete:
        cfg = seed["configuration"]
        out["applied"] = dict(channels=seed["bdd_layout"]["channels"], dimensions=seed["dimensions"],
                              bdd_coordinates=cfg.get("bdd_coordinates", False),
                              bdd_interface=cfg.get("bdd_interface", "amplitude"),
                              matsubara_grid=cfg["matsubara_grid"], field_kinetics=cfg["field_kinetics"],
                              la_algorithm=seed["passport"]["acoustic"]["algorithm"],
                              radial_method=seed["passport"]["radial_method"],
                              gauss_orders=cfg.get("gauss_orders", []))
        if "bdd_radial_order" in cfg:
            out["applied"]["bdd_radial_order"] = cfg["bdd_radial_order"]
        rows = {}
        for name, prior, _ in route:
            directory = root/name
            row, digest = _document(directory, "summary.toml")
            _stage(plan, name, row, zero["stages"][name], index["summaries"].get(prior))
            if "zero_steps" in zero:
                rows[name] = row
                if name in _FREE:
                    _free_input(row, rows[prior])
            report = _verify(card, source, directory, root/prior if prior else None, verified_source=old)
            _require(report["summary_sha256"] == digest == index["summaries"][name], "BDD zero changed "+name)
            stages[name] = report
            if name == "free":
                direct = row
                first = _failure(row["metrics"], row["transfer"])
                _require(first == index["first_failure"], "BDD zero first failure")
                actual = _failure(report["result"]["metrics"], report["transfer"])
                out.update(first_failure=first, independent_first_failure=actual, failure_agrees=first == actual,
                           free_steps=1)
            elif name == "replay":
                for key in ("previous_sha256", "causal_sha256", "metrics", "currents", "transfer", "mode_files"):
                    _require(identical(direct[key], row[key]), "BDD zero restart "+key)
                _require(stages["free"]["result"] == report["result"], "BDD zero independent replay")
                out["replayed"] = True
        if mass:
            from .equilibrium_bdd_causal_mass import verify_mass

            out.update(mass_sha256=index["mass_sha256"], mass=verify_mass(root, plan, index))
            if "zero_steps" in zero:
                _chain(root, plan, index, rows, out)
    _require(_document(root, "summary.toml")[1] == index_sha and _document(root, "check.toml")[1] == plan_sha
             and hashlib.sha256(card.read_bytes()).hexdigest() == plan["input_sha256"], "BDD zero changed input")
    _index(root, index, mass=mass, route=route)
    return out


def verify_causal_zero(card: Path, root: Path) -> dict:
    """Сверить маршрут, остановку и повтор первого шага.

    Пять свободных шагов учитываются целиком для диагностики дрейфа.
    Первый отказ по прямой подстановке и первый отказ массы возвращаются
    отдельно. Повтор не увеличивает число шагов.
    """
    try:
        return _read(card, root)
    except (KeyError, IndexError, TypeError, AttributeError, ArithmeticError, np.linalg.LinAlgError) as exc:
        raise ValueError(f"invalid BDD causal zero {exc}") from exc
