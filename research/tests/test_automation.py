"""Проверки координатора в изолированных каталогах и на доступной описи V843."""

import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cycle import coordination, delivery, evidence, memory, registry, review

ROOT = memory.ROOT
BUNDLE = ROOT / ".build/next/day17/morning18"


class AutomationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / "test.db"
        self.now = datetime.now(UTC)
        self.name = "sample"
        self.spec = {"dependencies": {"pool": ["pool"], "charge": ["physics"]}}
        self.s = {
            "name": self.name,
            "reports": {"a": "v1"},
            "as_of": self.now.isoformat(),
            "counts": {},
            "pairs": [],
            "fields": {},
            "acceptance": {},
            "attempts": [],
            "accepted": 0,
        }
        self.counter = {
            "total": {"calls": 1, "uncached": 20, "output": 2, "compactions": 0}
        }

    def update(self):
        report = {"review": self.s, "gates": {}}

        def sync(db):
            return registry.sync(
                db,
                report,
                self.spec,
                None,
                self.counter,
                self.now - timedelta(hours=1),
                self.now + timedelta(hours=1),
                coordination.budget(self.counter),
            )

        with patch.object(registry, "archive", return_value={}):
            delta = memory.track(report, memory.load(self.db), self.db, on_update=sync)
        return report["cycle"], delta["changed"]

    def task(self, key="charge", op="claim", **opts):
        return coordination.branch(
            self.db,
            self.name,
            op,
            key,
            change="measure",
            prediction="J",
            control="run twice",
            **opts,
        )

    def test_control_ownership_expiry(self):
        self.update()
        item = self.task()
        self.assertEqual(self.task()["state"], "duplicate")
        self.assertEqual(self.task(item["ticket"], "poll")["state"], "active")
        later = self.now + timedelta(minutes=21)
        self.assertEqual(
            self.task(item["ticket"], "poll", now=later)["state"], "expired"
        )
        self.assertEqual(self.task(now=later)["state"], "active")
        self.assertEqual(self.task("other")["state"], "unknown")

    def test_lead_reviews_current_versions_before_repeating_a_route(self):
        self.spec["lead"] = {"decision": "charge", "routes": ["radial", "angle"]}
        c, _ = self.update()
        self.assertEqual(c["lead"]["pending"], ["radial", "angle"])
        self.assertEqual(c["lead"]["gaps"]["radial"], "experiment")
        self.assertEqual(self.task("radial")["state"], "merge_required")
        independent = self.task("pool")["ticket"]

        def update(key, finding):
            old = memory.load(self.db)[key]
            memory.record(
                dict(
                    old,
                    previous=memory.fingerprint(old),
                    finding=finding,
                    sources=["research/knowledge/cases.toml"],
                ),
                self.db,
            )

        refs = " ".join(f"{k}@{v}" for k, v in c["lead"]["versions"].items())
        update("charge", "Общий контроль " + refs)
        self.assertEqual(self.update()[0]["lead"]["pending"], [])
        ticket = self.task("radial")["ticket"]
        update("radial", "Изменение опоры")
        self.assertEqual(self.task(ticket, "poll")["state"], "decision_changed")
        # Новый результат другой ветви после сводки не теряется даже до cycle.
        self.assertEqual(self.task("radial")["lead"]["pending"], ["radial"])
        self.assertEqual(self.task("angle")["state"], "active")
        self.assertEqual(self.task(independent, "poll")["state"], "active")
        self.assertEqual(self.update()[0]["lead"]["pending"], ["radial"])

    def test_lead_configuration(self):
        for routes in ([], "angle", ["charge"], ["missing"], ["angle", "angle"]):
            with self.subTest(routes=routes), self.assertRaises(ValueError):
                coordination.leadership(
                    {"decision": "charge", "routes": routes}, memory.seed()
                )

    def test_known_operation(self):
        self.assertTrue(memory.operations("сверка повторов"))
        for item in memory.read(memory.BOOK.with_name("operations.toml"))["operation"]:
            self.assertTrue((ROOT / item["source"]).is_file())

    def test_branch_limit_release_and_stale(self):
        self.update()
        keys = [self.task(k)["ticket"] for k in ("charge", "pool", "angle")]
        self.assertEqual(self.task("radial")["state"], "capacity")
        self.assertEqual(self.task(keys[0], "finish")["state"], "finished")
        self.assertEqual(self.task("radial")["state"], "active")
        self.assertEqual(
            self.task(now=self.now + timedelta(hours=1))["state"], "refresh_required"
        )

    def test_lead_and_four_routes(self):
        keys = ["angle", "radial", "pool", "chain"]
        self.spec["lead"] = {"decision": "charge", "routes": keys}
        c, _ = self.update()
        refs = " ".join(f"{k}@{v}" for k, v in c["lead"]["versions"].items())
        entry = dict(memory.seed()["charge"], finding=refs)
        entry["previous"] = memory.fingerprint(memory.seed()["charge"])
        entry["sources"] = ["research/knowledge/cases.toml"]
        memory.record(entry, self.db)
        self.update()
        active = [self.task(k) for k in ["charge", *keys]]
        self.assertEqual([x["state"] for x in active], ["active"] * 5)
        self.assertEqual(self.task("angle")["state"], "duplicate")
        self.assertEqual(self.task("volume")["state"], "capacity")
        self.assertEqual(self.task(active[0]["ticket"], "finish")["state"], "finished")
        self.assertEqual(self.task("volume")["state"], "active")

    def test_invalidate_only_dependent(self):
        self.update()
        left = self.task(depends=["radial"])
        right = self.task("pool")
        old = memory.seed()["radial"]
        memory.record(
            dict(
                old,
                previous=memory.fingerprint(old),
                finding="changed",
                sources=["research/CURRENT.md"],
            ),
            self.db,
        )
        t = self.task(left["ticket"], "poll")
        self.assertEqual(t["state"], "decision_changed")
        self.assertEqual(t["updated"][0]["finding"], "changed")
        self.assertEqual(self.task(right["ticket"], "poll")["state"], "active")

    def test_budget_and_evidence_stop(self):
        self.update()
        self.task()
        self.task("pool")
        self.s["attempts"] = [
            {
                "receipt_sha256": "a",
                "resources": {
                    "task_cpu_seconds": 7200,
                    "returned_unix_s": self.now.timestamp(),
                },
                "cluster": 17,
            }
        ]
        new, delta = self.update()
        self.assertEqual(delta, ["физика"])
        self.assertEqual(new["stopped"], {"charge": "evidence_changed"})
        self.assertEqual(new["review_needed"], ["charge"])
        self.assertEqual(new["cpu_hours"], 2)
        again, delta = self.update()
        self.assertEqual((again["added"], delta), (0, []))
        self.assertEqual(again["review_needed"], ["charge"])
        self.assertEqual(
            registry.lookup(self.db, "17", 1)["returns"][0][1]["cluster"], 17
        )
        self.counter["total"]["uncached"] = 12_000_000
        self.assertEqual(self.update()[0]["stopped"], {"pool": "budget"})
        self.assertEqual(self.task()["state"], "budget")

    def test_compactions_do_not_stop_or_block_branches(self):
        self.update()
        ticket = self.task()["ticket"]
        self.counter["total"]["compactions"] = 250
        cycle, _ = self.update()
        self.assertNotIn("compactions", cycle["budget"]["limits"])
        self.assertEqual(self.task(ticket, "poll")["state"], "active")
        self.assertEqual(self.task("pool")["state"], "active")

    def test_legacy_compaction_limit_is_ignored(self):
        self.counter["total"]["compactions"] = 25
        limits = {"compactions": 25, "output": 3}
        self.assertTrue(coordination.budget(self.counter, limits)["allow_new"])
        self.counter["total"]["output"] = 3
        self.assertEqual(coordination.budget(self.counter, limits)["exhausted"], ["output"])
        with self.assertRaises(ValueError):
            coordination.budget(self.counter, {"compaction": 1})

    def test_verification_depth_is_not_a_software_change(self):
        source = self.s["provenance"] = {"receipt_sha256": "a", "verified_outputs": 3}
        self.update()
        source["verified_outputs"] = 69
        self.assertEqual(self.update()[1], [])
        source["receipt_sha256"] = "b"
        self.assertEqual(self.update()[1], ["внедрение"])

    def test_pending_until_decision(self):
        self.update()
        self.s["fields"]["example"] = 1
        self.update()
        self.assertEqual(self.task()["review_needed"], ["charge"])
        old = memory.seed()["charge"]
        memory.record(
            dict(
                old,
                previous=memory.fingerprint(old),
                finding="updated",
                sources=["research/CURRENT.md"],
            ),
            self.db,
        )
        self.assertEqual(self.update()[0]["review_needed"], [])

    def test_records_and_rollback(self):
        self.update()
        old = memory.seed()["charge"]
        memory.record(
            dict(
                old,
                previous=memory.fingerprint(old),
                status="excluded",
                sources=["research/CURRENT.md"],
            ),
            self.db,
        )
        report, _ = self.update()
        self.assertEqual(report["metrics"]["tokens_per_resolution"], 22)
        self.assertIsNone(report["metrics"]["cpu_h_per_resolution"])
        self.s["reports"] = {}
        with self.assertRaisesRegex(ValueError, "Пропал"):
            self.update()
        with closing(sqlite3.connect(self.db)) as db:
            self.assertIn(
                "a",
                json.loads(db.execute("SELECT payload FROM programs").fetchone()[0])[
                    "reports"
                ],
            )

    def test_discovery_and_boundaries(self):
        spec = {"reports": ["a.json"], "discover": ["*.json"]}
        for name in ("b.json", "a.json", "unfinished.part"):
            (self.root / name).touch()
        paths = review.reports_in(self.root, spec, lambda p: self.root / p)
        self.assertEqual([p.name for p in paths], ["a.json", "b.json"])
        spec["discover"] = ["../*.json"]
        with self.assertRaises(ValueError):
            review.reports_in(self.root, spec, lambda p: self.root / p)
        with self.assertRaises(ValueError):
            coordination.budget({}, {"output": -1})

    def test_damaged_packet(self):
        inbox = self.root / "inbox"
        card = self.root / "card.toml"
        card.write_text("test = true")
        result = self.root / "result"
        result.mkdir()
        (result / "receipt.toml").write_text('[outputs]\n"check.toml"="bad"\n')
        (result / "check.toml").write_text("")
        with self.assertRaisesRegex(ValueError, "квитанции"):
            delivery.receive(card, result, inbox)
        self.assertFalse(inbox.exists())
        payload = inbox / ("a" * 64)
        payload.mkdir(parents=True)
        (payload / "seal.json").write_text('{"pass1.json":"bad"}')
        with self.assertRaises(ValueError):
            list(delivery.packets(inbox))

    def test_search_markdown(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            registry.initialize(db)
            count = registry.archive(db)
            self.assertGreater(count["passages"], 100)
            self.assertEqual(registry.archive(db), count)
        self.assertTrue(registry.lookup(self.db, "7259", 1)["passages"])

    def test_receive_once_then_assess(self):
        result = self.root / "result"
        summary = result / "primary/summary.toml"
        summary.parent.mkdir(parents=True)
        summary.write_text("test = true")
        marker = result / "receipt.toml"
        marker.write_text("test = true")
        key = evidence.digest(marker)
        receipt = {"outputs": {"primary/summary.toml": evidence.digest(summary)}}
        plan = {
            "configuration": {"field_stride": 27},
            "input_sha256": "a" * 64,
            "source_identity": {
                k: {"source_tree_sha256": "b" * 64} for k in ("runner", "core")
            },
        }
        inbox = self.root / "inbox"
        args = (self.root / "card", result, inbox)
        parts = (result, {"primary": summary}, key, receipt, plan)
        with (
            patch.object(delivery, "inspect", return_value=parts),
            patch.object(
                review,
                "component",
                side_effect=[[{}], {}, [{}], {"assessment": "test"}, {}],
            ) as component,
        ):
            self.assertFalse(delivery.receive(*args)["assessed"])
            self.assertEqual(delivery.receive(*args)["status"], "reused")
            self.assertTrue(delivery.receive(*args, matrices=True)["assessed"])
            self.assertEqual(delivery.receive(*args, matrices=True)["status"], "reused")
            self.assertEqual(component.call_count, 5)
        self.assertIn("assessment.json", dict(delivery.packets(inbox))[inbox / key])
        (inbox / key / "assessment.json").write_text("{}")
        with self.assertRaises(ValueError):
            list(delivery.packets(inbox))

    def test_scan_waits_for_receipt_and_keeps_input_separate(self):
        incoming, inbox = self.root / "incoming", self.root / "inbox"
        attempt = incoming / "case"
        result = attempt / "result"
        result.mkdir(parents=True)
        receipt = result / "receipt.toml"
        receipt.write_text("test = true")
        stdout = attempt / "job.out"
        stdout.write_text("QCL_RECEIPT pending")
        with self.assertRaises(ValueError):
            delivery.scan(incoming, result)
        with patch.object(delivery, "receive") as receive:
            delivery.scan(incoming, inbox)
            receive.assert_not_called()
            card = attempt / "inputs/v843/case.toml"
            card.parent.mkdir(parents=True)
            card.touch()
            stdout.write_text("QCL_RECEIPT " + evidence.digest(receipt))
            delivery.scan(incoming, inbox)
            receive.assert_called_once_with(card, result, inbox)

    @unittest.skipUnless(
        (BUNDLE / "weekend/pass1/local7259.json").exists(), "нужен архив V843"
    )
    def test_replay_report_7259(self):
        source = BUNDLE / "weekend/pass1/local7259.json"
        facts = review.costs([source, source])
        self.assertEqual(len(facts), 1)
        h = next(iter(facts))
        pair = BUNDLE / memory.read(ROOT / "research/knowledge/v843.toml")["pair"]
        self.assertEqual(evidence.digest(pair / "receipt.toml"), h)
