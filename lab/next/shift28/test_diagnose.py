"""Малые искусственные отчёты без чтения больших матриц."""
import json
from pathlib import Path
import tempfile
import unittest

if __package__:
    from . import diagnose, read
else:
    import diagnose
    import read


APP = "b"*40


def sample(h, current, *, delta=.0001):
    flux = 16 if 0 < h <= 64 else 0
    rule = dict(nodes=[-.25, .25], weights=[.5, .5], phase_la="aligned", flux_steps=0)
    identity = dict(model="S3", variant="S3", base_sha256="b"*64, profile_sha256="a"*64,
                    temperature_K=140, offgrid=3, lo_steps=64, phase_rule=rule,
                    versions=dict(tree_verified=True, core_git_tree_sha1="e"*40,
                                  core_revision="d"*40), faces_nm=list(range(12)))

    def stage(j, count=8):
        steps = [dict(i=i, N=1., reported_N=1., faces=[j]*12, J=j, B0_max=0., Bphi_max=0.,
                      continuity=.07, phase_continuity=.075, failures=["continuity_L1"],
                      independent=dict(failed=[], disagreements={})) for i in range(1, count+1)]
        return dict(steps=steps, prepare="transfer" if count == 8 else "thermal",
                    requested=1040 if count == 8 else 224, history=16, blend=.5, flux_steps=flux,
                    first_failure=[1, "continuity_L1"])

    def diff(n):
        return dict(lines={k: dict(relative=n) for k in ("used_n", "used_p", "used_width")},
                    phases=[n, -n], potential_max=dict(used=0.), occupied_L1=2*n, number=0.,
                    face_max=delta, profile_L1=0.)

    summaries = {key: f"{i:064x}" for i, (key, *_) in enumerate(read.stages(h))}
    data = dict(schema=read.SCHEMA, identity=identity, verified=True, accepted=False,
                diagnostic_only=True, pending=["full_mass"], h=h, mV=h*read.UNIT_MV,
                stages={"Z": stage(0., 5)}, summaries=summaries, diagnostic=None)
    if h:
        identity["field_rule"] = dict(rule, flux_steps=flux)
        data["stages"].update(H=stage(current), C=stage(current+delta))
        data["diagnostic"] = read.screen({k: data["stages"][k]["steps"] for k in ("H", "C")}, h)
        data["comparison"] = dict(diagnostic_only=True, shift=h*3, exchange=dict(fraction=.01),
                                  sources=[f"{i:064x}" for i in (2, 5, 6, 8)],
                                  initial=diff(.02), free=[diff(.01)]*7+[diff(.005)])
    return data


