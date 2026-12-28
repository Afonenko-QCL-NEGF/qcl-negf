"""Малые квитанции Linux и QC без доступа к пулу или матрицам."""
import contextlib
import json
from pathlib import Path
import tempfile
import unittest

import returns
from test_read import sample


class Returns(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        session = contextlib.chdir(work.name)
        session.__enter__()
        self.addCleanup(session.__exit__, None, None, None)
        self.root = Path("pilot")
        self.root.mkdir()

    def fixture(self, windows):
        root = self.root
        if windows:
            (root/"launch.ps1").touch()
        (root/"runner").mkdir()
        (root/"runner/Manifest.toml").write_text("version = 1")
        (root/"controls").write_text("run_s")
        (root/"sources.sha256").write_text("input")

        def output(path, content):
            f = returns.source(root, path)
            f.parent.mkdir(exist_ok=True, parents=True)
            f.write_text(content)
            return returns.digest(f)

        files = {"metrics.toml": 'process="completed"\napp="rev"\n[versions]\ncore_revision="solver"',
                 "Z/summary.toml": "first", "Zr/summary.toml": "repeat", "summaries.sha256": "index"}
        receipt = "".join(output("batch/"+k, v)+"  "+k+"\n" for k, v in files.items())
        sig = output("batch/receipt.sha256", receipt)
        suite = output("suite.toml", f'''revision="solver"
app="rev"
pkg="{returns.digest(root/'runner/Manifest.toml')}"
base="{returns.digest(root/'sources.sha256')}"
controls=["run_s"]
receipt="{sig}"
[versions]
tree_verified=true''')
        output("tests.log", suite+"  suite.toml\n")

    def test_wait(self):
        log = self.root/"job.log"
        log.write_text("Job executing on host")
        with self.assertRaises(SystemExit) as exc:
            returns.ready(self.root, 10**11)
        self.assertEqual(exc.exception.code, 42)
        with self.assertRaises(ValueError):
            returns.ready(self.root, 0)
        log.write_text("Job was held")
        with self.assertRaises(ValueError):
            returns.ready(self.root, 10**11)

    def test_linux(self):
        self.fixture(False)
        with self.assertRaises(ValueError):
            returns.verified_batch(self.root, "rev", "other")
        target, _ = returns.verified_batch(self.root, "rev", "solver")
        self.assertEqual(target, self.root/"result/batch")
        (target/"Z/summary.toml").write_text("changed")
        with self.assertRaises(ValueError):
            returns.verified_batch(self.root, "rev", "solver")

    def test_qc(self):
        self.fixture(True)
        target, _ = returns.verified_batch(self.root, "rev", "solver")
        self.assertEqual((target/"Zr/summary.toml").read_text(), "repeat")
        with self.assertRaises(ValueError):
            returns.source(self.root, "batch/../other")

    def test_partial(self):
        parent = Path("audits")
        parent.mkdir()
        p = parent/"point1.json"
        p.write_text(json.dumps(sample(1)))
        (parent/"verified.sha256").write_text(returns.digest(p)+"  point1.json\n")
        returns.merge([parent, Path("nightm0")])
        self.assertEqual(json.loads(Path("missing.json").read_text()), ["nightm0"])
        self.assertFalse(json.loads(Path("map.json").read_text())["accepted"])
        self.assertTrue(Path("map.svg").is_file())
