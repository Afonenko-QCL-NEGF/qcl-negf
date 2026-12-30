"""Малые контроли. Натурный архив нужен только для последнего теста."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cycle import coordination, evidence, maintenance, memory, review

ROOT = memory.ROOT
BUNDLE = ROOT / ".build/next/day17/morning18"
SPEC = ROOT / "research/knowledge/v843.toml"


class CycleTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = self.root / "isolated.sqlite"

    def test_book(self):
        entries = memory.load(self.db)
        self.assertIn("charge", entries)
        self.assertFalse(self.db.exists())
        self.assertEqual(memory.find(entries, "7259", 1)["matches"][0]["id"], "charge")
        self.assertEqual(
            memory.find(entries, "окно", 1)["matches"][0]["id"], "kinetic-window"
        )
        self.assertEqual(memory.find(entries, "не_существует_59142")["matched"], 0)

    def test_default_lead_tracks_each_route(self):
        config = memory.read(SPEC)["lead"]
        entries = memory.seed()
        lead = coordination.leadership(config, entries)
        self.assertEqual(lead["decision"], "iv29-program")
        self.assertEqual(set(lead["versions"]), {"iv29-route", "iv29-spectrum", "iv29-kinetics", "iv29-curves"})
        self.assertEqual(lead["pending"], [])
        for key in lead["versions"]:
            changed = dict(entries[key], finding="Новый результат")
            updated = coordination.leadership(config, {**entries, key: changed})
            self.assertEqual(updated["pending"], [key])

    def test_archived_lead_tracks_each_route(self):
        config = dict(decision="iv26-lead", routes=[
            "iv26-reference", "iv26-solver", "iv26-bosco", "iv26-precision"
        ])
        entries = memory.seed()
        lead = coordination.leadership(config, entries)
        self.assertEqual(lead["decision"], "iv26-lead")
        self.assertEqual(set(lead["versions"]), {
            "iv26-reference", "iv26-solver", "iv26-bosco", "iv26-precision"
        })
        # Старые версии в журнале построены на неизменном первом решении.
        self.assertEqual(lead["pending"], ["iv26-bosco", "iv26-precision"])
        refs = " ".join(f"{k}@{v}" for k, v in lead["versions"].items())
        entries["iv26-lead"] = dict(entries["iv26-lead"], finding=refs)
        lead = coordination.leadership(config, entries)
        self.assertEqual(lead["pending"], [])
        for key in lead["versions"]:
            changed = dict(entries[key], finding="Новый результат")
            updated = coordination.leadership(config, {**entries, key: changed})
            self.assertEqual(updated["pending"], [key])

    def test_new_and_concurrent_versions(self):
        row = {
            "id": "control",
            "status": "open",
            "scope": "scope",
            "finding": "initial",
            "next": "compare",
            "sources": ["research/CURRENT.md"],
        }
        v = memory.record(row, self.db)
        self.assertEqual(memory.record(row, self.db), v)
        new = dict(row, previous=v, finding="changed")
        memory.record(new, self.db)
        with self.assertRaises(ValueError):
            memory.record(dict(new, finding="stale update"), self.db)
        self.assertEqual(memory.load(self.db)["control"], new)

    def test_closed_case_requires_prediction(self):
        entries = memory.load(self.db)
        k = "kinetic-window"
        self.assertEqual(memory.check(entries, k)["decision"], "reuse")
        self.assertEqual(
            memory.check(entries, k, "U", "J", "profiles")["decision"], "review"
        )
        self.assertEqual(memory.check(entries, "x")["decision"], "unknown")
        closed = entries[k]
        row = dict(
            closed,
            previous=memory.fingerprint(closed),
            status="open",
            sources=["research/CURRENT.md"],
        )
        with self.assertRaisesRegex(ValueError, "prediction"):
            memory.record(row, self.db)
        changed = dict(row, change="new axis", prediction="J changes")
        with self.assertRaisesRegex(ValueError, "control"):
            memory.record(changed, self.db)
        with self.assertRaisesRegex(ValueError, "различаться"):
            memory.record(dict(changed, control="J changes"), self.db)
        memory.record(dict(changed, control="same baseline"), self.db)
        self.assertEqual(memory.load(self.db)[k]["status"], "open")

    def test_invalid_claims(self):
        base = memory.seed()["charge"]
        for bad in (
            {"sources": ["../outside"]},
            {"evidence": {"paired": "e"}},
            {"id": "INVALID"},
            {"status": "accepted"},
            {"next": ""},
        ):
            with self.assertRaises(ValueError):
                memory.validate(dict(base, **bad))

    def test_manifest(self):
        manifest = evidence.pin()
        self.assertEqual(len(manifest["tree"]), 40)
        copied = self.root / "runner"
        for path in [
            "Project.toml",
            "tools/quality/Project.toml",
            "docs/Project.toml",
            "Manifest.toml",
            "tools/quality/Manifest.toml",
        ]:
            target = copied / path
            target.parent.mkdir(exist_ok=True, parents=True)
            target.write_bytes((ROOT / "runner" / path).read_bytes())
        target.write_text(target.read_text().replace(manifest["tree"], "a" * 40))
        with self.assertRaisesRegex(ValueError, "Manifest"):
            evidence.pin(copied)

    def test_no_solver_is_unknown(self):
        result = evidence.gates(memory.seed(), self.root)
        self.assertFalse(result["tree_verified"])
        self.assertTrue(all(i["in_pin"] is None for i in result["improvements"]))

    def test_receipt_outputs(self):
        pair = self.root / "pair"
        pair.mkdir()
        matrix = pair / "matrix.bin"
        matrix.write_bytes(b"input")
        sums = {"matrix.bin": evidence.digest(matrix)}
        self.assertEqual(evidence.verify_outputs(pair, sums, sums), sums)
        matrix.write_bytes(b"other")
        with self.assertRaisesRegex(ValueError, "matrix.bin"):
            evidence.verify_outputs(pair, sums, sums)
        (pair / "link").symlink_to(matrix)
        (pair / "dir").symlink_to(pair)
        for name in (
            "../file",
            str(matrix),
            "link",
            "dir/matrix.bin",
            ".",
            "./matrix.bin",
        ):
            with self.subTest(name=name), self.assertRaises(ValueError):
                evidence.output_file(pair, name)

    def test_full_verification_requires_pair(self):
        spec = self.root / "spec.toml"
        spec.write_text("reports = []")
        with self.assertRaisesRegex(ValueError, "pair"):
            review.review(self.root, spec, None, full=True)

    def test_repeat_without_copies_or_symlinks(self):
        code = "import QCLNEGFRunner\nQCL_GEOMETRY=1\n" + "\n".join(
            f"a{i}=0" for i in range(10)
        )
        (self.root / "first.jl").write_text(code)
        (self.root / "copy.jl").write_text(code)
        (self.root / "other.jl").write_text(code + "\ny=2")
        (self.root / "packages").mkdir()
        (self.root / "packages/unrelated.jl").write_text(code + "y")
        if hasattr(os, "mkfifo"):
            os.mkfifo(self.root / "pipe")
        (self.root / "alias.py").symlink_to(self.root / "other.jl")
        a = maintenance.audit(self.root)
        self.assertEqual((a["files"], a["unique"], a["repeated"]), (3, 2, 2))
        self.assertEqual(a["owners"], {"Runner": 2})
        self.assertEqual(a["candidates"][0]["variants"], 2)

    def test_usage_no_inherited_window_or_duplicate_response(self):
        start = datetime.fromisoformat("2026-12-18T21:00:00+03:00")
        end = datetime.fromisoformat("2026-12-18T22:00:00+03:00")

        def line(kind, data, ts=start):
            return (
                json.dumps({"timestamp": ts.isoformat(), "type": kind, "payload": data})
                + "\n"
            )

        meta = {
            "id": "a",
            "timestamp": start.isoformat(),
            "thread_source": "subagent",
            "cwd": str(ROOT),
            "subagent_history_start_ordinal": 1,
        }
        usage = {
            "usage": {
                "input_tokens": 100,
                "cached_input_tokens": 70,
                "output_tokens": 5,
            },
            "thread_id": "a",
            "response_id": "r",
        }
        rows = (
            line("compacted", {}) * 2
            + line("token_usage_record", usage) * 2
            + line("token_usage_record", dict(usage, response_id="r2"), end)
        )
        (self.root / "first.jsonl").write_text(line("session_meta", meta) + rows)
        (self.root / "other.jsonl").write_text(
            line("session_meta", dict(meta, cwd="/other")) + rows
        )
        data = maintenance.usage(self.root, start, end)
        self.assertEqual(
            data["total"],
            {"calls": 1, "uncached": 30, "cached": 70, "output": 5, "compactions": 1},
        )
        self.assertEqual(data["threads"], {"branch": 1})

    def test_tracking_changes_and_old_slice(self):
        data = {
            "as_of": "2026-12-18T22:20:00+03:00",
            "name": "test",
            "attempts": [],
            "fields": {},
            "counts": {},
            "pairs": [],
            "acceptance": {},
        }
        report = {"review": data, "gates": {}}
        entries = memory.seed()
        self.assertIsNone(memory.track(report, entries, self.db)["previous_as_of"])
        self.assertEqual(memory.track(report, entries, self.db)["changed"], [])
        data["counts"]["rejected"] = 1
        self.assertEqual(memory.track(report, entries, self.db)["changed"], ["физика"])
        data["provenance"] = {"same_as_checkout": {"runner": False}}
        self.assertEqual(
            memory.track(report, entries, self.db)["changed"], ["внедрение"]
        )
        data["as_of"] = "2026-12-16T22:20:00+03:00"
        with self.assertRaisesRegex(ValueError, "поздний"):
            memory.track(report, entries, self.db)
        self.assertEqual(memory.load(self.db), entries)

    def test_bad_receipt(self):
        for name in ("check.toml", "primary/summary.toml", "replay/summary.toml"):
            path = self.root / name
            path.parent.mkdir(exist_ok=True)
            path.write_text("changed=true")
        (self.root / "receipt.toml").write_text('[outputs]\n"check.toml"="bad"\n')
        with self.assertRaisesRegex(ValueError, "квитанции"):
            evidence.compare_summaries(self.root, None)

    def test_wrong_design(self):
        spec = self.root / "test.toml"
        spec.write_text(
            'name="test"\nas_of="2026-12-18T22:20:00+03:00"\nreports=["test.toml"]\ndesign="test.toml"'
        )
        item = {
            "attempt": "one",
            "cluster": 1,
            "files": "verified",
            "core_revision": "a",
            "input_sha256": "b",
        }
        result = {
            "accepted": 0,
            "total": 1,
            "diagnostic_only": True,
            "acceptance": {},
            "counts": {},
            "fields": {},
            "attempts": [item],
        }
        plan = {
            "count": 1,
            "shared_cards": [],
            "conflicts": [],
            "unknown": {},
            "groups": {},
            "rows": [{"name": "one", "cluster": 1, "rev": "wrong", "card_sha": "b"}],
        }
        with (
            patch.object(review, "component", side_effect=[result, plan]),
            self.assertRaisesRegex(ValueError, "плана"),
        ):
            review.review(self.root, spec, None)

    def test_required_bundle_fails_closed(self):
        s = subprocess.run(
            [
                sys.executable,
                "-B",
                ROOT / "research/qcl.py",
                "--db",
                self.db,
                "review",
                "--bundle",
                self.root,
            ],
            capture_output=True,
            check=False,
        )
        self.assertEqual(s.returncode, 2)
        self.assertFalse(s.stdout)

    @unittest.skipUnless(
        (BUNDLE / "weekend/pass2/sample4/report.json").exists(),
        "нужен локальный пакет V843",
    )
    def test_archive_18_december(self):
        s = review.review(
            BUNDLE, SPEC, ROOT / ".build/next/QCLNEGF.jl", maintenance=True
        )
        self.assertEqual((s["accepted"], s["total"]), (0, 4))
        self.assertFalse(s["acceptance"]["supported"])
        self.assertEqual(s["counts"]["numerical_pairs"], 5)
        self.assertEqual(s["counts"]["balanced_pairs"], 1)
        self.assertEqual(s["counts"]["rejected"], 1)
        self.assertEqual(s["counts"]["unknown"], 4)
        self.assertEqual(s["provenance"]["cluster"], 7259)
        zero = s["provenance"]["zero"]
        self.assertEqual(zero["rows"], 6)
        self.assertEqual(
            zero["first_charge_failure"], {"reason": "direct_number", "step": 0}
        )
        self.assertAlmostEqual(
            zero["difference_N0"],
            s["attempts"][0]["first_peak"]["value"],
            places=14,
        )
        self.assertEqual(
            s["attempts"][0]["first_peak"]["criterion"], "zero_number_difference"
        )
        first = s["attempts"][0]["first_violation"]
        self.assertEqual(first["source"], "free_zero.checked_integrals")
        self.assertEqual((first["step"], first["criterion"]), (0, "zero_direct_number"))
        self.assertEqual(first["value"], abs(zero["initial"]["direct_number"] - 1))
        self.assertEqual(s["attempts"][0]["zero_history"]["rows"], 6)
        self.assertEqual(s["plan"]["count"], 534)
        self.assertEqual(s["plan"]["unknown"]["physics_key"], 534)
        self.assertAlmostEqual(
            s["pool"]["hosts"]["QC"]["julia_cpu"], 13.47096, places=4
        )
        self.assertIn("zero_return:7805.0", s["incident"]["flags"])
        self.assertTrue(s["audit"]["repeated"])
        self.assertIn("7263", "\n".join(review.lines(s)))
        visible = review.current(s, memory.read(SPEC))
        self.assertTrue(visible["archive_only"])
        self.assertNotIn("accepted", visible)
        self.assertNotIn("attempts", visible)
        self.assertIn("review --history", "\n".join(review.lines(visible)))
        legacy = memory.read(SPEC)
        del legacy["archive_reports"], legacy["archive_fields_sha256"]
        self.assertEqual(review.current(s, legacy), visible)
