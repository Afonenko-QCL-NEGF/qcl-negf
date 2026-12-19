"""Приём локального возврата. Квитанция не доказывает выход процесса планировщика."""
from __future__ import annotations

import hashlib
from pathlib import Path
import tomllib

from .equilibrium import _require
from .equilibrium_bdd_history import field_history


def describe(path: Path):
    raw = path.read_bytes()
    item = tomllib.loads(raw.decode())
    f = item["matsubara"]["continuation"]
    cfg = item["configuration"]
    _require(item["process"] == "completed", "BDD incomplete process")
    counters = field_history(f, cfg, item["passport"]["E0_eV"]) if f.get("history") else {}
    return dict(summary_sha256=hashlib.sha256(raw).hexdigest(),
                solver_status=f["status"], solver_screen=f.get("screen", {}),
                restart_sha256=item.get("restart_sha256"), checkpoint_sha256=f.get("checkpoint_sha256"),
                zero=dict(charge_passed=f.get("bridge", {}).get("free_zero", {}).get("charge_passed")),
                free_target=cfg["free_steps"], free_count=f["free_count"],
                numerical_free_count=counters.get("numerical_free_count", 0),
                first_imbalance=counters.get("first_imbalance"))
