"""Малые проверки отказов и знака на искусственных квитанциях без физики."""
import importlib.util
from pathlib import Path
import tempfile
import unittest

import numpy as np


spec = importlib.util.spec_from_file_location("signed_check", Path(__file__).with_name("check.py"))
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)


def rows(rate):
    # Собственный ненулевой фон каждого знака. Величина условная.
    return {key: dict(A_ND=.5+x, B_ND=.5-x,
                      flows=dict(aligned=dict(A_A_cm2=0.), overlap=dict(A_A_cm2=7.+rate*x)))
            for key, x in check.TRANSFER.items()}


class TestSign(unittest.TestCase):
    def test_restoring(self):
        result = check.contrast(rows(-7.), 6)
        self.assertEqual(result["aligned"]["status"], "unresolved")
        report = result["overlap"]
        self.assertEqual(report["status"], "restoring")
        self.assertAlmostEqual(report["slope_A_cm2_per_ND"], -7.)
        self.assertAlmostEqual(report["slope_half_A_cm2_per_ND"], -7.)

    def test_anti_restoring(self):
        self.assertEqual(check.contrast(rows(7.), 4)["overlap"]["status"], "amplifying")

    def test_gross_flow_alone(self):
        self.assertEqual(check.contrast(rows(0.), 1)["overlap"]["status"], "unresolved")

    def test_same_sign(self):
        samples = rows(7.)
        for k in ("plus", "minus", "halfplus", "halfminus"):
            samples[k]["flows"]["overlap"]["A_A_cm2"] += 1.
        self.assertEqual(check.contrast(samples, 4)["overlap"]["status"], "mixed")

    def test_invalid_moves(self):
        for fault in ("half", "missing", "sheet", "swap"):
            samples = rows(-7.)
            if fault == "half":
                samples["halfminus"]["flows"]["overlap"]["A_A_cm2"] += .001
            if fault == "missing":
                del samples["minus"]
            if fault == "sheet":
                samples["plus"]["B_ND"] = .5
            if fault == "swap":
                samples["plus"], samples["minus"] = samples["minus"], samples["plus"]
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                check.contrast(samples, 1)


class TestDirection(unittest.TestCase):
    def test_preserve(self):
        baseline = dict(used_n=np.array([[[[.25, .75]]]]), used_p=np.array([[[[.75, .25]]]]),
                        used_U=np.array([.01]))
        for fault in ("none", "U", "Gamma", "polarity", "coefficient"):
            data = {k: v.copy() for k, v in baseline.items()}
            delta = (.25*.75)*np.array([.001, -.001])
            if fault == "polarity":
                delta = -delta
            data["used_n"] += delta
            data["used_p"] -= delta
            if fault == "U":
                data["used_U"] += 1e-8
            if fault == "Gamma":
                data["used_n"] += 1e-8
            a = np.array([.1, .2 if fault == "coefficient" else .1])
            if fault == "none":
                check.signed_input(data, baseline, 1e-4, a, 1)
            else:
                with self.subTest(fault=fault), self.assertRaises(ValueError):
                    check.signed_input(data, baseline, 1e-4, a, 1)

    def test_binding(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            files = {}
            shape = (1, 1, 1, 2)
            for k in check.LINES:
                a = np.ones(1 if k == "used_U" else shape, dtype="<f8")
                path = root/(k+".bin")
                a.tofile(path)
                files[k] = dict(element="Float64", shape=list(a.shape), sha256=check._digest(path))
            hashes = {k: f["sha256"] for k, f in files.items()}
            trial = {la: dict(hashes=dict(hashes, sigma="s")) for la in check.LA}
            self.assertEqual(set(check.lines(root, files, shape, trial, "s")), set(check.LINES))
            trial["overlap"]["hashes"]["P"] = "changed"
            with self.assertRaises(ValueError):
                check.lines(root, files, shape, trial, "s")


if __name__ == "__main__":
    unittest.main()
