"""Проверки на малых сводках. python3 -B lab/next/theory29/horizon.py"""

import csv
import hashlib
import json
from itertools import combinations
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
BASE = ROOT / ".build/next"
Q_LIM = 1e-10
B_LIM = 5e-5


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def signed(path, name="receipt"):
    directory = path.parent
    if not (directory / name).is_file() and (directory.parent / name).is_file():
        directory = directory.parent
    manifest = (directory / name).read_text().splitlines()
    hashes = {
        k.removeprefix("./"): h for h, k in (s.split(maxsplit=1) for s in manifest)
    }
    assert hashes[str(path.relative_to(directory))] == sha(path)
    return path


def forecast(q):
    """Точное решение минимакса в вещественной арифметике по всем тройкам."""
    assert len(q) == 8
    best = max(
        abs(q[j] - ((k - j) * q[i] + (j - i) * q[k]) / (k - i)) / 2
        for i, j, k in combinations(range(len(q)), 3)
    )

    # Независимый контроль на пересечениях прямых верхней и нижней оболочек.
    def radius(slope):
        b = [v - i * slope for i, v in enumerate(q)]
        return (max(b) - min(b)) / 2

    check = min(radius((q[j] - q[i]) / (j - i)) for i, j in combinations(range(8), 2))
    assert abs(best - check) < 1e-19
    return {
        "first": q[0],
        "last": q[-1],
        "start_d": q[1] - q[0],
        "max_Q": max(map(abs, q)),
        "error8": q[-1] - q[0] - 7 * (q[1] - q[0]),
        "constant": radius(0),
        "affine": best,
    }


def profiles(h, c):
    x, y = h["profile"], c["profile"]
    gap = sum(abs(a - b) for a, b in zip(x, y, strict=True))
    sheet = abs(h["N"] - 1) + abs(c["N"] - 1)
    assert max(abs(sum(s["profile"]) - s["N"]) for s in (h, c)) < 1e-11
    return gap, gap - sheet - 2 * Q_LIM


def checked(doc):
    assert doc["verified"] and not doc["accepted"] and doc["diagnostic_only"]
    return doc


def read_archive():
    index = BASE / "review29/points.csv"
    assert (
        sha(index) == "96bed7ed7f162bd49171c09dd6f352511c6a2922b5eea7f62dd8969dc88a639f"
    )
    seen = set()
    for r in csv.DictReader(index.read_text().splitlines()):
        if not int(r["k"]):
            continue
        p = ROOT / r["file"]
        assert sha(p) == r["sha256"] and r["sha256"] not in seen
        seen.add(r["sha256"])
        new = r["series"] == "10399"
        if new:
            signed(p)
        else:
            name = "receipt" if (p.parent / "receipt").is_file() else "verified.sha256"
            signed(p, name)
            m = json.loads(signed(p.parent / "map.json", name).read_text())
            assert any(row["sha256"] == r["sha256"] for row in m["points"])
        t = checked(json.loads(p.read_bytes()))
        a = t["identity"]
        assert (
            a["versions"]["tree_verified"]
            and a["versions"]["core_revision"] == r["solver"]
        )
        assert a["temperature_K"] == 140 and a["lo_steps"] == 64 and a["offgrid"] == 3
        assert t["h"] == int(r["k"]) and t["summaries"]["Z"] == r["Z"]
        assert (
            a["field_rule"]["gamma_degree"] == 7
            and a["field_rule"]["transfer"] == "resolved"
        )
        yield "10399" if new else "older", t


