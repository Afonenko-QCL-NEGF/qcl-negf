"""Отбор архивных опор отделён от проверки и регистрации исходного среза."""

import io
import json
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import qcl
from cycle import capture, coordination, delivery, evidence, memory, review


class ArchiveScopeTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = root / "unused.sqlite"
        self.bundle = root / "bundle"
        self.bundle.mkdir()
        fields = self.bundle / "fields.json"
        fields.write_text('{"schema":"v843-weekend-comparisons/v1","version":1}')
        sha = evidence.digest(fields)
        self.spec = root / "spec.toml"
        self.spec.write_text(f"""
name = "V843"
as_of = "2026-12-18T22:20:00+03:00"
reports = ["fields.json"]
discover = ["returns/*.json"]
archive_reports = "{memory.fingerprint({fields.name: sha})}"
archive_fields_sha256 = "{sha}"
""")
        # Подменяем выход Analysis, оставляя сверку хешей и разбор описи.
        self.analysis = {
            "accepted": 0,
            "total": 4,
            "diagnostic_only": True,
            "acceptance": {"supported": False},
            "counts": {
                "numerical_pairs": 0,
                "balanced_pairs": 0,
                "rejected": 0,
                "unknown": 0,
                "missing_references": 4,
                "incomplete_controls": 4,
            },
            "fields": {"field": {"reference": "archive-ref", "missing": ["control"]}},
            "attempts": [],
        }
        gates = {
            "pin": {"revision": "a" * 40},
            "tree_verified": True,
            "improvements": [],
        }
        self.enterContext(patch.object(review, "component", return_value=self.analysis))
        self.enterContext(patch.object(evidence, "gates", return_value=gates))
        self.enterContext(patch.object(memory, "load", return_value={}))

    def invoke(self, action, *options):
        argv = ["--db", self.db, action, "--bundle", self.bundle, "--spec", self.spec]
        args = qcl.parser().parse_args([*map(str, argv), *map(str, options)])
        report = qcl.run(args)
        with redirect_stdout(io.StringIO()) as out:
            qcl.render(action, report, history=args.history)
        self.assertFalse(self.db.exists())
        return json.loads(json.dumps(report, allow_nan=False)), out.getvalue()

    def use_legacy_spec(self):
        baseline = self.spec
        self.enterContext(patch.object(review, "DEFAULT_SPEC", baseline))
        self.spec = baseline.with_name("legacy.toml")
        self.spec.write_text(
            "\n".join(
                line
                for line in baseline.read_text().splitlines()
                if not line.startswith("archive_")
            )
        )

    def test_legacy_spec_uses_default_source_hashes_only(self):
        self.use_legacy_spec()
        for action in ("brief", "review"):
            result, text = self.invoke(action)
            self.assertTrue(result["review"]["archive_only"])
            self.assertNotIn("accepted", result["review"])
            self.assertIn("review --history", text)
            full, _ = self.invoke(action, "--history")
            self.assertEqual(full["review"]["total"], 4)
        (self.bundle / "fields.json").write_text(
            '{"schema":"v843-weekend-comparisons/v1","version":2}'
        )
        fresh, _ = self.invoke("brief")
        self.assertEqual(fresh["review"]["total"], 4)

    def test_archive_survives_move_and_history_is_explicit(self):
        self.bundle = shutil.copytree(self.bundle, self.bundle.parent / "copy")
        for action in ("brief", "review"):
            with self.subTest(action=action):
                result, text = self.invoke(action)
                self.assertTrue(result["review"]["archive_only"])
                self.assertIn("review --history", text)
                self.assertNotIn("опорных полей", text)
                self.assertNotIn("archive-ref", json.dumps(result))
                self.assertNotIn("accepted", result["review"])
                old, text = self.invoke(action, "--history")
                self.assertIn("archive-ref", text)
                self.assertEqual(old["review"]["total"], 4)

    def test_new_fields_with_same_numbers_are_visible(self):
        (self.bundle / "fields.json").write_text(
            '{"schema":"v843-weekend-comparisons/v1","version":2}'
        )
        self.analysis["fields"]["field"]["reference"] = "new-ref"
        result, text = self.invoke("brief")
        self.assertEqual(result["review"]["accepted"], 0)
        self.assertEqual(result["review"]["total"], 4)
        self.assertIn("new-ref", text)
        self.assertIn("0 из 4", text)

    def test_partial_archive_keeps_field_role_and_fresh_pool(self):
        source = self.invoke("brief", "--history")[0]["review"]
        spec = memory.read(self.spec)
        # Опись другого узла без необязательной части архива.
        spec["archive_reports"] = memory.fingerprint(
            source["reports"] | {"optional/summary.toml": "a" * 64}
        )
        source["pool"] = {
            "as_of": "2026-12-30T08:30:00+03:00",
            "flags": ["fresh"],
            "hosts": {},
        }
        visible = review.current(source, spec)
        self.assertNotIn("accepted", visible)
        self.assertIn("fresh", "\n".join(review.lines(visible)))
        self.assertEqual(source["total"], 4)
        self.assertIn("missing_references", source["counts"])

    def test_missing_declared_file_still_fails_verification(self):
        (self.bundle / "fields.json").rename(self.bundle / "unknown.json")
        for options in ((), ("--history",)):
            with self.assertRaises(FileNotFoundError):
                self.invoke("brief", *options)

    def test_inbox_and_discovery_do_not_reactivate_old_fields(self):
        self.use_legacy_spec()
        item = self.bundle.parent / "inbox" / "packet" / "pass1.json"
        item.parent.mkdir(parents=True)
        item.write_text("{}")
        self.analysis["attempts"].append(
            {"cluster": 42, "files": "not_reported", "steps": {"primary": None}}
        )
        self.analysis["counts"]["unknown"] = 1
        packet = (item.parent, {item.name: evidence.digest(item)})
        with patch.object(delivery, "packets", return_value=[packet]):
            inbox = self.invoke("review", "--inbox", item.parent.parent)
        returns = self.bundle / "returns"
        returns.mkdir()
        item.rename(returns / item.name)
        for result, text in (inbox, self.invoke("brief")):
            current = result["review"]
            self.assertFalse(current["archive_only"])
            self.assertNotIn("accepted", current)
            self.assertNotIn("total", current)
            self.assertNotIn("missing_references", current["counts"])
            self.assertNotIn("archive-ref", json.dumps(result))
            self.assertEqual(current["attempts"][0]["cluster"], 42)
            self.assertIn("без оценки 1", text)
            self.assertNotIn("опорных полей", text)

    def test_cycle_registers_full_input_even_when_delta_is_empty(self):
        self.use_legacy_spec()

        def track(report, *args, **kwargs):
            self.assertEqual(report["review"]["total"], 4)
            self.assertIn("field", report["review"]["fields"])
            report["cycle"] = {
                "catalog": {
                    "added": 0,
                    "updated": 0,
                    "files": 0,
                    "imported": 0,
                    "pool": "offline",
                    "pending": 0,
                    "incomplete": 0,
                    "warnings": [],
                },
                "added": 0,
                "cpu_hours": None,
                "stopped": {},
                "review_needed": [],
                "metrics": {
                    "accepted": 0,
                    "resolved": 1,
                    "integration_seconds": [],
                    "host_usage": {},
                },
                "budget": {"allow_new": True, "metered": True},
            }
            return {"changed": []}

        with (
            patch.object(capture, "settings", return_value={}),
            patch.object(capture, "prepare", return_value={"items": []}),
            patch.object(capture, "reviewed", return_value=[]),
            patch.object(coordination, "measure", return_value=({}, None, None)),
            patch.object(memory, "track", side_effect=track),
        ):
            result, text = self.invoke("cycle", "--offline")
            self.assertNotIn("accepted", result["cycle"]["metrics"])
            self.assertEqual(result["cycle"]["metrics"]["resolved"], 1)
            self.assertNotIn("archive-ref", text)
            old, text = self.invoke("cycle", "--offline", "--history")
            self.assertEqual(old["cycle"]["metrics"]["accepted"], 0)
            self.assertIn("archive-ref", text)
