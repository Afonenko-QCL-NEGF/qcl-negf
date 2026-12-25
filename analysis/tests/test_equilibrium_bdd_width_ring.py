"""Два порядка квадратуры, независимый байтовый эталон и подмены кольца Γ."""
import tomllib

import numpy as np
import pytest
import test_equilibrium_bdd_export as sample
import test_equilibrium_bdd_storage as storage
from qcl_negf_results import equilibrium_bdd_width_ring as width
from qcl_negf_results.equilibrium_bdd_causal import _rule
from qcl_negf_results.equilibrium_bdd_causal_zero import _controls
from test_equilibrium_bdd_causal_zero import _publish, _seed

exported = sample.exported
plans = storage.plans


def test_lineage(exported, plans, tmp_path):
    _, plan, index = _seed(exported, plans, tmp_path, stopped=False)
    t = tomllib.loads((tmp_path/"seed/summary.toml").read_text())
    stage = plan["zero"]["stages"]["fine"]
    index["summaries"]["prepared"] = "a"*64
    t.update(schema="qcl-bdd-causal/v1", process="completed", restart_sha256=index["summaries"]["seed"],
             rule=_rule(t["matsubara"]["continuation"]["rule"], 2), causal=_controls(stage["options"]),
             versions=plan["versions"], previous_sha256="a"*64, currents={},
             nodes=[{"phase": (j+.5)/48-.5, "weight": 1./48} for j in range(48)])
    t["environment"].update(field_storage=stage["storage"], required_memory_bytes=stage["memory_bytes"],
                            required_disk_bytes=stage["disk_bytes"])
    assert width._lineage(tmp_path, "fine", index, t) == sample._sha((tmp_path/"check.toml").read_bytes())
    t["rule"]["first"] -= 1
    with pytest.raises(ValueError, match="grid"):
        width._lineage(tmp_path, "fine", index, t)
    t["rule"]["first"] += 1
    t["passport"]["interfaces_nm"].append(42.)
    with pytest.raises(ValueError, match="passport"):
        width._lineage(tmp_path, "fine", index, t)


