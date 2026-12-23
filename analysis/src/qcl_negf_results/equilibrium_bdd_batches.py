"""Независимая сверка опор и ведомости пакетного повтора БДД."""
from __future__ import annotations

import math
from pathlib import Path

from .commits import safe_path
from .equilibrium import _require
from .equilibrium_bdd_causal_zero import _index, _stage
from .equilibrium_bdd_charge import _document
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_width_ring import verify_width_ring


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
    _require(identical(axes, {"r": r, "n": n, "nk": k, "batch": batch, "block": block, "workers": workers,
                                  "memory_bytes": memory, "disk_bytes": disk}), "BDD batch axes")
    _require(identical(env["required_memory_bytes"], memory) and identical(env["required_disk_bytes"], disk)
             and identical(env["julia_threads"], threads) and memory <= env["additional_safe_bytes"]
             and disk <= env["available_disk_bytes"], "BDD batch budget")


def _generation(root, stage, plan, index, info):
    direct, digest = _document(safe_path(root, stage), "summary.toml")
    previous = index["summaries"]["prepared" if stage == "fine" else "fine"]
    _stage(plan, stage, direct, plan["zero"]["stages"][stage], previous)
    _require(info.keys() == {"seconds", "previous_sha256", "summary_sha256", "sha256"}
             and info["summary_sha256"] == digest == index["summaries"][stage]
             and info["previous_sha256"] == previous and type(info["seconds"]) is float
             and math.isfinite(info["seconds"]) and info["seconds"] >= 0, "BDD batch generation")
    expected = {key: data["sha256"] for key, data in direct["mode_files"].items()}
    _require(len(expected) == 12 and identical(info["sha256"], expected), "BDD batch fields")


def verify_causal_batches(zero, directory):
    """Проверить Γ24, ресурсы и совпадение хешей с исходными поколениями.

    Для отдельной проверки физики и массивов эталонной траектории
    используйте verify_causal_zero. Повтор не добавляет свободных шагов.
    """
    zero, directory = Path(zero), Path(directory)
    try:
        _require(all(p.is_dir() and not p.is_symlink() for p in (zero, directory)), "BDD batch path")
        record, digest = _document(directory, "summary.toml")
        index, index_sha = _document(zero, "summary.toml")
        plan, plan_sha = _document(zero, "check.toml")
        _require(_index(zero, index, mass=True), "BDD batch reference")
        _require(record.keys() == {"axes", "environment", "process", "physical_validation", "index_sha256",
                                   "plan_sha256", "versions", "gamma24", "stages", "maxrss_bytes"}
                 and record["physical_validation"] == "pending" and record["process"] == "completed"
                 and record["index_sha256"] == index_sha and record["plan_sha256"] == plan_sha
                 and identical(record["versions"], plan["versions"]) and plan["versions"]["tree_verified"] is True
                 and type(record["maxrss_bytes"]) is int and record["maxrss_bytes"] > 0, "BDD batch identity")
        _resources(plan, record["axes"], record["environment"])
        stages = record["stages"]
        _require(stages.keys() == {"fine", "free"}, "BDD batch stages")
        for stage, info in stages.items():
            _generation(zero, stage, plan, index, info)
        rings = record["gamma24"]
        _require(isinstance(rings, list) and len(rings) == record["axes"]["nk"], "BDD batch rings")
        for k, expected in enumerate(rings, 1):
            row = verify_width_ring(zero, directory/f"gamma-24-{k}.bin", stage="prepared", ring=k,
                                    sha256=expected, source_sha256=index["summaries"]["prepared"])
            _require(row["index_sha256"] == index_sha and row["plan_sha256"] == plan_sha, "BDD batch origin")
        for path, name, sha in ((zero, "summary.toml", index_sha), (zero, "check.toml", plan_sha),
                                (directory, "summary.toml", digest)):
            _require(_document(path, name)[1] == sha, "BDD batch changed input")
        return {"summary_sha256": digest, "index_sha256": index_sha, "plan_sha256": plan_sha,
                "axes": record["axes"], "gamma24": rings, "stages": stages, "diagnostic_only": True,
                "physical_validation": "pending", "free_steps_added": 0}
    except (TypeError, KeyError, IndexError, AttributeError, ArithmeticError) as exc:
        raise ValueError(f"invalid BDD batch record {exc}") from exc
