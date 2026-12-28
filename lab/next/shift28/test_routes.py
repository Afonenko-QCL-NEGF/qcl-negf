"""Проверка разложения по кольцам на точных целых суммах."""
import unittest

if __package__:
    from .routes import verify_split
else:
    from routes import verify_split


class SplitControl(unittest.TestCase):
    def setUp(self):
        def parts():
            return dict(difference=[6., 4.], covariance=[4., 7.], moment=[2., -3.])
        self.step = dict(power_split=dict(LO=parts(), fresh=parts(), used=parts()),
                         independent=dict(disagreements={}, unchecked=["dyson"]), window=[0., 0.],
                         B0=9., Bphi=-1., channels={"LO": [11., 1.]},
                         balances=dict(cell=dict(field_plus_used=7.), phase=dict(field_plus_used=-3.)))

    def test_equal_totals_do_not_hide_wrong_ring(self):
        verify_split(self.step)
        row = self.step["power_split"]["fresh"]
        row["covariance"] = [5., 6.]
        with self.assertRaisesRegex(ValueError, "components"):
            verify_split(self.step)
        row["moment"] = [1., -2.]
        with self.assertRaisesRegex(ValueError, "channel sum"):
            verify_split(self.step)

    def test_unmeasured_continuity_is_not_an_independent_decision(self):
        self.step["independent"]["unchecked"].append("phase_continuity")
        with self.assertRaisesRegex(ValueError, "missing independent"):
            verify_split(self.step)
