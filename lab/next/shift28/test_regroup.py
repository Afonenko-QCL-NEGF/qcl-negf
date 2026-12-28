"""Искусственные линии с известными нулевым и первым моментами."""
import unittest

import numpy as np

if __package__:
    from . import regroup
else:
    import regroup


def kernels(n, P):
    n = np.asarray(n, dtype=float)[None, :, None]
    P = np.asarray(P, dtype=float)[None, :, None]
    zero = np.zeros_like(n)
    return dict(used_n=n, used_p=zero, fresh_n=2*n, fresh_p=zero, P=P, L=zero,
                face_current=np.concatenate((zero, n*P), axis=0))


class TestGrouping(unittest.TestCase):
    def test_covariance_and_offset(self):
        # C = (1, 9), произведение средних равно 4, центр равен 2.
        row = regroup.grouped(np.array([1., 3.]), np.ones(1), kernels([1, 3], [1, 3]), 2)
        self.assertEqual(row["mean_L1"], 2.)
        self.assertEqual(row["phase_L1"], 0.)
        self.assertEqual(row["used"]["minus_cov"], -4.)
        self.assertEqual(row["used"]["offset"], 8.)
        self.assertEqual(row["used"]["B0"], 16.)
        self.assertEqual(row["used"]["Bphi"], 28.)
        self.assertEqual(row["fresh"]["Bphi"], 56.)

    def test_offset_survives_without_covariance(self):
        lines = kernels([2, 2], [1, 3])
        for width in (1, 2):
            row = regroup.grouped(np.array([1., 3.]), np.ones(1), lines, width)
            self.assertEqual(row["cov_L1"], 0.)
            self.assertEqual(row["used"]["offset"], 4. if width == 2 else 0.)
        with self.assertRaises(ValueError):
            regroup.grouped(np.array([1., 3.]), np.ones(1), lines, 3)

    def test_interaction(self):
        def run(a, b):
            def metrics(x):
                return dict(used=dict(B0=x), fresh=dict(B0=x), mean_L1=x)
            return {"groups": {"5": metrics(a), "3": metrics(b)}}
        for effect in regroup.effects(run(10, 4), run(8, 6)).values():
            self.assertEqual(effect["interaction"], 4.)
            self.assertEqual(effect["group"], -4.)
            self.assertEqual(effect["state"], 0.)
            self.assertEqual(effect["total"], -4.)


if __name__ == "__main__":
    unittest.main()
