"""Малый полевой ответ с заведомо разными встречными потоками."""
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

from field_exchange import _flow, _measure_matches, _receipt, compare
from qcl_negf_results.modular_kernels import Kernel
from qcl_negf_results.modular_phase_run import OverlapKernel, _digest, _scatter


class FieldChecks(unittest.TestCase):
    def test_exact_temperature_across_toml_and_json(self):
        zero = dict(temperature_K=140, offgrid=3, weights=[.5, .5])
        field = dict(zero, temperature_K=140.)
        self.assertTrue(_measure_matches(field, zero))
        for value in (140.00000000001, 139, "140", None, True):
            self.assertFalse(_measure_matches(dict(field, temperature_K=value), zero))
        self.assertFalse(_measure_matches(dict(field, offgrid=3.), zero))
        self.assertFalse(_measure_matches(dict(field, weights=[.51, .49]), zero))

    def test_nonthermal_rates(self):
        x = (np.arange(3)+.5)/3-.5
        w, wk = np.full(3, 1/3), np.array([.25, .75])
        axes = dict(en=np.arange(6)*.6, step=.6, energy_scale_eV=.2, spin=2, current_scale=1.5, wk=wk)
        rng = np.random.default_rng(117)
        L, P = rng.uniform(size=(2, 2, 6, 2, 3))
        args = ([1, 1], [0, 1, 2], [.5, .7, .8], [.5, .3, .2], rng.uniform(size=(2, 1, 3, 1)), None)
        for k in (Kernel(*args), OverlapKernel(*args, 3)):
            n, p = _scatter(k, L, P, wk)
            s = np.einsum("zeka,k->ea", n*P-p*L, wk)*.6*1.5/np.pi
            energy = (axes["en"][:, None]+.6*x)*.2
            own = dict(rows=[dict(phase=a, weight=b, collisions=dict(acoustic=float(q)))
                             for a, b, q in zip(x, w, s.sum(axis=0), strict=True)],
                       energy=dict(powers=dict(acoustic=float((s*energy*w).sum()))))
            observed = _flow(k, (L, P), axes, (x, w), own)
            json.dumps(observed, allow_nan=False)
            self.assertGreater(abs(observed["power_W_cm2"]), 1.e-6)
            self.assertLess(observed["solver_gap_W_cm2"], 1.e-13)
            self.assertLess(observed["solver_gap_A_cm2"], 1.e-13)
            self.assertAlmostEqual(sum(observed["net_by_phase_A_cm2"]), 0.)
            self.assertEqual(observed["cross_fraction"] > 0, isinstance(k, OverlapKernel))
            self.assertLessEqual(observed["cross_fraction_with_onsite"], observed["cross_fraction"])
            own["energy"]["powers"]["acoustic"] += 1.e-3
            with self.assertRaisesRegex(ValueError, "power mismatch"):
                _flow(k, (L, P), axes, (x, w), own)

    def test_broken_receipt_and_unverified_zero(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            batch = root/"batch"
            batch.mkdir()
            rows = []
            for name in ("metrics.toml", "F/summary.toml", "Fr/summary.toml", "C0/summary.toml"):
                (batch/name).parent.mkdir(exist_ok=True)
                (batch/name).write_text(name)
                rows.append(_digest(batch/name)+"  "+name)
            stamp = batch/"receipt.sha256"
            stamp.write_text("\n".join(rows))
            suite = root/"suite.toml"
            suite.write_text(f'receipt="{_digest(stamp)}"\napp="rev"\nversions={{}}\ncontrols="S3 aligned starts both ref"\n')
            (root/"tests.log").write_text(_digest(suite)+"  suite.toml\n")
            meta = dict(model="S3", la="aligned", app="rev", versions={}, seed=dict(source="ref"))
            self.assertEqual(_receipt(batch, meta), _digest(stamp))
            (batch/"F"/"summary.toml").write_text("changed")
            with self.assertRaisesRegex(ValueError, "field receipt F/summary.toml"):
                _receipt(batch, meta)
            with self.assertRaisesRegex(ValueError, "unverified LA pair"):
                compare(batch, batch, dict(schema="qcl-la-pair/v1", verified=False))


if __name__ == "__main__":
    unittest.main()
