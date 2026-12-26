"""Цикл и поиск. Вместо планировщика используются только локальные объявления."""

import sqlite3
import sys
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import qcl
from cycle import capture, catalog, evidence, memory, pool_catalog, registry, review


def ad(job=8123, proc=0, status=2, **extra):
    return {
        "ClusterId": job,
        "ProcId": proc,
        "QDate": 70,
        "JobStatus": status,
        "Iwd": "/srv/project/attempt",
        "QCLAttempt": "test77",
        **extra,
    }


class CatalogTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / "memory.sqlite3"
        self.cfg = self.root / "catalog.toml"
        self.cfg.write_text("pool=true\nsince=75\n")
        self.fetch = self.enterContext(patch.object(pool_catalog, "fetch"))

    def command(self, *args):
        return qcl.run(qcl.parser().parse_args(["--db", str(self.db), *map(str, args)]))

    def poll(self, stamp, ads=(), history=(), rechecked=None):
        self.fetch.return_value = {
            "as_of": stamp,
            "ads": ads,
            "history": history,
            "rechecked": rechecked or {},
        }
        return self.command("catalog", "--sync", "--catalog-config", self.cfg)["sync"]

    def test_ordinary_cycle_and_find(self):
        spec = self.root / "spec.toml"
        spec.write_text('name="test"')
        summary = {
            "name": "test",
            "as_of": "2026-12-01T00:00:00+00:00",
            "counts": {},
            "pairs": [],
            "fields": {},
            "acceptance": {},
            "reports": {},
            "attempts": [{"cluster": 2, "physical": "unknown", "attempt": "x"}],
            "accepted": 0,
        }
        self.enterContext(patch.object(memory, "DB", self.db))
        self.enterContext(patch.object(review, "review", return_value=summary))
        self.enterContext(patch.object(registry, "archive", return_value={}))
        self.enterContext(patch.object(evidence, "gates", return_value={}))
        self.fetch.return_value = {"as_of": 100, "ads": [ad()], "history": []}
        args = ("cycle", "--spec", spec, "--sessions", self.root)
        first = self.command(*args)
        self.assertEqual(first["cycle"]["catalog"]["added"], 2)
        self.assertEqual(first["cycle"]["added"], 1)
        self.fetch.return_value = {
            "as_of": 110,
            "ads": [],
            "history": [ad(status=4, ExitCode=0)],
        }
        second = self.command(*args)
        self.assertEqual(second["cycle"]["catalog"]["updated"], 1)
        self.assertEqual(second["cycle"]["added"], 0)
        self.assertEqual(second["delta"]["changed"], [])
        row = self.command("find", "8123")["catalog"]["entries"][0]
        self.assertEqual(row["state"], "exit0")
        self.assertNotIn("physical", row["metadata"])
        self.assertEqual(
            self.command("catalog", "2")["entries"][0]["metadata"]["physical"],
            "unknown",
        )
        self.fetch.reset_mock()
        self.command(*args, "--offline")
        self.fetch.assert_not_called()

    def test_queue_history_and_retries(self):
        self.assertEqual(self.poll(101, [ad(), ad(proc=1, status=5)])["pending"], 2)
        self.fetch.assert_called_once_with(75, [], {})
        self.assertEqual(self.poll(102, [ad(), ad(proc=1, status=5)])["updated"], 0)
        self.fetch.assert_called_with(101, ["8123.0", "8123.1"], {})
        self.fetch.side_effect = OSError("offline")
        info = self.command("catalog", "--sync", "--catalog-config", self.cfg)["sync"]
        self.assertEqual(info["pool"], "unavailable")
        self.assertEqual(catalog.checkpoint(self.db)[0], 102)
        self.fetch.side_effect = None
        row = ad(status=4, ExitCode=3, incomplete="not returned")
        info = self.poll(103, [ad()], [row])
        self.assertEqual(info["pending"], 2)
        self.assertIn("8123.1", info["warnings"][0])
        self.assertEqual(
            self.command("catalog", "8123.0")["entries"][0]["state"], "exit3"
        )
        files = [
            {
                "path": "nested/pair.bin",
                "size": 10,
                "state": "declared",
                "sha256": "af" * 32,
            }
        ]
        self.poll(104, [], [ad(proc=1, status=3)], {"8123.0": {"files": files}})
        self.fetch.assert_called_with(103, ["8123.1"], {"8123.0": row["Iwd"]})
        self.assertEqual(catalog.checkpoint(self.db), (104, {}))
        self.assertEqual(
            len(self.command("catalog", "8123.0", "--history")["entries"]), 3
        )
        self.assertEqual(len(self.command("catalog", "8123")["entries"]), 2)
        self.assertEqual(
            self.command("catalog", "AFAFAF")["entries"][0]["files"][0]["bytes"], 10
        )
        self.assertFalse(
            self.command("catalog", "--job", "8123.1", "pair.bin")["entries"]
        )
        self.assertEqual(
            self.command("catalog", "8123.1")["entries"][0]["state"], "removed"
        )
        self.assertEqual(self.poll(102, [ad()])["pool"], "superseded")
        self.assertEqual(catalog.checkpoint(self.db), (104, {}))

    def test_default_local_incoming_and_cache(self):
        attempt = self.root / "incoming/one"
        attempt.mkdir(parents=True)
        (attempt / "jobid.txt").write_text("8112.3")
        self.assertEqual(self.command("catalog", "--sync")["sync"]["added"], 1)
        with patch.object(pool_catalog, "inspect_files", side_effect=AssertionError):
            self.assertEqual(self.command("catalog", "--sync")["sync"]["updated"], 0)
        (attempt / "one.bin").write_bytes(b"test")
        self.assertEqual(self.command("catalog", "--sync")["sync"]["updated"], 1)
        self.assertEqual(self.command("catalog", "one.bin")["entries"][0]["job"], 8112)
        self.fetch.assert_not_called()

    def test_import_only_once_and_rollback(self):
        path = self.root / "snapshot.db"
        with closing(sqlite3.connect(path)) as db, db:
            db.execute(
                "CREATE TABLE results(job,state,origin,location,sha256,bytes,evidence,utc)"
            )
            db.execute(
                "INSERT INTO results VALUES(77,'archived','saved.bin','server:path','af13',9,'proof','utc')"
            )
        batch = {
            "archive": path,
            "seen": time.time_ns(),
            "items": [{"key": "invalid"}],
            "as_of": 90,
        }
        with self.assertRaises(KeyError):
            catalog.save(self.db, batch)
        self.assertEqual(catalog.checkpoint(self.db), (0, {}))
        batch["items"] = []
        self.assertEqual(catalog.save(self.db, batch)["imported"], 1)
        self.assertEqual(catalog.save(self.db, batch)["imported"], 0)
        self.assertEqual(
            self.command("catalog", "AF13", "--job", "77")["archive"][0]["bytes"], 9
        )
        self.assertFalse(self.command("catalog", "saved.bin", "--job", "7")["archive"])

    def test_read_only_lookup_in_clean_copy(self):
        self.assertFalse(self.command("catalog", "8123.1")["entries"])
        self.assertFalse(self.db.exists())
        self.fetch.assert_not_called()

    def test_receipt_links_unlabelled_copy_without_guessing_a_job(self):
        folder = self.root / "incoming/attempt/result"
        folder.mkdir(parents=True)
        receipt = folder / "receipt.toml"
        receipt.write_text("[outputs]\n")
        artifact = {
            "path": r"result\receipt.toml",
            "state": "observed",
            "sha256": evidence.digest(receipt),
        }
        self.poll(101, history=[ad(status=4, ExitCode=0, files=[artifact])])
        rows = self.command("catalog", "8123.0")["entries"]
        self.assertEqual([r["kind"] for r in rows], ["pool", "local"])
        self.assertIsNone(rows[1]["job"])
        self.assertFalse(self.command("catalog", "8123.7")["entries"])
        self.assertEqual(
            len(
                self.command("catalog", "project/attempt/result/receipt.toml")[
                    "entries"
                ]
            ),
            1,
        )

    def test_reviewed_receipt_does_not_assert_missing_outputs(self):
        receipt = self.root / "receipt.toml"
        receipt.write_text(f'[outputs]\n"missing.bin"="{"f" * 64}"\n')
        digest = evidence.digest(receipt)
        origin = {"receipt_sha256": digest, "verified_outputs": 0, "hashes": {}}
        data = {
            "name": "test",
            "attempts": [{"cluster": 77, "receipt_sha256": digest}],
            "provenance": origin,
        }
        (row,) = capture.reviewed(data, self.root, {"pair": "."})
        self.assertEqual(row["files"][1]["state"], "missing")
        origin["verified_outputs"] = 1
        with self.assertRaises(ValueError):
            list(capture.reviewed(data, self.root, {"pair": "."}))
