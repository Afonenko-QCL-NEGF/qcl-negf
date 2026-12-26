"""Лимиты расхода по описи программы и целостность измерений."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cycle import coordination


class ProgramLimitsTests(unittest.TestCase):
    def setUp(self):
        self.usage = {"total": {"calls": 5, "uncached": 12_000_001, "output": 3_000_000}}

    def test_explicit_opt_out_keeps_the_counters(self):
        limits = {"uncached": "unlimited", "output": "unlimited"}
        state = coordination.budget(self.usage, limits)
        self.assertEqual(state["limits"], {})
        self.assertTrue(state["metered"])
        self.assertTrue(state["allow_new"])
        self.assertEqual(self.usage["total"]["uncached"], 12_000_001)
        self.assertEqual(self.usage["total"]["output"], 3_000_000)
        self.assertEqual(set(coordination.budget(self.usage)["exhausted"]), set(limits))

    def test_independent_threshold_and_malformed_usage(self):
        limits = {"uncached": "unlimited"}
        self.assertEqual(coordination.budget(self.usage, limits)["exhausted"], ["output"])
        limits["output"] = "unlimited"
        state = coordination.budget(dict(self.usage, malformed=1), limits)
        self.assertFalse(state["allow_new"])

    def test_invalid_overrides_fail_closed(self):
        for value in (0, -1, False, None, "Unlimited", "0"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                coordination.budget(self.usage, {"output": value})
        with self.assertRaises(ValueError):
            coordination.budget(self.usage, {"outputs": "unlimited"})
