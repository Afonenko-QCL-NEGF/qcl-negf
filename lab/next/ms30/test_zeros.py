"""Контроли независимых тепловых нулей без расчёта."""

import sys
import tempfile
import tomllib
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cards
import zeros


class Zeros(unittest.TestCase):
    def test_no_implicit_generation(self):
        with self.assertRaisesRegex(ValueError, "phases-140K.toml"):
            zeros.build()
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "zeros"
            for replay in (False, 1, "true"):
                with self.assertRaisesRegex(ValueError, "--replay-ms30"):
                    zeros.generate(out, replay_ms30=replay)
            self.assertFalse(out.exists())

    def test_controls(self):
        plan, files = zeros.build(replay_ms30=True)
        self.assertEqual(
            cards.digest(files["plan.json"]),
            "6c82279ffd1530daaafba67df4c874854876ef0b9881101512a0967a713dd941",
        )
        self.assertTrue(plan["zeros_only"] and plan["diagnostic_only"])
        self.assertEqual(plan["temperature_K"], 140)
        self.assertEqual(
            Counter(r["rings"] for r in plan["cases"]), {4: 8, 8: 2, 16: 14}
        )
        seen = {}
        signatures = set()
        for r in plan["cases"]:
            key = r["id"]
            self.assertTrue(key.startswith(("z-s3", "z-m6")))
            req = tomllib.loads(files[r["card"]].decode())
            base = tomllib.loads(files[r["base"]].decode())
            self.assertEqual(
                Path(r["card"]).with_name(req.pop("base")), Path(r["base"])
            )
            self.assertEqual(
                (r["point"], r["voltage_mV"], r["shift"], req["shift"]), (0, 0, 0, 0)
            )
            self.assertEqual(
                (r["lo_steps"], r["energy_nodes"], r["kmax_nm_inv"]), (64, 1793, 0.6)
            )
            self.assertEqual(
                (req["steps"], req["free"], req["history"], req["blend"]),
                (224, 5, 10, 0.5),
            )
            self.assertEqual(
                (req["prepare"], req["accelerator"], req["quadrature"]),
                ("thermal", "diagonal", "centres"),
            )
            self.assertEqual(req["seed_factor"] * base["seed_meV"], 0.5)
            self.assertTrue(req["save_free"] and req["check_pairs"])
            for f in ("card", "base"):
                self.assertEqual(
                    cards.digest(files[r[f]]),
                    r["sha256" if f == "card" else "base_sha256"],
                )
            actual = base | req
            signature = cards.flat_toml(actual)
            self.assertNotIn(signature, signatures)
            signatures.add(signature)
            if key != "z-s3":
                ref = seen[r["control"]]
                changed = {
                    k for k in actual.keys() | ref.keys() if actual.get(k) != ref.get(k)
                }
                allowed = {
                    "rings": {"rings", "gauss_orders"},
                    "impurity_area": {"model", "impurity_pair_order"},
                    "lo_groups": {"model", "representation"},
                }
                self.assertEqual(changed, allowed.get(r["axis"], {r["axis"]}), key)
            if "secondary_control" in r:
                node = seen[r["secondary_control"]]
                self.assertEqual(
                    {
                        k
                        for k in actual.keys() | node.keys()
                        if actual.get(k) != node.get(k)
                    },
                    {"model", "impurity_pair_order"},
                )
            seen[key] = actual
        self.assertEqual(sum("secondary_control" in r for r in plan["cases"]), 4)
        for ref in ("z-s3", "z-m6"):
            for suffix in ("", "-k16"):
                anchor = seen[ref + "-area-la64" + suffix]
                self.assertEqual(
                    (
                        anchor["la_nangle"],
                        anchor["la_order"],
                        anchor["impurity_pair_order"],
                    ),
                    (64, 16, 24),
                )
            self.assertEqual(seen[ref + "-area-la128-k16"]["la_nangle"], 128)
            self.assertEqual(seen[ref + "-area-la64-order32-k16"]["la_order"], 32)
            self.assertEqual(seen[ref + "-area48-la64-k16"]["impurity_pair_order"], 48)

    def test_verify(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "zeros"
            cards.generate(root / "cards", replay_ms30=True)
            with self.assertRaisesRegex(ValueError, "--replay-ms30"):
                zeros.generate(out)
            self.assertFalse(out.exists())
            plan = zeros.generate(out, replay_ms30=True)
            self.assertEqual(zeros.generate(out, verify=True), plan)
            for f in (
                out / "plan.json",
                out / plan["cases"][0]["card"],
                root / "cards/plan.json",
            ):
                data = f.read_bytes()
                f.write_bytes(data + b"\n")
                with self.assertRaises(ValueError):
                    zeros.generate(out, verify=True)
                f.write_bytes(data)


if __name__ == "__main__":
    unittest.main()
