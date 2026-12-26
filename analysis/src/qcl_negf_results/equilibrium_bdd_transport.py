"""Компактный вход следующего шага из проверенного полного нуля БДД."""
from __future__ import annotations

import hashlib
from pathlib import Path
import shutil
import tempfile

from .commits import safe_path
from .equilibrium import _require
from .equilibrium_bdd_causal import verify_causal_step
from .equilibrium_bdd_causal_mass import verify_mass_step
from .equilibrium_bdd_charge import _document
from .equilibrium_bdd_checkpoint import _digest

_SCHEMA = "qcl-negf-bdd-transport/v1"
_FRESH = ("bdd_fresh_n", "bdd_fresh_p", "bdd_fresh_U")


def _check_file(path: Path, expected: str) -> None:
    _require(path.is_file() and not path.is_symlink(), "BDD transport file "+path.name)
    with path.open("rb") as stream:
        _require(hashlib.file_digest(stream, "sha256").hexdigest() == expected,
                 "BDD transport SHA-256 "+path.name)


def _check_destination(dest: Path, *inputs: Path) -> None:
    _require(not dest.exists() and not dest.is_symlink() and dest.parent.is_dir()
             and not any(p.is_symlink() for p in dest.absolute().parents)
             and not any(dest.resolve().is_relative_to(root.resolve()) for root in inputs),
             "BDD transport destination")


def pack_causal_transport(card: Path, source: Path, step: Path, dest: Path, *, restart: Path) -> str:
    """Проверить полный шаг GL2 и вернуть внешний SHA-256 новой квитанции.

    source — каталог опоры causal_seed, restart — полный предшественник
    step. Обе свежие инжекции и U копируются без преобразования. Для
    смешивания с использованными инжекциями нужен полный исходный шаг.
    """
    _require(restart is not None and step.is_dir() and not card.is_symlink(),
             "BDD transport requires a full step and predecessor")
    _check_destination(dest, source, step, restart)
    checked = verify_causal_step(card, source, step, restart=restart)
    row, summary = _document(step, "summary.toml")
    _require(checked["kind"] == "bdd_causal_step" and checked["source_status"] == "causal_seed"
             and checked["summary_sha256"] == summary and checked["source_sha256"] == row["restart_sha256"],
             "BDD transport origin")
    op, files = row["causal"], row["mode_files"]
    _require(op.get("area_format") == "hermitian-v1" and "width_mix" not in op
             and row.get("radial", {}).get("order") == 2
             and all(len(files[k]["shape"]) == 5 for k in _FRESH[:2]),
             "BDD transport requires packed GL2 without mixing")
    count = checked["checked_arrays"]
    expected_count = 12+int("prepare_steps" in op)+2*int("source_steps" in op)
    _require(count == len(files) == expected_count, "BDD transport array count")
    _require(all(set(record) == {"element", "shape", "sha256"} for record in files.values()),
             "BDD transport array metadata")
    mass = safe_path(step, "mass")
    if mass.exists():
        _, stamp = _document(mass, "summary.toml")
        verify_mass_step(step, row, step_sha256=summary, mass_sha256=stamp)

    digests = dict(summary_sha256=summary, source_sha256=checked["source_sha256"],
                   input_sha256=row["input_sha256"], causal_sha256=row["causal_sha256"])
    for digest in digests.values():
        _digest(digest)
    receipt = (f'schema = "{_SCHEMA}"\n'
               + "".join(f'{k} = "{v}"\n' for k, v in digests.items())
               + f"verified_arrays = {count}\n").encode("ascii")
    signature = hashlib.sha256(receipt).hexdigest()
    expected = {"summary.toml": summary, "causal.toml": row["causal_sha256"],
                **{name+".bin": files[name]["sha256"] for name in _FRESH}}
    # Только после сверки всех копий каталог получает окончательное имя.
    with tempfile.TemporaryDirectory(prefix=".bdd-transport-", dir=dest.parent) as tmp:
        output = Path(tmp)/"transport"
        output.mkdir()
        for name, digest in expected.items():
            path = safe_path(step, name)
            _check_file(path, digest)
            with path.open("rb") as reader, (output/name).open("xb") as writer:
                shutil.copyfileobj(reader, writer, length=2**20)
        (output/"transport.toml").write_bytes(receipt)
        expected["transport.toml"] = signature
        _require({p.name for p in output.iterdir()} == expected.keys(), "BDD transport file set")
        for name, digest in expected.items():
            _check_file(output/name, digest)
            if name != "transport.toml":
                _check_file(safe_path(step, name), digest)
        _check_file(card, row["input_sha256"])
        _check_file(source/"summary.toml", row["restart_sha256"])
        _check_file(restart/"summary.toml", row["previous_sha256"])
        _check_destination(dest, source, step, restart)
        output.rename(dest)
    return signature
