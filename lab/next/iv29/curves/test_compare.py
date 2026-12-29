import copy
import json
from pathlib import Path
import tempfile
import unittest
if __package__:
    from . import build, compare
    from .test_build import fixture
else:
    import build, compare
    from test_build import fixture


class TestPair(unittest.TestCase):
    def make(self, la):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            lines = []
            for h in (0, 1):
                f = root/f"point{h}.json"
                f.write_text(json.dumps(fixture(h, la=la, zero=la)))
                lines.append(build.read.digest(f)+"  "+f.name)
            (root/"receipt").write_text("\n".join(lines)+"\n")
            return build.collect([root/"receipt"], preview=True, la=la)

    def test_pairs(self):
        a, b = self.make("aligned"), self.make("overlap")
        report = compare.compare(a, b)
        self.assertIn("Профиль", compare.markdown(report))
        self.assertEqual(len(report["pairs"]), 8)
        valid = [x for x in report["pairs"] if x["available"]]
        self.assertEqual(len(valid), 1)
        self.assertEqual(valid[0]["h"], 1)
        self.assertEqual(valid[0]["ratios"]["J_span"], 1.)
        self.assertIsNone(valid[0]["ratios"]["n"])
        self.assertFalse(valid[0]["jointly_smaller"])
        for change in ("Zr", "index", "axes", "shared"):
            src = copy.deepcopy(b)
            z, _, f = src["models"]["S3"]["points"][:3]
            row = f["reports"][0]
            if change == "Zr":
                row["summaries"]["Zr"] = "a"*64
            if change == "index":
                row["index_sha256"] = "a"*64
            if change == "axes":
                row["identity"]["phase_rule"]["weights"] = [.8, .2]
            if change == "shared":
                z["reports"][0]["summaries"]["Z"] = row["summaries"]["Z"] = a["models"]["S3"]["points"][0]["reports"][0]["summaries"]["Z"]
            self.assertFalse(any(x["available"] for x in compare.compare(a, src)["pairs"]))
        b["preview"] = False
        with self.assertRaises(ValueError):
            compare.compare(a, b)
