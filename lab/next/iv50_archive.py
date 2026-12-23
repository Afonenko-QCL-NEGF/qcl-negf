"""Лабораторный архив двух свежих инжекций для проверенного шага БДД.

Сводка и её внешний SHA-256 нужны при записи и чтении. Остальные файлы
рестарта не входят в архив. Рабочий блок содержит одно кольцо одной позиции.
"""
from __future__ import annotations

import hashlib
import os
import struct
import tempfile
import tomllib
import zlib
from pathlib import Path

import numpy as np

from qcl_negf_results.equilibrium_bdd_area import area_nodes

_FIELDS = ("bdd_fresh_n", "bdd_fresh_p")
_MAGIC = b"QCL-pair-1\0"
_LENGTH = struct.Struct("<Q")


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _layout(summary: Path, expected: str):
    raw = summary.read_bytes()
    _require(hashlib.sha256(raw).hexdigest() == expected, "changed summary")
    t = tomllib.loads(raw.decode())
    _require(t["process"] == "completed" and t["mode_endian"] == "little"
             and t["causal"]["area_format"] == "hermitian-v1", "incompatible pair")
    cfg = t["configuration"]
    r, n, k = cfg["rank"], t["rule"]["length"], cfg["rings"]
    nodes = area_nodes(t)
    _require(nodes and all(type(i) is int and i > 0 for i in (r, n, k)), "axes")
    for field in _FIELDS:
        record = t["mode_files"][field]
        _require(record["element"] == "Float64"
                 and record["shape"] == [r, r, n, k, len(nodes)], "field axes")
    return t, (n, r*r), k, nodes


def _predictor(t, phase):
    rule, passport = t["rule"], t["passport"]
    kt = 1.380649e-23 * passport["lattice_K"] / 1.602176634e-19 / passport["E0_eV"]
    en = (rule["first"] + rule["phase"] + phase + np.arange(rule["length"])) * rule["step"]
    delta = en - t["used_mu"]
    _require(np.isfinite(delta).all() and np.isfinite(kt) and kt > 0, "thermal scale")
    return np.exp(-abs(delta) / kt).astype("<f8")[:, None], (delta <= 0)[:, None]


def _read(stream, n):
    raw = stream.read(n)
    _require(len(raw) == n, "truncated data")
    return raw


def _write_frame(stream, data):
    raw = data.ravel().view("u1").reshape(-1, 8).T.tobytes()
    encoded = zlib.compress(raw, 1)
    stream.write(_LENGTH.pack(len(encoded)))
    stream.write(encoded)


def _read_frame(stream, shape):
    n = 8 * shape[0] * shape[1]
    size, = _LENGTH.unpack(_read(stream, _LENGTH.size))
    _require(0 < size <= n * 2 + 64, "frame length")
    codec = zlib.decompressobj()
    raw = codec.decompress(_read(stream, size), n + 1)
    _require(codec.eof and len(raw) == n and not codec.unused_data, "frame contents")
    return np.frombuffer(raw, "u1").reshape(8, -1).T.copy().view("<u8").reshape(shape)


def _verify_fields(t, digests):
    for name, digest in zip(_FIELDS, digests, strict=True):
        _require(digest.hexdigest() == t["mode_files"][name]["sha256"], "changed " + name)


def pack_pair(source: Path, expected: str, archive: Path) -> str:
    """Записать новый архив и вернуть хеш, необходимый для его открытия."""
    t, shape, rings, nodes = _layout(source / "summary.toml", expected)
    files = [source / (key + ".bin") for key in _FIELDS]
    _require(all(p.is_file() and not p.is_symlink() for p in files), "source paths")
    digests = hashlib.sha256(), hashlib.sha256()
    with tempfile.TemporaryDirectory(dir=archive.parent) as tmp:
        pending = Path(tmp) / "pending"
        with files[0].open("rb") as sn, files[1].open("rb") as sp, pending.open("xb") as out:
            out.write(_MAGIC + bytes.fromhex(expected))
            for node in nodes:
                f, mask = _predictor(t, node["phase"])
                out.write(f.tobytes() + mask.tobytes())
                for _ in range(rings):
                    pair = []
                    for stream, digest in zip((sn, sp), digests, strict=True):
                        raw = _read(stream, 8 * shape[0] * shape[1])
                        digest.update(raw)
                        a = np.frombuffer(raw, "<f8").reshape(shape)
                        _require(np.isfinite(a).all(), "nonfinite source")
                        pair.append(a)
                    a, b = pair
                    x, y = np.where(mask, a, b), np.where(mask, b, a)
                    _write_frame(out, x.astype("<f8", copy=False))
                    _write_frame(out, ((x*f).view("u8") ^ y.view("u8")).astype("<u8", copy=False))
            _require(not sn.read(1) and not sp.read(1), "trailing field data")
            _verify_fields(t, digests)
        with pending.open("rb") as stream:
            checksum = hashlib.file_digest(stream, "sha256").hexdigest()
        os.link(pending, archive)
    return checksum


def restore_pair(summary: Path, expected: str, archive: Path, checksum: str, dest: Path):
    """Восстановить пару в новый каталог. Маркер готовности создаётся последним."""
    t, shape, rings, nodes = _layout(summary, expected)
    _require(not archive.is_symlink(), "archive path")
    digests = hashlib.sha256(), hashlib.sha256()
    with archive.open("rb") as stream:
        _require(hashlib.file_digest(stream, "sha256").hexdigest() == checksum, "archive SHA-256")
        stream.seek(0)
        header = _MAGIC + bytes.fromhex(expected)
        _require(_read(stream, len(header)) == header, "different generation")
        dest.mkdir()
        with (dest / "bdd_fresh_n.bin").open("xb") as sn, (dest / "bdd_fresh_p.bin").open("xb") as sp:
            for _ in nodes:
                f = np.frombuffer(_read(stream, 8 * shape[0]), "<f8")[:, None]
                mask = np.frombuffer(_read(stream, shape[0]), "u1")[:, None]
                _require(((0 <= f) & (f <= 1)).all() and (mask <= 1).all(), "bad predictor")
                for _ in range(rings):
                    x = _read_frame(stream, shape).view("<f8")
                    z = _read_frame(stream, shape)
                    y = ((x*f).view("u8") ^ z).view("f8")
                    for out, digest, a, b in ((sn, digests[0], x, y), (sp, digests[1], y, x)):
                        raw = np.where(mask, a, b).astype("<f8", copy=False).tobytes()
                        digest.update(raw)
                        out.write(raw)
            _require(not stream.read(1), "trailing archive data")
            _verify_fields(t, digests)
        with (dest / "pair.sha256").open("x", encoding="ascii") as marker:
            marker.write(checksum + "\n")
