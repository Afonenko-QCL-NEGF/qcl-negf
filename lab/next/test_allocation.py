import io
import json
import unittest
from contextlib import redirect_stdout
from copy import deepcopy
from datetime import datetime
from unittest.mock import patch

import monitor
import observe


class Placement(unittest.TestCase):
    def setUp(self):
        self.stamp = int(datetime.fromisoformat("2026-01-10T00:00:00Z").timestamp())
        self.snapshot = {
            "schema": "qcl-pool/v1",
            "as_of": "2026-01-10T00:00:00Z",
            "ads": [],
            "history": [],
            "design": [],
            "hosts": {
                "worker": {
                    "state": "Unclaimed",
                    "activity": "Idle",
                    "reserved_cpus": 0,
                    "advertised_cpus": 6,
                    "free_slot_cpus": 6,
                    "vm_total_mib": 8500,
                    "advertised_mib": 8000,
                    "free_slot_mib": 8000,
                    "vm_available_mib": 4500,
                    "free_slot_disk_kib": 50000,
                    "disk_available_kib": 23000,
                    "slot_age_s": 20,
                    "measured_at": self.stamp,
                }
            },
        }
        self.node = self.snapshot["hosts"]["worker"]
        for i, (group, priority) in enumerate(
            [
                ("slow", 5),
                ("fast", 1),
                ("unknown", 1),
                ("slow", 1),
                ("slow", 0),
                ("fast", 0),
            ],
            1,
        ):
            row = {
                "worker": "worker",
                "name": str(i),
                "key": str(i) * 64,
                "nominal_min": 10,
                "group": group,
                "rev": "r",
                "job_id": f"{i}.0",
                "cpus": 2,
                "memory_mib": 2000,
                "disk_mib": 10,
                "job_priority": priority,
            }
            self.snapshot["design"].append(row)
            ad = {
                "ClusterId": i,
                "ProcId": 0,
                "QCLAttempt": row["name"],
                "QCLPhysicsKey": row["key"],
                "RequestCpus": 2,
                "RequestMemory": 2000,
                "RequestDisk": 10240,
                "JobStatus": 1,
                "NumJobStarts": 0,
            }
            if i > 4:
                ad.update(
                    JobStatus=4,
                    NumJobStarts=1,
                    RemoteHost="slot1@worker",
                    ExitCode=0,
                    RemoteWallClockTime=1200 if i == 5 else 300,
                    RemoteUserCpu=500,
                    RemoteSysCpu=10,
                )
                self.snapshot["history"].append(ad)
            else:
                self.snapshot["ads"].append(ad)

    def plan(self, age=0):
        return monitor.report(
            self.snapshot, now=self.stamp + age, reserve_mib=500, reserve_disk_mib=2
        )["plan"]

    def field_pair(self, host):
        self.snapshot["hosts"] = {host: self.node}
        self.node.update(
            advertised_cpus=30,
            free_slot_cpus=30,
            advertised_mib=55296,
            free_slot_mib=55296,
            vm_total_mib=38804,
            vm_available_mib=33711,
        )
        self.snapshot["history"] = []
        del self.snapshot["ads"][2:]
        del self.snapshot["design"][2:]
        for row, ad in zip(self.snapshot["design"], self.snapshot["ads"]):
            row.update(worker=host, cpus=15, memory_mib=18432, group="pair")
            ad.update(RequestCpus=15, RequestMemory=18432)

    def test_qcl_condor_uses_parent_slot_memory(self):
        host = "qcl-condor"
        self.field_pair(host)
        result = monitor.report(
            self.snapshot, now=self.stamp, reserve_mib=500, reserve_disk_mib=2
        )
        self.assertTrue(result["hosts"][host]["memory_overadvertised"])
        self.assertIn("RAM слота свободно/всего 55296/55296", monitor.compact(result))
        self.assertFalse(result["flags"])
        self.assertEqual(result["recommendations"][0]["additional_upper_bound"], 2)
        self.assertEqual(len(result["plan"]["selected"]), 2)
        self.assertEqual(result["plan"]["remaining"][host]["memory_mib"], 18432)

        # A running request is already deducted from the parent slot.
        self.snapshot["ads"][0].update(
            JobStatus=2, NumJobStarts=1, RemoteHost="slot1_1@qcl-condor", step=0
        )
        self.node.update(
            reserved_cpus=15, free_slot_cpus=15, free_slot_mib=36864, vm_available_mib=1
        )
        self.assertEqual(self.plan()["remaining"][host]["memory_mib"], 18432)
        with patch.dict(self.snapshot["ads"][0], MemoryUsage=18433):
            self.assertIn("running_over_budget:1.0", self.plan()["blocked"])
        self.node["free_slot_mib"] = 18431
        self.assertEqual(self.plan()["deferred"][0]["reason"], "memory_mib")

    def test_qcl_condor_requires_fresh_slot_and_disk(self):
        self.field_pair("qcl-condor")
        del self.node["vm_available_mib"], self.node["vm_total_mib"]
        self.assertEqual(len(self.plan()["selected"]), 2)
        self.assertTrue(self.plan(age=590)["blocked"])
        with patch.dict(self.node, free_slot_mib=55297):
            self.assertTrue(self.plan()["blocked"])
        self.node["disk_available_kib"] = 2048
        self.assertEqual(self.plan()["deferred"][0]["reason"], "disk_kib")

    def test_qc_retains_guest_memory_limit_and_reserve(self):
        self.field_pair("QC")
        self.assertIn("memory_overadvertised:QC", self.plan()["blocked"])
        self.node.update(vm_total_mib=65536, vm_available_mib=36864)
        self.assertEqual(len(self.plan()["selected"]), 1)
        self.assertEqual(self.plan()["remaining"]["QC"]["memory_mib"], 17932)
        self.assertEqual(self.plan()["deferred"][0]["reason"], "memory_mib")

    def test_rss_expression_in_history_and_running_job(self):
        expression = "/Expr(((ResidentSetSize + 1023) / 1024))/"
        past = self.snapshot["history"][1]
        past.update(MemoryUsage=expression, ResidentSetSize=2000 * 1024)
        self.assertIn("2", [v["name"] for v in self.plan()["selected"]])
        past["ResidentSetSize"] += 1
        self.assertEqual(self.plan()["deferred"][0]["reason"], "budget_exceeded")
        live = self.snapshot["ads"][0]
        live.update(
            JobStatus=2,
            RemoteHost="slot1@worker",
            MemoryUsage=expression,
            ResidentSetSize=2000 * 1024 + 1,
        )
        result = monitor.report(self.snapshot, now=self.stamp)
        self.assertIn("running_over_budget:1.0", result["flags"])
        self.assertEqual(result["hosts"]["worker"]["jobs"][0]["MemoryUsage"], 2001)
        self.assertEqual(live["MemoryUsage"], expression)

    def test_unresolved_memory_blocks_allocation(self):
        past = self.snapshot["history"][0]
        for value in ("/Expr(((ResidentSetSize + 1023) / 1024))/", "/Expr(other)/",
                      -1, True, 2**4096, float("nan"), float("inf")):
            with self.subTest(value=value), patch.dict(past, MemoryUsage=value):
                result = monitor.report(
                    self.snapshot, now=self.stamp, reserve_mib=500, reserve_disk_mib=2
                )
                self.assertIn("unknown_memory:5.0", result["plan"]["blocked"])
                self.assertFalse(result["plan"]["selected"])
                for row in result["recommendations"]:
                    self.assertIsNone(row["additional_upper_bound"])

    def test_share_one_budget_between_groups(self):
        plan = self.plan()
        self.assertTrue(plan["dry_run"])
        self.assertFalse(plan["blocked"])
        self.assertEqual([x["name"] for x in plan["selected"]], ["1", "2"])
        self.assertEqual(plan["selected"][1]["duration_s"], 300)
        self.assertEqual(plan["selected"][1]["measured_jobs"], ["6.0"])
        self.assertEqual(
            plan["remaining"]["worker"], {"cpus": 2, "memory_mib": 0, "disk_kib": 472}
        )
        self.assertEqual(plan["projected_returns_per_hour"], 15)
        self.node["vm_available_mib"] = 8000
        self.assertEqual(self.plan()["deferred"][0]["reason"], "disk_kib")
        self.node["free_slot_disk_kib"] = 10240
        self.snapshot["ads"][1]["JobPrio"] = 100
        self.assertEqual([v["name"] for v in self.plan()["selected"]], ["2"])
        self.snapshot["history"][1]["MemoryUsage"] = 2001
        self.assertEqual(self.plan()["deferred"][0]["reason"], "budget_exceeded")

    def test_incomplete_stale_or_unsafe(self):
        self.assertTrue(
            monitor.report(self.snapshot, now=self.stamp)["plan"]["blocked"]
        )
        self.assertTrue(self.plan(age=590)["blocked"])  # slot age is 610 s now
        for changes in (
            {"partial_queue": True},
            {"flags": ["history:TimeoutExpired"]},
            {"counts": {"1": 5}},
        ):
            with patch.dict(self.snapshot, changes):
                self.assertFalse(self.plan()["selected"])
        for changes in (
            {"storage_ok": False},
            {"vm_total_mib": 1000},
            {"activity": "Retiring"},
            {"free_slot_cpus": 7},
            {"disk_available_kib": -1},
            {"measured_at": self.stamp - 601},
        ):
            with patch.dict(self.node, changes):
                self.assertTrue(self.plan()["blocked"])
                self.assertFalse(self.plan()["selected"])
        for changes in (
            {"JobStatus": 5},
            {"VacateReasonCode": 1007},
            {"NumJobStarts": 1},
            {"RequestCpus": 1},
            {"QCLStartBefore": self.stamp + 10},
        ):
            with patch.dict(self.snapshot["ads"][0], changes):
                self.assertFalse(self.plan(age=10)["selected"])
        for ad in self.snapshot["ads"][:2]:
            ad.update(QCLProblemKey="p", QCLMethodKey="m", QCLImplementationKey="i")
        self.assertIn("duplicate:declared_input", self.plan()["blocked"])

    def test_watch_replans_on_each_sample_without_condor(self):
        later = deepcopy(self.snapshot)
        later["hosts"]["worker"]["disk_available_kib"] = 2048
        stream = io.StringIO()
        with (
            patch(
                "sys.argv",
                [
                    "monitor",
                    "watch",
                    "--samples",
                    "2",
                    "--output",
                    "ignored",
                    "--json",
                    "--reserve-mib",
                    "500",
                    "--reserve-disk-mib",
                    "2",
                    "--dry-run",
                ],
            ),
            patch.object(observe, "watch_pool", return_value=[self.snapshot, later]),
            patch.object(monitor.time, "time", return_value=self.stamp),
            patch.object(observe, "read", side_effect=AssertionError),
            redirect_stdout(stream),
        ):
            monitor.main()
        plans = [json.loads(line)["plan"] for line in stream.getvalue().splitlines()]
        self.assertEqual([len(p["selected"]) for p in plans], [2, 0])
        self.assertEqual(plans[1]["deferred"][0]["reason"], "disk_kib")
