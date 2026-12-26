"""Локальная опись на небольших искусственных выкладках."""

import hashlib
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cycle import local_catalog, pool_catalog


class LocalCatalogTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root / "ret9999/r19/packetminus"
        self.folder.mkdir(parents=True)

    def item(self):
        (row,) = local_catalog.entries(self.root)
        return row

    def test_submit_event_and_declared_matrix(self):
        (self.folder / "job.log").write_bytes(
            b"000 (8529.002.000) submitted\r\n001 (21.000.000) running\r\n"
        )
        (self.folder / "receipt").write_text(f"{'b' * 64}  A.bin\n")
        (self.folder / "A.bin").write_bytes(b"small fixture")
        first = self.item()
        self.assertEqual((first["job"], first["proc"]), (8529, 2))
        self.assertEqual(first["root"], str(self.folder))
        self.assertEqual(first["state"], "observed")
        matrix = next(f for f in first["files"] if f["path"] == "A.bin")
        self.assertEqual((matrix["state"], matrix["sha256"]), ("declared", "b" * 64))
        self.assertEqual(first, self.item())
        (self.folder / "jobid.txt").write_text("8529.2 - 8529.2\n")
        self.assertEqual(self.item()["job"], 8529)

    def test_ambiguous_jobs_do_not_claim_files(self):
        job = self.folder / "jobid.txt"
        log = self.folder / "job.log"
        job.write_text("10.0 - 10.1\n")
        self.assertNotIn("job", self.item())
        job.write_text("10.0\n")
        log.write_text("000 (11.000.000) submitted\n")
        row = self.item()
        self.assertEqual(row["metadata"]["job_candidates"], ["10.0", "11.0"])
        self.assertNotIn("job", row)
        self.assertNotIn("proc", row)
        self.assertEqual(row["state"], "incomplete")
        log.write_bytes(b"000 (10.000.000)\n" + b"x" * pool_catalog.MAX_BYTES)
        self.assertNotIn("job", self.item())
        log.write_text("000 (10.000.000)\n000 (12.000.000)\n")
        self.assertNotIn("job", self.item())

    def test_result_without_job_and_nested_receipt(self):
        result = self.folder / "result"
        result.mkdir()
        receipt = result / "receipt.toml"
        receipt.write_text(f'[outputs]\n"missing.bin"="{"a" * 64}"\n')
        (result / "receipt").touch()
        row = self.item()
        self.assertEqual(row["root"], str(self.folder))
        self.assertNotIn("job", row)
        self.assertEqual(row["state"], "incomplete")
        self.assertIn("missing.bin", row["metadata"]["incomplete"])
        self.assertEqual(
            row["metadata"]["receipt_sha256"],
            hashlib.sha256(receipt.read_bytes()).hexdigest(),
        )
        self.assertIn("missing", {f["state"] for f in row["files"]})

    def test_receipt_requires_one_observed_hash(self):
        manifest = self.folder / "receipt"
        manifest.write_text(f"{'f' * 64}  result/receipt.toml\n")
        self.assertNotIn("receipt_sha256", self.item()["metadata"])
        manifest.write_text("")
        (self.folder / "receipt.toml").write_text("[outputs]\n")
        (self.folder / r"result\receipt.toml").write_text("# other\n[outputs]\n")
        row = self.item()
        self.assertNotIn("receipt_sha256", row["metadata"])
        self.assertIn("ambiguous receipt", row["metadata"]["incomplete"])

    def test_submitted_and_exclusions(self):
        for name in (".hidden", "env", "inputs"):
            directory = self.root / name
            directory.mkdir()
            (directory / "jobid.txt").write_text("999.0")
        (self.root / "link").symlink_to(self.folder)
        (self.root / "jobid.txt").symlink_to(self.root / "env/jobid.txt")
        (self.folder / "job.log").symlink_to(self.root / "env/jobid.txt")
        (self.folder / "submitted").touch()
        row = self.item()
        self.assertEqual([f["path"] for f in row["files"]], ["submitted"])
        self.assertNotIn("job", row)
        self.assertEqual(row["state"], "incomplete")
        (self.folder / "jobid.txt").write_text("12.0\n")
        registered = self.item()
        self.assertEqual(registered["key"], row["key"])
        self.assertEqual(registered["job"], 12)
        with self.assertRaises(ValueError):
            list(local_catalog.entries(self.root / "link"))

    def test_nested_id_does_not_claim_entire_group(self):
        (self.folder.parent / "submitted").touch()
        (self.folder / "jobid.txt").write_text("12.0")
        row = self.item()
        self.assertEqual(row["root"], str(self.folder.parent))
        self.assertEqual(row["metadata"]["job_candidates"], ["12.0"])
        self.assertNotIn("job", row)
