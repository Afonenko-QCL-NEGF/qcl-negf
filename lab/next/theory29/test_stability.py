"""Лёгкая проверка границ из research/archive/theory29/stability.md.

python3 -B lab/next/theory29/test_stability.py -v
Читает только сводки. Ни одно уравнение Solver здесь не пересчитывается.
"""

import hashlib
import importlib.util
import itertools
import json
import math
import sys
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
NEXT = ROOT / ".build/next"
BATCH = NEXT / "review29/shift28/sec1d/result/batch"
PAUSE = NEXT / "c28/pause"
PAIRS = {
    "S3": "cb00eaa901c9bab6a56f77d7bb7b9b0a75e1bb3424c93ed5089b2fe285b8c4f8",
    "M6": "8a3ebc9a21f348e67b08e9f86fda62a19a02e30767f6436c9a47a1ff93d99665",
}
CHECKER = ROOT / "lab/next/shift28/secant/check_secant.py"
KT_MIN = 0.12  # k_B · 140 К / (0.1 эВ) > 0.12
FIRST = {
    "s3first/laf1rsah": "46f0e6dddf3383a8e6c444991c370f64078f9d38a1987d552f40058b33b221a9",
    "m6first/laf1pma": "11b75093c35cbda7012a193b8038d538426b47544e40d404a3748d4a63b38de1",
}


def triangle_test(a, mu):
    """Если ω(A) ≤ μ, H(z) = μ||z||² - 〈z,Az〉 задаёт квадрат полунормы."""
    parts = a["terms"]

    def size(k):
        z = parts[k]
        assert z["sign_forward"] > 0 and z["sign_backward"] > 0
        assert z["active"] == 0 and z["branch_radius"] > 0
        return math.sqrt(mu * z["input"]["norm"] ** 2 - z["dot_v"])

    # Сумма трёх действий и действие на хорде совпадают до округления.
    # Оцениваем H для суммы сверху даже при сохранённых дефектах аддитивности.
    v, e, r = parts["combined"], a["v_additivity"], a["A_additivity"]
    n = v["input"]["norm"]
    excess = mu * (2 * n + e) * e + v["A"]["norm"] * e + (n + e) * r
    cap = math.sqrt(size("combined") ** 2 + excess)
    return size("width") / (cap + size("filling") + size("potential"))


def bounds(case, arm, direction, step):
    a = case[direction]
    d, old = a["direct"], a["archive"]
    v, f, u = (a["terms"][tag] for tag in ("combined", "filling", "potential"))
    assert a["within_branch"] and v["active"] == 0
    for z in (f, u):
        assert z["active"] == 0 and z["branch_radius"] == math.inf
        assert min(z["sign_forward"], z["sign_backward"]) > 0
    assert u["input"]["n"] == u["input"]["p"] == f["input"]["U"] == 0
    assert f["D_I"] != 0 and u["D_I"] != 0 and case[arm]["I"] > 0

    # S использует меру (1) из drift28. W заморожена на одном конце хорды.
    # Даже для немного разных старого и нового прямых ответов эти границы
    # следуют из обратного и обычного неравенств треугольника.
    lo, hi = {}, {}
    for block in ("n", "p"):
        r = old["rx"][block]
        scale = r / step["changes"]["lines"][block]["relative"]
        lo[block], hi[block] = scale - r, scale + d["rx"][block]
    assert min(lo.values()) > math.sqrt(sys.float_info.epsilon) * max(hi.values())

    def upper(y):
        return math.hypot(y["n"] / lo["n"], y["p"] / lo["p"], y["U"] / KT_MIN)

    def lower(y):
        return math.hypot(y["n"] / hi["n"], y["p"] / hi["p"])

    c = -u["D_I"] / f["D_I"]
    gain_s = (u["A"]["p"] - abs(c) * (f["A"]["p"] + f["input"]["p"])) / math.hypot(
        u["input"]["U"], c * f["input"]["norm"]
    )

    eta = abs(u["D_I"]) / case[arm]["I"]
    size = math.hypot(u["input"]["U"] / KT_MIN, eta, eta * hi["n"] / lo["p"])
    response = u["A"]["n"] / hi["n"] - eta
    gain_w = response / size
    # (F' - Id)z в блоке n равен ±δF_n(U) - η(F_n - n)
    strong = (u["A"]["n"] - eta * d["rx"]["n"]) / hi["n"] / size
    weak = math.hypot(upper(v["A"]), v["D_I"]) / lower(v["input"])

    # Дополнительная условная граница. Нужны положительные диагональные
    # коэффициенты, общий LO-термостат 140 К и максимум передачи ≤ 36.7 мэВ.
    # Константы 22 и 0.021 и проверяемые предпосылки выведены в записи.
    def neutral_bound(drop_u):
        delta = abs(v["D_I"] - drop_u * u["D_I"])
        h = delta / case[arm]["I"]
        denominator = v["input"]["n"] / hi["n"] - h
        assert denominator > 0.0
        n, p, potential = (v["A"][k] + drop_u * u["A"][k] for k in ("n", "p", "U"))
        return (
            math.hypot(
                (n + h * d["rx"]["n"]) / lo["n"],
                (p + h * 23 * hi["n"]) / lo["p"],
                (potential + delta * 0.021) / KT_MIN,
            )
            / denominator
        )

    h = abs(f["D_I"]) / case[arm]["I"]
    strong_zero = (
        (f["A"]["n"] - h * d["rx"]["n"])
        / hi["n"]
        / (upper(f["input"]) + h * math.hypot(1.0, hi["n"] / lo["p"]))
    )
    return {
        "c": c,
        "eta": eta,
        "gain_S": gain_s,
        "gain_W": gain_w,
        "strong": strong,
        "weak": weak,
        "cond": strong / weak,
        "q_per_norm": abs(v["D_I"]) / lower(v["input"]),
        "secant_S": d["gain"],
        "secant_W_min": lower(d["after"]) / upper(d["v"]),
        "secant_W_max": upper(d["after"]) / lower(d["v"]),
        "error_per_delta": a["A_error_relative"],
        "gap": response - size,
        "neutral": neutral_bound(0),
        "neutral_zero": neutral_bound(1),
        "strong_zero": strong_zero,
        "cond_neutral": strong / neutral_bound(0),
        "cond_zero": strong_zero / neutral_bound(1),
    }


