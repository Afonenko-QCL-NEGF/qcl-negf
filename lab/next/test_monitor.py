import json
import subprocess
import tempfile
import unittest
from argparse import Namespace
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import monitor
import observe


class Monitor(unittest.TestCase):
    def setUp(self):
        tree = tempfile.TemporaryDirectory()
        self.addCleanup(tree.cleanup)
        self.root = Path(tree.name)
        self.snapshot = {
            "schema": "qcl-pool/v1",
            "as_of": "2026-01-10T00:00:00+00:00",
            "ads": [],
            "history": [],
            "design": [],
            "hosts": {},
        }
        self.stamp = int(datetime.fromisoformat(self.snapshot["as_of"]).timestamp())
        self.node = {
            "reserved_cpus": 2,
            "advertised_cpus": 6,
            "free_slot_cpus": 4,
            "free_slot_mib": 6000,
            "vm_available_mib": 3200,
            "free_slot_disk_kib": 50000,
            "disk_available_kib": 40000,
            "slot_age_s": 10,
            "measured_at": self.stamp,
        }
        self.snapshot["hosts"]["worker"] = self.node

    def test_replay_measured_feedback_and_alarm(self):
        for i, state in enumerate([4, 4, 2, 1, 1]):
            self.snapshot["design"].append(
                {
                    "worker": "worker",
                    "name": str(i),
                    "cpus": 2,
                    "nominal_min": 10,
                    "group": "g",
                    "memory_mib": 2000,
                    "disk_mib": 10,
                    "rev": "r",
                    "job_id": f"{i}.0",
                }
            )
            ad = {
                "ClusterId": i,
                "ProcId": 0,
                "QCLAttempt": str(i),
                "JobStatus": state,
                "RequestCpus": 2,
                "NumJobStarts": int(state != 1),
            }
            if state == 4:
                ad.update(
                    ExitCode=i,
                    RemoteWallClockTime=1200,
                    RemoteUserCpu=1600,
                    RemoteSysCpu=200,
                )
                self.snapshot["history"].append(ad)
            else:
                if state == 2:
                    ad.update(
                        RemoteHost="slot1@worker", JobCurrentStartDate=self.stamp - 500
                    )
                self.snapshot["ads"].append(ad)
        path = self.root / "data.json"
        path.write_text(json.dumps(self.snapshot))
        result = monitor.replay(path, now=self.stamp, reserve_mib=500)
        (forecast,) = result["forecast"]
        self.assertEqual(forecast["remaining_s"], 700)
        (recommendation,) = result["recommendations"]
        self.assertEqual(recommendation["median_used_cpu"], 1.5)
        self.assertEqual(recommendation["additional_upper_bound"], 1)
        self.assertEqual(recommendation["projected_returns_per_hour"], 3)
        self.assertIn("failed:1.0", result["flags"])
        self.assertIn("step_unknown:2.0", result["flags"])
        stale = monitor.replay(path, now=self.stamp + 700, reserve_mib=500)
        self.assertIn("stale_snapshot", stale["flags"])
        self.assertIsNone(stale["recommendations"][0]["additional_upper_bound"])
        self.snapshot["history"][0]["MemoryUsage"] = 3000
        high = monitor.report(self.snapshot, now=self.stamp, reserve_mib=500)
        self.assertTrue(high["recommendations"][0]["budget_exceeded"])
        self.assertIsNone(high["recommendations"][0]["additional_upper_bound"])

    def test_empty_starts_and_storage(self):
        self.node.update(storage_ok=False, slot_age_s=900)
        self.snapshot["ads"] = [
            {
                "ClusterId": 99,
                "ProcId": 0,
                "NumJobStarts": 0,
                "NumShadowStarts": 3,
                "JobStatus": 1,
            }
        ]
        result = monitor.report(self.snapshot, now=self.stamp)
        self.assertIn("stale_slot:worker", result["flags"])
        self.assertIn("storage_error:worker", result["flags"])
        self.assertIn("empty_start_suspected:99.0", result["flags"])

    def test_incident_partial_queue(self):
        path = self.root / "Live.log"
        path.write_text("""2026-01-10T00:00:00+00:00
10 job 1 undefined 3 1 1768003000 100.0 5.0 10 5 1 1768003000 1 1768003001
slot1@worker Unclaimed Idle 3 1000 5000 1768003000 1000 1.23
004 (10.000.000) 2026-01-09 23:59:00 Job was evicted. Code 1007 Subcode 0
    0  -  Run Bytes Sent By Job
""")
        result = monitor.replay(path, now=self.stamp)
        self.assertIn("partial_queue", result["flags"])
        self.assertIn("zero_return:10.0", result["flags"])
        self.assertIn("starter_error_1007:10.0", result["flags"])

    def test_offline_load_without_context(self):
        path = self.root / "load.json"
        path.write_text(
            json.dumps(
                {
                    "end": self.snapshot["as_of"],
                    "readings": [1, 2, 3, 4],
                    "reserved_cpu": {"worker": 6, "second": 2},
                    "allocated_new": {"worker": {"3": 6}, "second": {"4": 2}},
                    "worker": {"julia_cpu": 2, "seconds": 20, "per_pid": {"7": 2}},
                    "linux": {"cpu_2": 1.5, "steal_percent": 0, "seconds": 20},
                }
            )
        )
        result = monitor.replay(path, now=self.stamp)
        self.assertIn("state_missing", result["flags"])
        self.assertEqual(result["hosts"]["worker"]["julia_cpu"], 2)
        self.assertNotIn("julia_cpu", result["hosts"]["second"])

    def test_watch_no_mutation_and_replay(self):
        args = Namespace(
            samples=2,
            interval=2,
            probe=[],
            output=self.root,
            design=None,
            execute=self.root,
        )

        def fake(*cmd):
            if cmd[0] == "condor_config_val":
                return "worker"
            if cmd[0] == "condor_status":
                return json.dumps(
                    [
                        {
                            "Machine": "worker",
                            "Cpus": 2,
                            "TotalSlotCpus": 4,
                            "Memory": 100,
                            "TotalSlotMemory": 200,
                            "Disk": 1000,
                            "LastHeardFrom": self.stamp,
                        }
                    ]
                )
            if cmd[0] == "condor_q":
                return json.dumps(
                    [
                        {
                            "JobStatus": 2,
                            "ClusterId": 7,
                            "ProcId": 0,
                            "RemoteHost": "slot1@worker",
                            "RequestCpus": 2,
                            "JobCurrentStartDate": self.stamp,
                            "QCLAttempt": "example",
                        }
                    ]
                )
            if cmd[0] == "condor_history":
                raise subprocess.TimeoutExpired(cmd, 8)
            if cmd[0] == "condor_tail":
                return "QCL_STEP (stage = :field, step = 9, mode = :free)"
            self.fail(cmd)

        rss = {"MemTotal": 400, "MemAvailable": 300}
        samples = [([0] * 8, rss, {}, {}), ([10, 0, 0, 10, 0, 0, 0, 0], rss, {}, {})]
        with (
            patch.object(observe, "read", side_effect=fake),
            patch.object(observe.time, "sleep") as sleep,
            patch.object(observe.pool_load, "sample", side_effect=samples * 2),
        ):
            snapshots = list(observe.watch_pool(args, monitor.progress))
        self.assertEqual(sleep.call_count, 2)
        self.assertEqual(len(list(self.root.glob("pool-*.json"))), 2)
        self.assertIn("history:TimeoutExpired", snapshots[-1]["flags"])
        self.assertEqual(snapshots[-1]["ads"][0]["previous_step"]["step"], 9)
        for path in self.root.glob("pool-*.json"):
            self.assertEqual(monitor.replay(path)["queue"]["running"], 1)
        args.samples = 100_000
        with self.assertRaises(ValueError):
            next(observe.watch_pool(args, monitor.progress))
