"""Независимая сверка малых матриц и профилей диагностического отклика."""

import hashlib
import json
import math
import tomllib
from pathlib import Path

import numpy as np


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(sample):
    base = sample["base"]
    a = np.array(base["profile"])
    c, g, b = (np.asarray(sample[k]) for k in ("C", "G", "b"))
    assert c.shape == g.shape == (11, 11)
    assert np.isfinite(g).all() and np.isfinite(c).all()
    assert max(sample["err_profile"], sample["err_r"]) < 1e-9
    d = c.sum(axis=0)
    w, u, n = (np.asarray(sample[k]) for k in ("w", "U", "N"))
    assert abs(w @ u / w.sum()) < 1e-12
    target = np.array(sample["target"])
    assert abs(target.sum() - 1) < 1e-12
    np.testing.assert_allclose(
        np.array(sample["B"]) @ u,
        sample["lambda"] * (target * sample["sheet"] / w - n),
        atol=1e-12,
        rtol=1e-12,
    )
    singular = np.linalg.svd(c, compute_uv=False)
    np.testing.assert_allclose(singular, sample["s"], atol=1e-14)
    out = {"condition": float(singular[0] / singular[-1]) if singular[-1] > 0 else None}
    for key in ("base", "number", "spatial", "optimal"):
        case = sample[key]
        if "c" in case:
            h = np.asarray(case["c"])
            assert abs(base["Q"] + d @ h) < 1e-13
            if key == "number":
                assert np.ptp(h) == 0
            elif key == "spatial":
                assert singular[-1] > np.sqrt(np.finfo(float).eps) * singular[0]
                assert np.linalg.norm(a + c @ h - target) < 1e-13
            elif key == "optimal":
                # Проверяем минимум решением окаймлённой системы, без базиса ядра.
                system = np.block([[g, d[:, None]], [d[None, :], np.zeros((1, 1))]])
                expected = np.linalg.solve(system, np.r_[-b, -base["Q"]])[:-1]
                np.testing.assert_allclose(h, expected, rtol=1e-6, atol=1e-16)
                z = np.linalg.svd(d[None, :])[2][1:, :]
                ev = np.linalg.eigvalsh(z @ g @ z.T)
                assert ev[0] > 1e-8 * ev[-1] > 0
            wr = math.sqrt(max(0.0, base["W"] ** 2 + 2 * h @ b + h @ g @ h))
            assert abs(wr - case["wr"]) < 1e-15
        if "profile" not in case:
            assert case["reason"] in ("rank", "empty", "bounds")
            out[key] = {"skip": case["reason"]}
            continue
        if key != "base":
            assert case["floor"] >= 0 and case["step"] <= 0.1
            assert np.linalg.norm(a + c @ h - case["profile"]) < 1e-12
            assert abs(wr - case["W"]) < 1e-12
        q = math.fsum(case["profile"]) - 1
        drift = math.fsum(case["next_profile"]) - (1 + q)
        assert abs(case["Q"] - q) < 2e-15 and abs(case["D"] - drift) < 3e-15
        out[key] = {
            "Q": q,
            "D": drift,
            "W": case["W"],
            "rP": case["m"]["rP"],
            "verdict": case.get("reason", "input"),
            "internal": bool(max(abs(q), abs(drift)) <= 1e-11),
        }
    return out


def main(root):
    batch = root / "batch"
    path = batch / "metrics.toml"
    signed = batch / "receipt.sha256"
    assert signed.read_text() == digest(path) + "  metrics.toml\n"
    suite = tomllib.loads((root / "suite.toml").read_text())
    assert suite["receipt"] == digest(signed)
    m = tomllib.loads(path.read_text())
    assert m["diagnostic_only"] and m["physical_validation"] == "pending"
    assert m["app"] == suite["app"] and m["versions"] == suite["versions"]
    assert m["versions"]["tree_verified"]
    assert m["instrument"] == digest(root.parent / "phase_profile_probe.jl")
    assert m["probe"] == digest(root.parent / "probe.jl")
    for tag in "HC":
        obj = m[tag]
        if obj["status"] != "completed":
            print(json.dumps({tag: obj["reason"]}, ensure_ascii=False))
            continue
        assert max(obj["relative"].values()) < 1e-10
        assert abs(obj["observed"] - obj["result"]["base"]["Q"]) < 1e-12
        print(json.dumps({tag: verify(obj["result"])}, allow_nan=False))


if __name__ == "__main__":
    main(Path("result"))
