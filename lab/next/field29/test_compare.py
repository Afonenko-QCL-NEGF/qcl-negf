"""Малые проверки идентичности входов и маркировки возвратов."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from compare import compact, read, same_trial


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
