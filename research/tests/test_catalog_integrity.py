"""При регистрации возвратов используем только проверенный срез файлов."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import qcl
from cycle import capture, delivery, evidence, memory, registry, review


class CatalogIntegrityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / "memory.sqlite3"
        self.pair = self.root / "pair"
        self.spec = self.root / "spec.toml"
        self.spec.write_text(
            'name="test"\nas_of="2026-12-01T10:00:00+03:00"\n'
            'reports=["report.json"]\npair="pair"\n'
        )
        (self.root / "report.json").write_text("{}")
        plan = """
input_sha256 = "test"
measure = "radial"
[configuration]
[execution_options]
[source_identity.core]
source_tree_sha256 = "core"
[source_identity.runner]
source_tree_sha256 = "runner"
[passport]
faces_nm = [0, 1]
error_nm = 0
tolerance_nm = 1e-10
"""
        names = ("check.toml", "primary/summary.toml", "replay/summary.toml")
        for name in names:
            path = self.pair / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(plan)
        self.matrix = self.pair / "data.bin"
        self.matrix.write_bytes(b"test")
        outputs = {n: evidence.digest(self.pair / n) for n in (*names, "data.bin")}
        receipt = self.pair / "receipt.toml"
        receipt.write_text(
            "[outputs]\n" + "".join(f'"{n}"="{sha}"\n' for n, sha in outputs.items())
        )
        result = {
            "accepted": 0,
            "total": 1,
            "diagnostic_only": True,
            "acceptance": {},
            "counts": {},
            "fields": {},
            "attempts": [
                {
                    "cluster": 10,
                    "receipt_sha256": evidence.digest(receipt),
                    "primary_sha256": outputs["primary/summary.toml"],
                    "restart_sha256": outputs["replay/summary.toml"],
                }
            ],
        }
        self.enterContext(patch.object(evidence, "ROOT", self.root))
        self.enterContext(patch.object(registry, "ROOT", self.root))
        self.enterContext(patch.object(evidence, "gates", return_value={}))
        self.enterContext(
            patch.object(
                review,
                "component",
                side_effect=lambda _, code, *args, **kw: (
                    None if "review_zero_pair" in code else result
                ),
            )
        )

    def command(self, *args, db=None):
        argv = ["--db", str(db or self.db), *map(str, args)]
        return qcl.run(qcl.parser().parse_args(argv))

    def cycle(self, *options):
        return self.command(
            "cycle",
            "--offline",
            "--bundle",
            self.root,
            "--spec",
            self.spec,
            "--core",
            self.root,
            "--sessions",
            self.root,
            *options,
        )

    def test_change_during_collection_aborts_before_tracking(self):
        def replace(*args):
            st = target.stat()
            other = self.root / "replacement"
            other.write_bytes(b"fake" if target == self.matrix else b"changed=true")
            os.utime(other, ns=(st.st_atime_ns, st.st_mtime_ns))
            other.replace(target)
            return {"items": []}

        for target, options in (
            (self.matrix, ("--verify-files",)),
            (self.pair / "check.toml", ()),
        ):
            with (
                self.subTest(target=target),
                patch.object(capture, "prepare", side_effect=replace),
                patch.object(memory, "track") as track,
            ):
                with self.assertRaisesRegex(ValueError, "после сверки.*" + target.name):
                    self.cycle(*options)
                track.assert_not_called()
                self.assertFalse(self.db.exists())

    def test_hash_and_catalog_use_one_matrix_read_and_no_stat_in_summary(self):
        for options in ((), ("--verify-files",)):
            with self.subTest(options=options):
                full = bool(options)
                self.matrix.touch()
                with patch.object(evidence, "digest", wraps=evidence.digest) as digest:
                    report = self.cycle(*options)
                    (row,) = self.command("catalog", "--job", "10")["entries"]
                reads = [
                    call
                    for call in digest.call_args_list
                    if call.args[0] == self.matrix
                ]
                self.assertEqual(len(reads), int(full))
                states = {item["path"]: item["state"] for item in row["files"]}
                self.assertEqual(states["data.bin"], "verified" if full else "declared")
                self.assertEqual(states["check.toml"], "verified")
                if full:
                    self.assertEqual(report["delta"]["changed"], [])
                    self.assertEqual(report["cycle"]["added"], 0)

    def test_change_during_digest_is_not_recorded(self):
        original = evidence.digest

        def change(path):
            sha = original(path)
            path.write_bytes(b"changed")
            return sha

        outputs = {"data.bin": original(self.matrix)}
        stamps = {}
        with (
            patch.object(evidence, "digest", change),
            self.assertRaisesRegex(ValueError, "data.bin"),
        ):
            evidence.verify_outputs(self.pair, outputs, outputs, stamps=stamps)
        self.assertFalse(stamps)

    def test_receipt_must_keep_its_own_digest_and_size(self):
        stamps = {}
        summary = review.review(self.root, self.spec, None, stamps=stamps)
        receipt = self.pair / "receipt.toml"
        original = evidence.digest

        def change(path):
            sha = original(path)
            if path == receipt:
                path.write_bytes(b"changed")
            return sha

        with (
            patch.object(evidence, "digest", change),
            self.assertRaisesRegex(ValueError, "receipt.toml"),
        ):
            list(
                capture.reviewed(
                    summary, self.root, memory.read(self.spec), stamps=stamps
                )
            )

    def test_receipt_cannot_replace_its_own_hash(self):
        receipt = self.pair / "receipt.toml"
        receipt.write_text('[outputs]\n"receipt.toml"="fake"\n')
        sha = evidence.digest(receipt)
        summary = {
            "name": "test",
            "provenance": {"receipt_sha256": sha, "verified_outputs": 0, "hashes": {}},
            "attempts": [{"receipt_sha256": sha}],
        }
        with self.assertRaisesRegex(ValueError, "саму себя"):
            list(capture.reviewed(summary, self.root, memory.read(self.spec)))

    def test_receive_database_cannot_be_in_the_result(self):
        alias = self.root / "alias"
        alias.symlink_to(self.pair)
        inbox = self.root / "inbox"
        with patch.object(delivery, "receive") as receive:
            for db in (self.pair / "memory.db", alias / "new/memory.db"):
                with self.subTest(db=db), self.assertRaisesRegex(ValueError, "--db"):
                    self.command(
                        "receive", self.spec, self.pair, "--inbox", inbox, db=db
                    )
            receive.assert_not_called()
        self.assertFalse(inbox.exists())
        self.assertFalse((self.pair / "new").exists())

    def test_invalid_sync_options_precede_collection_and_writes(self):
        with patch.object(capture, "prepare", return_value={"items": []}) as prepare:
            for option, value in (
                ("--job", "12.x"),
                ("--job", "1.12345678901"),
                ("--limit", 0),
                ("--limit", 1001),
            ):
                with self.subTest(value=value), self.assertRaises(ValueError):
                    self.command("catalog", "--sync", "--offline", option, value)
            prepare.assert_not_called()
        self.assertFalse(self.db.exists())
