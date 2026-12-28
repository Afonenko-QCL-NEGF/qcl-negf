"""Проверки структуры ночных зависимостей без подачи и подстановок."""
from pathlib import Path
import tempfile
import unittest

if __package__:
    from . import night
else:
    import night


class TestNight(unittest.TestCase):
    def test_graph(self):
        plan = night.plan()
        graph = night.dag("trial")
        seen, seeds, cases = set(), set(), set()
        for key, model, n, fields, parent, inherit in night.CASES:
            self.assertIn(f"JOB {key} job.submit DIR trial{key}\n", graph)
            self.assertIn(f"PARENT {key} CHILD a{key}\n", graph)
            self.assertEqual(plan["a"+key], ("audit", key))
            if parent:
                self.assertIn(f"PARENT a{parent} CHILD {key}\n", graph)
                self.assertIn(parent, seen)
            if inherit:
                self.assertIn((model, n), seeds)
                self.assertEqual(plan[parent][1].split()[:2], [model, str(n)])
            else:
                self.assertNotIn((model, n), seeds)
                seeds.add((model, n))
            for h in fields:
                self.assertNotIn((model, n, h), cases)
                cases.add((model, n, h))
            seen.add(key)
        self.assertEqual((len(seeds), len(cases), len(plan)), (9, 22, 23))
        self.assertIn("FINAL report job.submit DIR trialreport", graph)
        with self.assertRaises(ValueError):
            night.dag("../existing")

    def test_real_calls_required(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            sub = root/"Z"
            sub.mkdir()
            path = sub/"summary.toml"
            text = """checks = [1]
preparation = [1,2]
request.accelerator = "diagonal"
request.phase_rule = {transfer="resolved",phase_la="aligned",gamma_degree=7,reduce_la=true,nodes=[-0.25,0.25]}
operator.grouped_free_la = true
method_usage.preparation_steps = 2
method_usage.free_steps = 1
method_usage.phase = {operator_counts="recorded",common_la_calls=4,blocked_la_calls=0}
"""
            path.write_text(text)
            self.assertEqual(night.phase_usage(root, ["Z"])["Z"]["phase"]["common_la_calls"], 4)
            path.write_text(text.replace("calls=4", "calls=0"))
            with self.assertRaisesRegex(ValueError, "missing common LA"):
                night.phase_usage(root, ["Z"])
