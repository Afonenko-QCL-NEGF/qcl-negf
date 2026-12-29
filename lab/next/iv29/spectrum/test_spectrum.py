"""Проверка чтения на малых подменах, дополнительно на реальном возврате."""

import copy
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check
import check_wannier as wannier


class ReaderTests(unittest.TestCase):
    def test_reference(self):
        ref = check.reference()
        self.assertEqual(ref["tolerance_meV"], 0.01)
        self.assertEqual(sum(ref["v1_cells"]), 11)
        self.assertEqual(sum(ref["fine_cells"]), 144)
        self.assertEqual(list(ref["reference_meV"]), ["144", "288", "576", "1152"])

    def test_invalid_dimension_and_nonfinite(self):
        for values in ([1], [1, math.nan], [1, math.inf], [1, True]):
            with self.subTest(values=values), self.assertRaises(ValueError):
                check.vector(values, 2, "контроль")

    def test_no_relaxed_threshold(self):
        with self.assertRaises(ValueError):
            check.compare([0], [0.010001], 0.01, "порог")

    def test_probe_order(self):
        # На первом месте по энергии постороннее состояние.
        row = dict(energy_meV=[1, 4, 6], real=[[0, 0, 1], [0, 1, 0]], imag=[[0]*3]*2)
        pair = wannier.pair(row, 3)
        self.assertEqual(pair["levels"], [2, 3])
        self.assertEqual(pair["gap_meV"], 2)
        self.assertEqual(pair["detuning_meV"], -2)
        self.assertTrue(pair["isolated"])
        row["real"].reverse()
        self.assertEqual(wannier.pair(row, 3)["detuning_meV"], 2)

    def test_probe_mixing(self):
        q = math.sqrt(0.5)
        row = dict(energy_meV=[1, 2, 4], real=[[q, q, 0], [0, 0, 0]],
                   imag=[[0, 0, 0], [q, -q, 0]])
        good = wannier.pair(row, 3)
        self.assertTrue(good["isolated"])
        self.assertEqual(good["detuning_meV"], 0)
        row["imag"][1] = [0, q, q]
        row["real"][0] = [1, 0, 0]
        self.assertFalse(wannier.pair(row, 3)["isolated"])


class ReturnTests(unittest.TestCase):
    report = None

    def test_reject_modified_return(self):
        if self.report is None:
            self.skipTest("Передайте edges.toml для отрицательных контролей реального возврата")
        check.check(self.report)
        mutations = [
            (("solver",), "0"*40),
            (("tolerance_meV",), 0.1),
            (("active_channels",), ["LO"]),
            (("k_nm_inv",), 0.07071067811865475),
            (("rows", 0, "lattice_K"), 50),
            (("rows", 0, "voltage_per_period_V"), 0.01),
            (("rows", 0, "interfaces_nm", 1), 4.400001),
            (("rows", 1, "faces_nm", 4), 0.0),
            (("rows", 1, "widths_nm", 4), 0.0),
            (("rows", 1, "mass_z", 0), 0.067),
            (("rows", 1, "links_meV", -1), 0.0),
            (("rows", 1, "edges_meV", 0), 28.2074),
            (("rows", 2, "vectors", 0, 14), 2.0),
            (("rows", 3, "diagonal_meV", 0), math.nan),
            (("rows", 4, "cells", 0), 1),
        ]
        for path, replacement in mutations:
            data = copy.deepcopy(self.report)
            obj = data
            for key in path[:-1]:
                obj = obj[key]
            obj[path[-1]] = replacement
            with self.subTest(path=path), self.assertRaises(ValueError):
                check.check(data)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        ReturnTests.report = check.read(Path(sys.argv.pop(1)))[0]
    unittest.main()
