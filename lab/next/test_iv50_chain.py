"""Малые проверки индекса. Повтор первого шага не увеличивает счётчик."""

import unittest
from copy import deepcopy

from iv50_chain import roles


def receipt(count, *, stopped=False):
    names = ["late", "free", "replay"] + [f"free{j}" for j in range(2, count + 1)]
    return dict(process="stopped" if stopped else "completed",
                diagnostic_only=True, physical_validation="pending", replayed=True,
                stage=names[-1], free_steps=count,
                first_failure="direct_number" if stopped else "pending",
                summaries={key: str(i) * 64 for i, key in enumerate(names)},
                mass_sha256={key: "c" * 64 for key in names[1:]})


class ChainIndex(unittest.TestCase):
    def test_completed_and_stopped(self):
        self.assertEqual(roles(receipt(5)), ["late", "free", "replay", "free2", "free3", "free4", "free5"])
        for n in range(1, 6):
            self.assertEqual(len(roles(receipt(n, stopped=True))), n + 2)

    def test_invalid_claims(self):
        valid = receipt(5)
        for changes in (dict(replayed=False), dict(free_steps=True), dict(stage="free4"),
                        dict(process="started"), dict(process="stopped"), dict(first_failure="kms"),
                        dict(physical_validation="accepted"), dict(diagnostic_only=False)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                roles(dict(valid, **changes))
        with self.assertRaises(ValueError):
            roles(receipt(4))

    def test_reject_changed_files(self):
        valid = receipt(5)
        for key in ("mass_sha256", "summaries"):
            bad = deepcopy(valid)
            del bad[key]["free3"]
            with self.assertRaises(ValueError):
                roles(bad)
        valid["mass_sha256"]["replay"] = "b" * 64
        with self.assertRaises(ValueError):
            roles(valid)


if __name__ == "__main__":
    unittest.main()
