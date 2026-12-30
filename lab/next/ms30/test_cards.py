"""Проверки меры, пар контролей и происхождения диагностических входов."""

import hashlib
import json
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cards


def load(path):
    return tomllib.loads(path.read_text(encoding="utf-8"))


class ReplayRequired(unittest.TestCase):
    def test_api_requires_explicit_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "cards"
            with self.assertRaisesRegex(ValueError, "phases-140K.toml"):
                cards.build(cards.ROOT)
            for kwargs in (
                {},
                {"replay_ms30": "true"},
                {"replay_ms30": 1},
                {"verify": 1},
            ):
                with (
                    self.subTest(kwargs=kwargs),
                    self.assertRaisesRegex(ValueError, "--replay-ms30"),
                ):
                    cards.generate(out, **kwargs)
            with self.assertRaisesRegex(ValueError, "Не совпал файл плана"):
                cards.generate(out, verify=True)
            self.assertFalse(out.exists())

    def test_cli_no_implicit_generation(self):
        here = Path(__file__).resolve().parent
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("cards", "zeros"):
                cmd = [sys.executable, "-IB", here / f"{name}.py", name]
                result = subprocess.run(
                    cmd, check=False, cwd=root, capture_output=True, text=True
                )
                self.assertEqual(result.returncode, 2)
                self.assertIn("examples/v843-spectrum/phases-140K.toml", result.stderr)
                self.assertIn("13_v843_phase_inputs.jl", result.stderr)
                self.assertIn("--replay-ms30", result.stderr)
                shortened = subprocess.run(
                    [*cmd, "--replay"], check=False, cwd=root, capture_output=True
                )
                self.assertEqual(shortened.returncode, 2)
                self.assertFalse((root / name).exists())
                # Для нулей нужен уже проверенный соседний каталог cards.
                for action in ("--replay-ms30", "--verify"):
                    subprocess.run(
                        [*cmd, action], cwd=root, check=True, stdout=subprocess.PIPE
                    )


