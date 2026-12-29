"""Проверка одной причинной подстановки БДД с исходной карточкой и нижней линией."""
from __future__ import annotations

import math
from pathlib import Path
import re

import numpy as np

from .equilibrium import _EPS, _measure, _require, _same, _values, verify_equilibrium
from .equilibrium_bdd_area import area_nodes
from .equilibrium_bdd_blocks import HermitianBlocks, verify_transfer
from .equilibrium_bdd_causal_direct import causal_direct, root_iterations
from .equilibrium_bdd_charge import _document
from .equilibrium_bdd_checkpoint import _digest, identical
from .equilibrium_bdd_energy_groups import verify_groups
from .equilibrium_bdd_floor import CONTOUR_METRICS, FLOOR_METRICS
from .equilibrium_bdd_frozen import verify_frozen
from .equilibrium_bdd_measurement import _array
from .equilibrium_bdd_potential import trace_header, verify_trace
from .equilibrium_bdd_root import potential_factors, root_arrays
from .equilibrium_bdd_sources import source_controls, source_input, source_potential
from .equilibrium_bdd_storage import verify_plan_storage
from .equilibrium_bdd_width import width_controls

_SCHEMA_V1 = "qcl-bdd-causal/v1"
_SCHEMA = "qcl-bdd-causal/v2"
_SEAL = ("schema", "causal", "restart_sha256", "identities", "mode_files", "mode_endian",
         "rule", "used_mu", "fresh_mu", "metrics", "versions", "previous_sha256", "nodes", "radial",
         "currents", "preparation", "transfer", "frozen", "potential_factors", "source_preparation",
         "energy_groups", "contour", "potential_trace")
_METRICS = {"I", "H", "L1", "rP", "mean", "dU", "wn", "wp", "width", "psd", "kms", "jump", "window", "roots"}


def _rule(base, m):
    _require(type(m) is int and m in (1, 2, 4), "BDD causal subdivisions")
    return dict(base, first=base["first"]*m, length=base["length"]*m, pad=base["pad"]*m,
                step=base["step"]/m, y=base["y"]*m)


def _radial_rule(t, cfg):
    """Грани в κ, узлы в κ². Положительные веса нормированы внутри каждого кольца."""
    enabled = "area_order" in t["causal"] and "bdd_radial_order" in cfg
    _require(("radial" in t) == enabled, "BDD causal radial presence")
    if not enabled:
        return
    a = t["radial"]
    order, nk = cfg["bdd_radial_order"], cfg["rings"]
    _require(type(order) is int and 1 <= order <= 128 and set(a) == {"order", "nodes", "weights", "faces"}
             and identical(a["order"], order), "BDD causal radial order")
    faces = _values(t["bdd_layout"]["axes"]["k"]["faces_t"], (nk+1,))
    _require(faces[0] == 0 and np.all(np.diff(faces) > 0), "BDD causal radial cells")
    _same(t["bdd_applied"]["radial"]["faces"], faces, "BDD causal radial operator")
    _same(a["faces"], np.sqrt(faces), "BDD causal radial faces")
    x, w = np.polynomial.legendre.leggauss(order)
    weights = _values(a["weights"], (order,))
    nodes = _values(a["nodes"], (order, nk))
    _require(np.all(weights > 0) and abs(weights.sum()-1.) <= 64*_EPS
             and np.all((faces[:-1] < nodes) & (nodes < faces[1:])), "BDD causal radial domain")
    _same(weights, w/2, "BDD causal radial weights", atol=128*_EPS)
    _same(nodes, faces[:-1]+.5*(1+x[:, None])*np.diff(faces), "BDD causal radial nodes",
          atol=64*_EPS*np.diff(faces))


def _boundary(op):
    if "drive_boundary" not in op:
        return "window"
    _require(op["mode"] == "driven" and op["drive_boundary"] in ("window_paired", "shared", "shared_paired"),
             "BDD invalid drive boundary")
    return op["drive_boundary"]


