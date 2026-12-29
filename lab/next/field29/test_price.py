"""Контроли расчёта цены по сводкам малых задач."""
import math
import unittest

import numpy as np

from price import band, price, prefix_intervals


class BandTests(unittest.TestCase):
    def test_exact_and_slack(self):
        # R² = (1+Q)² + max(0, |2+Q|-1)²
        exact,slack,q = band(np.ones(1), np.ones(1), 2., 1., 1., 1.)
        self.assertAlmostEqual(exact,math.sqrt(2.))
        self.assertEqual((slack,q),(0.,-1.))

    def test_interior_and_sign(self):
        for sign in (-1,1):
            exact,slack,q = band(np.zeros(1),np.ones(1),sign*2.,1.,1.,1.)
            self.assertAlmostEqual(exact,1.)
            self.assertAlmostEqual(slack,math.sqrt(.5))
            self.assertAlmostEqual(q,-.5*sign)

    def test_no_response_to_q(self):
        exact,slack,_ = band(np.ones(1),np.zeros(1),0.,0.,1.,1.)
        self.assertEqual((exact,slack),(1.,1.))

    def test_expanding_columns(self):
        # У второго направления есть отклик на D, у первого его нет.
        d = dict(columns=2,rank=2,basis_rank=2,drift_gain=1.,drift_floor=1.e-14,
                 hessenberg=[1.,0.,0.,0.,1.,0.],beta=1.,slack_column=[0.]*4,
                 drift_columns=[0.,1.],drift_offset=.5,DDu=0.,DIu=1.,
                 initial_residual=1., drift_low=-.5,drift_high=1.5)
        a,b = prefix_intervals(d)
        self.assertFalse(a["feasible"])
        self.assertIsNone(a["zero_ratio"])
        self.assertTrue(b["feasible"])
        self.assertEqual(b["zero_ratio"],.5)
        with self.assertRaisesRegex(ValueError,"final interval"):
            prefix_intervals(dict(d,drift_high=1.))

    def test_projected_cost_and_guards(self):
        d = dict(columns=1, rank=1, basis_rank=1, drift_gain=1., drift_floor=1.e-14,
                 hessenberg=[1.,0.], beta=1., slack_column=[0.,0.,0.], drift_columns=[1.],
                 drift_offset=3., DDu=0., DIu=1., linear_minimum=0., minimum_D=2.,
                 initial_residual=1., drift_slack_low=1., drift_slack_high=3.,
                 reason="lost_tolerance", initial_norms={"wp":1.e-12}, trial_norms={"wp":2.e-11})
        v = price(d)
        self.assertAlmostEqual(v["exact_ratio"],2.-1.e-11)
        self.assertEqual(v["lost_internal"],["wp"])
        with self.assertRaisesRegex(ValueError,"projection"):
            price(dict(d,drift_gain=2.))
        with self.assertRaisesRegex(ValueError,"columns"):
            price(dict(d,rank=0))
        with self.assertRaisesRegex(ValueError,"interval"):
            price(dict(d,drift_slack_low=-1.))


if __name__=="__main__":
    unittest.main()
