"""Независимая сверка серии причинных подстановок с общим источником БДД."""
from __future__ import annotations

from collections.abc import Sequence
from copy import deepcopy
from dataclasses import dataclass
import hashlib
import math
from pathlib import Path
import stat

import numpy as np

from .equilibrium import _require, verify_equilibrium
from .equilibrium_bdd_causal import _arrays, _header, _previous, _verify
from .equilibrium_bdd_charge import _document
from .equilibrium_bdd_checkpoint import _digest, identical


@dataclass(frozen=True)
class CausalStage:
    """Один завершённый выход, его ожидаемая подпись и имя более раннего родителя."""

    name: str
    directory: Path
    summary_sha256: str
    restart: str | None = None


_TIMES = {"elapsed_seconds", "solve_seconds", "solve_gc_seconds"}
_COUNTERS = {"maxrss_bytes", "solve_allocated_bytes"}
_MEMORY = {"additional_safe_bytes", "available_memory_bytes", "cgroup_memory_current_bytes",
           "physical_memory_bytes", "resident_bytes"}


def _stamp(path):
    info = path.lstat()
    _require(stat.S_ISREG(info.st_mode), "BDD series regular file "+path.name)
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


class _Evidence:
    """Вся история одного вызова. Внешние отметки об успешной проверке не принимаются."""

    def __init__(self):
        self.files = {}
        self.roots = {}

    def add(self, path, digest):
        _digest(digest)
        item = digest, _stamp(path)
        _require(self.files.setdefault(path, item) == item, "BDD series changed file "+path.name)

    def input_file(self, path, digest):
        self.add(path, digest)
        with path.open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        _require(actual == digest, "BDD series input SHA-256 "+path.name)

    def report(self, root, expected, *, seed=False):
        _require(root.is_dir() and not root.is_symlink(), "BDD series directory or symbolic link")
        resolved = root.resolve()
        _require(resolved not in self.roots, "BDD series repeated directory")
        self.add(root/"summary.toml", expected)
        t, signature = _document(root, "summary.toml")
        _require(signature == expected, "BDD series summary SHA-256")
        binaries = set()
        for name, row in t["mode_files"].items():
            filename = name+".bin"
            _require(Path(filename).name == filename, "BDD series array name")
            binaries.add(filename)
            self.add(root/filename, row["sha256"])
        self.roots[resolved] = root, binaries
        if seed:
            state = t["matsubara"]["continuation"]
            for kind in ("diagnostic", "checkpoint"):
                key = kind+"_sha256"
                if key in state:
                    self.add(root/("bdd_"+kind+".toml"), state[key])
        else:
            self.add(root/"causal.toml", t["causal_sha256"])
        return t

    def finish(self):
        for resolved, (root, binaries) in self.roots.items():
            _require(root.is_dir() and not root.is_symlink() and root.resolve() == resolved
                     and {f.name for f in root.glob("*.bin")} == binaries, "BDD series changed directory")
        for path, (digest, before) in self.files.items():
            _require(_stamp(path) == before, "BDD series changed file "+path.name)
            with path.open("rb") as stream:
                actual = hashlib.file_digest(stream, "sha256").hexdigest()
            _require(actual == digest and _stamp(path) == before, "BDD series changed SHA-256 "+path.name)


def _same_run(a, b):
    """Исключить из сравнения только измеренное время и динамические счётчики памяти."""
    if a.keys() != b.keys() or a["environment"].keys() != b["environment"].keys():
        return False

    def same_except(left, right, skip):
        return all(identical(left[k], right[k]) for k in left.keys() - skip)

    for t in (a, b):
        for k in _TIMES & t.keys():
            if type(t[k]) is not float or not math.isfinite(t[k]) or t[k] < 0:
                return False
        for row, fields in ((t, _COUNTERS), (t["environment"], _MEMORY)):
            if any(type(row[k]) is not int or row[k] < 0 for k in fields & row.keys()):
                return False
    return (same_except(a, b, _TIMES | _COUNTERS | {"environment"})
            and same_except(a["environment"], b["environment"], _MEMORY))


