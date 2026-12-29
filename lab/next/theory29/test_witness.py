"""Контроль различающих оценок и целостности малых сводок."""

import copy
import tomllib
import unittest

import horizon
import numpy as np
import poisson_bound
import verify_price
import verify_profile

W = horizon.BASE / "theory29"
SOURCE = W / "first/result/batch/metrics.toml"
PRICE = W / "price/result/batch/metrics.toml"


def test_minimax():
    linear = np.arange(8) * 3.0e-9 - 2.0e-8
    assert horizon.forecast(linear)["affine"] < 1e-22
    q = linear + np.array([0.0, 1.0, -1.0, 1.0, -1.0, 0.0, 0.0, 0.0]) * 1e-9
    assert abs(horizon.forecast(q)["affine"] - 1e-9) < 1e-22


def test_single_sign():
    # Изменения разных знаков здесь разрешены только между стартами.
    a = {"N": 0.97, "profile": [0.15, 0.82]}
    b = {"N": 1.01, "profile": [0.79, 0.22]}
    _, lower = horizon.profiles(a, b)
    for x in np.linspace(0, 0.03, 5):
        for y in np.linspace(0, 0.01, 5):
            gap = abs(0.15 + x - (0.79 - y)) + abs(0.82 + 0.03 - x - (0.22 - 0.01 + y))
            assert gap >= lower


@unittest.skipUnless(
    (horizon.BASE / "review29/points.csv").exists(), "нужна сводка review29"
)
def test_horizon():
    entries = list(horizon.read_archive())
    assert len(entries) == 90
    published = horizon.summarize(t for key, t in entries if key == "10399")
    assert published["gap_power"] == 352 and published["shape"] == 176
    assert published["sheet"] == published["shape_sheet"] == 144
    assert published["first_QD"] == published["passes"] == 39
    assert published["fail_after"] == 0


@unittest.skipUnless(SOURCE.exists(), "нужен возврат 10509")
def test_bounds():
    x = poisson_bound.check()
    assert x["fixed_lower"] > 5.25e-6 and x["ratio"] > 164
    doc = tomllib.loads(SOURCE.read_text())
    for arm in "HC":
        sample = doc[arm]["result"]
        out = verify_profile.verify(sample)
        assert not any(out[key]["internal"] for key in ("number", "spatial", "optimal"))
        assert out["spatial"]["verdict"] == "residual_growth"
        assert out["optimal"]["verdict"] == "drift_growth"
        bad = copy.deepcopy(sample)
        bad["optimal"]["next_profile"][3] += 1e-6
        with np.testing.assert_raises(AssertionError):
            verify_profile.verify(bad)


@unittest.skipUnless(SOURCE.exists() and PRICE.exists(), "нужны возвраты 10509, 10512")
def test_price():
    doc = tomllib.loads(PRICE.read_text())
    old = tomllib.loads(SOURCE.read_text())
    for arm in "HC":
        sample = doc[arm]["result"]
        verify_price.verify(sample, old[arm]["result"])
        bad = copy.deepcopy(sample)
        bad["bounded"]["c"][0] += 1e-4
        with np.testing.assert_raises(AssertionError):
            verify_price.verify(bad, old[arm]["result"])


@unittest.skipUnless(SOURCE.exists() and PRICE.exists(), "нужны возвраты 10509, 10512")
def test_dual():
    import dual

    doc, old = dual.read("price"), dual.read("first")
    for arm, margin in (("H", 1.67e-11), ("C", 5.2e-9)):
        sample = doc[arm]["result"]
        original = old[arm]["result"]
        result = dual.support(original, sample)
        assert result["upper_unrestricted_Q"] < -1e-11
        assert result["required_error"] >= margin
        assert sample["bounded"]["reason"] == "accepted"
        assert sample["exact"]["reason"] == "residual_growth"
        bad = copy.deepcopy(original)
        bad["G"][0][0] = 0
        with np.testing.assert_raises(AssertionError):
            dual.support(bad, sample)


@unittest.skipUnless(
    (horizon.BASE / "drift29/aafter/exp1rsac/receipt").exists(), "нужен 10507"
)
def test_arm_identity():
    samples = horizon.refined()
    assert len(samples) == 7
    assert samples["10500"]["last"] < 0 < samples["10184"]["last"]
    assert all(r["constant"] > 1e-10 > r["affine"] for r in samples.values())
    assert sum(abs(r["error8"]) > 1e-10 for r in samples.values()) == 6