@pytest.mark.parametrize(("stage", "q", "endian"), [
    ("prepared", 24, "little"), ("fine", 48, "big"), ("reclosed", 48, "little"),
])
def test_width(tmp_path, stage, q, endian, monkeypatch):
    # Проверка большого плана и геометрии вынесена в test_lineage.
    monkeypatch.setattr(width, "_lineage", lambda *_: "d"*64)
    root = tmp_path/stage
    root.mkdir()
    dtype = "<f8" if endian == "little" else ">f8"
    files = {}
    shape = (2, 2, 3, 2, q)
    a = np.arange(np.prod(shape), dtype=float).reshape(shape)
    b = .25*a
    a[0, 0, 0, 1, 0] = b[0, 0, 0, 1, 0] = -0.
    for name, values in (("bdd_fresh_n", a), ("bdd_fresh_p", b)):
        raw = values.astype(dtype).tobytes(order="F")
        (root/(name+".bin")).write_bytes(raw)
        files[name] = {"element": "Float64", "shape": list(shape), "sha256": sample._sha(raw)}
    op = {"area_format": "hermitian-v1", "mode": "neutral", "area_rule": "midpoint"}
    op.update({"area_refine": True} if stage == "fine" else {"prepare_steps": 6})
    seal = {"mode_files": files, "causal": op, "rule": {"length": 3}, "mode_endian": endian,
            "nodes": list(range(q)), "previous_sha256": "a"*64, "identities": {}}
    passport = {"device_sha256": "f"*64, "study_sha256": "2"*64,
                "k_nm_inv": [.1, .2], "radial_weights": [.4, .6]}
    t = dict(seal, input_sha256="e"*64, dimensions={"rank": 2, "rings": 2}, passport=passport,
             causal_sha256=_publish(root, seal, "causal.toml"))
    source = _publish(root, t)
    summaries = {"base": "a"*64, "prepared": "a"*64, "fine": "a"*64, stage: source}
    index = {"process": "completed", "stage": "replay", "replayed": True, "seed_status": "causal_seed",
             "physical_validation": "pending", "summaries": summaries}
    _publish(tmp_path, index)
    binary = tmp_path/f"gamma-{q}-2.bin"
    blocks = [(a[:, :, e, 1, j]+b[:, :, e, 1, j]).astype(dtype).tobytes(order="F")
              for e in range(3) for j in range(q)]
    raw = b"".join(blocks)
    binary.write_bytes(raw)
    args = {"stage": stage, "ring": 2, "sha256": sample._sha(raw), "source_sha256": source}

    def check(**changes):
        return width.verify_width_ring(tmp_path, binary, **(args | changes))

    result = check()
    assert result["exact"] and result["signed_zeros"] and result["shape"] == [2, 2, 3*q]
    assert result["k_nm_inv"] == .2 and result["radial_weight"] == .6
    assert result["bytes"] == len(raw) and result["physical_validation"] == "pending"
    for change in ({"ring": 1}, {"ring": True}, {"stage": "free"}, {"source_sha256": "b"*64},
                   {"sha256": "c"*64}, {"stage": "prepared" if stage == "fine" else "fine"}):
        with pytest.raises(ValueError):
            check(**change)
    other = tmp_path/f"gamma-{q}-1.bin"
    other.write_bytes(raw)
    with pytest.raises(ValueError, match="width packed sum"):
        width.verify_width_ring(tmp_path, other, **(args | {"ring": 1}))
    energy_first = b"".join(blocks[e*q+j] for j in range(q) for e in range(3))
    for wrong in (raw[:-8], raw*2, b"".join(blocks[1:]+blocks[:1]), bytes(8)+raw[8:],
                  raw[:-32]+blocks[1], energy_first):
        binary.write_bytes(wrong)
        with pytest.raises(ValueError, match="width (length|packed sum)"):
            check(sha256=sample._sha(wrong))
    binary.write_bytes(raw)
    for name in files:
        path = root/(name+".bin")
        original = path.read_bytes()
        path.write_bytes(bytes(16)+original[16:])
        with pytest.raises(ValueError, match="measurement SHA-256"):
            check()
        path.write_bytes(original)
    _publish(root, dict(seal, previous_sha256="b"*64), "causal.toml")
    with pytest.raises(ValueError, match="width seal"):
        check()
    index["summaries"][stage] = "c"*64
    _publish(tmp_path, index)
    with pytest.raises(ValueError, match="width generation"):
        check()


def test_imaginary_signed_zero(tmp_path):
    # Противоположные знаки дают +0 при сложении и сверху, и снизу.
    # Распаковка верхнего нуля даёт -0 внизу, как в строгом сравнении Julia.
    a = np.zeros((2, 2, 1, 1, 1))
    b = a.copy()
    b[1, 1, 0, 0, 0] = -0.
    raw = a.tobytes()
    path = tmp_path/"gamma.bin"
    path.write_bytes(raw)
    with pytest.raises(ValueError, match="Hermitian sum"):
        width._check_sum(path, sample._sha(raw), a, b, 0)


def test_last_short_batch(tmp_path):
    # 42 энергии в полном блоке при лимите 1 МиБ, одна в остатке.
    a = np.arange(8*8*43*48, dtype=float).reshape((8, 8, 43, 1, 48), order="F")
    b = a*.5
    raw = b"".join((a[:, :, e, 0, :]+b[:, :, e, 0, :]).tobytes(order="F") for e in range(43))
    path = tmp_path/"gamma.bin"
    path.write_bytes(raw)
    assert width._check_sum(path, sample._sha(raw), a, b, 0) == len(raw)
    wrong = raw[:-8]+bytes(8)
    path.write_bytes(wrong)
    with pytest.raises(ValueError, match="width packed sum"):
        width._check_sum(path, sample._sha(wrong), a, b, 0)
