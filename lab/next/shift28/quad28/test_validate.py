"""Малые отрицательные контроли читателя, без матриц и сети."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

if __package__:
    from . import validate
else:
    import validate


def sample():
    return dict(number=1., mean=2., profile=[1./11]*11, faces=[2.]*12, mass=[0.]*4,
                offsets=[0.], weights=[1.], limited=0, min_pair=0., min_kinetic=0.,
                min_fresh=0., dyson=1.e-14, linear_n=0., linear_p=0.,
                **dict.fromkeys(validate.POWERS, 0.))


class Validation(unittest.TestCase):
    def test_components(self):
        valid = sample()
        validate.check_trial("direct", valid)
        for key, value in (("number", .9), ("profile", [1.]*10), ("faces", [1.]*12),
                           ("mass", [-1.]*4), ("min_fresh", -1e-14), ("weights", [.7]),
                           ("offsets", [.5]), ("dyson", float("nan")), ("limited", -1),
                           ("linear_p", .01), ("linear_n", .01), ("Bphi", float("inf"))):
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate.check_trial("direct", dict(valid, **{key: value}))

    def test_bad_rule(self):
        valid = sample()
        for error in (dict(offsets=[0., 0.], weights=[.5, .5]),
                      dict(offsets=[-.2, .2], weights=[1.1, -.1])):
            with self.assertRaises(ValueError):
                validate.check_trial("adaptive", dict(valid, **error))
        for key in ("whole4", "gl4"):
            with self.assertRaises(ValueError):
                validate.check_trial(key, dict(valid, offsets=[-.35, -.15, .15, .35],
                                               weights=[.25]*4))

    def test_duplicate(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp)/"receipt"
            f.write_text(("0"*64+"  file\n")*2)
            with self.assertRaises(ValueError):
                validate.receipt(f)

    def test_powers(self):
        got = deepcopy(sample())
        ref = dict.fromkeys(validate.POWERS, 0.)
        validate.compare("direct", got, ref)
        for name in validate.POWERS:
            with self.subTest(name=name), self.assertRaises(ValueError):
                validate.compare("direct", dict(got, **{name: .001}), ref)


if __name__ == "__main__":
    unittest.main()
