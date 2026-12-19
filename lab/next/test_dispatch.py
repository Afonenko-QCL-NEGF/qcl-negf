import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import dispatch


class Dispatch(unittest.TestCase):
    def setUp(self):
        tree = tempfile.TemporaryDirectory()
        self.addCleanup(tree.cleanup)
        self.root = Path(tree.name)
        self.input = self.root / "source"
        self.input.mkdir()
        self.output = self.root / "attempt"
        for name in ("Project.toml", "Manifest.toml", "task.jl"):
            (self.input / name).write_text("# frozen\n")

    def build(self, os="LINUX"):
        dispatch.prepare(self.input, self.output, os, 2, 1024, 128)
        return self.output

    def test_bad_input(self):
        for value in (True, -1, 4, "3", 3.0):
            with self.assertRaisesRegex(ValueError, "opt_level"):
                dispatch.prepare(
                    self.input, self.output, "LINUX", 2, 512, 16, opt_level=value
                )
        with self.assertRaises(ValueError):
            dispatch.prepare(self.input, self.output, "LINUX", 0, 512, 16)
        (self.input / "escape").symlink_to(self.root)
        with self.assertRaises(ValueError):
            self.build()

    def test_hash_and_reuse(self):
        run = self.build()
        cfg = dispatch.validate_inputs(run)
        self.assertEqual(cfg["memory_bytes"], 1024 * 2**20)
        self.assertEqual(cfg["disk_bytes"], 128 * 2**20)
        submit = (run / "job.submit").read_text()
        self.assertIn("QCL_CPUS=2", submit)
        self.assertIn("QCL_OPT_LEVEL=2", submit)
        self.assertEqual(cfg["opt_level"], 2)
        self.assertEqual(cfg["cpu_target"], "native")
        self.assertNotIn("TARGET.Disk", submit)
        self.assertIn("TARGET.DynamicSlot", submit)
        self.assertIn("TARGET.Cpus == RequestCpus", submit)
        self.assertIn("request_disk = 128MB", submit)
        with self.assertRaises(FileExistsError):
            self.build()
        (run / "task.jl").write_text("# changed")
        with self.assertRaisesRegex(ValueError, "Changed input"):
            dispatch.submit(run)

    def test_ring_request_and_capacity_cli(self):
        (self.input / "case.toml").write_text(
            'schema = "qcl-negf-equilibrium/v1"\nmode = "field"\nrings = 7\n'
        )
        command = [sys.executable, "-B", dispatch.__file__]
        budget = [
            "--os",
            "WINDOWS",
            "--cpus",
            "rings",
            "--memory",
            "16384",
            "--disk",
            "1472",
        ]
        subprocess.run(
            [*command, "prepare", self.input, self.output, *budget],
            check=True,
        )
        cfg = dispatch.validate_inputs(self.output)
        self.assertEqual(cfg["cpus"], 7)
        submit = (self.output / "job.submit").read_text()
        for expected in (
            "QCL_CPUS=7",
            "request_cpus = 7",
            "request_memory = 16384MB",
            "request_disk = 1472MB",
            "TARGET.Cpus == RequestCpus",
        ):
            self.assertIn(expected, submit)
        limits = [
            "--free-cpus",
            "27",
            "--free-memory-mib",
            "98302",
            "--free-disk-kib",
            "4545792",
            "--usable-memory-mib",
            "49151",
        ]
        args = [*command, "capacity", self.output, *limits]
        result = subprocess.check_output(args, text=True)
        report = json.loads(result)
        self.assertEqual(report["request"]["memory_bytes"], 16384 * 2**20)
        self.assertEqual(
            report["limits"],
            {
                "cpus": 3,
                "slot_memory": 5,
                "usable_memory": 2,
                "disk": 3,
            },
        )
        self.assertEqual(report["upper_bound"], 2)
        (self.output / "case.toml").write_text("rings = 27")
        failed = subprocess.run(args, capture_output=True, text=True, check=False)
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("Changed input", failed.stderr)

    def test_rings_requires_a_known_field_card_and_preserves_manual_requests(self):
        card = self.input / "case.toml"
        header = 'schema = "qcl-negf-equilibrium/v1"\nmode = "field"\n'
        for body in (
            None,
            'schema = "other"\nmode = "field"\nrings = 7',
            header.replace("field", "zero") + "rings = 7",
            header,
            header + "rings = 0",
            header + "rings = true",
            header + "rings = 7.0",
        ):
            if body is not None:
                card.write_text(body)
            with self.assertRaisesRegex(ValueError, "rings"):
                dispatch.prepare(self.input, self.output, "LINUX", "rings", 1024, 128)
            self.assertFalse(self.output.exists())
        card.write_text(header + "rings = 12")
        self.assertEqual(dispatch.field_rings(self.input), 12)
        dispatch.prepare(self.input, self.output, "LINUX", 27, 2048, 512)
        self.assertEqual(dispatch.validate_inputs(self.output)["cpus"], 27)

    def test_capacity_checks_the_frozen_request_and_each_limit(self):
        run = self.build()
        free = {
            "free_cpus": 4,
            "free_memory_mib": 2048,
            "free_disk_kib": 262144,
            "usable_memory_mib": 2048,
        }
        with patch.object(dispatch, "run") as external:
            self.assertEqual(dispatch.capacity(run, **free)["upper_bound"], 2)
            for key, n in free.items():
                for value, bound in ((0, 0), (n - 1, 1)):
                    result = dispatch.capacity(run, **(free | {key: value}))
                    self.assertEqual(result["upper_bound"], bound)
                for invalid in (-1, True, 1.5):
                    with self.assertRaises(ValueError):
                        dispatch.capacity(run, **(free | {key: invalid}))
            (run / "job.toml").write_text("cpus = 1")
            with self.assertRaisesRegex(ValueError, "Changed input"):
                dispatch.capacity(run, **free)
            external.assert_not_called()

    def test_duplicate_submit(self):
        run = self.build()
        (run / "job.ad").write_text(
            "RequestCpus=2\nRequestMemory=1024\nRequestDisk=131072\n"
        )
        with patch.object(dispatch, "run", return_value="1.0 - 1.0") as mock:
            with patch("builtins.print"):
                dispatch.submit(run)
            with self.assertRaises(FileExistsError):
                dispatch.submit(run)
            self.assertEqual(
                sum(call.args[2] == "-terse" for call in mock.call_args_list), 1
            )

    def test_status_tracks_history_after_queue_exit(self):
        run = self.build()
        (run / "jobid.txt").write_text("12.0 - 12.0\n")
        (run / "job.log").write_text("submit\n")
        ad = {
            "ClusterId": 12,
            "ProcId": 0,
            "JobStatus": 4,
            "JobStartDate": 1740000000,
            "RemoteUserCpu": 12.5,
            "ResidentSetSize": 1000,
        }
        with (
            patch.object(dispatch, "run", side_effect=["[]", json.dumps([ad])]),
            patch("builtins.print"),
        ):
            dispatch.status(run)
        observed = json.loads((run / "progress.jsonl").read_text())
        self.assertEqual(observed["ad"], ad)
        self.assertGreater(observed["last_write_unix_s"]["job.log"], 0)

    def test_empty_queue_stdout_and_history_gap(self):
        run = self.build()
        (run / "jobid.txt").write_text("12.0 - 12.0\n")
        history = [{"ClusterId": 12, "ProcId": 0, "JobStatus": 4}]
        with patch.object(dispatch, "run", side_effect=["", json.dumps(history)]):
            self.assertEqual(dispatch.snapshot(run, current=True), history)
        with (
            patch.object(dispatch, "run", side_effect=["\n", ""]),
            self.assertRaisesRegex(ValueError, "No matching job"),
        ):
            dispatch.status(run)
        with (
            patch.object(dispatch, "run", return_value="not json"),
            self.assertRaises(json.JSONDecodeError),
        ):
            dispatch.snapshot(run, current=True)

    @unittest.skipUnless(
        shutil.which("julia") and os.name == "posix", "requires Julia and sh"
    )
    def test_julia_slot_and_bounds(self):
        (self.input / "task.jl").write_text(
            'Base.JLOptions().check_bounds == 1 || error("bounds")\n'
            'ENV["QCL_SLOT_CPUS"] == "2" || error("slot")\n'
            + Path(__file__).with_name("test_redirect.jl").read_text()
        )
        run = self.output
        dispatch.prepare(
            self.input, run, "LINUX", 2, 1024, 128, check_bounds=True, opt_level=3
        )
        machine = run / "machine"
        job = run / "job"
        machine.write_text("Cpus = 64\nMemory = 4096\nDisk = 262144\n")
        job.write_text("RequestCpus = 2\nRequestMemory = 1024\nRequestDisk = 131072\n")
        env = dict(
            os.environ,
            _CONDOR_MACHINE_AD=str(machine),
            _CONDOR_JOB_AD=str(job),
            QCL_CPUS="2",
            QCL_BOUNDS="yes",
            QCL_OPT_LEVEL="3",
            QCL_JULIA=shutil.which("julia"),
        )
        result = subprocess.run(
            ["sh", "launch.sh"], cwd=run, env=env, check=True, capture_output=True
        )
        self.assertIn(b"QCL_PROGRESS running ", result.stderr)
        self.assertNotIn(b"QCL_PROGRESS ", result.stdout)
        self.assertIn(b"QCL_RECEIPT ", result.stdout)
        self.assertEqual(
            (run / "result/summary.toml").read_text(),
            "process = true\nheartbeat = true\n",
        )
        receipt = dispatch.tomllib.loads((run / "result/receipt.toml").read_text())
        self.assertEqual(receipt["slot"]["allocated_cpus"], 64)
        self.assertEqual(receipt["slot"]["julia_threads"], 2)
        self.assertTrue(receipt["slot"]["check_bounds"])
        self.assertEqual(receipt["slot"]["opt_level"], 3)
        self.assertEqual(receipt["slot"]["cpu_target"], "native")
        self.assertTrue(receipt["slot"]["cpu_name"])
        self.assertGreaterEqual(receipt["task_cpu_seconds"], 0)
        self.assertLessEqual(receipt["started_unix_s"], receipt["returned_unix_s"])

        rejected = self.root / "denied"
        dispatch.prepare(self.input, rejected, "LINUX", 2, 1024, 128, check_bounds=True)
        machine.write_text("Cpus = 1\nMemory = 4096\nDisk = 262144\n")
        failed = subprocess.run(
            ["sh", "launch.sh"], cwd=rejected, env=env, check=False, capture_output=True
        )
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn(b"Budget mismatch: Cpus", failed.stderr)
        self.assertFalse((rejected / "result/summary.toml").exists())

        rejected = self.root / "wrong-opt-level"
        dispatch.prepare(self.input, rejected, "LINUX", 2, 1024, 128, check_bounds=True)
        machine.write_text("Cpus = 2\nMemory = 4096\nDisk = 262144\n")
        failed = subprocess.run(
            ["sh", "launch.sh"], cwd=rejected, env=env, check=False, capture_output=True
        )
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn(b"compiler options mismatch", failed.stderr)
        self.assertFalse((rejected / "result/summary.toml").exists())

    def test_windows_return(self):
        run = self.build("WINDOWS")
        # Windows PowerShell can lose ExitCode if WaitForExit() is used
        # after an asynchronous Start-Process. Keep the synchronous contract.
        self.assertIn("-Wait -PassThru", (run / "launch.ps1").read_text())
        self.assertIn("-O$env:QCL_OPT_LEVEL", (run / "launch.ps1").read_text())
        self.assertIn(
            "when_to_transfer_output = ON_EXIT\n", (run / "job.submit").read_text()
        )
        (run / "jobid.txt").write_text("11.0 - 11.0\n")
        (run / "result").mkdir()
        summary = run / r"result\summary.toml"
        summary.write_text('process = "completed"\nconverged = false\n')
        receipt = run / r"result\receipt.toml"
        receipt.write_text(f"""job_sha256 = "{dispatch.digest(run / "job.toml")}"
[outputs]
"summary.toml" = "{dispatch.digest(summary)}"
[slot]
cpu_target = "native"
opt_level = 2
cpus = 2
julia_threads = 2
interactive_threads = 0
blas_threads = 1
fftw_threads = 1
memory_bytes = 1073741824
disk_bytes = 134217728
""")
        (run / "job.out").write_text(f"QCL_RECEIPT {dispatch.digest(receipt)}\n")
        ad = {
            "ClusterId": 11,
            "ProcId": 0,
            "JobStatus": 4,
            "ExitBySignal": False,
            "ExitCode": 0,
        }
        with patch.object(dispatch, "run", return_value=json.dumps([ad])):
            with patch("builtins.print") as output:
                dispatch.verify(run)
                self.assertEqual(
                    json.loads(output.call_args.args[0])["physics"], "unverified"
                )
            self.assertEqual(
                summary.read_bytes(), (run / "result/summary.toml").read_bytes()
            )
            with (
                patch.object(dispatch, "run") as external,
                patch("builtins.print") as saved,
            ):
                dispatch.verify(run, offline=True)
                self.assertEqual(
                    json.loads(saved.call_args.args[0])["history_source"], "archive"
                )
                external.assert_not_called()
            valid = (run / "result/receipt.toml").read_text()
            for record in (
                valid.replace("opt_level = 2", "opt_level = 3"),
                valid.replace("native", "generic"),
                valid.replace("opt_level = 2", ""),
            ):
                (run / "result/receipt.toml").write_text(record)
                sha = dispatch.digest(run / "result/receipt.toml")
                (run / "job.out").write_text(f"QCL_RECEIPT {sha}\n")
                with self.assertRaisesRegex(ValueError, "compiler options mismatch"):
                    dispatch.verify(run, offline=True)
            (run / "result/receipt.toml").write_text(valid)
            (run / "job.out").write_text(f"QCL_RECEIPT {dispatch.digest(receipt)}\n")
            (run / "result/summary.toml").write_text("converged = true\n")
            with self.assertRaisesRegex(ValueError, "Returned files"):
                dispatch.verify(run, offline=True)
            with self.assertRaisesRegex(ValueError, "Conflicting"):
                dispatch.verify(run)
        with (
            patch.object(
                dispatch, "run", return_value=json.dumps([{**ad, "ExitCode": 2}])
            ),
            self.assertRaisesRegex(ValueError, "Process failed"),
        ):
            dispatch.verify(run)
        with self.assertRaisesRegex(ValueError, "Process failed"):
            dispatch.verify(run, offline=True)


if __name__ == "__main__":
    unittest.main()
