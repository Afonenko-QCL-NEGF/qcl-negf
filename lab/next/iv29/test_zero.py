"""Малые проверки отказа до открытия массивов Z."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

if __package__:
    from . import zero
    from .curves.test_build import fixture
else:
    import zero
    from test_build import fixture


class Continuation(unittest.TestCase):
    def setUp(self):
        self.report = fixture(0, preview=False, la="overlap")
        self.index = self.report["index_sha256"]
        self.audit = dict(mu=-1., scale_eV=.2, summaries=self.report["summaries"].copy(),
                          kms=[dict.fromkeys(zero.THERMAL, 1.e-10) for _ in range(5)])

    def check(self, row, audit):
        zero.check(row, audit, "S3", "overlap", self.index)

    def test_identity(self):
        self.check(self.report, self.audit)
        for obj in [fixture(1, preview=False, la="overlap"), fixture(0, preview=False),
                    fixture(0, preview=True, la="overlap"),
                    fixture(0, "M6", preview=False, la="overlap"),
                    dict(self.report, index_sha256="b"*64)]:
            with self.assertRaises(ValueError):
                self.check(obj, self.audit)

    def test_replay_and_kms(self):
        for key in ["Z", "Zr"]:
            a = copy.deepcopy(self.audit)
            a["summaries"][key] = "a"*64
            with self.assertRaises(ValueError):
                self.check(self.report, a)
        for value in (1.01e-10, float("nan"), -1.e-9, None):
            a = copy.deepcopy(self.audit)
            if value is None:
                del a["kms"][1]["diag"]
            else:
                a["kms"][1]["diag"] = value
            with self.assertRaises(ValueError):
                self.check(self.report, a)
        with self.assertRaises(ValueError):
            self.check(self.report, dict(self.audit, kms=self.audit["kms"][:-1]))

    def test_direct_or_independent_failure(self):
        for i in range(5):
            for key in ("failures", "failed", "disagreements"):
                data = copy.deepcopy(self.report)
                step = data["stages"]["Z"]["steps"][i]
                if key == "failures":
                    step[key] = ["direct_number"]
                elif key == "failed":
                    step["independent"][key] = ["direct_number"]
                else:
                    step["independent"][key] = {"direct_number": True}
                with self.assertRaises(ValueError):
                    self.check(data, self.audit)

    def test_two_roots(self):
        with tempfile.TemporaryDirectory() as directory:
            child, parent = Path(directory)/"child", Path(directory)/"parent"
            ref = zero.Branch(child, parent)
            self.assertEqual(ref/"Z", parent/"Z")
            self.assertEqual(ref/"Zr", parent/"Zr")
            self.assertEqual(ref/"p01-H", child/"p01-H")
            self.assertEqual(ref/"summaries.sha256", child/"summaries.sha256")
            with self.assertRaises(ValueError):
                ref/"../Z"

    def test_return_signature_and_payload(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            result = root/"result"
            batch, bound = result/"batch", result/"bound"
            bound.mkdir(parents=True)
            for name in ("Z", "Zr"):
                (batch/name).mkdir(parents=True)
                (batch/name/"summary.toml").write_text("S3z"+name)
                self.assertEqual(zero.digest(batch/name/"summary.toml"), self.report["summaries"][name])
            (batch/"metrics.toml").write_text("fixture")
            (batch/"summaries.sha256").write_text("fixture")
            payload = batch/"Z"/"pair.bin"
            payload.write_bytes(b"fixture")

            def seal(folder, files, manifest):
                (folder/manifest).write_text("".join(
                    f"{zero.digest(file)}  {file.relative_to(folder)}\n" for file in files))

            seal(batch, [p for p in batch.rglob("*") if p.is_file()], "receipt.sha256")
            (root/"sources.sha256").write_text("fixture")
            b = zero.build.bind
            suite = (f'controls = "S3 overlap fine"\napp = "{b.APP}"\n'
                     f'source = "{zero.digest(root/"sources.sha256")}"\n'
                     f'receipt = "{zero.digest(batch/"receipt.sha256")}"\n'
                     f'[versions]\ncore_revision = "{b.CORE}"\ncore_git_tree_sha1 = "{b.TREE}"\n'
                     f'tree_verified = true\n[versions.runner]\ncommit = "{b.APP}"\n')
            (result/"suite.toml").write_text(suite)
            (result/"thermal.json").write_text(json.dumps(self.audit))
            point = bound/"point0.json"
            point.write_text(json.dumps(self.report))
            seal(bound, [point], "receipt")
            seal(result, [point, bound/"receipt", result/"suite.toml", result/"thermal.json"], "receipt")
            args = root, "S3", "overlap", self.index
            initial = zero.parent(*args, arrays=False)
            self.assertEqual(zero.parent(*args, arrays=True), initial)
            payload.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                zero.parent(*args, arrays=True)
            point.write_text("{}")
            with self.assertRaises(ValueError):
                zero.parent(*args, arrays=False)


if __name__ == "__main__":
    unittest.main()
