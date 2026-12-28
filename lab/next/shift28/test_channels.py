"""Искусственные малые точки для парного сравнения сплава и IFR."""
import json
from pathlib import Path
import tempfile
import unittest

if __package__:
    from . import channels as c, read
    from .test_diagnose import sample
else:
    import channels as c
    import read
    from test_diagnose import sample


def fixture(model, h, current, *, la="aligned", delta=.0001):
    row = sample(h, current, delta=delta)
    identity = row["identity"]
    variant = model if la == "aligned" else model+"+LA-overlap-v1"
    rule = dict(nodes=[-.25, .25], weights=[.5, .5], phase_la=la, gamma_degree=7,
                transfer="resolved", real_history=True, reduce_la=True, grouped_free_la=True)
    identity.update(model=model, variant=variant, base_sha256=c.BASE, profile_sha256=c.PROFILE,
                    phase_rule=dict(rule, regularize=False, flux_steps=0),
                    field_rule=dict(rule, regularize=True, flux_steps=16))
    identity["versions"].update(core_revision=c.SOLVER, core_git_tree_sha1=c.TREE, runner={})
    names = ["LO", "acoustic", "impurity"]
    if model in ("S4", "S5", "M7", "M8"):
        names.append("alloy")
    if model in ("S5", "M8"):
        names.append("IFR")
    for k, count in dict(F=1, D2=2, C0=1).items():
        row["stages"][k] = dict(steps=[{} for _ in range(count)], prepare="none", history=10,
                                blend=.5, requested=0, flux_steps=0)
    row["stages"]["Z"].update(history=10, flux_steps=0)
    for k in ("H", "C"):
        row["stages"][k]["history"] = 16 if model.startswith("S") else 20
    for stage in row["stages"].values():
        for step in stage["steps"]:
            step["channels"] = {name: [0., 0.] for name in names}
    return row


