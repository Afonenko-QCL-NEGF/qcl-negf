"""Проверка Γ одного кольца по фактическим инжекциям подготовленного нуля."""
from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np

from .commits import safe_path
from .equilibrium import _measure, _require
from .equilibrium_bdd_blocks import HermitianBlocks
from .equilibrium_bdd_causal import _SEAL, _header
from .equilibrium_bdd_causal_zero import _match_seed, _options, _stage
from .equilibrium_bdd_charge import _document
from .equilibrium_bdd_checkpoint import _digest, identical
from .equilibrium_bdd_measurement import _array

_GENERATIONS = {"prepared": (24, "base"), "fine": (48, "prepared"), "reclosed": (48, "fine")}


def _seal(root, t):
    seal, sha = _document(root, "causal.toml")
    _require(t["causal_sha256"] == sha and identical(seal, {k: t[k] for k in _SEAL if k in t}),
             "BDD width seal")
    return sha


def _lineage(zero, stage, index, source):
    plan, plan_sha = _document(zero, "check.toml")
    seed, seed_sha = _document(safe_path(zero, "seed"), "summary.toml")
    _require(seed_sha == index["summaries"]["seed"]
             and seed["matsubara"]["continuation"]["status"] == "causal_seed", "BDD width seed")
    _measure(plan["configuration"], plan["passport"], planned=True)
    _match_seed(plan, seed)
    _header(source, seed, seed_sha, plan=False)
    q, previous = _GENERATIONS[stage]
    steps = plan["zero"].get("reclose_steps", 0)
    _require(stage != "reclosed" or (type(steps) is int and steps >= 3 and
             identical(plan["zero"]["prepare_history"], 3)), "BDD width reclosure")
    expected = plan["zero"]["stages"][stage]
    _require(expected["previous"] == previous
             and identical(expected["options"], _options(stage, q, plan["zero"]["prepare_history"], steps)),
             "BDD width plan")
    _stage(plan, stage, source, expected, index["summaries"][previous])
    if stage == "reclosed":
        prior = safe_path(zero, previous)
        fine, digest = _document(prior, "summary.toml")
        _require(digest == source["previous_sha256"], "BDD width reclosure origin")
        _seal(prior, fine)
        _require(_lineage(zero, "fine", index, fine) == plan_sha, "BDD width reclosure plan")
        for key in ("rule", "nodes", "radial", "mode_endian"):
            _require(identical(fine.get(key), source.get(key)), "BDD width reclosure "+key)
        initial = source["preparation"]
        entry = fine["mode_files"]["bdd_fresh_U"]
        _require(identical(initial["initial_mu"], fine["fresh_mu"]) and entry["element"] == "Float64"
                 and identical(entry["shape"], [len(initial["initial_U"])]), "BDD width reclosure state")
        u = _array(prior, "bdd_fresh_U", entry, fine["mode_endian"])
        _require(np.array_equal(u, initial["initial_U"]), "BDD width reclosure U")
    return plan_sha


