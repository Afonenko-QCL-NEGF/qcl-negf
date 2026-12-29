"""Малые проверки идентичности входов и маркировки возвратов."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from compare import compact, read, same_trial, start_memory
from phase_spread import spread


class Comparison(unittest.TestCase):
    def test_used_input(self):
        base = dict.fromkeys(("previous_sha256","versions","operator","passport","axes","shift","mu","measure","model"),1)
        values = dict.fromkeys(("initial_Q","initial_D","initial_residual","DIu","rank","columns","smin","smax"),1.)
        base["preparation"] = [dict(step=i, metrics={}, mixing={}, charge=dict(detail=values.copy())) for i in range(1,81)]
        other = copy.deepcopy(base)
        other["preparation"][-1]["metrics"]["different"] = True
        self.assertEqual(same_trial(base,other)["compared_step"],79)
        other["preparation"][78]["charge"]["detail"]["initial_D"] = .9
        with self.assertRaisesRegex(ValueError,"projection"):
            same_trial(base,other)
        other["previous_sha256"] = 2
        with self.assertRaisesRegex(ValueError,"previous_sha256"):
            same_trial(base,other)

    def test_incomplete(self):
        with self.assertRaisesRegex(ValueError,"eight free"):
            compact(dict(steps=[{}]*7))

    def test_equal_norm_can_hide_direction_change(self):
        samples = [dict(number=i, phases=[i+j for j in range(-4,5)],
                        phase_number_rms=(60/9)**.5) for i in range(24)]
        self.assertEqual(spread(samples)["maximum"],0.)
        self.assertEqual(spread(samples)["range_mean"],23.)
        samples[-1]["phases"].reverse()
        self.assertEqual(spread(samples)["maximum"],8.)
        with self.assertRaisesRegex(ValueError,"24 vectors"):
            spread(samples[:-1])

    def test_centered_phase_difference(self):
        steps = [dict(i=i, N=1., independent=dict(disagreements={})) for i in range(1,9)]
        pair = dict(arms={s:dict(steps=copy.deepcopy(steps)) for s in "HC"}, comparison=[])
        for i,row in enumerate(pair["arms"]["C"]["steps"]):
            number = i*1.e-9
            row["N"] += number
            pair["comparison"].append(dict(number=number, phases=[number-1.e-6,number+1.e-6],
                                           phase_number_rms=1.e-6, profile_L1=2.e-7, occupied_L1=1.e-6))
        view = start_memory(pair)
        self.assertLess(view["max_phase_change"],1.e-20)
        self.assertEqual(view["excluded_steps"],8)
        self.assertAlmostEqual(view["min_lower"],2.e-7-7.e-9-2.e-10,15)
        pair["comparison"][-1]["phases"].reverse()
        self.assertEqual(start_memory(pair)["max_phase_change"],2.e-6)
        pair["comparison"][2]["number"] = 1.
        with self.assertRaisesRegex(ValueError,"pair measures"):
            start_memory(pair)

    def test_windows_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder/"check.sha256").write_bytes(b"demo")
            report = dict(verified=True,accepted=False,controls={},input=hashlib.sha256(b"demo").hexdigest())
            f = folder/"result\\review.json"
            f.write_text(json.dumps(report))
            (folder/"result\\receipt").write_text(hashlib.sha256(f.read_bytes()).hexdigest()+"  review.json\n")
            self.assertEqual(read(folder)["review.json"],report)
            f.write_text("{}")
            with self.assertRaisesRegex(ValueError,"changed"):
                read(folder)