def observed(steps):
    """Ограничение на F⁷(x₂)−F⁷(x₁) при W, замороженной на первом шаге."""
    q, r = [], []
    assert [s["i"] for s in steps] == list(range(1, 9))
    for step in steps:
        assert not step["independent"]["disagreements"]
        q.append(step["N"] - 1.0)
        w = step["residual"]
        assert math.isclose(
            math.hypot(w["n"], w["p"], w["U"]), w["residual"], rel_tol=1.0e-12
        )
        r.append(w["residual"])
    assert all(0 < y < x < 1 for x, y in itertools.pairwise(r))
    d = q[1] - q[0]
    return {
        "minimum": r[-1] / r[0] * math.prod(1 - x for x in r[:-1]),
        "maximum": r[-1] / r[0] / math.prod(1 - x for x in r[1:]),
        "D1": d,
        "persistence": (q[-1] - q[0]) / (7 * d),
        "error": max(abs(x - q[0] - j * d) for j, x in enumerate(q)),
    }


class Stability(unittest.TestCase):
    def test_constants(self):
        # Только округлённые вверх оценки коэффициентов, не решение уравнений.
        self.assertLess(math.exp(0.0367 / (KT_MIN * 0.1)), 22.0)
        self.assertLess(
            1.603e-19 * 3.25e14 * 36.16e-9 / (8 * 8.85e-12 * 12.9 * 0.1), 0.021
        )

    def test_equal_chord_and_opposite_long_term_behavior(self):
        # Столбец B e1=(a,b) фиксирован. Ортогональное дополнение свободно.
        a, b = 0.9989, 0.003
        y = (a, b)
        self.assertLess(math.hypot(*y), 1)
        self.assertGreater(b, 0)
        stable, unstable = y, y
        for _ in range(7):
            stable = a * stable[0], b * stable[0]
            unstable = a * unstable[0], b * unstable[0] + 3 * unstable[1]
        self.assertLess(math.hypot(*stable), 1)
        self.assertGreater(math.hypot(*unstable), 1)

    def test_zero_spectrum_delayed_failure(self):
        # Q(x) = первая координата. Начинаем с x_1 и проверяем x_1…x_8.
        def direct(link):
            x = [0.0] * 7 + [1.0e-12]
            charges = []
            for _ in range(8):
                charges.append(x[0])
                y = [link * x[1]] + [4 * t for t in x[2:]] + [0.0]
                if len(charges) == 1:
                    self.assertLess(math.dist(x, y), 1.0e-11)
                x = y
            self.assertEqual(x, [0.0] * 8)
            return charges

        self.assertEqual(direct(0), [0.0] * 8)
        self.assertEqual(direct(4), [0.0] * 7 + [4**7 * 1.0e-12])
        self.assertGreater(direct(4)[-1], 1.0e-10)

    def test_linear_tradeoff(self):
        # Аффинная карта в координатах отклонений. DI=(0,0,1).
        e, s, h = 1.0e-8, 0.01, math.sqrt(2.0)

        def residual(x):
            return -2 * e + x[0] / h, -3 * e + s * x[1], e + x[0] / h

        def direct(x):
            return tuple(a + b for a, b in zip(x, residual(x)))

        x = (0.0, 0.0, 0.0)
        center = (e / h, 3 * e / s, 0.0)  # Kᵀr = 0
        trial = (-h * e, 3 * e / s, 0.0)
        a, b, c = residual(center)
        self.assertAlmostEqual((a + c) / e, 0.0)
        self.assertAlmostEqual(b / e, 0.0)
        # d=(1/√2,0), KᵀK=diag(1,s²). Сохранение нормы исходного
        # остатка допускает устранение D, более тесная граница 2.5e — нет.
        tau = 1 / h
        price = abs(c) / tau
        m = math.hypot(a, b, c)
        self.assertAlmostEqual(math.hypot(m, price) / e, 3.0)
        self.assertLess(price, math.sqrt(math.hypot(*residual(x)) ** 2 - m * m))
        self.assertGreater(price, math.sqrt((2.5 * e) ** 2 - m * m))
        self.assertAlmostEqual((center[0] - price - trial[0]) / e, 0.0)
        self.assertGreater(direct(center)[2], direct(x)[2])
        self.assertLess(math.hypot(*residual(center)), math.hypot(*residual(trial)))
        self.assertLess(math.hypot(*residual(trial)), math.hypot(*residual(x)))
        self.assertLess(math.hypot(*trial), 0.1)
        self.assertEqual(trial[2], 0.0)
        self.assertLess(abs(direct(trial)[2]), 1.0e-18)
        self.assertAlmostEqual(direct(direct(trial))[2] / e, -3 / h)

    @unittest.skipUnless(
        BATCH.exists() or any((PAUSE / f"{k}-pair.json").exists() for k in PAIRS),
        "нет местных сводок 10288 и pin12",
    )
    def test_archive(self):
        self.assertTrue(__debug__, "проверка 10288 требует Python без -O")
        spec = importlib.util.spec_from_file_location("verify10288", CHECKER)
        checker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(checker)
        report = checker.check(BATCH, "effdb3a0739b9dd31c244f474f3d797d8322f334")
        self.assertEqual(
            report["metrics_sha256"],
            "5c5d688a66f5f001347793904a79725534cef7e88cd34600de15411efa1c7480",
        )
        data = tomllib.loads((BATCH / "metrics.toml").read_text())
        self.assertEqual(data["source"], "9a84776567376646294a81bb4807ef0ff46c9985")
        for model, sha in PAIRS.items():
            path = PAUSE / f"{model}-pair.json"
            self.assertEqual(checker.sha(path), sha)
            case = data["cases"][model]
            self.assertTrue(report[model]["archive_verified"])
            self.assertEqual(len(case["qk"]), 4)
            self.assertEqual(len(case["U_weights"]), 11)
            self.assertEqual(
                case["need"], 19924486824 if model == "S3" else 24449252056
            )
            fields = json.loads(path.read_text())["fields"]
            for j, (arm, direction) in enumerate((("H", "H_to_C"), ("C", "C_to_H"))):
                with self.subTest(model=model, arm=arm):
                    self.assertTrue(
                        fields[j]["job"].startswith(str(case["jobs"][j]) + ".0")
                    )
                    step = fields[j]["steps"][-1]
                    self.assertEqual(step["step"], 8)
                    self.assertEqual(step["summary"], case["parent_sha256"][j])
                    self.assertEqual(step["delta_number"], case[arm]["archive_I"] - 1)
                    self.assertLess(abs(step["mean"]), 2.0e-18)
                    self.assertIn("direct_number", step["residual"])
                    result = bounds(case, arm, direction, step)
                    self.assertLess(result["secant_W_max"], 1.0)
                    self.assertGreater(
                        result["gap"], 1.793e-7 if model == "S3" else 2.419e-8
                    )
                    self.assertGreater(
                        result["gap"] / 4.0e-18, 4.48e10 if model == "S3" else 6.04e9
                    )
                    self.assertGreater(
                        result["gain_W"], 5.5358 if model == "S3" else 4.2580
                    )
                    self.assertGreater(
                        result["gain_S"], 19.08 if model == "S3" else 11.29
                    )
                    self.assertGreater(result["cond"], 1668 if model == "S3" else 1203)
                    result["triangle"] = triangle_test(
                        case[direction], 0.20 if model == "S3" else 0.17
                    )
                    self.assertGreater(result["triangle"], 1.0)
                    self.assertGreater(
                        result["cond_neutral"], 4393 if model == "S3" else 3067
                    )
                    self.assertGreater(
                        result["cond_zero"], 87 if model == "S3" else 159
                    )
                    print(
                        model, arm, " ".join(f"{k}={v:.9g}" for k, v in result.items())
                    )

    @unittest.skipUnless(
        any((NEXT / "drift29" / name).exists() for name in FIRST),
        "нет местных сводок Analysis 10495 и 10505",
    )
    def test_observed(self):
        for name, digest in FIRST.items():
            path = NEXT / "drift29" / name / "result/point.json"
            self.assertTrue(
                path.is_file()
                and not path.is_symlink()
                and path.stat().st_size < 1 << 20
            )
            raw = path.read_bytes()
            self.assertEqual(hashlib.sha256(raw).hexdigest(), digest)
            point = json.loads(raw)
            self.assertTrue(point["verified"] and not point["accepted"])
            arms = point.get("arms", point.get("stages"))
            self.assertEqual(set(arms), {"H", "C"} if name.startswith("m6") else {"H"})
            for arm, series in arms.items():
                self.assertEqual(series["first_failure"], [1, "direct_number"])
                result = observed(series["steps"])
                self.assertTrue(0.94 < result["minimum"] <= result["maximum"] < 1.0)
                self.assertTrue(0.97 < result["persistence"] < 1.0)
                print(name, arm, " ".join(f"{k}={v:.10g}" for k, v in result.items()))


if __name__ == "__main__":
    unittest.main()