class Channels(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def publish(self, row, app=c.NEXT):
        root = self.root/str(len(list(self.root.iterdir())))
        root.mkdir()
        (root/"app.rev").write_text(app+"\n")
        p = root/f'point{row["h"]}.json'
        p.write_text(json.dumps(row))
        (root/"verified.sha256").write_text(read.digest(p)+"  "+p.name+"\n")
        return p

    def test_signed_ladders(self):
        points = []
        for family in c.FAMILIES.values():
            for model, pair in zip(family, ((10, 20), (12, 21), (16, 29)), strict=True):
                app = c.FIRST if model in ("S3", "M6", "M8") else c.NEXT
                for h, j in zip((27, 35), pair, strict=True):
                    points.append(self.publish(fixture(model, h, j), app))
        report = c.compare(points)
        self.assertFalse(report["accepted"])
        self.assertFalse(report["excluded"])
        self.assertEqual(report, c.compare(reversed(points)))
        for s in report["series"]:
            if s["la"] == "overlap":
                self.assertEqual(len(s["missing"]), 6)
                continue
            self.assertFalse(s["missing"])
            e = s["effects"]
            self.assertEqual(e["alloy"]["change"]["sign"], "negative")
            self.assertEqual(e["IFR"]["change"]["sign"], "positive")
            self.assertEqual(e["IFR"]["change"]["by_start"]["H"], 4)
            self.assertAlmostEqual(e["IFR"]["slope"]["by_start"]["C"], 4/4.5875)
            self.assertAlmostEqual(e["both"]["change"]["interval"][0], 2.9998)
            self.assertAlmostEqual(e["both"]["change"]["interval"][1], 3.0002)
            self.assertFalse(e["both"]["change"]["flags"])
        self.assertIn("M8 − M7", c.table(report))

    def test_missing_intermediate_and_one_field(self):
        paths = [self.publish(fixture(m, k, j), c.FIRST) for (m, k, j) in
                 (("M6", 27, 20), ("M8", 27, 26), ("M6", 35, 40))]
        s = c.compare(paths)["series"][2]
        self.assertEqual(s["missing"], ["M7@27", "M7@35", "M8@35"])
        self.assertIsNone(s["effects"]["alloy"]["at27"])
        self.assertIsNone(s["effects"]["IFR"]["at27"])
        self.assertIsNone(s["effects"]["both"]["change"])
        self.assertEqual(s["effects"]["both"]["at27"]["by_start"]["H"], 6)
        self.assertIn("Нет данных", c.table(c.compare([])))

    def test_no_mixing_la_or_duplicates(self):
        paths = [self.publish(fixture("S3", 27, 2)), self.publish(fixture("S4", 27, 5, la="overlap"))]
        for s in c.compare(paths)["series"]:
            self.assertIsNone(s["effects"]["alloy"]["at27"])
        paths.append(self.publish(fixture("S3", 27, 3)))
        s = c.compare([paths[0], *paths])["series"][0]
        self.assertEqual(s["ambiguous"], ["S3@27"])
        self.assertIsNone(s["models"]["S3"]["at27"])

    def test_unsupported_versions_channels_and_history(self):
        rows = [fixture("M7", 27, 4) for _ in range(7)]
        rows[0]["identity"]["versions"]["core_revision"] = "9"*40
        rows[1]["identity"]["versions"]["core_git_tree_sha1"] = "7"*40
        rows[2]["identity"]["base_sha256"] = "c"*64
        rows[3]["stages"]["H"]["steps"][-1]["channels"].pop("alloy")
        for arm in ("H", "C"):
            rows[4]["stages"][arm]["history"] = 16
        rows[5]["identity"]["field_rule"]["phase_la"] = "overlap"
        rows[6]["identity"]["field_rule"]["weights"] = [.4, .6]
        paths = [self.publish(row) for row in rows]
        paths.extend([self.publish(fixture("S4", 27, 4), c.FIRST),
                      self.publish(fixture("S5", 35, 5), "0"*40)])
        result = c.compare(paths)
        self.assertEqual(len(result["excluded"]), len(paths))
        self.assertFalse(any(s["evidence"] for s in result["series"]))

    def test_fit_requires_same_grid_and_signed_points(self):
        first = self.publish(fixture("S3", 27, 4))
        second = fixture("S4", 27, 5)
        second["identity"]["faces_nm"][2] += .2
        with self.assertRaises(ValueError):
            c.compare([first, self.publish(second)])
        first.write_text(first.read_text()+" ")
        with self.assertRaises(ValueError):
            c.compare([first])

    def test_verified_tree_across_sites_and_different_preparation(self):
        windows = fixture("M6", 27, 21)
        windows["identity"]["versions"]["tree_method"] = "windows-regular-files"
        changed = fixture("M8", 27, 45)
        changed["stages"]["D2"]["requested"] = 100
        report = c.compare([self.publish(windows, c.FIRST), self.publish(fixture("M7", 27, 24)),
                            self.publish(changed)])
        self.assertEqual(len(report["excluded"]), 1)
        s = report["series"][2]
        self.assertEqual(s["effects"]["alloy"]["at27"]["sign"], "positive")
        self.assertEqual(s["evidence"]["M6@27"]["source"]["tree_method"], "windows-regular-files")

    def test_screen_propagation_and_zero(self):
        bad = fixture("M7", 35, 26)
        bad["stages"]["C"]["steps"][2]["faces"][5] += 2
        bad["diagnostic"] = read.screen({k: bad["stages"][k]["steps"] for k in ("H", "C")}, 35)
        bad["summaries"]["Z"] = "3"*64
        files = [self.publish(bad)] + [self.publish(fixture(m, h, j)) for m, h, j in
                 (("M7", 27, 12), ("M8", 27, 18), ("M8", 35, 39))]
        s = c.compare(files)["series"][2]
        v = s["effects"]["IFR"]["change"]
        self.assertEqual(v["flags"], ["M7:zero", "M7@35:current"])
        self.assertEqual(v["sign"], "unknown")
        self.assertAlmostEqual(v["interval"][0], 4.9998)
        self.assertEqual(s["effects"]["IFR"]["at27"]["sign"], "positive")


if __name__ == "__main__":
    unittest.main()
