"""Лёгкие проверки сборки карты. Для проверки матриц нужен реальный возврат."""
import json
from pathlib import Path
import tempfile
import unittest
from xml.etree import ElementTree

if __package__:
    from . import read
else:
    import read


def steps(j):
    return [dict(i=i, N=1., reported_N=1., J=j, faces=[j]*12, B0_max=0., Bphi_max=0.)
            for i in range(1, 9)]


def sample(h):
    arms = {"H": steps(30.), "C": steps(30.01)}
    stages = {"Z": dict(first_failure=None, steps=steps(0.)[:5])}
    if h:
        stages.update({k: dict(first_failure=[1, "direct_number"], steps=v)
                       for k, v in arms.items()})
    return dict(schema=read.SCHEMA, verified=True, accepted=False, diagnostic_only=True,
                identity=dict(variant="S3", lo_steps=64, offgrid=3,
                              phase_rule=dict(nodes=[-.25, .25]), versions=dict(core_revision="abc")),
                h=h, mV=read.UNIT_MV*h, stages=stages,
                diagnostic=read.screen(arms, h) if h else None)


class Reading(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)

    def test_schedule(self):
        self.assertEqual(len(list(read.stages(0))), 2)
        for h, prefix in [(-1, "m01"), (1, "p01"), (27, "p27"), (128, "p128")]:
            plan = {key: args for key, *args in read.stages(h)}
            self.assertEqual(len(plan), 10)
            self.assertEqual(plan[prefix+"-C"], [prefix+"-C0", "used", 8, False])
            self.assertEqual(plan[prefix+"-Hr"], [prefix+"-H", "used", 1, True])

    def test_manifest(self):
        f = self.root/"summaries.sha256"
        line = "f"*64+"  Z/summary.toml\n"
        f.write_text(line)
        self.assertEqual(read.signatures(f), {"Z": "f"*64})
        for wrong in (line+line, line.replace("Z/", "../Z/"), line.replace("Z/", "Z\\"),
                      line.replace("f", "g")):
            f.write_text(wrong)
            with self.assertRaises(ValueError):
                read.signatures(f)

    def test_worst_step_and_face(self):
        arms = {"H": steps(30.), "C": steps(30.01)}
        self.assertTrue(read.screen(arms, 1)["stable"])
        arms["H"][2]["faces"][5] += .4
        arms["C"][1]["N"] -= 1.1e-6
        arms["C"][4]["Bphi_max"] = 2.e-4
        self.assertEqual(read.screen(arms, 1)["failed"], ["sheet", "current", "power"])
        self.assertNotIn("power", read.screen(arms, 27)["failed"])

    def test_energy_checks(self):
        # Обе меры мощности включают used, fresh, шов и непрерывность.
        metrics = dict(I=1., continuity_L1=0., **dict.fromkeys(read.POWER, 0.))
        energy = dict(metrics)
        row = dict(i=4, metrics=metrics, energy=dict(balance=energy),
                   current=[30.]*12, profile=[1/11]*11)
        step = dict(current=30., number=1., rP=0., B0=0., Bphi=0., channels={},
                    failures=["direct_number"], direct_checks={}, window=[], phase_audit={}, balances={}, power_split={})
        arms = {"H": steps(30.), "C": steps(30.)}
        for data in (metrics, energy):
            for name in read.POWER:
                data[name] = -.0002
                arms["C"][3] = read.measure(row, step)
                self.assertEqual(read.screen(arms, 1)["failed"], ["power"])
                data[name] = 0.
        step["Bphi"] = .0002
        arms["C"][3] = read.measure(row, step)
        self.assertEqual(read.screen(arms, 1)["failed"], ["power"])

    def test_finite_values_and_sheet_disagreement(self):
        arms = {"H": steps(-30.), "C": steps(-30.)}
        arms["H"][2]["reported_N"] += 1.5e-6
        self.assertEqual(read.screen(arms, -1)["failed"], ["sheet"])
        arms["C"][-1]["faces"][-1] = float("nan")
        with self.assertRaises(ValueError):
            read.screen(arms, -1)

    def test_missing_and_zero_power(self):
        arms = {"H": steps(0.), "C": steps(0.)}
        self.assertEqual(read.screen(arms, -1)["failed"], ["power"])
        arms["H"].pop()
        with self.assertRaises(ValueError):
            read.screen(arms, -1)
        with self.assertRaises(ValueError):
            read.screen({"C": steps(1.)}, 1)

    def test_map(self):
        files = []
        for h in (1, 0, -1):
            p = self.root/f"{h}.json"
            files.append(p)
            p.write_text(json.dumps(sample(h)))
        result = read.collect(files)
        self.assertFalse(result["accepted"])
        self.assertEqual([r["h"] for r in result["points"]], [-1, 0, 1])
        self.assertEqual(result["points"][2]["first"]["C"], [1, "direct_number"])
        self.assertTrue(result["points"][2]["diagnostic"]["stable"])
        ElementTree.fromstring(read.plot(result))
        invalid = sample(1)
        invalid["stages"]["H"]["steps"][0]["N"] = 1.1
        files[0].write_text(json.dumps(invalid))
        with self.assertRaises(ValueError):
            read.collect(files)
        invalid = sample(1)
        invalid["accepted"] = True
        files[0].write_text(json.dumps(invalid))
        with self.assertRaises(ValueError):
            read.collect(files)


if __name__ == "__main__":
    unittest.main()