class Cards(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name) / "bundle"
        cards.generate(self.out, replay_ms30=True)
        self.plan = json.loads((self.out / "plan.json").read_bytes())
        self.cases = {case["id"]: case for case in self.plan["cases"]}

    def test_self_contained_and_deterministic(self):
        # Исходная опись MS30 включает SHA-256 всех входов и 132 карточек.
        self.assertEqual(
            cards.digest((self.out / "plan.json").read_bytes()),
            "da1d25774dac316bd7d47be0141b13a137d48f191e23590a1f2be559b446a8e6",
        )
        self.assertEqual(self.plan["schema"], "ms30-cards/v1")
        self.assertTrue(self.plan["diagnostic_only"])
        self.assertEqual(self.plan["temperature_K"], 140)
        self.assertEqual(self.plan["seed"], {"width_meV": 0.5, "mu_meV": 0, "potential_meV": 0})
        files = self.plan["files"]
        for path, digest in files.items():
            self.assertEqual(hashlib.sha256((self.out / path).read_bytes()).hexdigest(), digest)
        device = self.out / cards.DEVICE
        self.assertIn("device: dupont-v843", (device / "zero-140K.yaml").read_text())
        catalog = (device / "devices.yaml").read_text()
        for rel in ("dupont-v843.yaml", "../../runner/examples/config/reference-2019-70k.yaml"):
            self.assertIn("path: " + rel, catalog)
            self.assertIn(hashlib.sha256((device / rel).read_bytes()).hexdigest(), catalog)
        self.assertEqual(cards.generate(self.out, verify=True), self.plan)
        self.assertEqual(cards.generate(self.out.with_name("copy"), replay_ms30=True), self.plan)
        with self.assertRaises(FileExistsError):
            cards.generate(self.out, replay_ms30=True)

    def test_no_duplicate_or_implicit_restart(self):
        self.assertEqual(len(self.cases), len(self.plan["cases"]))
        signatures = set()
        for key, row in self.cases.items():
            with self.subTest(key=key):
                request = load(self.out / row["card"])
                base = load(self.out / row["base"])
                self.assertEqual(self.plan["files"][row["card"]], row["sha256"])
                self.assertEqual(self.plan["files"][row["base"]], row["base_sha256"])
                self.assertEqual(Path(row["card"]).with_name(request.pop("base")), Path(row["base"]))
                signature = row["base_sha256"], json.dumps(request, sort_keys=True)
                self.assertNotIn(signature, signatures)
                signatures.add(signature)
                self.assertEqual(row["command"], "modular")
                self.assertEqual(request["schema"], "qcl-modular-input/v1")
                self.assertEqual(request["model"], row["model"])
                self.assertEqual(request["prepare"], "none")
                self.assertEqual((request["history"], request["steps"], request["free"]), (0, 0, 2))
                self.assertEqual(request["seed_factor"] * base["seed_meV"], 0.5)
                self.assertTrue(request["save_free"] and request["check_pairs"])
                self.assertEqual(request["accelerator"], "none")
                self.assertNotIn("phase_rule", request)
                self.assertNotIn("offgrid", request)
                if row["model"].startswith("M"):
                    self.assertNotIn("representation", request)
                else:
                    self.assertEqual(request["representation"], "bdd_coordinates")
                self.assertEqual(base["cells"], [1, 2, 1, 1, 1, 2, 1, 2])
                self.assertEqual(base["rank"], 11)
                self.assertEqual(base["study"], "zero-140K.yaml")
                self.assertEqual(base["eta_meV"], 0)
                self.assertEqual(request["shift"] * 64, base["lo_steps"] * row["point"])
                self.assertAlmostEqual(request["shift"] * 36.7 / base["lo_steps"], row["voltage_mV"])
                self.assertEqual(request["shift"], row["shift"])
                span = base["energy_lo_max"] - base["energy_lo_min"]
                self.assertEqual(row["energy_nodes"], 1 + span * base["lo_steps"])
                for field in (
                    "lo_steps",
                    "bdd_periods",
                    "angles",
                    "rings",
                    "kmax_nm_inv",
                    "la_order",
                    "la_nangle",
                ):
                    self.assertEqual(row[field], base[field])

    def test_one_axis_at_a_time(self):
        # Не менять одновременно меру, способ сборки ядра и сохранение пар.
        allowed = {
            "lo_groups": {"model", "representation"},
            "rings": {"rings", "gauss_orders"},
            "kmax_nm_inv": {"kmax_nm_inv", "rings", "gauss_orders", "gauss_edges"},
            "lo_steps": {"lo_steps", "shift"},
            "point": {"shift"},
            "impurity_angle": {"model", "impurity_angular_order"},
            "impurity_area": {"model", "impurity_pair_order"},
            "impurity_groups": {"model"},
            "without_impurity": {"model"},
            "alloy": {"model"},
            "ifr": {"model"},
            "covariance": {"model"},
            "all_rings": {"model"},
            "joint": {"rings", "gauss_orders", "la_nangle", "la_order", "impurity_pair_order"},
        }
        inputs = {}
        for key, row in self.cases.items():
            request = load(self.out / row["card"])
            request.pop("base")
            values = load(self.out / row["base"]) | request
            inputs[key] = values
            if key == "s3":
                self.assertIsNone(row["control"])
                continue
            ref = inputs[row["control"]]
            changes = {k for k in ref.keys() | values.keys() if ref.get(k) != values.get(k)}
            self.assertEqual(changes, allowed.get(row["axis"], {row["axis"]}), key)

    def test_panels_and_channel_controls(self):
        for ref in ("s3", "m6"):
            for suffix in ("", "-k8", "-k16", "-k32", "-cap8"):
                base = load(self.out / self.cases[ref + suffix]["base"])
                panels = [base["kmax_nm_inv"] * x**0.5 for x in base["gauss_edges"]]
                expected = [0, 0.1, 0.3, 0.5, 0.6] + ([0.8] if suffix == "-cap8" else [])
                self.assertEqual(len(panels), len(expected))
                for a, b in zip(panels, expected):
                    self.assertAlmostEqual(a, b)
                self.assertEqual(sum(base["gauss_orders"]), base["rings"])
                self.assertEqual(sum(base["gauss_orders"][:2]), base["rings"] // 2)
            self.assertEqual(self.cases[ref + "-order32"]["la_order"], 32)
            self.assertEqual(
                {self.cases[ref + s]["bdd_periods"] for s in ("", "-p13", "-p17")}, {9, 13, 17}
            )
            for suffix in ("", "-k16", "-k16-v27", "-k16-v35"):
                self.assertEqual(
                    {
                        self.cases[ref + s + suffix]["la_nangle"]
                        for s in ("", "-la32", "-la64", "-la128")
                    },
                    {16, 32, 64, 128},
                )
                first = self.cases[ref + suffix]
                for label in ("Angle", "Area", "Pairs"):
                    row = self.cases[f"{ref}-{label.lower()}{suffix}"]
                    self.assertEqual(row["base_sha256"], first["base_sha256"])
                    self.assertEqual(row["model"], first["model"] + "II" + label)
                    req = load(self.out / row["card"])
                    if label == "Angle":
                        self.assertEqual(req["impurity_angular_order"], 64)
                    else:
                        self.assertEqual(req["impurity_pair_order"], 24)
        for point in (1, 27, 35):
            block = [r for r in self.cases.values() if r["point"] == point and r["rings"] == 16]
            self.assertEqual(len(block), 30 if point == 1 else 24)
            self.assertTrue(
                {"S1", "S3", "S4", "S5", "M5", "M6", "M7", "M8", "M9", "M10"}
                <= {r["model"] for r in block}
            )

    def test_joint_controls(self):
        self.assertEqual(len(self.cases), 132)
        self.assertEqual(sum("secondary_control" in row for row in self.cases.values()), 6)
        for ref in ("s3", "m6"):
            for suffix in ("-k16", "-k16-v27", "-k16-v35"):
                anchor = self.cases[ref + "-area-la64" + suffix]
                area = self.cases[anchor["control"]]
                node = self.cases[anchor["secondary_control"]]
                self.assertEqual(area["id"], ref + "-area" + suffix)
                self.assertEqual(node["id"], ref + "-la64" + suffix)
                self.assertEqual(area["control"], ref + suffix)
                self.assertEqual(node["control"], ref + suffix)
                self.assertEqual(anchor["base_sha256"], node["base_sha256"])
                self.assertEqual(anchor["shift"], node["shift"])
                self.assertEqual((anchor["rings"], anchor["kmax_nm_inv"]), (16, 0.6))
                self.assertEqual((anchor["la_nangle"], anchor["la_order"]), (64, 16))
                self.assertEqual(load(self.out / anchor["card"])["impurity_pair_order"], 24)
            anchor = ref + "-area-la64-k16"
            children = [r for r in self.cases.values() if r["control"] == anchor]
            self.assertEqual(len(children), 5)
            actual = {}
            for row in children:
                req = load(self.out / row["card"])
                base = load(self.out / row["base"])
                self.assertEqual((row["shift"], row["point"], row["kmax_nm_inv"]), (1, 1, 0.6))
                self.assertEqual(base["gauss_orders"], [row["rings"] // 4] * 4)
                actual[row["axis"]] = (
                    row["rings"],
                    row["la_nangle"],
                    row["la_order"],
                    req["impurity_pair_order"],
                )
            self.assertEqual(
                actual,
                {
                    "rings": (32, 64, 16, 24),
                    "la_nangle": (16, 128, 16, 24),
                    "la_order": (16, 64, 32, 24),
                    "impurity_pair_order": (16, 64, 16, 48),
                    "joint": (32, 128, 32, 48),
                },
            )

    def test_modified_input_rejected(self):
        for rel in (
            "plan.json",
            self.cases["m6"]["card"],
            self.cases["s3-k16"]["base"],
            f"{cards.DEVICE}/dupont-v843.yaml",
        ):
            path = self.out / rel
            old = path.read_bytes()
            path.write_bytes(old + b"\n")
            with self.subTest(path=rel), self.assertRaises(ValueError):
                cards.generate(self.out, verify=True)
            self.assertEqual(path.read_bytes(), old + b"\n")
            path.write_bytes(old)
        source = self.out / cards.BASE
        source.write_bytes(source.read_bytes().replace(b"rings = 4", b"rings = 5"))
        with self.assertRaises(ValueError):
            cards.generate(self.out.with_name("altered"), root=self.out, replay_ms30=True)


if __name__ == "__main__":
    unittest.main()
