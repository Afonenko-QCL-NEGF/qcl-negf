import tempfile
import unittest
from pathlib import Path

from pool_load import sample, summarize


class PoolLoad(unittest.TestCase):
    def test_idle_slot_and_reused_pid(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            (root / "meminfo").write_text("MemTotal: 8192 kB\nMemAvailable: 3072 kB\n")
            for pid in ("1", "2", "3"):
                (root / pid).mkdir()

            def read(cpu, start, work):
                (root / "stat").write_text("cpu " + cpu + " 90 10\n")
                for pid, born in (("1", 1), ("2", start)):
                    fields = [
                        pid,
                        "(julia)",
                        "R",
                        *([0] * 10),
                        work,
                        0,
                        *([0] * 6),
                        born,
                    ]
                    (root / pid / "stat").write_text(" ".join(map(str, fields)))
                fields = [
                    "3",
                    "(read ) job)",
                    "R",
                    *([0] * 10),
                    0,
                    work // 4,
                    *([0] * 6),
                    7,
                    *([0] * 18),
                    5,
                ]
                (root / "3" / "stat").write_text(" ".join(map(str, fields)))
                return sample(root)

            first = read("0 0 0 0 0 0 0 0", 2, 10)
            last = read("14 0 3 65 11 1 2 4", 3, 26)
            slot = {
                "Machine": "m",
                "Cpus": 2,
                "TotalCpus": 4,
                "TotalMemory": 12,
                "Memory": 6,
            }
            data = summarize(first, last, slot, 30, 1)
            self.assertEqual(data["reserved_cpus"], 2)
            self.assertEqual(data["vm_cpu_pct"], 20.0)
            self.assertEqual(data["julia_cpu_pct"], 16.0)
            self.assertEqual(data["sched_idle_cpu_pct"], 4.0)
            self.assertEqual(data["sched_idle_processes_both_samples"], 1)
            self.assertEqual(data["vm_available_mib"], 3)
            self.assertTrue(data["memory_overadvertised"])
            self.assertEqual(data["idle_pool_jobs"], 30)
            self.assertEqual(data["held_pool_jobs"], 1)
            with self.assertRaises(ValueError):
                summarize(first, first, slot, 0, 0)
