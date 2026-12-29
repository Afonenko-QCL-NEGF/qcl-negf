"""Лёгкое чтение 10274, 10288, 10495 и 10498 для research/archive/theory29/drift.md.

Запуск из корня проекта с локальными сводками
    python3 -B lab/next/theory29/test_drift.py
Здесь только арифметика сохранённых скаляров. Матрицы Solver не читаются.
"""

import csv
import hashlib
import json
import math
import runpy
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ARCHIVE = ROOT / ".build/next"
SECANT = ROOT / "lab/next/shift28/secant"
TAN = ARCHIVE / "tan28"
SEC = ARCHIVE / "review29/shift28/sec1d"
PAIR = ARCHIVE / "drift29/m6first"
STEPS = ARCHIVE / "c28/pause/steps-full.csv"
BLOCKS = ("n", "p", "U", "norm")


def digest(path):
    assert 0 < path.stat().st_size < 2**20
    return hashlib.sha256(path.read_bytes()).hexdigest()


def receipt(directory, entries, manifest="receipt"):
    lines = (directory / manifest).read_text().splitlines()
    for name in entries:
        assert lines.count(digest(directory / name) + "  " + name) == 1, name


def point(name):
    path = PAIR / name
    receipt(path, ("app.rev", "core.rev", "tree.rev", "controls", "result/point.json"))
    assert (path / "outcome").read_text().strip() == "0"
    assert (
        path / "app.rev"
    ).read_text().strip() == "286a61ad88010f337bbc4cec82f942e0afe32bae"
    assert (
        path / "core.rev"
    ).read_text().strip() == "cacf444802ec12aedd0c25dd65e458530f77dbf9"
    result = json.loads((path / "result/point.json").read_text())
    assert result["identity"] == ["M6", "aligned", "baseline", "laf1rmax"]
    assert result["verified"] and result["diagnostic_only"] and not result["accepted"]
    return result


def first_step():
    receipt(TAN, ("b4-verified.json",), "receipt-local.sha256")
    signed = json.loads((TAN / "b4-verified.json").read_text())["b4d"]
    assert signed["job"] == "10274.0 - 10274.0"
    assert (
        signed["metric_sha"]
        == "bbd1949cb149e0497e72317823ad949a756483af94442814eeb57c606962b534"
    )
    rows = signed["response"]
    assert rows["diagnostic_only"] and rows["pin"] == signed["suite"]["revision"]
    assert rows["pin"] == (SEC / "core.rev").read_text().strip()
    assert signed["suite"]["versions"]["tree_verified"]
    pair, drift = point("laf1pma"), point("drl1ma")
    assert drift["source"] == digest(PAIR / "laf1pma/result/point.json")
    assert (
        digest(STEPS)
        == "62f30f47e55bbb5be1c58ccb0b3e0da9797c396e21420bcdc713eac5f1cc7929"
    )
    with STEPS.open() as stream:
        summary = list(csv.DictReader(stream))
    parents = tomllib.loads((SECANT / "parents.toml").read_text())
    assert parents["revision"] == rows["source"] and len(parents["case"]) == 4
    cold = {}
    for source in parents["case"]:
        data = rows["cases"][source["id"]]
        assert data["verified"] and data["job"] == source["job"]
        assert (data["old"], data["next"]) == (source["sha1"], source["sha7"])
        seq = [s for s in summary if int(s["job"]) == data["job"]]
        assert [int(s["step"]) for s in seq] == list(range(1, 9))
        assert [s["summary_sha256"] for s in seq] == [data["old"]] + [data["next"]] * 7
        assert all(
            s["revision"] == rows["source"] and float(s["bias_mV"]) == 0.5734375
            for s in seq
        )
        grid, arm = seq[0]["model"], seq[0]["start"]
        q = [float(s["read_N_minus_1"]) for s in seq]
        reported = [float(s["N_minus_1"]) for s in seq]
        d = data["actual"]
        other = data["width"] + data["potential"]
        assert abs(data["sum"] - data["filling"] - other) < 1e-19
        assert abs(d - data["sum"]) < 1e-15
        assert abs(d - (q[1] - q[0])) < 1e-13
        if grid == "M6":
            step = pair["arms"][arm]
            row = drift["arms"][arm]
            assert step["prepared"] == 1040 and step["first_failure"] == [
                1,
                "direct_number",
            ]
            assert q == row["Q"] == [s["N"] - 1 for s in step["steps"]]
            assert reported == [s["reported_N"] - 1 for s in step["steps"]]
            assert abs(d - row["D"][0]) < 1e-20
            print(f"{grid} {arm}  D2/D1={row['D'][1] / row['D'][0]:.9f}")
        center = 1 + d / q[0]
        radius = 1e-11 / abs(q[0])
        print(
            f"{grid} {arm}  Q1={q[0]:+.9e}  D1={d:+.9e}  filling/D1={data['filling'] / d:.7f}"
            f"  width+U={other:+.8e}  G={center:.9f} ± {radius:.9f}"
        )
        if arm == "C":
            # Разрешаем весь интервал между двумя чтениями, |Q'|<=1e-12
            # и ещё ±1e-12 к D. Здесь оба исходных Q и D положительны.
            cold[grid] = (
                min(q[0], reported[0]) - 1e-12,
                max(q[0], reported[0]) + 1e-12,
                d,
            )
            assert min(cold[grid]) > 1e-11
    a, _, dm = cold["M6"]
    _, b, ds = cold["S3"]
    gap = (ds - 1.1e-11) / b - (dm + 1.1e-11) / a
    minimum = (a * (ds - 1e-12) - b * (dm + 1e-12)) / (a + b)
    print(f"C  зазор G={gap:.9f}  нижняя граница max|D'|={minimum:.9e}")
    assert gap > 0 and minimum > 1e-11


