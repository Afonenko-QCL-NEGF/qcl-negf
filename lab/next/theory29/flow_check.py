"""Малые таблицы, без доступа к тяжёлым состояниям. На вход подать каталоги возврата."""

import json
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

import numpy as np
from horizon import BASE, ROOT, checked, sha, signed


def rows(sample):
    """Анализатор хранит первую ось как источник, вторую как приёмник."""
    tables, weights, moments = (
        sample["tables"],
        np.array(sample["weights"]),
        sample["moments"],
    )
    b = len(weights)
    assert b in (9, 12) and abs(weights.sum() - 1) < 1e-14
    r = {key: np.array(t["up"]) + np.array(t["down"]) for key, t in tables.items()}
    for v in r.values():
        assert v.shape == (b, b) and np.isfinite(v).all() and v.min() >= 0
    profiles = {
        k: np.array(moments["profiles"][k]["signed"]) * weights for k in ("L", "P")
    }
    counts = {k: a.sum(axis=(0, 1)) for k, a in profiles.items()}
    for k in ("L", "P"):
        np.testing.assert_allclose(
            counts[k], weights * [s[k] for s in moments["phases"]], atol=1e-14
        )
    mass = [weights * [s[k] for s in moments["phases"]] for k in ("Pn", "Lp")]
    np.testing.assert_allclose(*mass, rtol=1e-10, atol=1e-15)
    return r, profiles, counts


def solve(r, counts):
    # Анонимный файл с четырьмя измеренными матрицами и двумя векторами.
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "flow.toml"
        path.write_text(
            "".join(
                f"{key} = {json.dumps(v.tolist())}\n"
                for key, v in (r | counts).items()
                if key != "test"
            )
        )
        command = [
            "julia",
            "--startup-file=no",
            "-O0",
            str(Path(__file__).with_name("reduce.jl")),
            str(BASE / "QCLNEGF.jl/test/support/phase_exchange_probe.jl"),
            str(path),
        ]
        return tomllib.loads(
            subprocess.check_output(command, cwd=ROOT, text=True, timeout=30)
        )


def certify(sample):
    r, profiles, counts = rows(sample)
    ans = solve(r, counts)
    assert ans["status"] == "verified", ans["status"]
    b = len(ans["z"])
    l, p = counts["L"], counts["P"]

    def mix(z):
        return np.minimum(z / l, 1), np.maximum((z - l) / p, 0)

    def transfer(x, y):
        return sum(
            r[a + c] * np.outer(u, v) for a, u in zip("LP", x) for c, v in zip("LP", y)
        )

    def matrix(x):
        return transfer(x, 1 - np.asarray(x))

    def drift(z):
        flow = matrix(mix(z))
        return flow.sum(axis=0) - flow.sum(axis=1)

    m = np.arange(b) % 2
    assert np.max(abs(r["test"] - matrix((1 - 0.01 * (1 - m), 0.01 * m)))) < 1e-9
    witness = sample["original"]["overlap"]["net_by_phase_A_cm2"]
    np.testing.assert_allclose(drift(l), witness, rtol=0, atol=1e-9)
    z = np.asarray(ans["z"])
    z0 = np.asarray(ans["z0"])
    x = mix(z)
    assert min(z) > 0 and min(l + p - z) > 0
    assert abs(z.sum() - 1) < 1e-13 and abs(z0.sum() - 1) < 1e-13
    assert min(ans["sv"]) > 0
    # Второй путь без линеаризации. Старт из пропорционального заполнения.
    check = z0.copy()
    for _ in range(512):
        if np.linalg.norm(drift(check), 1) < 1e-10:
            break
        check += ans["eta"] * drift(check)
        check /= check.sum()
    assert abs(z - check).sum() < 1e-12
    assert np.all(z < l)
    ans["clearance"] = float(min(l - z))
    ans["steps_alternate"] = _
    ans["alternate_delta"] = float(abs(check - z).sum())
    assert np.linalg.norm(drift(z), 1) / (b * ans["m"]) < 2e-13
    # Проверить локальный ранг независимо, разностями по каждому столбцу.
    step = np.minimum.reduce([abs(z - l), l + p - z, z]) * 0.25
    assert min(step) > 1e-12
    j = np.stack(
        [
            (drift(z + e) - drift(z - e)) / (2 * step[i])
            for i, e in enumerate(np.diag(step))
        ],
        axis=1,
    )
    sv = np.linalg.svd(
        np.vstack([j / ans["d"], np.ones(b) / np.sqrt(b)]), compute_uv=False
    )
    np.testing.assert_allclose(sv, ans["sv"], rtol=1e-5, atol=1e-11)

    def profile(c):
        return sum(profiles[k] @ t for k, t in zip("LP", c))

    ref, simple, both = [profile(mix(v)) for v in (l, z0, z)]
    ans["compared_to_scalar"] = float(abs(both - simple).sum())
    ans["redistribution"] = float(abs(z - z0).sum())
    ans["min_scaled_sv"] = min(ans["sv"])
    ans["condition"] = max(ans["sv"]) / min(ans["sv"])
    ans["profile_change_bound"] = float(abs(z - z0).sum())
    assert ans["compared_to_scalar"] <= ans["profile_change_bound"] + 1e-13
    ans["tau_abs"] = float(np.max(abs(x[0] - 1) + x[1]))
    return ans, np.stack((ref, simple, both))


def analyze(directory):
    root = Path(directory)
    source = signed(root / "result/point.json")
    assert (root / "outcome").read_text().strip() == "0"
    doc = checked(json.loads(source.read_text()))
    old = signed(
        BASE
        / "drift29/flow"
        / ("cross2e" + doc["model"][0].lower())
        / "result/point.json"
    )
    assert doc["source"] == sha(old)
    assert doc["origin"] == json.loads(old.read_text())["sources"]["overlap"]
    profiles = []
    for key in ("F", "C0"):
        sample = doc["stages"][key]
        assert sample["summary"] == doc["origin"][key]
        r, p = certify(sample)
        profiles.append(p)
        print(
            doc["model"], key, {k: v for k, v in r.items() if not isinstance(v, list)}
        )
    print(doc["model"], "L1(z,k)", abs(profiles[0] - profiles[1]).sum(axis=(1, 2)))


if __name__ == "__main__":
    for directory in sys.argv[1:]:
        analyze(directory)
