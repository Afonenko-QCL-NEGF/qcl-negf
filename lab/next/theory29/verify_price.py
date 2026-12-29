"""Проверка прогноза по окаймлённой системе без построения базиса ядра."""

import json
import tomllib
from pathlib import Path

import numpy as np
from verify_profile import digest


def verify(r, old):
    g = (np.array(r["probes"]) - old["base"]["D"]) / r["step"]
    np.testing.assert_allclose(g, r["g"], atol=5e-9, rtol=1e-6)
    d, b, G = [np.array(old[key]) for key in ("d", "b", "G")]
    K = np.block([[G, d[:, None]], [d[None, :], np.zeros((1, 1))]])
    v = np.linalg.solve(K, np.r_[r["g"], 0])[:-1]
    tau = np.sqrt(v @ r["g"])
    base = r["base"]
    wmin = old["optimal"]["wr"]
    reach = np.sqrt(base["W"] ** 2 - wmin**2) * tau
    Dmin = base["D"] + np.dot(r["g"], old["optimal"]["c"])
    cost = np.hypot(wmin, Dmin / tau)
    fit = r["fit"]
    np.testing.assert_allclose(
        [tau, reach, cost], [fit["tau"], fit["reach"], fit["cost"]], rtol=1e-7
    )
    out = {
        "cost_ratio": float(cost / base["W"]),
        "reach": float(reach),
        "Dmin": float(Dmin),
        "check": max(map(abs, r["errors"])),
    }
    for key in ("bounded", "exact"):
        y = r[key]
        if y["reason"] in ("same", "bounds"):
            out[key] = y["reason"]
            continue
        c = np.array(y["c"])
        assert abs(base["Q"] + d @ c) < 1e-12
        assert abs(y["Q"] - y["Qpred"]) < 1e-12
        assert abs(sum(y["next_profile"]) - 1 - y["Q"] - y["D"]) < 1e-13
        assert abs(sum(y["profile"]) - 1 - y["Q"]) < 1e-13
        w = np.sqrt(base["W"] ** 2 + 2 * c @ b + c @ G @ c)
        assert abs(y["W"] - w) < 1e-12
        delta = np.clip(Dmin, -0.95 * reach, 0.95 * reach) if key == "bounded" else Dmin
        z = np.asarray(old["optimal"]["c"]) - (delta / tau**2) * v
        np.testing.assert_allclose(z, c, atol=1e-13, rtol=1e-6)
        assert abs(y["Dpred"] - (Dmin - delta)) < 1e-12
        out[key] = {k: y[k] for k in ("W", "D", "Q", "Dpred", "Wpred", "reason")}
    return out


if __name__ == "__main__":
    root = Path("result")
    path = root / "batch/metrics.toml"
    signed = root / "batch/receipt.sha256"
    assert signed.read_text() == digest(path) + "  metrics.toml\n"
    suite = tomllib.loads((root / "suite.toml").read_text())
    assert suite["receipt"] == digest(signed)
    m = tomllib.loads(path.read_text())
    assert m["diagnostic_only"] and m["physical_validation"] == "pending"
    assert m["app"] == suite["app"] and m["versions"] == suite["versions"]
    assert m["versions"]["tree_verified"] and m["probe"] == digest(Path("probe.jl"))
    old = Path("../t29profile1/result/batch/metrics.toml")
    assert (
        digest(old)
        == "e46656241c298adbbf843fd96e069f1552708867ae7bb21dfd7830e900228bf1"
    )
    original = tomllib.loads(old.read_text())
    for tag in "HC":
        obj = m[tag]
        if obj["status"] != "completed":
            print(json.dumps({tag: obj["reason"]}, ensure_ascii=False))
            continue
        assert m["price"] == digest(Path("phase_price_probe.jl"))
        assert obj["summary"] == original[tag]["summary"]
        print(
            json.dumps(
                {tag: verify(obj["result"], original[tag]["result"])}, allow_nan=False
            )
        )