def metric_bounds(case, arm, row):
    """Интервалы масштабов повторного ответа по test_stability.py."""
    path = STEPS.parent / (case["model"] + "-pair.json")
    receipt(STEPS.parent, ("./" + path.name,), "SHA256SUMS")
    idx = ("H", "C").index(arm)
    parent = json.loads(path.read_text())["fields"][idx]
    step = parent["steps"][-1]
    assert parent["job"].startswith(str(case["jobs"][idx]) + ".0")
    assert step["step"] == 8 and step["summary"] == case["parent_sha256"][idx]
    assert step["delta_number"] == case[arm]["archive_I"] - 1
    r = row["direct"]["rx"]
    low, high = {}, {}
    for j in ("n", "p"):
        old = row["archive"]["rx"][j]
        scale = old / step["changes"]["lines"][j]["relative"]
        low[j], high[j] = scale - old, scale + r[j]
    assert min(low.values()) > math.sqrt(math.ulp(1.0)) * max(high.values())

    def lower(blocks):
        return math.hypot(*(blocks[j] / high[j] for j in ("n", "p")))

    def upper(blocks):
        return math.hypot(
            blocks["n"] / low["n"], blocks["p"] / low["p"], blocks["U"] / 0.12
        )

    assert lower(r) > 1e-11
    return lower, upper


def plane_bound(row, q, arm, tolerance, lower, upper):
    """Нижняя граница линеаризации на всей допустимой полосе M6."""
    f = row["terms"]["filling"]
    v = row["terms"]["combined"]
    c = v["D_I"]
    theta, k, eps = -q / c, f["D_I"] / c, tolerance / abs(c)
    back, forward = f["sign_backward"], f["sign_forward"]
    if arm == "H":
        limit = v["sign_backward"]
        assert k > limit / back
        minimum = (-limit - theta - eps) / (k + limit / forward)
        base = theta + k * minimum
    else:
        limit = v["sign_forward"]
        assert k > limit / forward
        minimum = (theta - limit - eps) / (k + limit / back)
        base = theta - k * minimum
    assert minimum > 0
    ratios = {}
    for name in BLOCKS:
        av, af = v["A"][name], f["A"][name]
        assert af - k * av > 0
        chord_max = chord(row, name, base)[1]
        ratios[name] = (minimum * af - chord_max - eps * av) / row["direct"]["rx"][name]
    r = row["direct"]["rx"]
    relative = lower({j: max(0.0, ratios[j]) * r[j] for j in ("n", "p")}) / upper(r)
    print(
        f"M6 {arm}  τ={tolerance:g}  |β|≥{minimum:.9f}  W≥{relative:.6f}  "
        + "  ".join(f"{key}≥{value:.6f}" for key, value in ratios.items())
    )
    assert ratios["norm"] > 1.9
    assert relative > (36.86 if arm == "H" else 6.49)
    if tolerance <= 1e-11:
        assert min(ratios.values()) > 1.02
    if tolerance == 1e-12:
        # При R0 >= 1e-11 допуск векторной ошибки и рост до R0
        # несовместимы с прогнозом > (1.1/.9)*R0.
        assert relative > 1.1 / 0.9
        assert relative > (38.14 if arm == "H" else 6.716)


