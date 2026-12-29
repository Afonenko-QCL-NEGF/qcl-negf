"""Сверка раздельных входов, числа записей и конечного срока в слоте."""

import os
import sys
import tempfile
import time
import unittest
from contextlib import chdir
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import worker


class WorkerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(chdir(tmp.name))
        self.enterContext(patch.dict(os.environ))
        self.enterContext(patch.object(worker, "slot"))
        self.enterContext(
            patch.object(worker, "shell", return_value="julia version 1.13.4")
        )
        self.stage = self.enterContext(patch.object(worker, "stage"))
        Path("sources.sha256").write_text("source")
        self.site = {"python": "python", "julia_version": "1.13.4", "depots": []}
        self.now = time.time()
        self.control = {
            "cutoff": self.now + 800,
            "deadline": self.now + 1500,
            "tags": {"source": worker.sha(Path("sources.sha256"))},
            "zero_parent": {"root": "sibling"},
        }

    def route(self, zero):
        folder = Path("zeros" if zero else "cards")
        folder.mkdir()
        (folder / "card.toml").write_text("shift = 0" if zero else "shift = 1")
        (folder / "base.toml").write_text("rings = 16")
        args = {
            "card": "card.toml",
            "base": "base.toml",
            "sha256": worker.sha(folder / "card.toml"),
            "base_sha256": worker.sha(folder / "base.toml"),
            "energy_nodes": 1793,
            "rings": 16,
            "point": int(not zero),
            "shift": int(not zero),
            "model": "M6",
            "free": 5 if zero else 2,
        }
        if zero:
            args["steps"] = 224
        self.control["row"] = {
            "kind": "zero" if zero else "card",
            "cpu": 6,
            "memory": 10240,
            "seconds": 7200,
            "args": args,
        }
        return args

    def test_routes(self):
        for zero in (False, True):
            self.route(zero)
            self.stage.reset_mock()
            worker.execute(self.control, self.site, self.now)
            launch, verify = self.stage.call_args_list
            k = launch.args[0].index(worker.TOOLS / "run.jl")
            argv = launch.args[0][k + 1 :]
            self.assertEqual(argv[0], "zero" if zero else "card")
            self.assertEqual(argv[1], Path("zeros" if zero else "cards") / "card.toml")
            self.assertEqual(argv[2:5], ["M6", "16", "1793"])
            self.assertEqual(argv[5:], ["0", "224", "5"] if zero else ["1"])
            self.assertEqual(verify.args[0][-2:], [argv[1], "5" if zero else "2"])
            self.assertLess(launch.args[1], verify.args[1])
            self.assertLess(verify.args[1], self.control["deadline"])

    def test_zero_refuses_substitution(self):
        args = self.route(True)
        for key in ("free", "steps", "shift", "point"):
            old = args[key]
            args[key] = 1
            with self.assertRaisesRegex(ValueError, "zero route"):
                worker.execute(self.control, self.site, self.now)
            args[key] = old
        del self.control["zero_parent"]
        with self.assertRaisesRegex(ValueError, "zero route"):
            worker.execute(self.control, self.site, self.now)
        self.stage.assert_not_called()


if __name__ == "__main__":
    unittest.main()
