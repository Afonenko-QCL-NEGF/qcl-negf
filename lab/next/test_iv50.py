"""Проверки общего входа до передачи задач и открытия архива."""

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import batch
import iv50
import series

SPEC = series.HERE / "series.iv50.toml"


class DefaultSeries(unittest.TestCase):
    def setUp(self):
        tree = tempfile.TemporaryDirectory()
        self.addCleanup(tree.cleanup)
        self.root = Path(tree.name)
        self.target = self.root / "plan"
        self.start = int(time.time()) + 3600

    def freeze(self, spec=SPEC):
        return series.freeze(spec, self.target, start_before=self.start, max_runs=2)

    def test_one_input_except_for_voltage(self):
        spec = series.read(SPEC)
        self.assertNotIn("card", spec)
        config = series.read(iv50.CARD)
        self.assertEqual(config["bdd_start"], "first-map-v2")
        self.assertEqual(config["bdd_radial_order"], 2)
        self.assertEqual(config["cells"], [9, 12, 2, 14, 4, 17, 2, 12])
        self.assertEqual(config["interface_count"], 8)
        self.assertEqual(config["bdd_periods"], 21)
        self.assertEqual(config["free_steps"], 8)
        self.assertEqual(config["acoustic_model"], "inelastic")
        self.assertEqual(config["rings"], 23)
        self.assertEqual(config["gauss_orders"], [1] * 23)
        edges = sorted(
            {0.0, 1.0}
            | {((i + 0.5) / (n - 1)) ** 2 for n in (11, 13) for i in range(n - 1)}
        )
        for a, b in zip(edges, config["gauss_edges"], strict=True):
            self.assertAlmostEqual(a, b, places=14)
        self.assertEqual(
            [v["set"] for v in spec["variants"]],
            [{"field_stride": 27}, {"field_stride": 35}],
        )
        iv50.validate_variant({"set": {"seed_meV": 0.25}}, True)

    def test_no_silent_change_in_common_series(self):
        for setting in (
            "evidence = false",
            "set = { rings = 7 }",
            "set = { field_stride = true }",
            'set = { study = "zero-140K.yaml" }',
            "set = { seed_meV = 0.35 }",
            "set = { bdd_radial_order = 1 }",
        ):
            with (
                self.subTest(setting=setting),
                patch.object(series.subprocess, "run") as call,
            ):
                spec = self.root / "bad.toml"
                spec.write_text(
                    SPEC.read_text().replace("set = { field_stride = 27 }", setting)
                )
                with self.assertRaisesRegex(ValueError, "IV50"):
                    self.freeze(spec)
                self.assertFalse(self.target.exists())
                call.assert_not_called()

    def test_common_label_cannot_select_another_card(self):
        alt = series.DEVICE / "field-p27-50K.toml"
        path = self.root / "other.toml"
        path.write_text(f'card = "{alt}"\n' + SPEC.read_text())
        with patch.object(series.subprocess, "run") as call, self.assertRaisesRegex(ValueError, "IV50"):
            self.freeze(path)
        call.assert_not_called()
        self.assertFalse(self.target.exists())

    def test_staging_rejects_conflicting_device_catalog(self):
        for filename in ("dupont-v843.yaml", "devices.yaml", "zero-50K.yaml"):
            tree = self.root / filename
            tree.mkdir()
            local = tree / iv50.CARD.name
            local.write_bytes(iv50.CARD.read_bytes())
            (tree / filename).write_text("different: true\n")
            with self.subTest(filename=filename), self.assertRaisesRegex(ValueError, "catalog"):
                series.stage(tree / "job", local, series.read(local))

    def test_old_pin_or_dirty_checkout(self):
        gates = json.dumps({"tree_verified": True, "pin": {"revision": "old"}})
        with (
            patch.object(iv50, "_main", side_effect=["app", "current"]),
            patch.object(iv50, "_output", return_value=gates),
            self.assertRaisesRegex(ValueError, "Pkg"),
        ):
            iv50.environment()
        (self.root / ".git").mkdir()
        for answers in (["other"], ["main", " M Manifest.toml"]):
            with (
                patch.object(iv50, "_output", side_effect=answers),
                self.assertRaisesRegex(ValueError, "IV50"),
            ):
                iv50._main(self.root)

    def test_recheck_before_batch(self):
        with patch.object(iv50, "environment", return_value={"core": "new"}) as current:
            iv50.require_current([{"implementation": {"core": "old"}}])
            current.assert_not_called()
            sample = {
                "iv50": {"core": "new"},
                "verified_identities": {"model": "V843", "implementation": "rev"},
            }
            iv50.require_current([sample])
            for key in ("model", "implementation"):
                altered = sample["verified_identities"] | {key: "changed"}
                with self.assertRaisesRegex(ValueError, key):
                    iv50.require_current(
                        [sample, sample | {"verified_identities": altered}]
                    )
            for job in ({"iv50": {"core": "old"}}, {}):
                with self.assertRaisesRegex(ValueError, "main"):
                    iv50.require_current([{"iv50": {"core": "new"}}, job])

    @unittest.skipUnless(
        os.getenv("QCL_TEST_JULIA") == "1", "needs clean main, Julia and Analysis"
    )
    def test_default_pair_plans_only(self):
        plan = self.freeze()
        first, second = plan["jobs"]
        self.assertEqual(first["iv50"], second["iv50"])
        self.assertEqual(first["iv50"]["scope"], "diagnostic")
        self.assertEqual(
            first["verified_identities"]["model"],
            second["verified_identities"]["model"],
        )
        for job, voltage in zip(plan["jobs"], (15.4828125, 20.0703125), strict=True):
            self.assertTrue(job["evidence"])
            self.assertAlmostEqual(job["physics"]["voltage_mV"], voltage)
            self.assertEqual(job["dimensions"]["rings"], 23)
            self.assertEqual(job["dimensions"]["chain_cells"], 1512)
            self.assertLessEqual(job["error_nm"], job["tolerance_nm"])
            self.assertFalse((self.target / job["source"] / "result").exists())
        self.assertEqual(batch.audit(self.target / "plan.json")["count"], 2)
        empty = self.root / "empty.json"
        empty.write_text("[]")
        target = self.root / "out"
        with (
            patch.object(iv50, "environment", return_value={"application": "later"}),
            self.assertRaisesRegex(ValueError, "main"),
        ):
            batch.prepare(self.target / "plan.json", target, queue=empty, archive=empty)
        self.assertFalse(target.exists())
