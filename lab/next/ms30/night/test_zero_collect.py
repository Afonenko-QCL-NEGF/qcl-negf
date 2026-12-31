"""Пять свободных шагов нулевого поля. Входы синтетические, без расчёта."""

import json
import sys
import tempfile
import unittest
from contextlib import chdir
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import collect
import graph


class ZeroCollect(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.tags = {"core": "a" * 40, "tree": "b" * 40}
        self.args = {
            "sha256": "1" * 64,
            "base_sha256": "2" * 64,
            "model": "M6",
            "point": 0,
            "shift": 0,
            "voltage_mV": 0.0,
            "steps": 224,
            "free": 5,
            "control": "z-s3",
            "axis": "lo_groups",
            "rings": 16,
            "energy_nodes": 1793,
        }
        self.out = self.root / "z-m6/result"
        self.summary = self.out / "point/summary.toml"
        self.summary.parent.mkdir(parents=True)
        common = f'''
input_sha256="{self.args["sha256"]}"
base_sha256="{self.args["base_sha256"]}"
shift=0
[versions]
tree_verified=true
core_revision="{self.tags["core"]}"
core_git_tree_sha1="{self.tags["tree"]}"
[model]
id="M6"
[execution_route]
steps=224
free=5
prepare="thermal"
[discretization]
free_steps=5
coordinates=11
cells=[1,2,1,1,1,2,1,2]
rings=16
energy_centres=1793
'''
        (self.out / "plan.toml").write_text(common)
        checks, steps = [], []
        for i in range(1, 6):
            # Подготовка завершилась до предела, номера в журнале сквозные.
            bad = ["direct_number", "dU"] if i == 2 else []
            checks.append(f"""
[[checks]]
step={80 + i}
mode="free"
mu=-0.125
current={[i, -2 * i] + [0] * 10}
failures={json.dumps(bad)}
tail={1 if i == 1 else i - 2}
[checks.metrics]
maximum_current={2 * i}
current_mean={(-1) ** i * i / 10}
""")
            steps.append(
                {
                    "step": 80 + i,
                    "replay_errors": {"metrics": {"current_mean": 0.0}},
                    "metrics": {
                        "I": 1.0 + i / 100,
                        "current_mean": (-1) ** i * i / 10,
                        "rP": i * 1.0e-12,
                        "dU": 1.0e-3 if i == 2 else 1.0e-9,
                        "kms": i * 1.0e-13,
                    },
                    "diagnostic_failures": bad,
                    "direct_failures": bad,
                    "unverified_metrics": ["dyson"],
                }
            )
        self.summary.write_text(
            "mu=-0.125\n"
            + common
            + "[axes]\nenergy_scale_eV=0.2\n[method_usage]\nfree_steps=5\n"
            "preparation_steps=80\n" + "".join(checks)
        )
        self.doc = {
            "input_sha256": self.args["sha256"],
            "base_sha256": self.args["base_sha256"],
            "versions": {
                "tree_verified": True,
                "core_revision": self.tags["core"],
                "core_git_tree_sha1": self.tags["tree"],
            },
            "model": {"id": "M6"},
            "shift": 0,
            "bias_mV": 0.0,
            "mu_E0": -0.125,
            "grid": {
                "E0_eV": 0.2,
                "step_E0": 0.0367 / 0.2 / 64,
                "nz": 11,
                "nk": 16,
                "ne": 1793,
            },
            "diagnostic_only": True,
            "physical_validation": "pending",
            "history": {
                "status": "checked",
                "prepare": "thermal",
                "prepared": 80,
                "free": 5,
                "matrix_steps_checked": 5,
                "tail": 3,
                "solver_failures": [s["diagnostic_failures"] for s in steps],
                "earlier_free": steps[:-1],
            },
            "mean_current_A_cm2": -0.5,
            "replay_errors": steps[-1]["replay_errors"],
            "metrics": steps[-1]["metrics"],
            "diagnostic_failures": ["window"],
            "direct_failures": ["window"],
            "unverified": ["grid_refinement"],
            "unverified_metrics": ["dyson"],
        }

    def read(self):
        self.doc["summary_sha256"] = graph.sha(self.summary)
        (self.out / "read.json").write_text(json.dumps(self.doc))
        return collect.read_card(self.out, self.args, self.tags, zero=True)

    def test_ranges_order_and_pending_status(self):
        row = self.read()
        self.assertEqual(row["mu_meV"], -25.0)
        self.assertEqual(row["tail"], 3)
        self.assertEqual([s["tail"] for s in row["free_steps"]], [1, 0, 1, 2, 3])
        self.assertAlmostEqual(row["free_steps"][1]["dU_meV"], 0.2)
        self.assertEqual(row["free_steps"][0]["rP"], 1.0e-12)
        self.assertEqual(row["free_steps"][2]["kms"], 3 * 1.0e-13)
        self.assertAlmostEqual(row["energy_step_meV"], 36.7 / 64)
        self.assertEqual(row["first_failure"], [2, "direct_number"])
        self.assertEqual(row["solver_first_failure"], [2, "direct_number"])
        self.assertEqual(
            [s["first_failure"] for s in row["free_steps"]],
            [None, "direct_number", None, None, "window"],
        )
        self.assertEqual(row["number_ratio_range"], [1.01, 1.05])
        self.assertEqual(row["J_mean_range_A_cm2"], [-0.5, 0.4])
        self.assertEqual(row["max_abs_J_range_A_cm2"], [2, 10])
        self.assertEqual(row["unverified_metrics"], ["dyson"])
        self.assertEqual(row["physical_validation"], "pending")
        self.assertEqual(row["discretization"]["rings"], 16)

    def test_zero_needs_all_five_maxima(self):
        source = self.summary.read_text()
        for value in ("", "maximum_current=0.0"):
            self.summary.write_text(source.replace("maximum_current=6", value))
            with self.assertRaisesRegex(ValueError, "zero free step"):
                self.read()

    def test_reject_resealed_shift_mu_and_missing_step(self):
        for field in ("shift", "mu_E0"):
            old = self.doc[field]
            self.doc[field] = 1
            with self.assertRaises(ValueError):
                self.read()
            self.doc[field] = old
        self.doc["grid"]["nz"] = 22
        with self.assertRaisesRegex(ValueError, "case"):
            self.read()
        self.doc["grid"]["nz"] = 11
        self.doc["history"]["tail"] = 4
        with self.assertRaisesRegex(ValueError, "history tail"):
            self.read()
        self.doc["history"]["tail"] = 3
        self.doc["history"]["earlier_free"].pop()
        with self.assertRaisesRegex(ValueError, "zero steps"):
            self.read()

    def test_control_and_no_spectrum(self):
        self.read()
        jobs = {"z-m6": {"kind": "zero", "args": self.args, "cpu": 7}}
        data = {"jobs": jobs, "tags": self.tags, "zero_parent": {"index": "c" * 64}}
        with chdir(self.root):
            graph.write(Path("night.json"), data)
            control = {
                "root": str(self.root),
                "index": graph.sha(Path("night.json")),
                "tags": self.tags,
                "zero_parent": data["zero_parent"],
            }
            graph.write(Path("control.json"), control)
            node = self.out.parent / "control.json"
            graph.write(
                node,
                dict(control, row=jobs["z-m6"], key="z-m6", cutoff=20, deadline=60),
            )
            status = {
                "success": True,
                "control": graph.sha(node),
                "start": 10,
                "end": 45,
                "cpu_seconds": 28.0,
                "mean_cpus": 0.8,
                "rss_kib": 1024,
            }
            graph.write(self.out / "status.json", status)
            receipt = self.out / "receipt"
            receipt.write_text(graph.manifest(self.out, graph.inventory(self.out)))
            (self.out / "outcome").write_text("0")
            graph.write(
                self.out.parent / "post.json",
                {
                    "code": 0,
                    "status": status,
                    "receipt": graph.sha(receipt),
                },
            )
            Path("result").mkdir()
            with patch.object(collect, "review_scans", side_effect=AssertionError):
                collect.main()
            review = json.loads(Path("result/review.json").read_text())
            self.assertEqual(review["strict"], [])
            self.assertEqual(review["zero_parent"], data["zero_parent"])
            self.assertEqual(review["verified"], 1)
            self.assertNotIn("delta_mu_meV", review["rows"]["z-m6"])
            self.assertFalse(Path("result/spectrum.json").exists())

    def test_mu_control(self):
        m6 = dict(self.read(), state="verified", secondary_control="z-m6-area")
        rows = {
            "z-m6": m6,
            "z-s3": {"state": "verified", "mu_meV": -26.5},
            "z-m6-area": {"state": "verified", "mu_meV": -24.0},
        }
        collect.compare(rows)
        self.assertEqual(m6["delta_mu_meV"], 1.5)
        self.assertEqual(m6["secondary_delta_mu_meV"], -1.0)


if __name__ == "__main__":
    unittest.main()