def _drive(t, src, nodes):
    """Смещение периода в узлах текущей меры. Знак определяет карточка."""
    op = t["causal"]
    boundary = _boundary(op)
    if op["mode"] != "driven":
        _require(not {"drive_shift", "voltage", "prepare_charge", "prepare_kinetic", "prepare_constrained"} & op.keys(),
                 "BDD unexpected drive at zero")
        return set()
    cfg, seed = src["configuration"], src["matsubara"]["continuation"]
    shift = cfg["field_stride"]*src["bdd_layout"]["axes"]["contour"]["stride"]
    m = op["subdivisions"]
    _require(nodes and op.get("area_format") == "hermitian-v1" and op.get("area_rule") == "midpoint"
             and op.get("limiter") == "continuous" and op.get("verify_transfer") is True
             and not {"area_refine", "width_mix", "prepare_steps", "thermal_scattering"} & op.keys(),
             "BDD driven quadrature")
    _require(type(m) is int and m in (1, 2, 4) and type(shift) is int and shift == seed["shift"]
             and 0 < abs(shift) < seed["rule"]["length"]
             and type(op.get("drive_shift")) is int and op["drive_shift"] == m*shift
             and type(op.get("voltage")) is float and op["voltage"] == m*shift*t["rule"]["step"]
             and op["voltage"] == seed["voltage"], "BDD driven field shift")
    fields = {"drive_shift", "voltage"}
    if boundary != "window":
        fields.add("drive_boundary")
    if "prepare_charge" in op:
        _require(op["prepare_charge"] is True, "BDD invalid charge control")
        fields.add("prepare_charge")
    if "prepare_kinetic" in op:
        _require(op["prepare_kinetic"] is True and boundary == "shared_paired" and "prepare_charge" not in op,
                 "BDD invalid kinetic control")
        fields.add("prepare_kinetic")
    if "prepare_constrained" in op:
        _require(op["prepare_constrained"] is True and boundary == "shared_paired"
                 and op.get("limiter") == "continuous" and not {"prepare_charge", "prepare_kinetic"} & op.keys(),
                 "BDD invalid constrained control")
        fields.add("prepare_constrained")
    return fields


def _drive_previous(old, new):
    previous, current = _boundary(old), _boundary(new)
    if old["mode"] == "driven":
        _require(new["mode"] == "driven" and old["drive_shift"] == new["drive_shift"]
                 and old["voltage"] == new["voltage"] and previous == current, "BDD changed drive on restart")
    if new["mode"] == "driven":
        _require(old.get("area_format") == "hermitian-v1" and
                 (old["mode"] in ("free", "driven") or
                  (old["mode"] == "neutral" and old.get("prepare_metric") == "root")),
                 "BDD driven step requires a packed free step or root")


def _energy_groups(t, *, plan):
    _require(("energy_groups" in t) == (t["schema"] == _SCHEMA and not plan),
             "BDD causal energy groups presence")
    if "energy_groups" in t:
        axes, op = t["bdd_layout"]["axes"], t["causal"]
        h = op["subdivisions"]*axes["contour"]["stride"]
        shifts = [m*h for m in axes["la"]["shifts"]] + [t["rule"]["pad"]]
        verify_groups(t["energy_groups"], t["passport"], t["rule"]["length"],
                      op.get("drive_shift", 0), shifts)


