"""Малые проверки разделения пары, бюджета, пропусков и семи переходов."""
from contextlib import chdir
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from moments import identity, lineage, transitions
from wait_pair import wait


class MomentChecks(unittest.TestCase):
    def test_wait_and_failure(self):
        with tempfile.TemporaryDirectory() as root:
            job = Path(root)/"job"
            job.mkdir()
            with chdir(job):
                Path("job.submit").write_text("+QCLStartBefore = 4000000000\n")
                with self.assertRaises(SystemExit) as raised:
                    wait("exp1psd")
                self.assertEqual(raised.exception.code, 42)
                Path("../exp1.status").write_text('Node = "psd";\n  NodeStatus = 7; /* "STATUS_FUTILE" */')
                with self.assertRaisesRegex(ValueError, "unreachable"):
                    wait("exp1psd")

    def test_lineage(self):
        for graph, codes in (("laf1", "ao"), ("exp1", "abcdf")):
            for model in "sm":
                for code in codes:
                    tag = model+code
                    m, la, method, root = ident = identity(graph, tag)
                    for arm in "HC":
                        exp = graph == "exp1"
                        cold = "F" if arm == "H" else "C0"
                        warm = "warm"+arm
                        parent = graph+"r"+model+"w"+arm.lower()
                        stage = warm if exp else cold
                        n = 80 if exp else 1040
                        t = dict(versions="V", model=dict(id=m), restart_mode="used", checks=[{}]*8,
                                 previous_sha256=stage, preparation=[{}]*n, request=dict(phase_rule=dict(phase_la=la)))
                        if exp:
                            t["charge_method"] = method
                        evidence = dict(prepared=n, first_failure=None, charge=dict(method=method, drift_verified=True) if exp else None)
                        pair = dict(identity=ident, arms={arm:evidence}, assemblies="V")
                        inputs = {
                            root: dict(model=m, mode="starts", la=la, summaries={cold:cold}),
                            parent: dict(mode="warm", arm=arm, seed=dict(source=root, sha256=cold, stage=cold),
                                         summaries={warm:warm}, stages={warm:dict(prepared=959)}, cpu=40.),
                            graph+"r"+tag+arm.lower(): dict(
                                model=m, mode=method, arm=arm, la=la, stages={arm:evidence},
                                seed=dict(source=parent if exp else root, sha256=stage, stage=stage), cpu=2.)}
                        with patch("moments.point", side_effect=inputs.__getitem__), patch("moments.read", return_value=("p","hash",t)):
                            result = lineage(graph, tag, pair, arm)[1]
                            self.assertEqual(result["total_steps"], 1039 if exp else 1040)
                            t["previous_sha256"] = "wrong"
                            with self.assertRaisesRegex(ValueError, "arm lineage"):
                                lineage(graph, tag, pair, arm)

    def test_seven_consecutive(self):
        def step(left, right):
            self.assertEqual(left[-1]+1, right[-1])
            return dict(total=dict(delta=.01, filling=.011, spectrum=-.001, closure7=0.),
                        absolute={}, phases=[], reader_minus_solver={})
        with patch("qcl_negf_results.modular_phase_drift.phase_drift", side_effect=step):
            raw = [dict(N=1.+j*.01) for j in range(8)]
            report = transitions(("p", "hash"), raw)
            self.assertEqual(len(report["D"]), 7)
            self.assertAlmostEqual(report["delta"], .07)
            raw[3]["N"] += .001
            with self.assertRaisesRegex(ValueError, "inconsistent phase drift"):
                transitions(("p", "hash"), raw)
