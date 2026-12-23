"""Размеры матриц и проверка четырёх возвращённых планов без расчёта Solver.

QCL_IV50_RETURNS=/path/to/return python3 lab/next/test_iv50_budget.py
"""

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

import iv50_budget as ib

RETURNS = os.environ.get("QCL_IV50_RETURNS")


class Columns(unittest.TestCase):
    def test_refine_uses_parent(self):
        for workers, memory in ((1, 62881344), (4, 144124992), (8, 252449856)):
            self.assertEqual(ib.column_work(1920 * 24, 72, 2, workers, True), memory)

    def test_free_uses_all_positions(self):
        for workers, memory in ((1, 94215744), (4, 241814592), (8, 438613056)):
            self.assertEqual(ib.column_work(1920 * 48, 72, 2, workers), memory)
        self.assertEqual(ib.column_work(16, 3, 7, 1), ib.column_work(16, 3, 6, 1))


class EnergyStrips(unittest.TestCase):
    def test_exact_input_coverage(self):
        for n, pad in ((131, 128), (1920, 128), (16, 1), (17, 4), (1, 1)):
            for tile in {1, min(n, 57), n, max(1, n // 2)}:
                report = ib.energy_strips(n, pad, tile, 72, 23)
                ranges = [range(i, min(i + tile, n) + 2 * pad) for i in range(0, n, tile)]
                kept, new = set(), []
                for rows in ranges:
                    new.extend(e for e in rows if e not in kept)
                    kept = set(rows)
                self.assertEqual(new, list(range(n + 2 * pad)))
                self.assertEqual(report["input_rows_with_reuse"], len(new))
                self.assertEqual(report["input_rows_without_reuse"], sum(map(len, ranges)))
                self.assertEqual(report["last_tile"], len(ranges[-1]) - 2 * pad)
                self.assertEqual(report["strip_field_bytes"], 16 * 72**2 * 23 * max(map(len, ranges)))
                self.assertEqual(report["full_field_bytes"], 16 * 72**2 * 23 * len(new))
        for tile in (0, 132, True, 1.5):
            with self.assertRaises(ValueError):
                ib.energy_strips(131, 128, tile, 72, 23)


@unittest.skipUnless(RETURNS, "Укажите QCL_IV50_RETURNS с возвращёнными suite1…suite4")
class ReturnedPlans(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        paths = patch.object(sys, "path", [str(ib.ROOT / "analysis/src"), *sys.path])
        paths.start()
        cls.addClassCleanup(paths.stop)
        cls.files = [
            Path(RETURNS) / f"suite{i}/result/plan/check.toml" for i in range(1, 5)
        ]
        cls.plans = [ib.checked_plan(path)[0] for path in cls.files]

    def test_runner_and_packed_arrays(self):
        expected = (
            (340006306176, 2634445560568, 175814737920, 22282076160),
            (368024244768, 2978053968184, 198747095040, 25188433920),
            (383686964064, 2634445562872, 175814737920, 22282076160),
            (45566802832, 269051871560, 17940971520, 2340126720),
        )
        for p, (ram, disk, required_pair, width) in zip(
            self.plans, expected, strict=True
        ):
            result = ib.budget(p)
            a, d = result["runner"], result["disk_bytes"]
            self.assertEqual((a["memory"], a["disk"]), (ram, disk))
            self.assertEqual(d["free_input"], required_pair)
            self.assertEqual(d["free_output"], required_pair)
            self.assertEqual(
                d["archive_two_pairs"] - d["archive_one_pair"], required_pair
            )
            self.assertEqual(d["prepared_gamma24"], width)
            self.assertEqual(d["direct_hermitian_gamma24"], required_pair // 4)
            self.assertGreaterEqual(d["archive_one_pair"], required_pair * 5 // 4)
            self.assertEqual(48 * d["six_fields_per_phase"], 7 * required_pair // 2)
            self.assertEqual(a["stages"]["free"], a["stages"]["replay"])
            self.assertEqual(
                a["stages"]["free"]["memory"],
                p["zero"]["stages"]["free"]["memory_bytes"]
                + p["zero"]["mass_storage"]["memory_bytes"],
            )

    def test_history_and_unmixed_return(self):
        a, b = (ib.budget(self.plans[i]) for i in (0, 2))
        w = a["disk_bytes"]["prepared_gamma24"]
        self.assertEqual(
            b["active_bytes"]["prepare"] - a["active_bytes"]["prepare"], 4 * w
        )
        self.assertEqual(b["disk_bytes"]["history_spill"], 3 * w)
        self.assertEqual(
            b["active_bytes"]["prepare_history_on_disk"],
            a["active_bytes"]["prepare"] + w,
        )
        self.assertEqual(
            a["active_bytes"]["free_transfer"], b["active_bytes"]["free_transfer"]
        )
        self.assertGreater(
            a["active_bytes"]["free_transfer"], a["active_bytes"]["free_direct"]
        )

    def test_batch_does_not_change_physics_or_runner(self):
        a, b = (ib.budget(self.plans[0], batch=j) for j in (1, 5))
        self.assertEqual(a["runner"], b["runner"])
        self.assertEqual(a["active_bytes"], b["active_bytes"])
        self.assertEqual(a["disk_bytes"]["free_input"], b["disk_bytes"]["free_input"])
        self.assertEqual(
            a["disk_bytes"]["batch_scratch"] * 5, b["disk_bytes"]["batch_scratch"]
        )
        self.assertEqual(b["split_storage"]["batches"], 10)
        for kwargs in ({"batch": 49}, {"block": 0}, {"workers": 9}, {"workers": True}):
            with self.assertRaises(ValueError):
                ib.budget(self.plans[0], **kwargs)

    def test_replay_charges_existing_generation_and_all_real_positions(self):
        for plan in self.plans:
            a = ib.budget(plan, batch=1)
            b = ib.budget(plan, batch=7)
            r, s = a["batch_replay"], b["batch_replay"]
            k = a["axes"]["rings"]
            single = a["disk_bytes"]["free_input"] // 48
            self.assertTrue(r["requires_reference"])
            self.assertEqual(r["memory_bytes"], sum(r["parts_bytes"].values()))
            self.assertEqual(r["additional_disk_bytes"], single * 12 + 2**20)
            self.assertEqual(r["additional_disk_bytes"], s["additional_disk_bytes"])
            self.assertEqual((r["ring_passes_per_stage"], s["ring_passes_per_stage"]), (48 * k, 7 * k))
            self.assertEqual(s["memory_bytes"] - r["memory_bytes"], 24 * (single + single // k))

    def test_cli_documents_limit(self):
        output = io.StringIO()
        args = ["iv50_budget.py", str(self.files[0]), "--batch", "3"]
        with patch.object(sys, "argv", args), contextlib.redirect_stdout(output):
            ib.main()
        data = json.loads(output.getvalue())
        self.assertFalse(data["admission"])
        self.assertFalse(data["rss_measured"])
        case = data["cases"][0]
        strips = case["energy_strips"]
        self.assertEqual((strips["strips"], strips["last_tile"]), (34, 39))
        self.assertEqual(strips["input_rows_without_reuse"], 10624)
        self.assertEqual(strips["input_rows_with_reuse"], 2176)
        self.assertEqual(strips["full_field_bytes"], case["components_bytes"]["padded"])
        self.assertEqual(ib.budget(self.plans[0], tile=1920)["runner"], case["runner"])
        self.assertEqual(case["split_storage"]["batches"], 16)
        self.assertEqual(
            case["analysis_arrays_bytes"]["ring_comparison"],
            6 * 16 * 72 * 72 * 1920 * 48,
        )
        self.assertGreater(case["analysis_arrays_bytes"]["direct_phase"], 31 * 2**30)

    def test_archive_binding(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "plan"
            shutil.copytree(self.files[0].parent, root)
            path = root / "check.toml"
            origin = root / "origin.toml"
            self.assertEqual(tomllib.loads(origin.read_text())["measure"], "M")
            origin.write_text(
                origin.read_text().replace('measure = "M"', 'measure = "F"')
            )
            with self.assertRaisesRegex(ValueError, "роль плана"):
                ib.estimate(path)
            path.write_bytes(path.read_bytes() + b"\n")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                ib.estimate(path)


if __name__ == "__main__":
    unittest.main()