def _header(t, src, digest, *, plan):
    trace_header(t, plan=plan)
    _require(t["schema"] in (_SCHEMA_V1, _SCHEMA) and t["restart_sha256"] == digest
             and t["physical_validation"] == "pending" and t["discrete_stationary"] is False
             and t["process"] == ("checked" if plan else "completed"), "BDD causal origin")
    for key in ("input_sha256", "identities", "configuration", "channels", "dimensions", "bdd_layout",
                "passport", "bdd_applied", "mode_endian", "source_identity", "execution_options"):
        _require(identical(t[key], src[key]), "BDD causal "+key)
    versions = t["versions"]
    if src["matsubara"]["continuation"].get("status") == "causal_seed":
        _require(versions["julia"] == src["toolchain"]["julia_version"]
                 and all(t["toolchain"].get(k) == src["toolchain"].get(k)
                         for k in ("julia_version", "project_sha256", "manifest_sha256")),
                 "BDD causal seed toolchain")
    _require(versions["tree_verified"] is True
             and all(re.fullmatch("[0-9a-f]{40}", versions[key]) for key in ("core_revision", "core_git_tree_sha1"))
             and all(versions["runner"][k] == t["source_identity"]["runner"][k] for k in ("uuid", "version")),
             "BDD causal versions")
    op = t["causal"]
    fields = {"subdivisions", "mode", "interpolation"}
    contour = "contour_charge" in op
    _require(("contour" in t) == (contour and not plan)
             and (op.get("prepare_metric") in CONTOUR_METRICS) == (contour and op.get("mode") == "neutral"),
             "BDD contour report presence")
    if contour:
        fields.add("contour_charge")
        _require(t["schema"] == _SCHEMA and op["contour_charge"] is True
                 and op["mode"] in ("neutral", "free") and "previous_sha256" in t
                 and op.get("area_rule") == "midpoint" and "area_order" in op
                 and not {"thermal_scattering", "width_mix", "area_refine"} & op.keys(),
                 "BDD contour controls")
    compare = "compare_refinement" in op
    _require(("frozen" in t) == (compare and not plan), "BDD frozen refinement presence")
    if compare:
        fields.add("compare_refinement")
        _require(op["compare_refinement"] is True and op.get("area_refine") is True,
                 "BDD frozen refinement controls")
        if not plan:
            f = t["frozen"]
            shape = (t["dimensions"]["cells"],)
            delta = _values(f["fine"], shape)-_values(f["coarse"], shape)
            _require(set(f) == {"mu", "U", "fine", "coarse", "L1"} and type(f["mu"]) is float
                     and math.isfinite(f["mu"]) and type(f["L1"]) is float and f["L1"] >= 0
                     and abs(math.fsum(map(abs, delta))-f["L1"]) <= 1e-12, "BDD frozen refinement")
            _values(f["U"], shape)
    if width_controls(t, plan=plan):
        fields.update(("prepare_steps", "prepare_history"))
        if "prepare_metric" in op:
            fields.add("prepare_metric")
    if "limiter" in op:
        fields.add("limiter")
    if "thermal_scattering" in op:
        fields.add("thermal_scattering")
        _require(op["thermal_scattering"] == "real" and op.get("mode") == "neutral",
                 "BDD thermal scattering")
    nodes = area_nodes(t)
    _radial_rule(t, src["configuration"])
    if nodes and op["mode"] == "free" and src["matsubara"]["continuation"].get("status") == "causal_seed":
        _require(op.get("verify_transfer") is True, "BDD causal seed requires transfer at zero")
    fields.update(_drive(t, src, nodes))
    verify_transfer(t, nodes, plan=plan)
    fields.update(source_controls(t, src, plan=plan))
    if nodes:
        if "area_format" in op:
            _require(op["area_format"] == "hermitian-v1", "BDD area format")
            fields.add("area_format")
        if "verify_transfer" in op:
            fields.add("verify_transfer")
        fields.add("area_order")
        if "area_refine" in op:
            fields.add("area_refine")
        if "width_mix" in op:
            fields.add("width_mix")
        if "area_rule" in op:
            fields.update(("area_rule", "area_stencil"))
    _require(set(op) == fields and op["interpolation"] in ("linear", "hermite5")
             and op["mode"] in ("neutral", "free", "driven") and (op["mode"] == "neutral" or "previous_sha256" in t),
             "BDD causal controls")
    if "previous_sha256" in t:
        _digest(t["previous_sha256"])
    m = op["subdivisions"]
    base = src["matsubara"]["continuation"]["rule"]
    _require(identical(t["rule"], _rule(base, m)), "BDD causal grid")
    _energy_groups(t, plan=plan)
    layout = dict(dimensions=src["dimensions"], working_nodes=base["length"], pad=base["pad"])
    storage = verify_plan_storage(t, layout, causal=m)
    flow = "flow_buffers" in storage["field_storage"]
    _require(("currents" in t) == (flow and not plan), "BDD causal flow presence")
    if plan:
        _require(not {"mode_files", "metrics", "causal_sha256", "used_mu", "fresh_mu"} & t.keys(),
                 "BDD causal check has output")
    return storage


