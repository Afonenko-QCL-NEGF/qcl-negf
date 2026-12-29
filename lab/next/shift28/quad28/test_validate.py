"""Малые отрицательные контроли читателя, без матриц и сети."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

if __package__:
    from . import summarize, symmetric, validate
else:
    import summarize
    import symmetric
    import validate


def sample():
    return dict(number=1., mean=2., profile=[1./11]*11, faces=[2.]*12, mass=[0.]*4,
                offsets=[0.], weights=[1.], limited=0, min_pair=0., min_kinetic=0.,
                min_fresh=0., dyson=1.e-14, linear_n=0., linear_p=0.,
                **dict.fromkeys(validate.POWERS, 0.))


def trials():
    parts = dict(LO=0., acoustic=0., impurity=0.)
    balance = dict(continuity_L1=0., seam_L1=0., field_plus_used=0.,
                   field_plus_fresh=0., fresh=0., used=0., field=0.)
    delta = dict.fromkeys(("number", "mean", "B0", "Bphi", "profile_L1", "faces_max",
                           "L", "P", "n", "p", "fresh_n", "fresh_p"), 0.)
    delta["mass"] = [0.]*4
    result = {}
    for key in ("direct", "shifted", "gl2", "whole4", "gl4", "adaptive"):
        result[key] = dict(sample(), gap=0., pair_error=0., channel_gap=0.,
                           mean_products=balance.copy(), phase_products=balance.copy(),
                           channels0=parts.copy(), channels_phi=parts.copy(),
                           direct=deepcopy(delta), previous=deepcopy(delta))
    return result


class Validation(unittest.TestCase):
    def test_return_errors(self):
        names = ["number", "profile", "mass", "mean", "faces", *validate.POWERS]
        for label in ("mean_products", "phase_products"):
            names.extend(label+"."+k for k in (
                "field_plus_used", "energy_continuity", "continuity_L1", "seam_L1"))
        row = dict.fromkeys(names, 0.)
        value = dict(additional=dict(adaptive=row), calls=dict(adaptive=1), higher={})
        result = dict(trials=trials())
        summarize.check_errors(value, result)
        for key, err in (("faces", 1.e-6), ("number", 1.e-9), ("Bphi", float("nan")),
                         ("mass", -1.e-15), ("phase_products.field_plus_used", 1.e-7)):
            row[key] = err
            with self.subTest(key=key), self.assertRaises(ValueError):
                summarize.check_errors(value, result)
            row[key] = 0.
        del row["mean"]
        with self.assertRaises(ValueError):
            summarize.check_errors(value, result)

    def test_return_digest(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path/"outcome").write_text("0")
            files = ("launch.sha256", "controls", "tests.log", "before.log", "run.time")
            for name in files:
                (path/name).write_text(name)
            (path/"receipt").write_text("".join(
                f"{validate.read.digest(path/name)}  {name}\n" for name in files))
            self.assertEqual(set(summarize.checked(path)), set(files))
            (path/"controls").write_text("другой вход")
            with self.assertRaises(ValueError):
                summarize.checked(path)

    def test_details(self):
        valid = trials()
        validate.check_details(valid)
        for field, key in (("channels_phi", "LO"), ("channels0", "impurity"),
                           ("mean_products", "field_plus_used"), ("phase_products", "field"),
                           ("previous", "Bphi"), ("direct", "faces_max"), ("previous", "profile_L1")):
            row = deepcopy(valid)
            row["gl2"][field][key] = .01
            with self.subTest(field=field, key=key), self.assertRaises(ValueError):
                validate.check_details(row)
        row = deepcopy(valid)
        row["adaptive"]["previous"]["mass"][0] = 1.e-6
        with self.assertRaises(ValueError):
            validate.check_details(row)

    def test_selection(self):
        # Известные узлы Гаусса четвёртого порядка на двух половинах.
        x = [-.4652840778985131, -.3349952608962141, -.1650047391037859, -.0347159221014869]
        w = [.08696371128436346, .16303628871563655]
        rule = dict(nodes=x+[-t for t in reversed(x)], weights=(w+w[::-1])*2)
        left = [t/2-.25 for t in rule["nodes"]]
        weights = [v/2 for v in rule["weights"]]
        quarters = dict(nodes=left+[-t for t in reversed(left)], weights=weights+weights[::-1])
        selected = dict(offsets=left, weights=weights)
        symmetric.panels(quarters, selected)
        for field in ("weights", "nodes"):
            altered = deepcopy(quarters)
            altered[field][-1] += 1.e-6
            with self.assertRaises(ValueError):
                symmetric.panels(altered, selected)
        plan = dict(coverage_verified=False, bounds=[-.5, 0., .5], history=[.8],
                    rule=rule, calls=12, reason="agreement")
        rows = trials()
        for key, n in (("shifted", 2), ("whole4", 4), ("gl2", 4), ("gl4", 8)):
            rows[key]["weights"] = [1./n]*n
        rows["adaptive"].update(weights=rule["weights"], offsets=rule["nodes"])
        checks = dict.fromkeys(("L", "P", "sigma", "fresh_n", "fresh_p", "face_current", "mass"), 0.)
        valid = dict(coverage_verified=False, trials=rows, selection=plan, checks=checks,
                     calls=19, sweeps=38, distinct=19, reused=True, storage_nodes=[-.25, .25])
        validate.check_selection(valid)
        for change in (dict(calls=18), dict(sweeps=37), dict(distinct=20), dict(reused=False),
                       dict(selection=dict(plan, history=[1.1])), dict(checks=dict(checks, mass=1.e-4)),
                       dict(coverage_verified=True)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate.check_selection(dict(valid, **change))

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