def summarize(points):
    counts = {
        "points": 0,
        "pairs": 0,
        "z_only": 0,
        "sheet": 0,
        "shape": 0,
        "shape_sheet": 0,
        "last_shape": 0,
        "last_direct": 0,
        "arms": 0,
        "gap_power": 0,
        "pass_charge": 0,
        "low_residual": 0,
        "low_residual_bad": 0,
        "first_QD": 0,
        "fail_after": 0,
        "fail_affine": 0,
        "extrapolated_error": 0,
        "passes": 0,
    }
    gaps, last = [], []
    for t in points:
        counts["points"] += 1
        H, C = [t["stages"][key]["steps"] for key in "HC"]
        for arm in (H, C):
            q = [s["N"] - 1 for s in arm]
            f = forecast(q)
            counts["arms"] += 1
            counts["fail_affine"] += f["affine"] > Q_LIM
            counts["extrapolated_error"] += abs(f["error8"]) > Q_LIM
            first_ok = max(abs(f["first"]), abs(f["start_d"])) <= 1e-11
            counts["first_QD"] += first_ok
            counts["fail_after"] += first_ok and f["max_Q"] > Q_LIM
            counts["passes"] += f["max_Q"] <= Q_LIM
        for i, (h, c) in enumerate(zip(H, C, strict=True)):
            assert i + 1 == h["i"] == c["i"]
            for s in (h, c):
                assert not s["independent"]["disagreements"]
                counts["gap_power"] += abs(s["B0"] - s["Bphi"]) > 2 * B_LIM
                counts["pass_charge"] += abs(s["N"] - 1) <= Q_LIM
                small = s["residual"]["residual"] <= 1e-11
                counts["low_residual"] += small
                counts["low_residual_bad"] += small and bool(s["failures"])
            gap, lower = profiles(h, c)
            # Профиль шага суммирован по кольцам, разность H/C сохранена с кольцами.
            resolved = t["comparison"]["free"][i]["profile_L1"]
            assert gap <= resolved + 1e-11
            counts["z_only"] += lower > Q_LIM
            lower += resolved - gap
            gap = resolved
            ok = max(abs(h["N"] - 1), abs(c["N"] - 1)) <= Q_LIM
            counts["pairs"] += 1
            counts["sheet"] += ok
            counts["shape"] += lower > Q_LIM
            counts["shape_sheet"] += ok and lower > Q_LIM
            if ok:
                gaps.append(lower)
            if i == 7:
                counts["last_shape"] += lower > Q_LIM
                counts["last_direct"] += gap > Q_LIM
                last.append(lower)
    return dict(counts, min_sheet=min(gaps), range_last=[min(last), max(last)])


def refined():
    path = signed(BASE / "c28/pause/steps-full.csv", "SHA256SUMS")
    assert (
        sha(path) == "62f30f47e55bbb5be1c58ccb0b3e0da9797c396e21420bcdc713eac5f1cc7929"
    )
    data = {}
    for r in csv.DictReader(path.read_text().splitlines()):
        q = data.setdefault(r["job"], [])
        assert r["revision"].startswith("9a84776") and int(r["step"]) == len(q) + 1
        q.append(float(r["read_N_minus_1"]))
    d = BASE / "drift29"
    for folder, stage in [
        ("m6first/laf1pma", "arms"),
        ("s3first/laf1rsah", "stages"),
        ("aafter/exp1rsac", "stages"),
    ]:
        directory = d / folder
        assert (directory / "outcome").read_text().strip() == "0"
        t = checked(json.loads(signed(directory / "result/point.json").read_bytes()))
        for arm, a in t[stage].items():
            assert a["first_failure"] == [1, "direct_number"]
            q = [s["N"] - 1 for s in a["steps"]]
            if "aafter" in folder:
                assert arm == "C" and a["prepared"] == 80
                parent = checked(
                    json.loads(
                        signed(d / "m6first/exp1rswc/result/point.json").read_bytes()
                    )
                )
                assert t["seed"]["sha256"] == parent["summaries"]["warmC"]
                assert t["source"]["versions"]["core_revision"].startswith("d6f221b")
                data["10500"] = q
            else:
                job = {"H": "10090", "C": "10091"}[arm] if stage == "arms" else "10141"
                assert q == data[job]
    return {k: forecast(q) for k, q in data.items()}


if __name__ == "__main__":
    entries = list(read_archive())
    for name in ("older", "10399"):
        print(name, summarize(t for key, t in entries if key == name))
    for job, case in refined().items():
        print(job, " ".join(f"{key}={value:.5g}" for key, value in case.items()))
