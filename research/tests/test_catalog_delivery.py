"""Опись возврата не зависит от физического заключения и места исходных данных."""

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import qcl
from cycle import delivery, evidence, review


class DeliveryCatalogTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.inbox = root / "inbox"
        self.incoming = root / "incoming"
        self.attempt = self.incoming / "first"
        self.result = self.attempt / "result"
        self.card = self.attempt / "inputs/bosco/case.toml"
        self.card.parent.mkdir(parents=True)
        self.card.write_text('name = "Bosco"')
        other = self.attempt / "inputs/v843/case.toml"
        other.parent.mkdir(parents=True)
        other.write_text('name = "V843"')
        (self.attempt / "jobid.txt").write_text("8123.2\n")
        pair = self.result / "bdd"
        primary = pair / "primary"
        primary.mkdir(parents=True)
        self.matrix = primary / "data.bin"
        self.matrix.write_bytes(b"sample")
        plan = f"""
input_sha256 = "{evidence.digest(self.card)}"
measure = "radial"
[configuration]
field_stride = 27
[execution_options]
[source_identity.core]
source_tree_sha256 = "{"a" * 64}"
[source_identity.runner]
source_tree_sha256 = "{"b" * 64}"
[passport]
interfaces_nm = [0]
faces_nm = [0, 1]
error_nm = 0
tolerance_nm = 1e-10
"""
        (pair / "check.toml").write_text(plan)
        (primary / "summary.toml").write_text(
            plan + "[matsubara.continuation]\nresume = false\n"
        )
        outputs = "".join(
            f'"{p.relative_to(self.result).as_posix()}" = "{evidence.digest(p)}"\n'
            for p in sorted(pair.rglob("*"))
            if p.is_file()
        )
        receipt = self.result / "receipt.toml"
        receipt.write_text("task_cpu_seconds = 42\n[outputs]\n" + outputs)
        self.key = evidence.digest(receipt)
        self.stdout = self.attempt / "job.out"
        self.stdout.write_text("QCL_RECEIPT " + self.key + "\n")
        self.packet = self.inbox / self.key
        self.component = self.enterContext(
            patch.object(review, "component", side_effect=[[{}], {}])
        )

    def entries(self):
        return {
            entry["root"]: entry
            for entry in delivery.catalog_entries(self.inbox, self.key)
        }

    def test_receive_registers_before_next_cycle(self):
        db = self.inbox.parent / "test.sqlite3"

        def run(*args):
            return qcl.run(qcl.parser().parse_args(["--db", str(db), *map(str, args)]))

        first = run("receive", self.card, self.result)
        self.assertEqual(first["catalog"]["added"], 1)
        self.assertEqual(run("receive", self.card, self.result)["catalog"]["added"], 0)
        (row,) = run("catalog", "--job", "8123.2", "data.bin")["entries"]
        self.assertEqual(row["files"][0]["state"], "verified")
        self.assertEqual(row["metadata"]["receipt_sha256"], self.key)
        self.assertNotIn("physical", row["metadata"])
        self.assertEqual(run("catalog", "--sync")["sync"]["added"], 0)

    def test_receipt_not_assigned_to_first_job_in_range(self):
        (self.attempt / "jobid.txt").write_text("8123.2 - 8123.7")
        delivery.scan(self.incoming, self.inbox)
        self.assertNotIn("job", self.entries()[str(self.result)])

    def test_completed_bosco_and_missing_source(self):
        self.stdout.write_text("QCL_RECEIPT pending\n")
        delivery.scan(self.incoming, self.inbox)
        self.assertFalse(self.entries())
        self.stdout.write_text("QCL_RECEIPT " + self.key + "\n")
        delivery.scan(self.incoming, self.inbox)
        row = self.entries()[str(self.result)]
        self.assertEqual((row["job"], row["proc"]), (8123, 2))
        self.assertEqual(row["metadata"]["input_sha256"], evidence.digest(self.card))
        self.assertEqual(row["metadata"]["card"], str(self.card))
        self.assertEqual(row["metadata"]["resources"], {"task_cpu_seconds": 42})
        self.assertEqual(row["state"], "verified")
        self.assertEqual(len(row["files"]), 4)
        matrix = next(f for f in row["files"] if f["path"].endswith("data.bin"))
        self.assertEqual(matrix["sha256"], evidence.digest(self.matrix))
        self.assertEqual((matrix["size"], matrix["role"]), (6, "primary"))
        self.assertFalse(list(delivery.catalog_entries(self.inbox, "f" * 64)))
        self.result.rename(self.attempt / "relocated")
        missing = self.entries()[str(self.result)]
        self.assertEqual(missing["state"], "missing")
        self.assertEqual(missing["key"], row["key"])
        for old, new in zip(row["files"], missing["files"], strict=True):
            self.assertEqual(new, {**old, "state": "missing"})

    def test_another_copy_is_declared_until_inspected(self):
        delivery.receive(self.card, self.result, self.inbox)
        copy = self.incoming / "second"
        shutil.copytree(self.attempt, copy)
        result = copy / "result"
        digest = evidence.digest

        def light(path):
            self.assertNotEqual(path.suffix, ".bin")
            return digest(path)

        with (
            patch.object(delivery, "digest", light),
            patch.object(evidence, "digest", light),
        ):
            delivery.scan(self.incoming, self.inbox)
            delivery.scan(self.incoming, self.inbox)
            entries = self.entries()
        first, second = entries[str(self.result)], entries[str(result)]
        self.assertNotEqual(first["key"], second["key"])
        self.assertEqual(first["state"], "verified")
        self.assertEqual(second["state"], "declared")
        received = delivery.receive(copy / "inputs/bosco/case.toml", result, self.inbox)
        self.assertEqual(received["status"], "reused")
        delivery.scan(self.incoming, self.inbox)
        self.assertEqual(self.entries()[str(result)]["state"], "verified")
        self.assertEqual(self.component.call_count, 2)
        self.matrix.write_bytes(b"broken")
        self.assertEqual(self.entries()[str(self.result)]["state"], "declared")
        with self.assertRaisesRegex(ValueError, "квитанции"):
            delivery.receive(self.card, self.result, self.inbox)

    def test_legacy_packet_and_damaged_inventory(self):
        delivery.receive(self.card, self.result, self.inbox)
        (self.packet / "sources").rename(self.attempt / "old")
        legacy = self.entries()[str(self.packet)]
        self.assertEqual(
            {f["path"] for f in legacy["files"]}, {"pass1.json", "primary.toml"}
        )
        delivery.scan(self.incoming, self.inbox)
        self.assertEqual(self.entries()[str(self.result)]["state"], "declared")
        source = next((self.packet / "sources").glob("*.json"))
        record = json.loads(source.read_text())
        record["receipt"] += "\n"
        source.write_text(json.dumps(record))
        with self.assertRaisesRegex(ValueError, "Опись"):
            self.entries()
        record["checksum"] = delivery.fingerprint(
            {k: v for k, v in record.items() if k != "checksum"}
        )
        source.write_text(json.dumps(record))
        with self.assertRaisesRegex(ValueError, "пакету"):
            self.entries()
        self.assertEqual(len(list(delivery.packets(self.inbox))), 1)

    def test_receipt_replaced_at_same_path(self):
        delivery.scan(self.incoming, self.inbox)
        first = self.entries()[str(self.result)]
        (self.result / "receipt.toml").write_text('[outputs]\n"other"="sha"')
        row = self.entries()[str(self.result)]
        self.assertEqual(row["key"], first["key"])
        self.assertTrue(all(f["state"] == "missing" for f in row["files"]))

    def test_another_copy_requires_matching_job_and_card(self):
        delivery.scan(self.incoming, self.inbox)
        second = self.incoming / "second"
        shutil.copytree(self.attempt, second)
        card = second / "inputs/bosco/case.toml"
        card.write_text("invalid = true")
        with self.assertRaisesRegex(ValueError, "карточки"):
            delivery.scan(self.incoming, self.inbox)
        card.write_bytes(self.card.read_bytes())
        (second / "job.toml").write_text("wrong = true")
        with self.assertRaisesRegex(ValueError, "чужого задания"):
            delivery.scan(self.incoming, self.inbox)
        self.assertEqual(list(self.entries()), [str(self.result)])
