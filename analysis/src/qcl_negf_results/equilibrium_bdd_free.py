"""Независимая подстановка на последовательности сохранённых входов БДД."""
from __future__ import annotations

import hashlib
import tomllib

from .commits import safe_path
from .equilibrium import _read_modes, _require
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_history import last_free_step
from .equilibrium_bdd_replay import _replay


def _index(root, t, summary_sha256, steps):
    raw = safe_path(root, "index.toml").read_bytes()
    index = tomllib.loads(raw.decode())
    _require(set(index) == {"schema", "summary_sha256", "input_sha256", "steps", "files"}
             and index["schema"] == "qcl-bdd-free/v1"
             and index["summary_sha256"] == summary_sha256
             and index["input_sha256"] == t["input_sha256"], "BDD free source")
    _require(steps and identical(index["steps"], steps), "BDD free steps")
    names = {f"bdd_free_{i}_{key}" for i in steps[:-1] for key in "rnphU"}
    _require(index["files"].keys() == names
             and {p.stem for p in root.glob("*.bin")} == names, "BDD free files")
    for name in names:
        meta = index["files"][name]
        template = t["mode_files"]["bdd_used_"+name[-1]]
        _require(set(meta) == {"element", "shape", "sha256"}
                 and all(identical(meta[k], template[k]) for k in ("shape", "element")),
                 "BDD free metadata "+name)
    return dict(mode_endian=t["mode_endian"], mode_files=index["files"]), hashlib.sha256(raw).hexdigest()


def replay_free(root, t, cfg, measure, files, summary_sha256):
    """От проверенной контрольной точки через все free до обычного used/fresh."""
    f = t["matsubara"]["continuation"]
    rows = [r for r in f["history"] if r["mode"] == "free"]
    steps = [r["step"] for r in rows]
    index, digest = _index(root, t, summary_sha256, steps)
    _require(f["checkpoint"] and steps[0] > 1 and steps == list(range(steps[0], len(f["history"])+1)),
             "BDD free sequence")

    def state(step):
        if step == steps[-1]:
            return {k: files["bdd_used_"+k] for k in "rnphU"}
        return {k: _read_modes(root, index, f"bdd_free_{step}_{k}",
                               files["bdd_used_"+k].shape, real=k == "U") for k in "rnphU"}

    # fresh текущего шага становится used следующего. Сверяем первое звено
    # от prepared, чтобы не допустить подстановки целой посторонней траектории.
    previous, measured = {}, []
    used = {k: files["bdd_prepared_"+k] for k in "rnphU"}
    for row, step in zip([f["history"][steps[0]-2], *rows[:-1]], steps, strict=True):
        fresh = state(step)
        frame = files | {"bdd_used_"+k: v for k, v in used.items()} | {"bdd_fresh_"+k: v for k, v in fresh.items()}
        replay = _replay(t, cfg, measure, frame, row=row, previous=previous)
        if row["mode"] == "free":
            _require(last_free_step(row, replay)["agrees"], "BDD free decision")
            measured.append(dict(step=row["step"], **replay))
        used = fresh
    last = _replay(t, cfg, measure, files, previous=previous)
    measured.append(dict(step=steps[-1], **{k: v for k, v in last.items() if k != "vertex"}))
    return last, dict(index_sha256=digest, summary_sha256=summary_sha256, input_sha256=t["input_sha256"],
                      rings=cfg["rings"], rank=cfg["rank"], target=cfg["free_steps"], rows=measured)