def _repeat(stage, row, src, digest, restart, original):
    # Строго тот же родитель, печать, файлы и численные результаты. Доступную память
    # и реальные подписи проверяем для этого экземпляра независимо от первого.
    storage = _header(row, src, digest, plan=False)
    _previous(restart, row, src, digest)
    _arrays(stage.directory, row)
    _require(identical(storage, original["storage"]), "BDD series repeat storage")
    out = deepcopy(original)
    out["summary_sha256"] = stage.summary_sha256
    return out


def _series(card, source, stages, source_sha256, author_inputs, reuse_repeats):
    _require(type(reuse_repeats) is bool and len(stages) > 0, "BDD series arguments")
    evidence = _Evidence()
    src = evidence.report(source, source_sha256, seed=True)
    evidence.input_file(card, src["input_sha256"])
    passport = src["passport"]
    evidence.input_file(card.parent/src["configuration"]["study"], passport["study_sha256"])
    expected = passport["author_inputs"]
    _require(len(author_inputs) == len(expected), "BDD series author inputs")
    for path, row in zip(author_inputs, expected, strict=True):
        _require(path.name == row["name"], "BDD series author input name")
        evidence.input_file(path, row["sha256"])

    # Прямая сверка seed, включая реальную сетку, выполняется один раз для всего дерева.
    old = verify_equilibrium(card, source)
    _require(old["summary_sha256"] == source_sha256, "BDD series changed seed")
    results, directories, candidates, repeats = {}, {}, {}, {}
    versions = None
    for stage in stages:
        _require(isinstance(stage, CausalStage) and isinstance(stage.name, str) and stage.name
                 and stage.name not in results, "BDD series stage name")
        row = evidence.report(stage.directory, stage.summary_sha256)
        parent = stage.restart
        _require(row["restart_sha256"] == source_sha256, "BDD series different seed")
        if parent is None:
            _require("previous_sha256" not in row, "BDD series missing parent")
        else:
            _require(isinstance(parent, str) and parent in results
                     and row.get("previous_sha256") == results[parent]["summary_sha256"],
                     "BDD series parent SHA-256")
        if versions is None:
            versions = row["versions"]
        _require(identical(versions, row["versions"]), "BDD series different versions")
        prior = directories.get(parent)
        key = parent, row["causal_sha256"]
        previous = candidates.get(key)
        if previous is not None and _same_run(previous[1], row):
            name = previous[0]
            report = _repeat(stage, row, src, source_sha256, prior, results[name])
            repeats[stage.name] = name
        else:
            report = _verify(card, source, stage.directory, prior, verified_source=old)
            if (reuse_repeats and prior is not None and row["causal"]["mode"] == "free"
                    and row.get("transfer", {}).get("passed") is True
                    and row["transfer"].get("correction") is False
                    and not any(row["causal"].get(k) for k in ("prepare_charge", "prepare_kinetic",
                                                               "prepare_constrained"))):
                candidates[key] = stage.name, row
        _require(report["summary_sha256"] == stage.summary_sha256 and report["source_sha256"] == source_sha256,
                 "BDD series changed stage")
        directories[stage.name] = stage.directory
        results[stage.name] = report
    evidence.finish()
    return dict(kind="bdd_causal_series", diagnostic_only=True, physical_validation="pending",
                source=old, stages=results, repeated_from=repeats)


def verify_causal_series(card: Path, source: Path, stages: Sequence[CausalStage], *,
                         source_sha256: str, author_inputs: Sequence[Path], reuse_repeats: bool = True) -> dict:
    """Проверить связанные выходы в порядке зависимостей без доверия к прежним запускам.

    SHA-256 относятся к summary.toml из внешней описи. Исходные файлы авторов
    передаются в порядке passport.author_inputs. Родитель каждого рестарта должен
    быть в серии. Точные повторы от одного родителя остаются отдельными отчётами,
    их происхождение указано в repeated_from. Физическая приёмка не выполняется.
    """
    try:
        return _series(card, source, tuple(stages), source_sha256, tuple(author_inputs), reuse_repeats)
    except (OSError, KeyError, IndexError, TypeError, AttributeError, ArithmeticError, np.linalg.LinAlgError) as exc:
        raise ValueError(f"invalid BDD causal series {exc}") from exc