def _check_sum(path, digest, a, b, k):
    r, _, n, _, q = a.shape
    size = r*r*q*8
    block = max(1, (1 << 20)//size)
    actual = hashlib.sha256()
    left, right = HermitianBlocks(a), HermitianBlocks(b)
    with path.open("rb") as stream:
        _require(stream.seek(0, 2) == n*size, "BDD width length")
        stream.seek(0)
        for start in range(0, n, block):
            end = min(n, start+block)
            raw = stream.read((end-start)*size)
            actual.update(raw)
            # Исходные оси (i,l,e,k,j), в файле Γ быстрее энергии меняется позиция j.
            key = (slice(None), slice(None), slice(start, end), k, slice(None))
            with np.errstate(over="ignore"):
                expected = np.add(a[key], b[key])
            _require(np.isfinite(expected).all() and
                     raw == expected.swapaxes(2, 3).astype(a.dtype, copy=False).tobytes(order="F"),
                     "BDD width packed sum")
            # Для сопряжённой половины знак мнимого нуля после сложения
            # может отличаться от знака после распаковки суммы.
            packed = np.frombuffer(raw, dtype=a.dtype).reshape((r, r, q, 1, end-start), order="F")
            full = HermitianBlocks(packed)[..., 0, :].swapaxes(2, 3)
            _require(full.tobytes(order="F") == (left[key]+right[key]).tobytes(order="F"),
                     "BDD width Hermitian sum")
        _require(not stream.read(1) and actual.hexdigest() == digest, "BDD width SHA-256")
    return n*size


def verify_width_ring(zero, binary, *, stage, ring, sha256, source_sha256):
    """Сверить gamma-{q}-{k}.bin с собственным нулём. Номер кольца начинается с 1.

    sha256 берётся из внешней ведомости ширин, source_sha256 из независимого
    индекса нуля для выбранной роли и поколения. Проверяются два свежих
    массива, без повтора расчёта остальных операторов и физической приёмки.
    """
    zero, binary = Path(zero), Path(binary)
    _digest(sha256)
    _digest(source_sha256)
    _require(stage in _GENERATIONS and type(ring) is int and ring > 0, "BDD width address")
    q, previous = _GENERATIONS[stage]
    _require(binary.name == f"gamma-{q}-{ring}.bin", "BDD width name")
    path = safe_path(binary.parent, binary.name)
    _require(zero.is_dir() and not zero.is_symlink() and path.is_file(), "BDD width paths")
    index, index_sha = _document(zero, "summary.toml")
    root = safe_path(zero, stage)
    _require(root.is_dir() and index["summaries"].get(stage) == source_sha256, "BDD width generation")
    t, source_sha = _document(root, "summary.toml")
    _require(index["process"] == "completed" and index["stage"] == "replay" and index["replayed"] is True
             and index["seed_status"] == "causal_seed" and index["physical_validation"] == "pending"
             and source_sha256 == source_sha
             and t["previous_sha256"] == index["summaries"][previous], "BDD width generation")
    seal_sha = _seal(root, t)
    plan_sha = _lineage(zero, stage, index, t)
    op, dim = t["causal"], t["dimensions"]
    _require(op["area_format"] == "hermitian-v1" and op["mode"] == "neutral" and op["area_rule"] == "midpoint"
             and len(t["nodes"]) == q and ("prepare_steps" in op) == (stage in ("prepared", "reclosed"))
             and op.get("area_refine", False) is (stage == "fine"), "BDD width measure")
    r, n, rings = dim["rank"], t["rule"]["length"], dim["rings"]
    _require(ring <= rings and t["mode_endian"] in ("little", "big"), "BDD width axes")
    arrays, hashes = [], {}
    for kind in ("n", "p"):
        name = "bdd_fresh_"+kind
        entry = t["mode_files"][name]
        _require(entry["element"] == "Float64" and identical(entry["shape"], [r, r, n, rings, q]),
                 "BDD width source "+kind)
        arrays.append(_array(root, name, entry, t["mode_endian"]))
        hashes[kind] = entry["sha256"]
    size = _check_sum(path, sha256, *arrays, ring-1)
    p = t["passport"]
    return {"stage": stage, "ring": ring, "positions": q, "shape": [r, r, n*q], "order": "j+q*(e-1)",
            "area_format": op["area_format"], "mode_endian": t["mode_endian"], "bytes": size,
            "sha256": sha256, "source_sha256": source_sha, "previous_sha256": t["previous_sha256"],
            "fresh_sha256": hashes, "index_sha256": index_sha, "plan_sha256": plan_sha, "causal_sha256": seal_sha,
            "input_sha256": t["input_sha256"], "identities": t["identities"], "rule": t["rule"],
            "k_nm_inv": p["k_nm_inv"][ring-1], "radial_weight": p["radial_weights"][ring-1],
            "device_sha256": p["device_sha256"], "study_sha256": p["study_sha256"],
            "exact": True, "signed_zeros": True, "physical_validation": "pending"}
