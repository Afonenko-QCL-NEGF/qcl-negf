"""Проверки на временных каталогах без подключения к планировщику."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cycle import pool_catalog as pool


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


class PoolCatalogTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.runs = Path(temp.name)
        self.job = self.runs / "series/run"
        self.job.mkdir(parents=True)

    def test_receipt_and_windows_names(self):
        (self.job / "result").mkdir()
        (self.job / "result/check.log").write_text("ok")
        (self.job / "result/receipt.toml").write_text(
            f'[outputs]\n"check.log" = "{sha("ok")}"\n'
        )
        (self.job / r"result\tables.tar").write_bytes(b"partial")
        (self.job / r"result\tests.log").write_text(f"{sha('archive')}  tables.tar\r\n")
        (self.job / "receipt").write_text(f"{sha('ok')}  result/check.log\n")
        result = pool.inspect_files(self.job)
        self.assertNotIn("incomplete", result)
        rows = {r["path"]: r for r in result["files"]}
        self.assertEqual(rows["result/check.log"]["state"], "verified")
        self.assertEqual(
            rows[r"result\tables.tar"],
            {
                "path": r"result\tables.tar",
                "size": 7,
                "state": "declared",
                "sha256": sha("archive"),
                "evidence": r"result\tests.log",
            },
        )

    def test_no_reading_matrices_inputs_or_links(self):
        batch = self.job / "batch/a"
        batch.mkdir(parents=True)
        (batch / "A.bin").write_bytes(b"matrix")
        (batch / "summary.toml").write_text(
            f'input_sha256="{sha("input")}"\n[mode_files.A]\nsha256="{sha("fixture")}"'
        )
        (self.job / "inputs").mkdir()
        (self.job / "inputs/private.log").write_text("input")
        (self.job / "link.log").symlink_to(self.job / "inputs/private.log")
        (self.job / "dirlink").symlink_to(self.job / "inputs")
        (self.job / "large.log").write_bytes(b"x" * (pool.MAX_BYTES + 1))
        with patch.object(pool.os, "fdopen", wraps=os.fdopen) as readers:
            result = pool.inspect_files(self.job)
        self.assertEqual(readers.call_count, 1)
        self.assertEqual(result["identity"]["input_sha256"], [sha("input")])
        self.assertNotIn("incomplete", result)
        rows = {r["path"]: r for r in result["files"]}
        self.assertEqual(
            set(rows), {"batch/a/A.bin", "batch/a/summary.toml", "large.log"}
        )
        self.assertEqual(rows["batch/a/A.bin"]["state"], "declared")
        self.assertEqual(rows["batch/a/A.bin"]["sha256"], sha("fixture"))
        self.assertNotIn("sha256", rows["large.log"])
        self.assertIn("incomplete", pool.inspect_files(self.job / "dirlink"))
        self.assertIn("incomplete", pool.inspect_files(self.job / "absent"))

    def test_bad_receipts_do_not_certify_incomplete_results(self):
        (self.job / "check.log").write_text("bad")
        (self.job / "receipt").write_text(
            f"{sha('ok')}  check.log\n{sha('ok')}  absent\n{sha('ok')}  ../outside\n"
        )
        result = pool.inspect_files(self.job)
        rows = {r["path"]: r for r in result["files"]}
        self.assertEqual(rows["check.log"]["state"], "observed")
        self.assertEqual(rows["check.log"]["sha256"], sha("bad"))
        self.assertEqual(rows["absent"]["state"], "missing")
        self.assertNotIn("../outside", rows)
        self.assertIn("sha256 mismatch", result["incomplete"])

    def test_log_budget_cannot_starve_manifests(self):
        for i in range(3):
            (self.job / f"{i}.log").write_bytes(b"x" * 256)
        (self.job / "summary.toml").write_text(f'[mode_files.A]\nsha256="{sha("ok")}"')
        (self.job / "A.bin").write_bytes(b"matrix")
        with patch.object(pool, "MAX_BYTES", 256):
            result = pool.inspect_files(self.job)
        self.assertNotIn("incomplete", result)
        rows = {r["path"]: r for r in result["files"]}
        self.assertNotIn("sha256", rows["2.log"])
        self.assertEqual(rows["A.bin"]["sha256"], sha("ok"))

    def test_bdd_transport_carries_only_fresh_arrays(self):
        packet = self.job / "packet"
        packet.mkdir()
        names = ["bdd_fresh_n", "bdd_fresh_p", "bdd_fresh_U", "bdd_used_U"]
        summary = "".join(
            f'[mode_files.{name}]\nsha256="{sha(name)}"\n' for name in names
        )
        (packet / "summary.toml").write_text(summary)
        (packet / "causal.toml").write_text("ok")
        (packet / "transport.toml").write_text(
            'schema = "qcl-negf-bdd-transport/v1"\n'
            f'summary_sha256="{sha(summary)}"\ncausal_sha256="{sha("ok")}"\n'
        )
        for stem in names[:3]:
            (packet / f"{stem}.bin").write_bytes(b"matrix")
        self.assertNotIn("incomplete", pool.inspect_files(self.job))
        (packet / "summary.toml").write_text(summary + "\n")
        self.assertIn("sha256 mismatch", pool.inspect_files(self.job)["incomplete"])

    def test_active_ssd_and_historical_runs(self):
        active = self.runs / "active"
        runs = self.runs / "runs"
        folders = [active / "new", runs / "old"]
        for folder in folders:
            folder.mkdir(parents=True)
            (folder / "job.log").write_text("ok")
        paths = folders + [active, runs, active / "../other", self.runs / "active2/new"]
        rows = [
            {"Iwd": str(path), "ClusterId": i, "ProcId": 0, "JobStatus": 4}
            for i, path in enumerate(paths)
        ]
        with (
            patch.object(pool, "RUNS", runs),
            patch.object(pool, "ACTIVE", active),
            patch.object(pool.subprocess, "run") as query,
        ):
            query.side_effect = [
                subprocess.CompletedProcess([], 0, json.dumps(batch))
                for batch in ([], rows)
            ]
            result = pool._collect(0, [])
        self.assertEqual(
            [row["Iwd"] for row in result["history"]], list(map(str, folders))
        )
        for row in result["history"]:
            self.assertEqual(row["files"][0]["sha256"], sha("ok"))
        for call in query.call_args_list:
            args = call.args[0]
            constraint = args[args.index("-constraint") + 1]
            self.assertIn("/runs|", constraint)
            self.assertIn("/active)/", constraint)

    def test_both_hosts_all_procs_and_old_returns(self):
        ad = {
            "Iwd": str(self.job),
            "ClusterId": 8,
            "QDate": 1,
            "ProcId": 3,
            "JobStatus": 5,
        }
        queue = [
            ad,
            dict(ad, Iwd=str(self.runs / "../outside")),
            dict(ad, Iwd=str(self.runs)),
        ]
        history = [
            dict(ad, JobStatus=4, ProcId=1, LastRemoteHost="slot1@QC", Env="secret"),
            dict(ad, JobStatus=3, ProcId=2, LastRemoteHost="slot2@qcl-condor"),
        ]
        replies = [
            subprocess.CompletedProcess([], 0, json.dumps(rows))
            for rows in (queue, history[1:], history[:1])
        ]
        (self.job / "job.log").write_text("finished")
        with (
            patch.object(pool, "RUNS", self.runs),
            patch.object(pool.time, "time", return_value=2000),
            patch.object(pool.subprocess, "run", side_effect=replies) as query,
            patch.object(pool, "inspect_files", wraps=pool.inspect_files) as inspect,
        ):
            result = pool._collect(1000, ["8.1", "8.2", "8.3"])
        self.assertEqual(result["as_of"], 2000)
        self.assertEqual(result["ads"], [dict(ad, files=[])])
        self.assertEqual([r["ProcId"] for r in result["history"]], [2, 1])
        self.assertNotIn("Env", result["history"][1])
        inspect.assert_called_once_with(self.job)
        for row in result["history"]:
            self.assertEqual(row["files"][0]["path"], "job.log")
        args = query.call_args_list[1].args[0]
        self.assertEqual(args[0], "condor_history")
        constraint = args[args.index("-constraint") + 1]
        self.assertEqual(
            args[args.index("-since") + 1], "CompletionDate > 0 && CompletionDate < 880"
        )
        self.assertIn("CompletionDate >= 880", constraint)
        self.assertIn("EnteredCurrentStatus >= 880", constraint)
        old = query.call_args_list[2].args[0]
        self.assertIn(
            "ClusterId == 8 && ProcId == 1", old[old.index("-constraint") + 1]
        )
        self.assertEqual(old[old.index("-limit") + 1], "1")
        self.assertIn("-scanlimit", old)

    def test_recheck_without_history_or_duplicate_traversal(self):
        queued = [{"Iwd": str(self.job), "ClusterId": 2, "ProcId": 0, "JobStatus": 2}]
        replies = [
            subprocess.CompletedProcess([], 0, s) for s in (json.dumps(queued), "  \n")
        ]
        retry = {
            "1.0": str(self.job),
            "1.1": str(self.job),
            "1.2": str(self.runs / "../outside"),
            "1.3": str(self.runs),
            "2.0": str(self.job),
        }
        (self.job / "job.log").write_text("ok")
        with (
            patch.object(pool, "RUNS", self.runs),
            patch.object(pool.subprocess, "run", side_effect=replies) as query,
            patch.object(pool, "inspect_files", wraps=pool.inspect_files) as inspect,
        ):
            result = pool._collect(0, ["1.0"], retry)
        self.assertEqual(query.call_count, 2)
        self.assertEqual(result["history"], [])
        inspect.assert_called_once_with(self.job)
        rechecked = result["rechecked"]
        self.assertEqual(set(rechecked), {"1.0", "1.1", "1.2", "1.3"})
        self.assertEqual(rechecked["1.0"]["files"][0]["sha256"], sha("ok"))
        self.assertEqual(rechecked["1.0"], rechecked["1.1"])
        self.assertIn("incomplete", rechecked["1.2"])
        self.assertIn("incomplete", rechecked["1.3"])

    def test_transport(self):
        reply = {"as_of": 7, "ads": [], "history": []}
        with patch.object(pool.subprocess, "run") as call:
            with self.assertRaises(ValueError):
                pool.fetch(10, ["8.2 || true"])
            call.assert_not_called()
            call.return_value = subprocess.CompletedProcess([], 0, json.dumps(reply))
            self.assertEqual(pool.fetch(5, ["1.0"]), reply)
            self.assertEqual(
                call.call_args.args[0][-4:], ["qcl-condor", "python3", "-IB", "-"]
            )
            compile(call.call_args.kwargs["input"], "<remote>", "exec")
            call.side_effect = subprocess.TimeoutExpired("ssh", 1)
            with self.assertRaises(OSError):
                pool.fetch(5, [])

    def test_two_dags_share_directory_but_not_results(self):
        for name in ("left", "right"):
            (self.job / (name + ".dag")).write_text("test")
            (self.job / (name + ".dag.dagman.log")).write_text("log")
        child = self.job / "child"
        child.mkdir()
        (child / "core.rev").write_text("a" * 40 + "\n")
        row = {
            "JobStatus": 4,
            "ClusterId": 7,
            "ProcId": 0,
            "Iwd": str(self.job),
            "Cmd": "/usr/bin/condor_dagman",
            "UserLog": str(self.job / "left.dag.dagman.log"),
        }
        with (
            patch.object(pool, "_query", side_effect=[[], [row]]),
            patch.object(pool, "RUNS", self.runs),
        ):
            result = pool._collect(0, [])
        files = result["history"][0]["files"]
        self.assertEqual(
            [x["path"] for x in files], ["left.dag", "left.dag.dagman.log"]
        )
        self.assertEqual(pool.inspect_files(child)["identity"]["core.rev"], "a" * 40)
