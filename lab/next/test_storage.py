"""One local, synthetic transfer. No queue, Julia project resolution or solver."""

import io
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import time
import tomllib
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import batch
import dispatch
import series
import storage


class Storage(unittest.TestCase):
    def setUp(self):
        tree = tempfile.TemporaryDirectory()
        self.addCleanup(tree.cleanup)
        self.root = Path(tree.name)
        self.source = self.root / "source"
        self.target = self.root / "job"
        self.source.mkdir()
        (self.source / "task.jl").write_text(
            'write("result/status.toml", "ok = true\\n")\n'
        )
        self.revision = "a" * 40
        (self.source / "Project.toml").write_text(
            f'[sources.QCLNEGF]\nrev = "{self.revision}"\n'
        )
        (self.source / "Manifest.toml").write_text(
            'manifest_format = "2.0"\n[[deps.QCLNEGF]]\n'
            'uuid = "11111111-2222-3333-4444-555555555555"\n'
            f'repo-rev = "{self.revision}"\ngit-tree-sha1 = "{"b" * 40}"\n'
        )
        self.card = self.source / "inputs/v843/case.toml"
        self.card.parent.mkdir(parents=True)
        self.card.write_text('study = "fixture"\n')
        self.job = {
            "name": "sample",
            "worker": "fixture",
            "os": "LINUX",
            "cpus": 1,
            "memory_mib": 512,
            "disk_mib": 2,
            "evidence": True,
            "nominal_min": 1,
            "hypothesis": "toy",
            "decision": "verify",
        }
        self.check = self.source / "check.toml"
        self.write_plan()

    def write_plan(self, one=100_000):
        evidence = 30_000 if self.job["evidence"] else 0
        self.check.write_text(f"""process = "checked"
input_sha256 = "{dispatch.digest(self.card)}"
free_evidence = {str(self.job["evidence"]).lower()}
pair_disk_bytes = {2 * one + evidence}
evidence_disk_bytes = {evidence}
measure = "synthetic"
[pair_storage]
primary_bytes = {one}
replay_bytes = {one}
evidence_bytes = {evidence}
memory_bytes = 1048576
concurrent_runs = 1
[environment]
source = "planned_slot"
julia_threads = 1
memory_budget_bytes = {self.job["memory_mib"] * 2**20}
available_disk_bytes = {self.job["disk_mib"] * 2**20}
required_memory_bytes = 1048576
required_disk_bytes = {one}
safety_margin_bytes = 1024
[versions]
tree_verified = true
core_revision = "{self.revision}"
core_git_tree_sha1 = "{"b" * 40}"
[versions.runner]
commit = "{"c" * 40}"
source_status = "fixture"
[source_identity.runner]
source_tree_sha256 = "{series.source_digest(self.source)}"
[toolchain]
manifest_sha256 = "{dispatch.digest(self.source / "Manifest.toml")}"
[dimensions]
cells = 4
[passport]
lattice_K = 100
error_nm = 0.0
tolerance_nm = 1e-14
lo_meV = 30
resolved_physics = {{unit = "synthetic"}}
k_nm_inv = [0.1]
radial_weights = [1.0]
[configuration]
study = "fixture"
field_stride = 1
lo_steps = 1
donor_center_nm = 2.0
roughness = "synthetic"
acoustic_model = "synthetic"
la_cutoff_meV = 4
""")

    def archive(self):
        with tarfile.open(self.source / "portable.tar", "w") as archive:
            directory = tarfile.TarInfo("packages/QCL")
            directory.type = tarfile.DIRTYPE
            archive.addfile(directory)
            regular = tarfile.TarInfo("packages/QCL/kernel.jl")
            regular.size = 8193
            archive.addfile(regular, io.BytesIO(bytes(8193)))
            duplicate = tarfile.TarInfo("packages/QCL/copy.jl")
            duplicate.type = tarfile.LNKTYPE
            duplicate.linkname = regular.name
            archive.addfile(duplicate)
            for name, target in (
                ("packages/kernel.jl", "QCL/kernel.jl"),
                ("kernel.jl", "packages/kernel.jl"),
                ("mirror", "packages/QCL"),
            ):
                link = tarfile.TarInfo(name)
                link.type = tarfile.SYMTYPE
                link.linkname = target
                archive.addfile(link)

    def describe(self):
        return series.describe(self.source, self.job, series.read(self.card))

    def prepare(self, **kw):
        dispatch.prepare(
            self.source,
            self.target,
            self.job["os"],
            1,
            512,
            self.job["disk_mib"],
            require="status.toml",
            **kw,
        )
        return dispatch.validate_inputs(self.target)

    def test_batch_and_capacity_preserve_exact_package(self):
        self.archive()
        entry = self.describe()
        s = entry["storage"]
        self.assertEqual(s["primary_bytes"], 100_000)
        self.assertEqual(s["replay_bytes"], 100_000)
        self.assertEqual(s["evidence_bytes"], 30_000)
        self.assertEqual(s["pair_disk_bytes"], 230_000)
        self.assertEqual(
            s["portable_bytes"], (self.source / "portable.tar").stat().st_size
        )
        # 3 directories, original + hardlink, 2 file links and one directory copy.
        self.assertEqual(s["extracted_bytes"], 4096 * (3 + 6 + 6 + 7))
        self.assertEqual(entry["pair_storage"], series.read(self.check)["pair_storage"])
        self.assertEqual(entry["extracted_bytes"], s["extracted_bytes"])
        self.assertEqual(entry["input_bytes"], s["input_bytes"])
        entry["frozen_sha256"] = batch.frozen_digest(
            entry, batch.source_key(self.source)
        )
        spec = self.root / "plan.json"
        spec.write_text(
            json.dumps(
                {
                    "schema": "qcl-bdd-plan/v1",
                    "family": "toy",
                    "jobs": [entry],
                    "start_before": int(time.time()) + 600,
                }
            )
        )
        empty = self.root / "empty.json"
        empty.write_text("[]")
        (row,) = batch.prepare(spec, self.target, queue=empty, archive=empty)["rows"]
        self.assertEqual(row["storage"], s)
        run = self.target / row["name"]
        cfg = dispatch.validate_inputs(run)
        self.assertEqual(cfg["storage"], s)
        transmitted = sum(
            p.stat().st_size
            for p in run.rglob("*")
            if p.is_file() and p.name not in ("job.submit", "input.sha256")
        )
        self.assertEqual(s["package_bytes"], transmitted)
        self.assertEqual(s["required_disk_bytes"], transmitted + 230_000 + 22 * 4096)
        bound = dispatch.capacity(
            run,
            free_cpus=2,
            free_memory_mib=1024,
            free_disk_kib=4096,
            usable_memory_mib=1024,
        )
        self.assertEqual(bound["storage"], s)
        self.assertEqual(bound["upper_bound"], 2)
        manifest = self.target / "batch.json"
        broken = json.loads(manifest.read_text())
        broken["jobs"][0]["storage"]["package_bytes"] += 1
        manifest.write_text(json.dumps(broken))
        with self.assertRaisesRegex(ValueError, "Wrong ClassAd"):
            batch.read_rows(self.target)

    def test_windows_without_depot_or_evidence(self):
        self.job.update(os="WINDOWS", evidence=False)
        self.write_plan()
        s = self.describe()["storage"]
        self.assertEqual(self.prepare(expected_storage=s)["storage"], s)
        self.assertEqual(s["evidence_bytes"], 0)
        self.assertEqual(s["portable_bytes"], 0)
        self.assertEqual(s["extracted_bytes"], 0)
        self.assertEqual(
            s["wrapper_bytes"],
            sum(
                (self.target / f).stat().st_size
                for f in ("launch.ps1", "bootstrap.jl", "job.toml")
            ),
        )

    def test_limit_includes_bootstrap_launcher_and_job(self):
        self.job.update(disk_mib=1, evidence=False)
        self.write_plan(one=(2**20 - 4096) // 2)
        inputs = sum(p.stat().st_size for p in self.source.rglob("*") if p.is_file())
        self.assertLess(inputs + series.read(self.check)["pair_disk_bytes"], 2**20)
        with self.assertRaisesRegex(ValueError, "Insufficient disk"):
            self.describe()
        with self.assertRaisesRegex(ValueError, "Insufficient disk"):
            self.prepare()
        self.assertFalse(self.target.exists())

    def test_limit_includes_extraction_even_when_archive_fits(self):
        self.job.update(disk_mib=1, evidence=False)
        self.write_plan(one=300_000)
        expected = self.describe()["storage"]["required_disk_bytes"]
        path = self.source / "portable.tar"
        with tarfile.open(path, "w") as archive:
            for idx in range(128):
                f = tarfile.TarInfo(f"packages/QCL/{idx}")
                f.size = 1
                archive.addfile(f, io.BytesIO(b"x"))
        self.assertLess(expected + path.stat().st_size, 2**20)
        self.assertGreater(expected + storage.extraction_bytes(path), 2**20)
        with self.assertRaisesRegex(ValueError, "Insufficient disk"):
            self.describe()
        with self.assertRaisesRegex(ValueError, "Insufficient disk"):
            self.prepare()
        self.assertFalse(self.target.exists())

    def test_changed_request_or_package(self):
        expected = self.describe()["storage"]
        (self.source / "task.jl").write_text("nothing")
        with self.assertRaisesRegex(ValueError, "Changed BDD package"):
            self.prepare(expected_storage=expected)
        self.assertFalse(self.target.exists())
        raw = self.check.read_text()
        for key in (
            "replay_bytes",
            "concurrent_runs",
            "pair_disk_bytes",
            "safety_margin_bytes",
        ):
            self.check.write_text(raw.replace(f"{key} = ", f"{key} = 1000000"))
            with self.assertRaisesRegex(ValueError, "pair_storage"):
                self.prepare()
        self.assertFalse(self.target.exists())

    def test_original_job_remains_readable(self):
        path = self.root / "job.toml"
        old = "cpus = 1\nmemory_bytes = 1048576\ndisk_bytes = 2097152\n[sha256]\n"
        path.write_text(old)
        (self.root / "input.sha256").write_text(f"{dispatch.digest(path)}  job.toml\n")
        before = dispatch.validate_inputs(self.root)
        storage.check_receipt(before, {})
        self.assertEqual(path.read_text(), old)
        self.assertNotIn("storage", before)

    @unittest.skipUnless(shutil.which("julia"), "requires Julia")
    def test_reject_before_unpack_and_before_task(self):
        self.archive()
        self.prepare()
        subprocess.run(
            [
                "julia",
                "--threads=1,0",
                "--startup-file=no",
                "--history-file=no",
                "--compiled-modules=existing",
                "--project=@stdlib",
                str(Path(__file__).with_name("test_storage.jl").resolve()),
            ],
            cwd=self.target,
            check=True,
            env=dict(os.environ, JULIA_PKG_OFFLINE="true", OPENBLAS_NUM_THREADS="1"),
        )

    def launch(self):
        machine = self.root / "machine"
        job = self.root / "ad"
        disk_kib = self.job["disk_mib"] * 1024
        machine.write_text(f"Cpus = 1\nMemory = 512\nDisk = {disk_kib}\n")
        job.write_text(
            f"RequestCpus = 1\nRequestMemory = 512\nRequestDisk = {disk_kib}\n"
        )
        env = dict(
            os.environ,
            _CONDOR_MACHINE_AD=str(machine),
            _CONDOR_JOB_AD=str(job),
            QCL_CPUS="1",
            QCL_BOUNDS="auto",
            QCL_OPT_LEVEL="2",
            QCL_JULIA=shutil.which("julia"),
            JULIA_PKG_OFFLINE="true",
            OPENBLAS_NUM_THREADS="1",
        )
        return subprocess.run(
            ["sh", "launch.sh"],
            cwd=self.target,
            env=env,
            check=False,
            capture_output=True,
            text=True,
        )

    @unittest.skipUnless(
        shutil.which("julia") and os.name == "posix", "requires Julia and sh"
    )
    def test_receipt_records_actual_working_directory(self):
        self.archive()
        cfg = self.prepare()
        trial = self.launch()
        self.assertEqual(trial.returncode, 0, trial.stderr)
        receipt = tomllib.loads((self.target / "result/receipt.toml").read_text())
        slot = receipt["slot"]
        self.assertEqual(slot["storage"], cfg["storage"])
        self.assertGreater(slot["free_disk_before_extract_bytes"], 0)
        self.assertGreater(slot["free_disk_bytes"], 0)
        storage.check_receipt(cfg, slot)
        for key in ("free_disk_before_extract_bytes", "free_disk_bytes"):
            with self.assertRaisesRegex(ValueError, "available disk"):
                storage.check_receipt(cfg, slot | {key: 1})
        # Verify the Julia receipt through the regular offline return path.
        (self.target / "jobid.txt").write_text("1.0\n")
        (self.target / "job.out").write_text(trial.stdout)
        (self.target / "history.json").write_text(
            '[{"ClusterId":1,"ProcId":0,"JobStatus":4,"ExitCode":0,"ExitBySignal":false}]'
        )
        with redirect_stdout(io.StringIO()) as out:
            dispatch.verify(self.target, offline=True)
        self.assertEqual(json.loads(out.getvalue())["slot"]["storage"], cfg["storage"])

    @unittest.skipUnless(
        shutil.which("julia") and os.name == "posix", "requires Julia and sh"
    )
    def test_known_slot_larger_than_filesystem(self):
        # A synthetic ClassAd claims more space than the volume could ever have.
        # The input tar remains tiny and no large outputs are allocated.
        one = shutil.disk_usage(self.root).total // 2 + 1
        self.job.update(disk_mib=2 * one // 2**20 + 2)
        self.write_plan(one)
        self.archive()
        self.prepare()
        trial = self.launch()
        self.assertNotEqual(trial.returncode, 0)
        self.assertIn("Insufficient free disk before extraction", trial.stderr)
        self.assertFalse((self.target / "portable").exists())
        self.assertFalse((self.target / "result/status.toml").exists())
