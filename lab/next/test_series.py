"""Offline declaration checks. Set QCL_TEST_JULIA=1 for the V843 Runner check."""

import json
import os
import tarfile
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import batch
import series


class Series(unittest.TestCase):
    def setUp(self):
        tree = tempfile.TemporaryDirectory()
        self.addCleanup(tree.cleanup)
        self.root = Path(tree.name)
        self.target = self.root / "plan"
        self.spec = series.HERE / "series.example.toml"
        self.start = int(time.time()) + 3600

    def freeze(self, path=None, maximum=2):
        return series.freeze(
            path or self.spec, self.target, max_runs=maximum, start_before=self.start
        )

    def test_limit_invalid_and_repeated_variants_never_publish(self):
        with patch.object(series.subprocess, "run") as run:
            with self.assertRaisesRegex(ValueError, "max-runs"):
                self.freeze(maximum=1)
            for original, wrong, message in (
                ("p27-long", "P27-REFERENCE", "Duplicate"),
                ("p27-long", "Batch.json", "reserved"),
                ("p27-long", "../outside", "Unsafe name"),
                ('cpus = "rings"', "cpus = true", "cpus"),
                ("disk_mib", "disk_mb", "Unexpected"),
            ):
                text = self.spec.read_text().replace(
                    "../../examples/v843-spectrum", str(series.DEVICE)
                )
                path = self.root / "draft.toml"
                path.write_text(text.replace(original, wrong))
                with self.assertRaisesRegex(ValueError, message):
                    self.freeze(path)
                self.assertFalse(self.target.exists())
            run.assert_not_called()
        self.target.mkdir()
        (self.target / "keep").touch()
        with self.assertRaisesRegex(ValueError, "new series"):
            self.freeze()
        self.assertTrue((self.target / "keep").exists())

    def test_budget_and_staged_files_are_bound_before_dispatch(self):
        spec = series.read(self.spec)
        variant = spec["variants"][0]
        card = self.spec.parent / spec["card"]
        config = series.read(card)
        source = self.root / variant["name"]
        series.stage(source, card, config)
        self.assertEqual(
            series.source_digest(source), series.source_digest(series.RUNNER)
        )
        self.assertEqual(
            (source / "inputs/v843/case.toml").read_bytes(), card.read_bytes()
        )
        self.assertFalse((source / "result").exists())
        job = series.resources(spec["resources"], variant, config)
        self.assertEqual(job["cpus"], config["rings"])
        job.update(
            variant,
            source=source.name,
            job_priority=3,
            physics={"input": "device", "initial_state": "matsubara_zero"},
            method={"steps": config, "quadrature": [1]},
            implementation={
                "runner": "a" * 40,
                "core": series.read(source / "Project.toml")["sources"]["QCLNEGF"][
                    "rev"
                ],
            },
            card_sha="b" * 64,
            check_sha="c" * 64,
        )
        plan = {
            "schema": "qcl-bdd-plan/v1",
            "family": "test",
            "start_before": self.start,
        }
        job["frozen_sha256"] = batch.frozen_digest(job, batch.source_key(source))
        self.assertEqual(batch.describe(plan, self.root, job)["job_priority"], 3)
        with self.assertRaisesRegex(ValueError, "Changed frozen input"):
            batch.describe(plan, self.root, job | {"cpus": 1})
        portable = source / "portable.tar"
        with tarfile.open(portable, "w") as archive:
            archive.add(source / "task.jl", "packages/test.jl")
        self.assertGreaterEqual(
            series.extraction_bytes(portable), (source / "task.jl").stat().st_size
        )
        with self.assertRaisesRegex(ValueError, "Changed portable"):
            batch.describe(plan, self.root, job)
        portable.unlink()
        (source / "task.jl").write_text("nothing")
        with self.assertRaisesRegex(ValueError, "Changed frozen input"):
            batch.describe(plan, self.root, job)

    @unittest.skipUnless(
        os.getenv("QCL_TEST_JULIA") == "1", "requires Julia and pinned Solver"
    )
    def test_v843_to_batch_without_solving(self):
        plan = self.freeze()
        first, second = plan["jobs"]
        before = batch.audit(self.target / "plan.json")
        self.assertEqual(before["count"], 2)
        self.assertEqual(sum(before["unknown"].values()), 0)
        self.assertEqual(first["physics"], second["physics"])
        self.assertAlmostEqual(first["physics"]["voltage_mV"], 15.4828125, places=12)
        self.assertEqual(first["dimensions"]["chain_cells"], 21 * 72)
        self.assertEqual(second["dimensions"]["chain_cells"], 25 * 72)
        self.assertLess(first["required_memory_bytes"], second["required_memory_bytes"])
        self.assertLessEqual(first["error_nm"], first["tolerance_nm"])
        self.assertFalse((self.target / first["source"] / "result").exists())
        empty = self.root / "fixture.json"
        empty.write_text(json.dumps([]))
        output = self.root / "attempts"
        report = batch.prepare(
            self.target / "plan.json", output, queue=empty, archive=empty
        )
        self.assertEqual(report["count"], 2)
        self.assertFalse(report["conflicts"])
        self.assertFalse((output / first["name"] / "submitted").exists())
