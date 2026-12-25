"""Байтовая опора для последней короткой полосы и смены поколения БДД."""
from hashlib import sha256

import numpy as np
import pytest

from qcl_negf_results import equilibrium_bdd_batches as batches


@pytest.mark.parametrize(("endian", "dtype"), [("little", "<f8"), ("big", ">f8")])
def test_strip_receipt(tmp_path, monkeypatch, endian, dtype):
    zero, dest = tmp_path/"zero", tmp_path/"batches"
    zero.mkdir()
    dest.mkdir()
    strips, direct = {"tile": 2}, {}
    for offset, stage in enumerate(("fine", "free")):
        root = zero/stage
        root.mkdir()
        files, blocks = {}, []
        for i, name in enumerate(("bdd_fresh_n", "bdd_fresh_p")):
            values = np.arange(48*2*5*4, dtype=float) + 10000*(i+2*offset)
            if not (i or offset):
                values[0] = -0.
            raw = values.astype(dtype).tobytes()
            (root/(name+".bin")).write_bytes(raw)
            files[name] = dict(element="Float64", shape=[2, 2, 5, 2, 48], sha256=sha256(raw).hexdigest())
            # В файле 160 байт на кольцо. Полосы по 2, 2, 1 энергии.
            blocks.append([raw[k:k+160] for k in range(0, len(raw), 160)])
        direct[stage] = dict(mode_files=files, mode_endian=endian, nodes=list(range(48)),
                             rule=dict(length=5, pad=3), causal=dict(area_format="hermitian-v1"))
        sequence = b"".join(source[2*j+k][a:b] for j in range(48)
                            for a, b in ((0, 64), (64, 128), (128, 160)) for source in blocks for k in range(2))
        strips[stage] = dict(count=144, dyson_rows=528, sha256=sha256(sequence).hexdigest())
        if stage == "fine":
            fine = sequence

    record = dict(axes=dict(r=2, n=5, nk=2), environment={}, process="completed", physical_validation="pending",
                  versions={"tree_verified": True}, maxrss_bytes=1, gamma24=["x", "y"], stages=dict(fine={}, free={}),
                  index_sha256="a"*64, plan_sha256="b"*64)
    docs = {(dest, "summary.toml"): (record, "c"*64), (zero, "summary.toml"): ({"summaries": {"prepared": ""}}, "a"*64),
            (zero, "check.toml"): ({"versions": record["versions"]}, "b"*64)}
    monkeypatch.setattr(batches, "_document", lambda *key: docs[key])
    monkeypatch.setattr(batches, "_batch_route", lambda *_: ())
    monkeypatch.setattr(batches, "_sources", lambda *_: None)
    monkeypatch.setattr(batches, "_index", lambda *args, **kw: True)
    monkeypatch.setattr(batches, "_resources", lambda *_: None)
    monkeypatch.setattr(batches, "_generation", lambda root, stage, *args: direct[stage])
    monkeypatch.setattr(batches, "verify_width_ring", lambda *args, **kw: record)
    assert "strips" not in batches.verify_causal_batches(zero, dest)
    record["strips"] = strips
    assert batches.verify_causal_batches(zero, dest)["strips"] == strips
    wrong = [{"tile": True}, {"tile": 5}, {"tile": 1}, {"fine": strips["free"]}]
    for raw in (bytes(8)+fine[8:], fine[:-32], fine[64:128]+fine[:64]+fine[128:]):
        wrong.append({"fine": strips["fine"] | {"sha256": sha256(raw).hexdigest()}})
    for change in ({"count": 143}, {"dyson_rows": 240}, {"count": 144.0}, {"extra": 0}):
        wrong.append({"free": strips["free"] | change})
    for invalid in ({"tile": 2, "fine": strips["fine"]}, *(strips | change for change in wrong)):
        record["strips"] = invalid
        with pytest.raises(ValueError, match="strip"):
            batches.verify_causal_batches(zero, dest)
    record["strips"] = strips
    path = zero/"free/bdd_fresh_p.bin"
    raw = path.read_bytes()
    for broken in (raw[:-8], raw[:-8]+bytes(8)):
        path.write_bytes(broken)
        with pytest.raises(ValueError, match="measurement"):
            batches.verify_causal_batches(zero, dest)
