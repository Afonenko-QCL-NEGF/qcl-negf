import json
import tempfile
import time
import unittest
from pathlib import Path

import batch
import dispatch


class Batch(unittest.TestCase):
    def setUp(self):
        tree = tempfile.TemporaryDirectory()
        self.addCleanup(tree.cleanup)
        self.root = Path(tree.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "task.jl").write_text("nothing")
        (self.source / "Project.toml").write_text(
            '[sources.QCLNEGF]\nrev="' + "a" * 40 + '"'
        )
        (self.source / "Manifest.toml").write_text(
            '[[deps.QCLNEGF]]\nrepo-rev="'
            + "a" * 40
            + '"\ngit-tree-sha1="'
            + "b" * 40
            + '"'
        )
        self.spec = {
            "source": "source",
            "name": "first",
            "worker": "machine",
            "os": "LINUX",
            "cpus": 3,
            "memory_mib": 512,
            "disk_mib": 10,
            "hypothesis": "control",
            "decision": "Choose method",
            "nominal_min": 10,
            "physics": {"input": "point", "initial_state": "zero"},
            "method": {"steps": [1, 2], "quadrature": ["k1", "k2"]},
            "implementation": {"runner": "c" * 40, "core": "a" * 40},
        }
        self.plan = self.root / "plan.json"
        self.queue = self.root / "queue.json"
        self.archive = self.root / "archive.json"
        self.queue.write_text("[]")
        self.archive.write_text("[]")

    def build(self, label="prepared"):
        self.plan.write_text(
            json.dumps(
                {
                    "jobs": [self.spec],
                    "family": "test",
                    "start_before": int(time.time()) + 600,
                }
            )
        )
        return batch.prepare(
            self.plan, self.root / label, queue=self.queue, archive=self.archive
        )

    def test_bind_revalidate_and_audit(self):
        (row,) = self.build()["rows"]
        target = self.root / "prepared" / "first"
        self.assertEqual(dispatch.validate_inputs(target)["cpus"], 3)
        text = (target / "job.submit").read_text()
        self.assertIn('TARGET.Machine == "machine"', text)
        self.assertIn("periodic_hold = (JobStatus == 1)", text)
        self.assertEqual(text.count("queue 1"), 1)
        ad = {v: row[k] for k, v in batch.KEYS.items()}
        ad.update(ClusterId=1, ProcId=0)
        self.queue.write_text(json.dumps([ad]))
        (target / "jobid.txt").write_text("1.0 - 1.0\n")
        self.assertFalse(batch.audit(target.parent, queue=self.queue)["conflicts"])
        (target / "task.jl").write_text("changed")
        with self.assertRaisesRegex(ValueError, "Changed input"):
            batch.audit(target.parent)

    def test_priority_is_an_integer_and_survives_audit(self):
        self.spec["job_priority"] = True
        with self.assertRaisesRegex(ValueError, "job_priority"):
            self.build()
        self.spec["job_priority"] = 4
        (row,) = self.build()["rows"]
        submission = (self.root / "prepared/first/job.submit").read_text().splitlines()
        self.assertIn("priority = 4", submission)
        self.assertEqual(row["job_priority"], 4)

    def test_repackaging_and_renaming_do_not_hide_duplicate(self):
        old = self.build()
        self.archive.write_text(json.dumps({"jobs": old["rows"]}))
        self.spec.update(name="second", worker="other", hypothesis="new", cpus=1)
        (self.source / "README").write_text("changed packaging")
        with self.assertRaisesRegex(ValueError, "declared_input"):
            self.build("other")
        self.assertFalse((self.root / "other").exists())
        self.spec["method"]["steps"] = [1, 3]
        self.assertFalse(self.build("third")["conflicts"])

    def test_reject_bad_revision_or_stale_snapshot(self):
        self.spec["implementation"]["core"] = "d" * 40
        with self.assertRaisesRegex(ValueError, "Core revision"):
            self.build()
        self.queue.write_text(
            json.dumps(
                {"schema": "qcl-pool/v1", "ads": [], "as_of": "2020-01-01T00:00:00Z"}
            )
        )
        with self.assertRaisesRegex(ValueError, "stale"):
            self.build()
