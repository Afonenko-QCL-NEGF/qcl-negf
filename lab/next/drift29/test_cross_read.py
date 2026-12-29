"""Проверка различия между подменой данных и несовпадением двух сборок."""
from pathlib import Path
import tempfile
import unittest

from cross_read import compare_files, digest


def field(root, payload):
    dest = root/"F"/"step_1"/"L.bin"
    dest.parent.mkdir(parents=True)
    dest.write_bytes(payload)
    summary = dest.parent.parent/"summary.toml"
    h = digest(dest)
    summary.write_text(f'[[checks]]\ni = 1\n[checks.files.L]\nsha256 = "{h}"\n')
    data = dict.fromkeys(("model", "configuration", "base_sha256", "operator", "axes", "mu", "shift",
                          "passport", "kernel_witness", "units", "measure", "request", "voltage",
                          "mode_endian"), "common")
    data["checks"] = [dict(i=1, files={"L": {"sha256": h}})]
    return summary.parent, digest(summary), data


def repeat(row):
    root, h, data = row
    replay = root.parent/"Fr"
    replay.mkdir()
    return replay, "repeat", dict(data, replay=[dict(summary_sha256=h, step=1)])


class CompareFiles(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.a = field(self.base/"published", b"L")
        self.b = field(self.base/"candidate", b"L")

    def test_signed_differences(self):
        self.assertEqual(compare_files(self.a, self.b, "F")["mismatches"], [])
        other = field(self.base/"different", b"changed")
        self.assertEqual(compare_files(self.a, other, "F")["mismatches"], [["F", 1, "L"]])
        (self.b[0]/"step_1"/"L.bin").write_bytes(b"corrupt")
        with self.assertRaisesRegex(ValueError, "L.bin"):
            compare_files(self.a, self.b, "F")

    def test_reject_measure_change(self):
        self.b[2]["measure"] = "changed"
        with self.assertRaisesRegex(ValueError, "measure"):
            compare_files(self.a, self.b, "F")

    def test_replay_is_a_reference(self):
        a, b = repeat(self.a), repeat(self.b)
        self.assertTrue(compare_files(a, b, "Fr")["replay"])
        (b[0]/"step_1").mkdir()
        with self.assertRaisesRegex(ValueError, "reference"):
            compare_files(a, b, "Fr")
        a[2]["replay"][0]["summary_sha256"] = "changed"
        with self.assertRaisesRegex(ValueError, "reference"):
            compare_files(a, a, "Fr")
