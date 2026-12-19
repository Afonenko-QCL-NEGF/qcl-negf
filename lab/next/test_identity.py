import csv
import hashlib
import io
import json
import tarfile
import tempfile
import unittest
from pathlib import Path

import batch
import dispatch
import identity


def sha(data):
    return hashlib.sha256(data).hexdigest()


class Historical(unittest.TestCase):
    def setUp(self):
        tree = tempfile.TemporaryDirectory()
        self.addCleanup(tree.cleanup)
        home = Path(tree.name)
        self.root = home / "weekend"
        design = self.root / "design"
        design.mkdir(parents=True)
        study, device = sha(b"study"), sha(b"device")
        rev, core = "1" * 40, "2" * 40
        card = b"""study="study.yaml"
donor_center_nm=2.2
roughness="exponential"
acoustic_model="inelastic"
la_cutoff_meV=19.0
field_stride=1
lo_steps=10
rings=2
cells=[1]
"""
        files = {
            "runner/src/QCLNEGFRunner.jl": b"error()",
            "runner/Project.toml": f'[sources.QCLNEGF]\nrev="{rev}"'.encode(),
            "runner/Manifest.toml": f'[[deps.QCLNEGF]]\nrepo-rev="{rev}"\ngit-tree-sha1="{core}"'.encode(),
            "examples/v843-spectrum/card.toml": card,
            "examples/v843-spectrum/study.yaml": b"study",
            "examples/v843-spectrum/device.yaml": b"device",
        }
        source = sha(
            "".join(
                f"{k}\0{sha(files['runner/' + k])}\n"
                for k in ("Project.toml", "src/QCLNEGFRunner.jl")
            ).encode()
        )
        base = home / "independent/basis/assess/v14"
        base.mkdir(parents=True)
        dry = base / "dry-data.toml"
        dry.write_text(f"""[rows.ref]
sha256="{sha(card)}"
k=[0.0,1.0]
wk=[0.25,0.75]
lo_meV=20.0
voltage_mV=2.0
faces=[0,1]
interfaces=[0]
faces_error_nm=0
faces_tolerance_nm=0
""")
        (base / "manifest.json").write_text(
            json.dumps(
                {
                    "schema": "v843-bdd-cards/v14",
                    "ready": True,
                    "revision": rev,
                    "tree": core,
                    "dry_sha256": dispatch.digest(dry),
                    "task_sha256": sha(b"task"),
                    "yaml_sha256": {"study.yaml": study, "device.yaml": device},
                }
            )
        )
        rows = []
        for i, group in enumerate(("anchor", "w1"), 1):
            name = f"case{i}"
            directory = (
                home / "cluster/universal/results"
                if i == 1
                else self.root / "pack" / group
            ) / name
            directory.mkdir(parents=True)
            with tarfile.open(directory / "application.tar", "w") as archive:
                for key, data in files.items():
                    info = tarfile.TarInfo(key)
                    info.size = len(data)
                    info.mtime = i
                    archive.addfile(info, io.BytesIO(data))
            (directory / "task.jl").write_text("task")
            (directory / "portable.tar").write_bytes(b"portable")
            (directory / "field.toml").write_text(
                f'revision="{rev}"\ncard="card.toml"\ncard_sha256="{sha(card)}"\nstride=1'
            )
            for file in ("Project.toml", "Manifest.toml"):
                (directory / file).write_bytes(files["runner/" + file])
            hashes = {p.name: dispatch.digest(p) for p in directory.iterdir()}
            key = batch.package_key(hashes)
            job = directory / "job.toml"
            job.write_text(
                "cpus=1\nmemory_bytes=1048576\ndisk_bytes=1048576\n[sha256]\n"
                + "".join(f'"{k}"="{v}"\n' for k, v in hashes.items())
            )
            (directory / "job.submit").write_text(
                f'+QCLAttempt = "{name}"\n+QCLPhysicsKey = "{key}"\nrequirements = (TARGET.Machine == "host")'
            )
            inputs = directory / "input.sha256"
            inputs.write_text(
                "".join(
                    f"{dispatch.digest(p)}  {p.name}\n" for p in directory.iterdir()
                )
            )
            rows.append(
                {
                    "name": name,
                    "group": group,
                    "cluster": i,
                    "id": name,
                    "reference": "ref",
                    "cpus": 1,
                    "memory_mib": 1,
                    "disk_mib": 1,
                    "nominal_min": 10,
                    "worker": "host",
                    "rev": rev,
                    "card_sha": sha(card),
                    "key": key,
                    "input_sha": dispatch.digest(inputs),
                    "job_sha": dispatch.digest(job),
                    "stride": 1,
                }
            )
            if group == "anchor":
                result = directory / "result"
                result.mkdir()
                check = result / "check.toml"
                check.write_text(f"""input_sha256="{sha(card)}"
process="checked"
measure="radial"
[source_identity.runner]
source_tree_sha256="{source}"
[configuration]
{card.decode()}
field_audit_period=1
[passport]
required_faces_nm=[0,1]
interfaces_nm=[0]
tolerance_nm=0
study_sha256="{study}"
author_inputs=[{{name="device.yaml", sha256="{device}"}}]
lo_meV=20.0
resolved_physics={{device="example"}}
k_nm_inv=[0.0,1.0]
radial_weights=[0.25,0.75]
""")
                (result / "receipt.toml").write_text(
                    f'job_sha256="{dispatch.digest(job)}"\n[outputs]\n"check.toml"="{dispatch.digest(check)}"'
                )
        with (design / "jobs.csv").open("w") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)

    def test_compare_new_series_without_claiming_a_runner_commit(self):
        output = identity.index(self.root)
        self.assertEqual(output["confidence"], {"passport": 1, "reconstructed": 1})
        self.assertEqual(output["duplicates"]["exact"], [["case1", "case2"]])
        self.assertFalse(output["duplicates"]["bundle"])
        historical = output["jobs"][0]
        self.assertIsNone(historical["implementation"]["runner"])
        new = {
            "name": "new",
            "physics": historical["physics"],
            "method": historical["method"],
            "implementation": dict(historical["implementation"], runner="a" * 40),
        }
        identity.compare(output, [new])
        self.assertEqual(output["conflicts"][0]["reason"], "same_source")
        new["implementation"]["core_tree"] = "b" * 40
        identity.compare(output, [new])
        self.assertFalse(output["conflicts"])
        self.assertEqual(len(output["matches"]["new"]["method"]), 2)
        new["method"] = dict(new["method"], steps={"field_stride": 2})
        identity.compare(output, [new])
        self.assertFalse(output["matches"]["new"]["method"])
        new["physics_key"] = "bad"
        with self.assertRaisesRegex(ValueError, "mismatch"):
            identity.compare(output, [new])

    def test_damaged_packet_or_missing_reference(self):
        (self.root / "pack/w1/case2/application.tar").write_bytes(b"changed")
        output = identity.index(self.root)
        self.assertEqual(output["unknown"]["physics_key"], 1)
        self.assertFalse(output["duplicates"]["physics"])
        self.assertIn("unsealed", output["jobs"][1]["reason"])
        (
            self.root.parent / "cluster/universal/results/case1/result/check.toml"
        ).write_text("")
        output = identity.index(self.root)
        self.assertEqual(output["confidence"], {"unknown": 2})
        self.assertIsNone(output["jobs"][0]["implementation_key"])

    def test_validate_saved_descriptors_before_batch_comparison(self):
        output = identity.index(self.root)
        path = self.root / "archive.json"
        path.write_text(json.dumps(output))
        self.assertEqual(len(batch.read_rows(path)), 2)
        output["jobs"][0]["method"]["steps"]["rings"] += 1
        path.write_text(json.dumps(output))
        with self.assertRaisesRegex(ValueError, "Changed V843 identity"):
            batch.read_rows(path)

    def test_check_boundaries_at_the_actual_cell_indices(self):
        pp = {
            "required_faces_nm": [0, 1, 2],
            "interfaces_nm": [0, 1],
            "tolerance_nm": 1e-12,
        }
        point = {
            "faces": [0, 0.5, 1, 2],
            "interfaces": [0, 1],
            "faces_error_nm": 0,
            "faces_tolerance_nm": 1e-12,
        }
        identity._geometry(point, pp, [2, 1])
        with self.assertRaisesRegex(ValueError, "geometry_mismatch"):
            identity._geometry(point, pp, [1, 2])
        with self.assertRaisesRegex(ValueError, "geometry_mismatch"):
            identity._geometry(dict(point, interfaces=[0, 1.1]), pp, [2, 1])
