"""Независимая сверка опор и ведомости пакетного повтора БДД."""
from __future__ import annotations

import hashlib
import math
from pathlib import Path

from .commits import safe_path
from .equilibrium import _require
from .equilibrium_bdd_causal import _header
from .equilibrium_bdd_causal_zero import _index, _options, _route, _stage
from .equilibrium_bdd_charge import _document
from .equilibrium_bdd_checkpoint import _digest, identical
from .equilibrium_bdd_measurement import _array
from .equilibrium_bdd_width_ring import _lineage, _seal, verify_width_ring


def _resources(plan, axes, env):
    r, k = (plan["dimensions"][key] for key in ("rank", "rings"))
    threads = plan["environment"]["julia_threads"]
    n = 2*plan["bdd_layout"]["settings"]["working_nodes"]["applied"]
    batch, block, workers = (axes[key] for key in ("batch", "block", "workers"))
    pairs = r*(r+1)//2
    _require(all(type(x) is int and x > 0 for x in (batch, block, workers))
             and batch <= 48 and block <= pairs and workers <= threads, "BDD batch controls")
    free = plan["zero"]["stages"]["free"]
    matrix = 16*r*r*n*k
    _require(free["storage"]["single_matrix"] == matrix, "BDD batch dimensions")

    def buffers(q):
        shifts = 48//q
        fixed = n*q*(18*shifts+6*block)+pairs
        local = n*q*block*(15+shifts)+4*r*r+40*pairs
        return 16*(fixed+workers*local)+8*n*q

    memory = (free["memory_bytes"]-free["storage"]["kernels"] + max(buffers(24), buffers(48))
              + (4*batch+2)*matrix + (4*batch+30)*(matrix//k))
    disk = 12*matrix+2**20
    expected = {"r": r, "n": n, "nk": k, "batch": batch, "block": block, "workers": workers}
    if "scratch_bytes" in axes:
        expected["scratch_bytes"] = 5*matrix*batch//2
        disk += expected["scratch_bytes"]
    if "position_bytes" in axes:
        expected["position_bytes"] = matrix
        disk += matrix
    _require(identical(axes, expected | {"memory_bytes": memory, "disk_bytes": disk}), "BDD batch axes")
    _require(identical(env["required_memory_bytes"], memory) and identical(env["required_disk_bytes"], disk)
             and identical(env["julia_threads"], threads) and memory <= env["additional_safe_bytes"]
             and disk <= env["available_disk_bytes"], "BDD batch budget")


def _batch_route(plan):
    zero = plan["zero"]
    steps, depth, count = zero.get("reclose_steps", 0), zero["prepare_history"], zero.get("zero_steps", 1)
    _require(type(depth) is int and depth in (0, 3) and (count != 5 or "mass_storage" in zero)
             and ("reclose_steps" not in zero or type(steps) is int and steps >= 3 and depth == 3),
             "BDD batch preparation")
    route = _route(steps, count)
    _require(zero["stages"].keys() == {name for name, _, _ in route}, "BDD batch route")
    for name, prior, positions in route:
        stage = zero["stages"][name]
        _require(stage["previous"] == prior and identical(stage["options"], _options(name, positions, depth, steps)),
                 "BDD batch plan "+name)
    return route


def _generation(root, stage, plan, index, info):
    direct, digest = _document(safe_path(root, stage), "summary.toml")
    previous = index["summaries"][plan["zero"]["stages"][stage]["previous"]]
    _stage(plan, stage, direct, plan["zero"]["stages"][stage], previous)
    _require(info.keys() == {"seconds", "previous_sha256", "summary_sha256", "sha256"}
             and info["summary_sha256"] == digest == index["summaries"][stage]
             and info["previous_sha256"] == previous and type(info["seconds"]) is float
             and math.isfinite(info["seconds"]) and info["seconds"] >= 0, "BDD batch generation")
    expected = {key: data["sha256"] for key, data in direct["mode_files"].items()}
    _require(len(expected) == 12 and identical(info["sha256"], expected), "BDD batch fields")
    return direct


def _free_source(source, free):
    for key in ("rule", "nodes", "radial", "mode_endian"):
        _require(identical(source.get(key), free.get(key)), "BDD batch source "+key)
    _require(type(source["fresh_mu"]) is float and identical(source["fresh_mu"], free["used_mu"])
             and identical(free["used_mu"], free["fresh_mu"]),
             "BDD batch source mu")
    for name in ("n", "p", "U"):
        old = source["mode_files"]["bdd_fresh_"+name]
        new = free["mode_files"]["bdd_used_"+name]
        _digest(old["sha256"])
        _require(identical(old, new), "BDD batch source "+name)


def _sources(root, plan, plan_sha, index, rows):
    """Γ24 берётся из prepared. У прямого шага обе инжекции из одного последнего поколения."""
    for stage, row in rows.items():
        _seal(safe_path(root, stage), row)
    prior = plan["zero"]["stages"]["free"]["previous"]
    if prior == "reclosed":
        folder = safe_path(root, prior)
        source, digest = _document(folder, "summary.toml")
        _require(digest == index["summaries"][prior], "BDD batch reclosed summary")
        _seal(folder, source)
    else:
        source = rows["fine"]
    _require(_lineage(root, prior, index, source) == plan_sha, "BDD batch source plan")
    seed, seed_sha = _document(safe_path(root, "seed"), "summary.toml")
    _require(seed_sha == index["summaries"]["seed"], "BDD batch seed")
    _header(rows["free"], seed, seed_sha, plan=False)
    _free_source(source, rows["free"])


def _strip_stage(root, direct, axes, tile, info):
    r, n, nk = (axes[key] for key in ("r", "n", "nk"))
    pad = direct["rule"]["pad"]
    _require(type(tile) is int and 1 <= tile < n and type(pad) is int and pad > 0
             and identical(direct["rule"]["length"], n) and len(direct["nodes"]) == 48
             and direct["causal"]["area_format"] == "hermitian-v1", "BDD strip grid")
    _digest(info["sha256"])
    _require(identical(info, {"sha256": info["sha256"], "count": 48*((n+tile-1)//tile),
                              "dyson_rows": 48*(n+2*pad)}), "BDD strip coverage")
    arrays = []
    for name in ("bdd_fresh_n", "bdd_fresh_p"):
        entry = direct["mode_files"][name]
        _require(entry["element"] == "Float64" and identical(entry["shape"], [r, r, n, nk, 48]),
                 "BDD strip axes "+name)
        arrays.append(_array(root, name, entry, direct["mode_endian"]))
    # Обходим данные эталона в порядке выдачи полос. Непрерывный срез
    # одного кольца сохраняет исходные байты, включая порядок байтов и знак нуля.
    actual = hashlib.sha256()
    for j in range(48):
        for start in range(0, n, tile):
            for a in arrays:
                for k in range(nk):
                    actual.update(a[:, :, start:start+tile, k, j].reshape(-1, order="F"))
    _require(actual.hexdigest() == info["sha256"], "BDD strip SHA-256")


def verify_causal_batches(zero, directory):
    """Проверить Γ24, ресурсы и совпадение хешей с исходными поколениями.

    При разбиении по энергии сверить охват и хеш обеих свежих инжекций
    в порядке полос. Для проверки физики и остальных массивов траектории
    используйте verify_causal_zero. Повтор не добавляет свободных шагов.
    """
    zero, directory = Path(zero), Path(directory)
    try:
        _require(all(p.is_dir() and not p.is_symlink() for p in (zero, directory)), "BDD batch path")
        record, digest = _document(directory, "summary.toml")
        index, index_sha = _document(zero, "summary.toml")
        plan, plan_sha = _document(zero, "check.toml")
        _require(_index(zero, index, mass=True, route=_batch_route(plan)), "BDD batch reference")
        required = {"axes", "environment", "process", "physical_validation", "index_sha256",
                    "plan_sha256", "versions", "gamma24", "stages", "maxrss_bytes"}
        _require(record.keys() - {"strips"} == required
                 and record["physical_validation"] == "pending" and record["process"] == "completed"
                 and record["index_sha256"] == index_sha and record["plan_sha256"] == plan_sha
                 and identical(record["versions"], plan["versions"]) and plan["versions"]["tree_verified"] is True
                 and type(record["maxrss_bytes"]) is int and record["maxrss_bytes"] > 0, "BDD batch identity")
        _require("position_bytes" not in record["axes"] or "strips" in record, "BDD position without strips")
        _resources(plan, record["axes"], record["environment"])
        stages = record["stages"]
        _require(stages.keys() == {"fine", "free"}, "BDD batch stages")
        if "strips" in record:
            strips = record["strips"]
            _require(strips.keys() == {"tile", "fine", "free"}, "BDD strip stages")
        rows = {name: _generation(zero, name, plan, index, info) for name, info in stages.items()}
        _sources(zero, plan, plan_sha, index, rows)
        if "strips" in record:
            for name, direct in rows.items():
                _strip_stage(safe_path(zero, name), direct, record["axes"], strips["tile"], strips[name])
        rings = record["gamma24"]
        _require(isinstance(rings, list) and len(rings) == record["axes"]["nk"], "BDD batch rings")
        for k, expected in enumerate(rings, 1):
            row = verify_width_ring(zero, directory/f"gamma-24-{k}.bin", stage="prepared", ring=k,
                                    sha256=expected, source_sha256=index["summaries"]["prepared"])
            _require(row["index_sha256"] == index_sha and row["plan_sha256"] == plan_sha, "BDD batch origin")
        for path, name, sha in ((zero, "summary.toml", index_sha), (zero, "check.toml", plan_sha),
                                (directory, "summary.toml", digest)):
            _require(_document(path, name)[1] == sha, "BDD batch changed input")
        result = {"summary_sha256": digest, "index_sha256": index_sha, "plan_sha256": plan_sha,
                  "axes": record["axes"], "gamma24": rings, "stages": stages, "diagnostic_only": True,
                  "physical_validation": "pending", "free_steps_added": 0}
        if "strips" in record:
            result["strips"] = strips
        return result
    except (TypeError, KeyError, IndexError, AttributeError, ArithmeticError) as exc:
        raise ValueError(f"invalid BDD batch record {exc}") from exc