def chord(row, name, t):
    """Вилка для ||r+t Av|| по поляризации и измеренному ||Av−Δr||."""
    r, s, d = (row["direct"][key][name] for key in ("rx", "ry", "dr"))
    length = math.sqrt((1 - t) * r * r + t * s * s - t * (1 - t) * d * d)
    error = abs(t) * row["A_error"][name]
    return max(0.0, length - error), length + error


def secant():
    receipt(
        SEC,
        ("app.rev", "core.rev", "tree.rev", "result/suite.toml", "result/tests.log"),
    )
    batch = SEC / "result/batch"
    audit = runpy.run_path(str(SECANT / "check_secant.py"))["check"]
    report = audit(batch, (SEC / "app.rev").read_text().strip())
    assert (
        report["metrics_sha256"]
        == "5c5d688a66f5f001347793904a79725534cef7e88cd34600de15411efa1c7480"
    )
    cases = tomllib.loads((batch / "metrics.toml").read_text())["cases"]
    for model, result in cases.items():
        assert result["verified"]
        for arm, opposite in (("H", "C"), ("C", "H")):
            row = result[arm + "_to_" + opposite]
            assert row["within_branch"]
            q = result[arm]["I"] - 1
            f = row["terms"]["filling"]
            v = row["terms"]["combined"]
            assert abs(q) > 1e-10
            step = -q / f["D_I"]
            minimum = (abs(q) - 1e-10) / abs(f["D_I"])
            back, forward = f["sign_backward"], f["sign_forward"]
            r = row["direct"]["rx"]
            ratios = {j: minimum * f["A"][j] / r[j] - 1 for j in BLOCKS}
            theta = -q / v["D_I"]
            limits = [-v["sign_backward"], v["sign_forward"]]
            lo, hi = (s / r["norm"] for s in chord(row, "norm", theta))
            lower, upper = metric_bounds(result, arm, row)
            chord_lo = lower({j: chord(row, j, theta)[0] for j in BLOCKS[:3]}) / upper(
                r
            )
            chord_hi = upper({j: chord(row, j, theta)[1] for j in BLOCKS[:3]}) / lower(
                r
            )
            print(
                f"{model} {arm}  Q8={q:+.9e}  DIw={f['D_I']:+.9e}  t0={step:+.9f}"
                f"  t∈[{-back:.9g},{forward:.9g}]  min|t|={minimum:.9f}"
                f"  min(n,p,U)≥{min(ratios[j] for j in BLOCKS[:3]):.6f}"
                f"  θ={theta:.9f}  пределы v={limits}  G/R∈[{lo:.9f},{hi:.9f}]"
                f"  W∈[{chord_lo:.9f},{chord_hi:.9f}]"
            )
            if (model, arm) == ("M6", "H"):
                assert step < 0 and minimum > back
            else:
                assert -back <= step <= forward and min(ratios.values()) > 36
            if model == "M6":
                assert not limits[0] <= theta <= limits[1]
                for tau in (1e-10, 1e-11, 1e-12):
                    plane_bound(row, q, arm, tau, lower, upper)
            else:
                assert limits[0] <= theta <= limits[1]
                if arm == "H":
                    assert lo > 1.09 and 0.22422 < chord_lo <= chord_hi < 0.22450
                else:
                    assert hi < 0.0072 and 0.000869 < chord_lo <= chord_hi < 0.00113


def test_drift():
    if __name__ != "__main__" and not all(x.exists() for x in (SEC, TAN, PAIR, STEPS)):
        raise unittest.SkipTest("нужны локальные сводки 10274, 10288, 10495 и 10498")
    if not __debug__:
        raise RuntimeError("нужны включённые проверки assert")
    first_step()
    secant()


if __name__ == "__main__":
    test_drift()
