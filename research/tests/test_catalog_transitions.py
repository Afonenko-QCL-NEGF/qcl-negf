"""Переход от локальной описи к принятой копии и повторное использование пути."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cycle import capture, catalog, delivery, evidence


class CatalogTransitionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.db = root / "memory.sqlite3"
        self.inbox = root / "inbox"
        self.incoming = root / "incoming"
        self.attempt = self.incoming / "one"
        self.result = self.attempt / "result"
        self.result.mkdir(parents=True)
        self.receipt = self.result / "receipt.toml"
        self.receipt.write_text("[outputs]\n")
        (self.attempt / "jobid.txt").write_text("8123.2")

    def batch(self, stamp):
        batch = capture.prepare(self.db, {}, self.inbox, self.incoming, True)
        return dict(batch, seen=stamp)

    def accept(self, stamp):
        sha = evidence.digest(self.receipt)
        packet = self.inbox / sha
        packet.mkdir(parents=True)
        card = self.attempt / "case.toml"
        card.write_text('name="test"')
        row = {"receipt_sha256": sha, "input": {"card_sha256": evidence.digest(card)}}
        (packet / "pass1.json").write_text(json.dumps({"results": [row]}))
        (packet / "primary.toml").write_text("")
        hashes = {p.name: evidence.digest(p) for p in packet.iterdir()}
        (packet / "seal.json").write_text(json.dumps(hashes))
        delivery._save_source(packet, card, self.result, sha, checked={})
        items = list(delivery.catalog_entries(self.inbox, sha))
        catalog.save(self.db, {"seen": stamp, "items": items})

    def rows(self, job="8123.2", **options):
        return catalog.lookup(self.db, job, **options)["entries"]

    def test_receive_retires_only_the_matching_copy(self):
        other = self.incoming / "another"
        other.mkdir()
        (other / "receipt.toml").write_bytes(self.receipt.read_bytes())
        delayed = self.batch(20)
        catalog.save(self.db, dict(delayed, seen=10))
        self.accept(30)
        catalog.save(self.db, delayed)
        catalog.save(self.db, self.batch(40))
        self.assertEqual(
            {(r["kind"], r["root"]) for r in self.rows()},
            {("receipt", str(self.result)), ("local", str(other))},
        )
        old = [r for r in self.rows(history=True) if not r["current"]]
        self.assertEqual([r["root"] for r in old], [str(self.attempt)])

    def test_reused_path_keeps_both_attempts(self):
        self.accept(10)
        (self.attempt / "jobid.txt").write_text("999.1")
        self.receipt.write_text("# another run\n[outputs]\n")
        catalog.save(self.db, self.batch(20))
        (old,) = self.rows()
        (new,) = self.rows("999.1")
        self.assertEqual((old["kind"], old["state"]), ("receipt", "missing"))
        self.assertEqual(new["kind"], "local")
        self.assertEqual(
            new["metadata"]["receipt_sha256"], evidence.digest(self.receipt)
        )

    def test_receipt_replaces_an_older_local_at_reused_path(self):
        catalog.save(self.db, self.batch(10))
        (self.attempt / "jobid.txt").write_text("999.1")
        self.receipt.write_text("# another run\n[outputs]\n")
        self.accept(20)
        catalog.save(self.db, self.batch(30))
        self.assertFalse(self.rows())
        self.assertEqual(len(self.rows(history=True)), 1)
        self.assertEqual([r["kind"] for r in self.rows("999.1")], ["receipt"])

    def test_unchanged_newer_observation_blocks_out_of_order_update(self):
        first = self.batch(10)
        catalog.save(self.db, first)
        (self.attempt / "jobid.txt").write_text("999.1")
        delayed = self.batch(20)
        catalog.save(self.db, dict(first, seen=30))
        catalog.save(self.db, delayed)
        self.assertFalse(self.rows("999.1"))
        self.assertEqual(len(self.rows(history=True)), 1)

    def test_cached_scan_does_not_yield_to_an_older_receive(self):
        catalog.save(self.db, self.batch(10))
        latest = self.batch(30)
        self.assertEqual(latest["items"], [])
        catalog.save(self.db, latest)
        self.accept(20)
        self.assertEqual([r["kind"] for r in self.rows()], ["local"])
        catalog.save(self.db, self.batch(40))
        self.assertEqual([r["kind"] for r in self.rows()], ["receipt"])
