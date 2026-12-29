"""Лёгкие проверки без очереди и запуска Julia."""

import json
import sys
import tempfile
import unittest
from contextlib import chdir
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import cards
import collect
import graph
import hook
import worker


class Night(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan, _ = cards.build(cards.ROOT)
        cls.jobs = graph.tasks(cls.plan)
        cls.site = {"machine": "linux-worker"}

    def test_schedule(self):
        budget = graph.estimate(self.jobs)
        self.assertEqual(budget["n"], 199)
        self.assertEqual(budget["window_seconds"], 8 * 3600)
        self.assertEqual(budget["strict_points"], 0)
        self.assertLess(budget["results_MiB"], 150 * 1024)
        spectrum = {
            tuple(j["args"]) for j in self.jobs.values() if j["kind"] == "spectrum"
        }
        self.assertEqual(len(spectrum), 60)
        cases = self.plan["cases"]
        with self.assertRaises(ValueError):
            graph.tasks(self.plan | {"cases": cases + cases[:1]})
        for row in cases:
            self.assertEqual(self.jobs[row["id"]]["args"], row)
            if row["control"]:
                self.assertIn(row["control"], self.jobs)
            if row.get("secondary_control"):
                self.assertIn(row["secondary_control"], self.jobs)
        self.assertEqual(sum(bool(row.get("secondary_control")) for row in cases), 6)
        for ref in ("m6", "s3"):
            self.assertGreater(
                self.jobs[ref + "-area-la64-k16"]["priority"],
                self.jobs[ref + "-area-la64-k32"]["priority"],
            )
            self.assertGreater(
                self.jobs[ref + "-area-la64-k32"]["priority"],
                self.jobs[ref + "-k16-v27"]["priority"],
            )
        self.assertIn("route_inventory", self.jobs["test-route"]["args"])

    def test_resources(self):
        host = {
            "Machine": "linux-worker",
            "Memory": 55296,
            "TotalMemory": 55296,
            "Cpus": 30,
            "TotalCpus": 30,
            "Disk": 245 * 1024**2,
            "LastHeardFrom": 12340,
        }
        state = {"free_mib": 249 * 1024, "queue": "", "slots": [host]}

        def check(**kw):
            graph.admission(self.site, self.jobs, state | kw, 12345)

        check()
        for bad in [
            {"LastHeardFrom": 11000},
            {"Memory": 15359},
            {"Cpus": 8},
            {"Disk": 4 * 1024**2},
        ]:
            with self.assertRaises(ValueError):
                check(slots=[host | bad])
        for bad in [{"slots": []}, {"queue": "queued"}, {"free_mib": 128 * 1024}]:
            with self.assertRaises(ValueError):
                check(**bad)

    def test_placement(self):
        job = self.jobs["m6-pairs-k16-v27"]
        text = graph.submit_text(
            "sample",
            job,
            self.site,
            {"source": "d" * 64},
            3000,
            3500,
            ["../pack/runner"],
        )
        for clause in (
            'TARGET.Machine == "linux-worker"',
            "MY.NumJobStarts == 0",
            "time() < 3000",
            "time() >= 3500",
            "transfer_output_files = result",
            "ON_EXIT_OR_EVICT",
            "TARGET.Cpus >= RequestCpus",
            "TARGET.Disk >= RequestDisk",
            "TARGET.Cpus == RequestCpus",
            f"QCL_SLOT_MEMORY_BYTES={job['memory'] * 2**20}",
            f"request_cpus = {job['cpu']}",
        ):
            self.assertIn(clause, text)

    def test_capacity(self):
        row = self.jobs["m6-area-la64-k16"]
        disk = row["disk"] * 1024
        job = f"RequestCpus=6\nRequestMemory=10240\nRequestDisk={disk}"
        slot = f"CPUs = 6\nMemory=10240\nDisk={disk}"
        self.assertEqual(worker.capacity(row, job, slot)["Cpus"], 6)
        for bad in (
            slot.replace("= 6", "= 7"),
            slot.replace("10240", "10239"),
            slot.replace(str(disk), str(disk - 1)),
            slot.replace("= 6", "= 3+3"),
        ):
            with self.assertRaises(ValueError):
                worker.capacity(row, job, bad)

    def test_scan_pair(self):
        with tempfile.TemporaryDirectory() as work, chdir(work):
            Path("scans").mkdir()
            source = Path("result")
            source.mkdir()
            raw = source / "scan.toml"
            raw.write_text("test=3")
            digest = graph.sha(raw)
            with self.assertRaises(FileNotFoundError):
                collect.stage_scan(source, "bad")
            self.assertFalse(any(Path("scans").iterdir()))
            graph.write(source / "scan.json", {"sha256": digest})
            key = "w576-f19-t1-k0"
            job = self.jobs[key]
            self.assertEqual(collect.stage_scan(source, key), digest)
            data = {"jobs": {key: job}, "tags": {"app": "1" * 40}}
            rows = {key: {"state": "verified", "scan_sha256": digest}}
            wrong = {
                "cases": [{"case": job["args"], "sha256": "0" * 64}],
                "received": 1,
                "complete": False,
                "expected": 60,
                "invalid": [],
            }
            with patch.object(collect, "shell", return_value=json.dumps(wrong)):
                self.assertFalse(collect.review_scans(data, rows)["complete"])
                self.assertEqual(rows[key]["state"], "incomplete")

    def test_secondary(self):
        def result(a, b):
            return {"state": "verified", "J1_A_cm2": a, "J2_A_cm2": b}

        row = result(5, 7) | {"control": "one", "secondary_control": "two"}
        collect.compare({"one": result(1, 2), "two": result(3, 4), "three": row})
        self.assertEqual(
            (row["delta_J1_A_cm2"], row["secondary_delta_J1_A_cm2"]), (4, 2)
        )
        self.assertEqual(
            (row["delta_J2_A_cm2"], row["secondary_delta_J2_A_cm2"]), (5, 3)
        )

    def test_partial_final(self):
        with tempfile.TemporaryDirectory() as work, chdir(work):
            root = Path.cwd()
            job = self.jobs["test-analysis"]
            data = {"jobs": {"first": job, "other": job}, "tags": {"app": "1" * 40}}
            graph.write(root / "night.json", data)
            control = {
                "root": work,
                "key": "first",
                "row": job,
                "tags": data["tags"],
                "cutoff": 20,
                "deadline": 60,
                "index": graph.sha(root / "night.json"),
            }
            graph.write(root / "control.json", control)
            folder = root / "first"
            result = folder / "result"
            result.mkdir(parents=True)
            graph.write(folder / "control.json", control)
            status = {
                "success": True,
                "control": graph.sha(folder / "control.json"),
                "start": 10,
                "end": 40,
                "cpu_seconds": 29.0,
                "rss_kib": 4,
                "mean_cpus": 0.97,
            }
            graph.write(result / "status.json", status)
            (result / "tests.txt").write_text("ok")
            (result / "receipt").write_text(
                graph.manifest(result, graph.inventory(result))
            )
            (result / "outcome").write_text("0")
            self.assertEqual(hook.verified(folder, control), status)
            graph.write(
                folder / "post.json",
                {"status": status, "code": 0, "receipt": graph.sha(result / "receipt")},
            )
            Path("result").mkdir()
            failed = root / "other"
            (failed / "result").mkdir(parents=True)
            graph.write(failed / "post.json", {"code": 7, "failure": "job failed"})
            graph.write(failed / "result/status.json", {"reason": "timeout"})
            with patch.object(collect, "shell", return_value='{"complete":false}'):
                collect.main()
            final = json.loads(Path("result/review.json").read_text())
            self.assertEqual(final["rows"]["other"]["worker_reason"], "timeout")
            self.assertTrue(Path("result/progress/other.json").is_file())
            self.assertEqual(
                (final["verified"], final["incomplete"], final["strict"]), (1, 1, [])
            )
            (result / "tests.txt").write_text("changed")
            with self.assertRaisesRegex(ValueError, "damaged return"):
                collect.inspect(root, "first", job, control["index"], data["tags"])

    def test_read_card(self):
        with tempfile.TemporaryDirectory() as work, chdir(work):
            args = self.jobs["s3"]["args"]
            tags = {"core": "a" * 40, "tree": "b" * 40}
            common = f'''input_sha256="{args["sha256"]}"
base_sha256="{args["base_sha256"]}"
[versions]
tree_verified=true
core_revision="{tags["core"]}"
core_git_tree_sha1="{tags["tree"]}"
[execution_route]
steps=0
[model]
id="S3"
[discretization]
rings=4
'''
            Path("point").mkdir()
            Path("plan.toml").write_text(common)
            p = Path("point/summary.toml")
            p.write_text(common + "[method_usage]\nfree_steps=2\n")
            document = {
                "versions": {
                    "tree_verified": True,
                    "core_revision": tags["core"],
                    "core_git_tree_sha1": tags["tree"],
                },
                "summary_sha256": graph.sha(p),
                "grid": {"nk": 4, "nz": 11, "ne": 1793},
                "history": {
                    "matrix_steps_checked": 2,
                    "earlier_free": [
                        {
                            "metrics": {"current_mean": 12.0},
                            "diagnostic_failures": ["direct_number"],
                        }
                    ],
                },
                "input_sha256": args["sha256"],
                "base_sha256": args["base_sha256"],
                "model": {"id": "S3"},
                "shift": args["shift"],
                "bias_mV": args["voltage_mV"],
                "diagnostic_only": True,
                "physical_validation": "pending",
                "mean_current_A_cm2": 10.0,
                "diagnostic_failures": [],
                "unverified": ["peak"],
            }
            graph.write(Path("read.json"), document)
            row = collect.read_card(Path("."), args, tags)
            self.assertEqual((row["J1_A_cm2"], row["J2_A_cm2"]), (12.0, 10.0))
            with self.assertRaises(ValueError):
                collect.read_card(Path("."), args | {"sha256": "1" * 64}, tags)
            Path("plan.toml").write_text(common.replace("rings=4", "rings=8"))
            with self.assertRaisesRegex(ValueError, "steps"):
                collect.read_card(Path("."), args, tags)


if __name__ == "__main__":
    unittest.main()
