"""Малые проверки зависимостей без решателя, пула и архивных массивов."""
from contextlib import chdir
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import tomllib
import unittest

from dependency import digest, pre
from report import summary


class Dependencies(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        work = Path(tmp.name)/"child"
        work.mkdir()
        self.enterContext(chdir(work))
        self.parent = Path("../verified")
        self.parent.mkdir()
        (self.parent/"result").mkdir()
        Path("app.rev").write_text("app\n")
        Path("core.rev").write_text("solver\n")
        Path("controls").write_text("S3 aligned starts both verified\n")
        Path("job.submit").write_text(f"+QCLStartBefore = {int(time.time())+600}\n")

    def source(self, stage="Z", failed=False, windows=False):
        if windows:
            batch = self.parent/"returned/batch"
        else:
            (self.parent/"controls").write_text("run\n")
            batch = Path("../run/result/batch")
        size = 5 if stage == "Z" else 1
        step = batch/stage/f"step_{size}"
        step.mkdir(parents=True)
        lines = ['[versions]', 'core_revision="solver"']
        for i in range(size):
            lines += ["[[checks]]", 'failures=["direct_number"]' if failed and i == 0 else "failures=[]"]
        for name in ("n", "p", "U"):
            key = ("fresh_" if stage == "Z" else "used_")+name
            f = step/(key+".bin")
            f.write_bytes(key.encode())
            lines.append(f'[checks.files.{key}]\nsha256="{digest(f)}"')
        f = batch/stage/"summary.toml"
        f.write_text("\n".join(lines)+"\n")
        target = self.parent/"result/point.json"
        target.write_text(json.dumps(dict(verified=True, source=dict(app="app"), summaries={stage:digest(f)})))
        (self.parent/"receipt").write_text(f"{digest(target)}  result/point.json\n")
        (self.parent/"outcome").write_text("0\n")
        return step

    def test_wait_then_zero(self):
        with self.assertRaises(SystemExit) as result:
            pre(["verified"])
        self.assertEqual(result.exception.code, 42)
        self.source()
        pre(["verified"])
        self.assertEqual(Path("origin/step_5/fresh_U.bin").read_bytes(), b"fresh_U")
        self.assertEqual(tomllib.loads(Path("origin/link.toml").read_text())["stage"], "Z")
        with self.assertRaisesRegex(ValueError, "occupied origin"):
            pre(["verified"])

    def test_rejected_zero(self):
        self.source(failed=True)
        with self.assertRaisesRegex(ValueError, "zero rejected"):
            pre(["verified"])

    def test_warm_used_and_bad_hash(self):
        Path("controls").write_text("M6 aligned krylov C verified\n")
        step = self.source(stage="warmC", failed=True, windows=True)
        (step/"used_n.bin").write_bytes(b"corrupt")
        with self.assertRaisesRegex(ValueError, "changed parent"):
            pre([])

    def test_diagnostic_can_continue_from_used(self):
        Path("controls").write_text("M6 aligned warm C verified\n")
        self.source(stage="C0", failed=True, windows=True)
        pre([])
        self.assertEqual(Path("origin/step_1/used_n.bin").read_bytes(), b"used_n")
        self.assertFalse(Path("origin/step_1/fresh_n.bin").exists())

    def test_failure_is_local_and_reported(self):
        (self.parent/"outcome").write_text("1\n")
        with self.assertRaisesRegex(ValueError, "parent rejected"):
            pre(["verified"])
        report = summary(["verified", "absent"])
        self.assertEqual(set(report["missing"]), {"verified", "absent"})
        self.assertFalse(report["accepted"])
        self.assertFalse(report["complete"])

    def test_window(self):
        Path("job.submit").write_text("+QCLStartBefore = 1\n")
        with self.assertRaises(TimeoutError):
            pre(["verified"])
