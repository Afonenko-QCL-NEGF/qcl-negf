"""Малые проверки пар LA без решения и обращения к пулу."""
from dataclasses import replace
import unittest

import numpy as np

from la_pair import exchange, kernel, nested
from qcl_negf_results.modular_kernels import Kernel
from qcl_negf_results.modular_phase_run import OverlapKernel


class PairChecks(unittest.TestCase):
    def setUp(self):
        self.axes = dict(en=np.arange(6)*.6, ne=6, step=.6, energy_scale_eV=.2, spin=2,
                         current_scale=1.5, kT=.8, wk=[.25, .75])
        self.rule = ((np.arange(3)+.5)/3-.5, np.full(3, 1/3))

        def make(h, c, coupled):
            shifts = np.arange(len(c))
            x = shifts*h/self.axes["kT"]
            em = np.r_[.5, -.5*x[1:]/np.expm1(-x[1:])]
            args = ([1, 1], shifts.tolist(), em, em*np.exp(-x), np.array(c)[None, None, :, None], None)
            return OverlapKernel(*args, 3) if coupled else Kernel(*args)

        self.a = make(.6, [3., 10., 3.], False)
        self.b = make(.2, [1., 2., 2., 5., 3., 3.], True)

    def test_edges_weights_and_exchange(self):
        a, b = self.a, self.b
        self.assertAlmostEqual(nested(a, b)["max_cell_weight_L1"], 0.)
        e = self.axes["en"][:, None]+self.rule[0]*self.axes["step"]
        p = np.ones((1, 6, 2, 3))
        lines = (p*np.exp(-e[None, :, None, :]/self.axes["kT"]), p)
        for k, count in ((a, 3), (b, 1)):
            data = kernel(k, self.axes, self.rule)
            self.assertEqual(data["phase_components"], count)
            r = exchange(k, lines, self.axes, self.rule)
            self.assertEqual(r["cross_A_cm2"] > 0, count == 1)
            self.assertAlmostEqual(r["power_W_cm2"], 0.)

    def test_corruption(self):
        k = self.b
        with self.assertRaisesRegex(ValueError, "zero lag"):
            kernel(replace(k, emission=np.ones_like(k.emission)), self.axes, self.rule)
        with self.assertRaisesRegex(ValueError, "thermal pair"):
            kernel(replace(k, absorption=k.emission), self.axes, self.rule)
        with self.assertRaisesRegex(ValueError, "moment"):
            nested(self.a, replace(k, covariance=1.01*k.covariance))
        c = k.covariance.copy()
        c[:, :, [1, 2, 4, 5]] = 0.
        with self.assertRaisesRegex(ValueError, "components"):
            kernel(replace(k, covariance=c), self.axes, self.rule)


if __name__ == "__main__":
    unittest.main()