def _arrays(root, t, *, field_probe=None):
    seal, sha = _document(root, "causal.toml")
    # Смешанный вход B или D не является обычным свободным шагом или рестартом.
    _require(("field_probe" in t) == (field_probe is not None) and identical(t.get("field_probe"), field_probe),
             "BDD field probe identity")
    keys = (*_SEAL, "field_probe") if field_probe is not None else _SEAL
    _require(t["causal_sha256"] == sha and identical(seal, {k: t[k] for k in keys if k in t}),
             "BDD causal seal")
    _require(type(t["used_mu"]) is float and identical(t["fresh_mu"], t["used_mu"]), "BDD causal mu")
    metrics = t["metrics"]
    if potential_factors(t, metrics) is not None:
        _require(t["causal"]["mode"] == "neutral" and "nodes" in t,
                 "BDD potential factors outside neutral quadrature")
    _require(set(metrics) == _METRICS
             and all(type(v) is float and math.isfinite(v) for k, v in metrics.items() if k != "roots"),
             "BDD causal metrics")
    root_iterations(t)
    d = t["dimensions"]
    z, r, k, n = d["cells"], d["rank"], d["rings"], t["rule"]["length"]
    files = t["mode_files"]
    prepared = "prepare_steps" in t["causal"]
    sources = "source_steps" in t["causal"]
    _require(len(files) == 12+prepared+2*sources and {p.stem for p in root.glob("*.bin")} == set(files),
             "BDD causal file set")

    def load(name, shape, kind):
        key = "bdd_"+name
        record = files[key]
        _require(identical(record["shape"], list(shape)) and record["element"] == kind, "BDD causal shape "+key)
        return _array(root, key, record, t["mode_endian"])

    q = len(area_nodes(t))
    shape = (r, r, n, k, q) if q else (r, r, n, k)

    def state(prefix, names):
        out = {}
        for name in names:
            if name != "h" and t["causal"].get("area_format") == "hermitian-v1":
                out[name] = HermitianBlocks(load(prefix+name, shape, "Float64"))
            else:
                out[name] = load(prefix+name, shape, "ComplexF64")
        out["U"] = load(prefix+"U", (z,), "Float64")
        return out

    used, fresh = state("used_", "rnph"), state("fresh_", "np")
    data = {key: load(key, (z, k), "Float64") for key in ("T", "D", "I", "FA")}
    if prepared:
        data["width"] = load("width", (n*q, r*(r+1)//2, k), "Float64")
    if sources:
        source_potential(t, used, fresh)
        data["candidate"] = {key: load("candidate_"+key, shape, "ComplexF64") for key in ("n", "p")}
    if t["causal"].get("prepare_metric") == "root":
        root_arrays(t, used, fresh, data)
    if "potential_trace" in t:
        verify_trace(t["passport"], t["potential_trace"], metrics["roots"], t["used_mu"],
                     used["U"], fresh["U"], np.sum(data["I"], axis=1))
    if t["causal"].get("prepare_metric") in CONTOUR_METRICS:
        last = t["preparation"]["log"][-1]
        _require(identical(t["used_mu"], last["mu"]) and np.array_equal(used["U"], last["U"]),
                 "BDD contour prepared input")
    return used, fresh, data


def _causal_usage(t, origin):
    """Мера первого переноса зависит от реальной размерности предыдущего состояния."""
    if "method_usage" not in t:
        return
    op = t["causal"]
    interpolation = "linear" if origin == "seed" else op["interpolation"]
    expected = dict(input=origin, interpolation=interpolation,
                    limiter=op.get("limiter", "dyadic") if interpolation == "hermite5" else "unused",
                    radial_order=t.get("radial", {}).get("order", 0),
                    charge="contour" if op.get("contour_charge") else "direct")
    if op.get("area_order", 0):
        expected["area_stencil"] = 5 if origin == "centres" else op.get("area_stencil", 5)
    _require(identical(t["method_usage"].get("causal"), expected), "BDD causal method usage")


def _previous(root, t, src, digest):
    _require(("previous_sha256" in t) == (root is not None), "BDD causal previous step required")
    if root is None:
        _causal_usage(t, "seed")
        return None
    earlier, sha = _document(root, "summary.toml")
    _require(t["previous_sha256"] == sha, "BDD causal previous SHA-256")
    _header(earlier, src, digest, plan=False)
    for k in ("schema", "versions", "rule"):
        _require(identical(earlier[k], t[k]), "BDD causal changed "+k)
    _require(earlier["causal"]["interpolation"] == t["causal"]["interpolation"],
             "BDD causal changed interpolation")
    _require(earlier["causal"].get("limiter") == t["causal"].get("limiter"),
             "BDD causal changed limiter")
    _require(("currents" in earlier) == ("flow_buffers" in t["environment"]["field_storage"]),
             "BDD causal changed flow")
    _drive_previous(earlier["causal"], t["causal"])
    old, new = earlier["causal"], t["causal"]
    if "contour_charge" in old or "contour_charge" in new:
        _require(new.get("contour_charge") is True
                 and (old.get("contour_charge") is True or old["mode"] == new["mode"] == "neutral")
                 and old.get("area_order") == new["area_order"], "BDD changed contour measure")
    before, after = area_nodes(earlier), area_nodes(t)
    _causal_usage(t, "area" if before else "centres")
    transition = not before and bool(after) and t["causal"]["mode"] == "neutral"
    if t["causal"].get("area_refine"):
        _require(before and len(after) == 2*len(before), "BDD causal expected doubled quadrature")
    else:
        _require(transition or identical(before, after), "BDD causal changed quadrature")
    _require(before or "width_mix" not in t["causal"], "BDD mixing requires previous quadrature")
    _require(before or "prepare_steps" not in t["causal"], "BDD preparation requires previous quadrature")
    if before:
        _require(identical(earlier.get("radial"), t.get("radial")), "BDD causal changed radial rule")
        _require(earlier["causal"].get("area_rule") == t["causal"].get("area_rule")
                 and earlier["causal"].get("area_stencil") == t["causal"].get("area_stencil"),
                 "BDD causal changed quadrature options")
    inputs, state, _ = _arrays(root, earlier)
    if "frozen" in t:
        f = t["frozen"]
        _require(identical(f["mu"], earlier["fresh_mu"]) and np.array_equal(f["U"], state["U"]),
                 "BDD frozen refinement state")
    if "preparation" in t:
        p = t["preparation"]
        _require(identical(p["initial_mu"], earlier["fresh_mu"]) and np.array_equal(p["initial_U"], state["U"]),
                 "BDD preparation previous state")
    if "source_preparation" in t:
        p = t["source_preparation"]
        _require(identical(p["initial_mu"], earlier["fresh_mu"]) and np.array_equal(p["initial_U"], state["U"]),
                 "BDD source preparation previous state")
    if "width_mix" in t["causal"]:
        state = dict(state, previous=inputs)
    return dict(state, mu=earlier["fresh_mu"])


def _verify(card, source, step, restart, *, verified_source=None, observer=None):
    _require(not source.is_symlink() and not step.is_symlink()
             and (restart is None or not restart.is_symlink()), "BDD causal symbolic link")
    src, digest = _document(source, "summary.toml")
    planned = step.is_file()
    directory, name = (step.parent, step.name) if planned else (step, "summary.toml")
    t, signature = _document(directory, name)
    storage = _header(t, src, digest, plan=planned)
    state = _previous(restart, t, src, digest)
    old = verify_equilibrium(card, source) if verified_source is None else verified_source
    _require(old["summary_sha256"] == digest, "BDD causal source changed")
    origin = old["continuation"]
    _require(origin["checkpoint"] or (origin["status"] in ("budget", "causal_seed")
             and origin.get("scope") == "measurement_only"), "BDD causal source checkpoint")
    if origin["status"] == "causal_seed":
        _require(origin["zero_replay"]["agrees"] and origin["lower_free_count"] == 8,
                 "BDD causal lower replay")
    out = dict(kind="bdd_causal_plan" if planned else "bdd_causal_step", diagnostic_only=True,
               physical_validation="pending", source_sha256=digest, summary_sha256=signature, storage=storage,
               source_status=old["continuation"]["status"], controls=t["causal"], rule=t["rule"])
    if "radial" in t:
        out["radial"] = t["radial"]
    if not planned:
        used, fresh, data = _arrays(step, t)
        if "energy_groups" in t:
            out["energy_groups"] = t["energy_groups"]
        if "frozen" in t:
            out["frozen"] = t["frozen"]
        if "transfer" in t:
            out["transfer"] = t["transfer"]
        if "preparation" in t:
            state = dict(state, prepared_width=data.pop("width"))
            out["preparation"] = t["preparation"]
        if "source_preparation" in t:
            state = source_input(t, state, used, data.pop("candidate"))
            out["source_preparation"] = t["source_preparation"]
        if state is not None and t["causal"]["mode"] in ("free", "driven"):
            # Полевой перенос разрешает только проверяемое перераспределение
            # обеих инжекций. Входной потенциал остаётся прежним.
            corrected = any(t["causal"].get(k) for k in ("prepare_charge", "prepare_kinetic", "prepare_constrained"))
            keys = ("U",) if corrected else ("U", "n", "p")
            for key in keys:
                x, y = used[key], state[key]
                _require(x.shape == y.shape, "BDD causal free axes")
                if x.ndim == 5:
                    for j in range(x.shape[4]):
                        for k in range(x.shape[3]):
                            index = (..., k, j)
                            _require(np.array_equal(x[index], y[index]), "BDD causal free "+key)
                    continue
                x, y = x.reshape(-1, order="F"), y.reshape(-1, order="F")
                for start in range(0, len(x), 2**18):
                    sl = slice(start, start+2**18)
                    _require(np.array_equal(x[sl], y[sl]), "BDD causal free "+key)
        files = {k: _array(source, k, src["mode_files"][k], src["mode_endian"])
                 for k in ("bdd_frame", "bdd_diagonal", "bdd_links", "bdd_lower")}
        measure = _measure(src["configuration"], src["passport"])
        out.update(checked_arrays=len(t["mode_files"]), used_mu_E0=t["used_mu"],
                   result=causal_direct(src, t, measure, files, state, used, fresh, data, observer=observer))
        if t["causal"].get("prepare_kinetic"):
            out["result"]["unverified"].extend(("kinetic_linear_solver", "kinetic_bound_optimizer"))
        if "source_preparation" in t:
            if len(t["source_preparation"]["log"]) > 1:
                out["result"]["unverified"].append("source_intermediate_maps")
            if t["causal"]["source_history"] > 0:
                out["result"]["unverified"].append("source_history_optimizer")
        if "potential_factors" in t:
            out["potential_factors"] = t["potential_factors"]
        if "potential_trace" in t:
            out["potential_trace"] = t["potential_trace"]
            out["result"]["root_search"]["checked_potential_steps"] = len(t["potential_trace"])
        if "potential_trace" in t or any("potential_trace" in r for r in t.get("preparation", {}).get("log", [])):
            out["result"]["unverified"].append("intermediate_potential_green_functions")
        if "potential_factors" in t or any("potential_factors" in r for r in t.get("preparation", {}).get("log", [])):
            out["result"]["unverified"].append("intermediate_potential_steps")
        if "frozen" in t:
            out["result"]["frozen"] = verify_frozen(src, t, measure, files, state)
        if "preparation" in t:
            out["result"]["unverified"].append("intermediate_width_updates")
            if t["causal"].get("prepare_metric") == "root":
                out["result"]["unverified"].append("intermediate_root_sources_and_rejected_trials")
            elif "prepare_metric" in t["causal"]:
                out["result"]["unverified"].append("intermediate_thermal_injection_norms")
            if t["causal"].get("prepare_metric") in FLOOR_METRICS:
                out["result"]["unverified"].append("intermediate_kinetic_gram_denominators")
            if t["causal"].get("prepare_metric") == "guarded":
                out["result"]["unverified"].append("intermediate_guard_thermal_evaluations")
    _require(_document(directory, name)[1] == signature and _document(source, "summary.toml")[1] == digest
             and (restart is None or _document(restart, "summary.toml")[1] == t["previous_sha256"]),
             "BDD causal source changed")
    return out


def verify_causal_step(card: Path, source: Path, step: Path, *, restart: Path | None = None) -> dict:
    """Сверить план TOML или один результат, включая привязку к предыдущей подстановке."""
    try:
        return _verify(card, source, step, restart)
    except (KeyError, IndexError, TypeError, AttributeError, ArithmeticError, np.linalg.LinAlgError) as exc:
        raise ValueError(f"invalid BDD causal step {exc}") from exc