class Diagnosis(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def publish(self, data, *, app=APP):
        root = self.root/str(len(list(self.root.iterdir())))
        root.mkdir()
        (root/"app.rev").write_text(app+"\n")
        p = root/f'point{data["h"]}.json'
        p.write_text(json.dumps(data))
        (root/"verified.sha256").write_text(read.digest(p)+"  "+p.name+"\n")
        return p

    def test_separate_no_flux(self):
        data = sample(1, 31)
        data["identity"]["field_rule"]["flux_steps"] = 0
        for key in ("H", "C"):
            data["stages"][key]["flux_steps"] = 0
        path = self.publish(data)
        with self.assertRaises(ValueError):
            diagnose.diagnose([path])
        self.assertEqual(len(diagnose.diagnose([path], no_flux=True)["series"]), 1)

    def test_pair_and_memory(self):
        paths = [self.publish(sample(h, j)) for h, j in [(0, 0), (1, 31), (-1, -29)]]
        report = diagnose.diagnose(paths)
        self.assertFalse(report["accepted"])
        self.assertEqual(len(report["zeros"]), 1)
        series, = report["series"]
        pair = series["weak"]
        self.assertEqual(pair["flags"], ["flux"])
        self.assertAlmostEqual(pair["slopes"]["H"], 30/read.UNIT_MV)
        self.assertAlmostEqual(pair["slope"][0], 59.9999/(2*read.UNIT_MV))
        self.assertAlmostEqual(pair["even"]["H"], 1.)
        self.assertAlmostEqual(pair["even"]["C"], 1.0001)
        r = series["points"][-1]
        self.assertTrue(r["diagnostic"]["stable"])
        self.assertEqual(r["arms"]["H"]["first"], [1, "continuity_L1"])
        self.assertEqual(r["memory"]["last"]["number"], 0.)
        self.assertEqual(r["memory"]["last"]["phases_L1"], .005)
        self.assertEqual(r["memory"]["last_over_first"]["n"], .5)
        self.assertEqual(r["memory"]["last_over_initial"]["n"], .25)
        self.assertIn("Чётная часть", diagnose.table(report))
        self.assertEqual(diagnose.diagnose(list(reversed(paths))), report)

    def test_shape(self):
        paths = [self.publish(sample(i, j)) for i, j in enumerate((10, 20, 21, 29, 22), 1)]
        s, = diagnose.diagnose(paths)["series"]
        self.assertEqual(s["candidates"], [dict(kind="shoulder", h=[2, 3]),
                                           dict(kind="maximum", h=[4])])
        duplicate = self.publish(sample(2, 23))
        s, = diagnose.diagnose([*paths, paths[-1], duplicate])["series"]
        self.assertEqual(s["duplicates"], [2])
        self.assertEqual([e["h"] for e in s["intervals"]], [[3, 4], [4, 5]])
        flat = [self.publish(sample(i, j)) for i, j in enumerate((10, 20, 20, 21), 1)]
        s, = diagnose.diagnose(flat)["series"]
        self.assertEqual(s["candidates"], [])

    def test_incompatible_points(self):
        rows = [sample(1, 31) for _ in range(5)]
        rows[0]["identity"]["versions"]["core_revision"] = "9"*40
        rows[1]["identity"]["base_sha256"] = "3"*64
        rows[2]["identity"]["phase_rule"]["nodes"] = [-.15, .15]
        rows[3]["identity"]["variant"] = "S3+LA-overlap-v1"
        paths = [self.publish(r) for r in rows] + [self.publish(sample(-1, -30), app="e"*40)]
        report = diagnose.diagnose(paths)
        self.assertEqual(len(report["series"]), 6)
        self.assertTrue(all(g["weak"] is None for g in report["series"]))
        with self.assertRaises(ValueError):
            diagnose.diagnose(paths, app=APP)

    def test_flags(self):
        r = sample(64, 20)
        r["summaries"]["Z"] = "d"*64
        r["stages"]["C"]["steps"][0]["N"] = 1.01
        r["stages"]["H"]["steps"][1]["Bphi_max"] = .01
        r["diagnostic"] = read.screen({k: r["stages"][k]["steps"] for k in ("H", "C")}, 64)
        s, = diagnose.diagnose([self.publish(p) for p in (sample(63, 10), r, sample(72, 12))])["series"]
        self.assertEqual(s["intervals"][1]["flags"], ["screen", "zero", "flux"])
        self.assertEqual(s["candidates"], [])
        self.assertAlmostEqual(s["points"][1]["arms"]["C"]["sheet"], .01)
        self.assertEqual(s["points"][1]["arms"]["H"]["Bphi"], .01)

    def test_reference_includes_intermediate_fields(self):
        paths = [self.publish(sample(h, j)) for h, j in [(27, 8), (30, 12), (35, 18)]]
        result = diagnose.diagnose(paths)
        s, = result["series"]
        self.assertEqual([e["h"] for e in s["intervals"]], [[27, 30], [30, 35]])
        self.assertEqual(s["reference"]["h"], [27, 35])
        self.assertEqual(s["reference"]["delta_by_start"]["H"], 10.)
        self.assertAlmostEqual(s["reference"]["delta_J"][0], 9.9999)
        self.assertIn("J(35) − J(27)", diagnose.table(result))

    def test_explicit_revision_and_receipt(self):
        p = self.root/"point1.json"
        p.write_text(json.dumps(sample(1, 25)))
        with self.assertRaises(ValueError):
            diagnose.diagnose([p], verified_inputs=True)
        with self.assertRaises(ValueError):
            diagnose.diagnose([p], app=APP)
        s = diagnose.diagnose([p], app=APP, verified_inputs=True)["series"][0]
        self.assertIsNone(s["points"][0]["source"]["receipt"])
        (self.root/"receipt").write_text(read.digest(p)+"  point1.json\n")
        s = diagnose.diagnose([p], app=APP)["series"][0]
        self.assertTrue(s["points"][0]["source"]["receipt"].endswith("receipt"))

    def test_refuse_unverified_or_inconsistent(self):
        path = self.publish(sample(1, 31))
        path.write_text(path.read_text()+" ")
        with self.assertRaises(ValueError):
            diagnose.diagnose([path], verified_inputs=True)
        for key in ("accepted", "comparison", "stages", "identity", "diagnostic"):
            p = sample(1, 31)
            if key == "accepted":
                p[key] = True
            elif key == "comparison":
                p[key]["sources"].reverse()
            elif key == "stages":
                p[key]["C"]["steps"].pop()
            elif key == "identity":
                p[key]["field_rule"]["flux_steps"] = 0
            else:
                p[key]["stable"] = False
            with self.subTest(key=key), self.assertRaises(ValueError):
                diagnose.diagnose([self.publish(p)])


if __name__ == "__main__":
    unittest.main()
