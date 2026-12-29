"""Локальные малые проверки масок и повреждений до получения данных Solver."""
import copy
import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import tomllib
import unittest
from unittest.mock import patch

import numpy as np


spec = importlib.util.spec_from_file_location("angular_check", Path(__file__).with_name("check.py"))
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)


def fixture(angle):
    p = check.passport(4, angle, 16)
    pairs, _ = check._pairs(p)
    # Искусственные положительные диагонали. Активны только разрешённые пары.
    active = np.array([pair["sampled"] for pair in pairs])[:, None] < np.arange(1, 17)*check.STEP
    raw = active[:, :, None]*np.arange(1., 12.)
    mean = np.einsum("p,pmz->mz", [pair["weight"] for pair in pairs], raw)
    opened = np.where(active.any(axis=0), (~active).sum(axis=0), 0)
    x = np.arange(16)*check.STEP/check.KT
    em = np.r_[.5, .25*x[1:]*np.exp(.5*x[1:])/np.sinh(.5*x[1:])]
    return raw, dict(raw=raw.ravel().tolist(), mean=mean.ravel().tolist(),
                     opened=opened.tolist(), emission=em.tolist(),
                     absorption=(em*np.exp(-x)).tolist(), nangle=angle, order=16)


class AngularChecks(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("QCL_TEST_JULIA") == "1", "requires Julia and Runner")
    def test_solver(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fixture.toml"
            subprocess.run(["julia", "--project=runner", "--startup-file=no", "--threads=1",
                            "--history-file=no", "--compiled-modules=existing", "--compile=min",
                            check.HERE / "fixture.jl", path], cwd=check.ROOT, check=True, timeout=90)
            data = tomllib.loads(path.read_text())
        p = check.passport(4, 16, 16)
        p.update(k_nm_inv=np.array([.02, .3]), radial_weights=np.array([1., 2.]))
        with patch.object(check, "FACES", np.array([0., 1.])):
            raw = check.replay(p)[:, :, 0]
        check._same(data["raw"], raw.ravel(), "raw", rtol=1.e-9)
        check._same(data["mean"], (np.array([1., 4., 4.])/9) @ raw, "mean", rtol=1.e-9)
        self.assertEqual(data["opened"], np.where(raw.any(axis=0), (raw == 0).sum(axis=0), 0).tolist())

    def test_header(self):
        app = "a"*40
        core, = tomllib.loads((check.ROOT / "runner/Manifest.toml").read_text())["deps"]["QCLNEGF"]
        spectrum = check.ROOT / "lab/next/iv29/spectrum"
        hashes = tomllib.loads((spectrum / "reference.toml").read_text())["input_sha256"]
        row = dict(schema="ms30-la-prefix/v1", diagnostic_only=True, lags=list(range(16)),
                   cutoff_meV=19., phase_limit=8., vertex="cell", application=app,
                   script_sha256=check.digest(check.HERE / "probe.jl"),
                   edges_sha256=check.digest(spectrum / "edges.jl"), input_sha256=hashes,
                   versions=dict(core_revision=core["repo-rev"], core_git_tree_sha1=core["git-tree-sha1"],
                                 tree_verified=True, runner={"commit": app}))
        check.verify_header(row, app)
        row["versions"]["core_git_tree_sha1"] = "0"*40
        with self.assertRaisesRegex(ValueError, "versions"):
            check.verify_header(row, app)

    def test_support(self):
        for angle, lag in ((16, 4), (32, 2), (64, 1), (128, 0)):
            raw, row = fixture(angle)
            with patch.object(check, "replay", return_value=raw):
                result = check.check_case(row, 4, angle, 16)
            self.assertEqual(result["first_active_lag"], lag)
            if angle == 16:
                self.assertEqual(result["active_pairs"][4:14], [[[1, 1]]]*10)
                self.assertEqual(result["opened"][4:14], [9]*10)
                self.assertAlmostEqual(result["opened_pair_weight"][4], 1.-1./1296)
                self.assertEqual(result["missed_by_angle"][4], 3)
                self.assertEqual(result["forbidden"][4], 6)

    def test_bad_evidence(self):
        raw, row = fixture(16)
        for key in ("raw", "mean", "opened", "absorption"):
            bad = copy.deepcopy(row)
            bad[key][0] += 1
            with self.subTest(case=key), patch.object(check, "replay", return_value=raw):
                with self.assertRaises(ValueError):
                    check.check_case(bad, 4, 16, 16)
        with patch.object(check, "replay", return_value=raw*1.01):
            with self.assertRaisesRegex(ValueError, "independent"):
                check.check_case(row, 4, 16, 16)

    def test_analysis_one_empty_pair(self):
        # Один искусственный узел k = 1 нм⁻¹ и одна ячейка. Первая
        # передача выше всей тестируемой полосы. Проверяем вызов Analysis.
        p = check.passport(4, 16, 16)
        p["k_nm_inv"] = np.array([1.])
        p["radial_weights"] = np.ones(1)
        with patch.object(check, "FACES", np.array([0., 1.])):
            self.assertTrue(np.array_equal(check.replay(p), np.zeros((1, 16, 1))))

    def test_grid(self):
        k, wk = check.measure(16)
        grid = dict(rings=16, lattice_K=140., lo_meV=36.7, E0_eV=.1, L0_m=1.e-8,
                    sound_velocity=5240., mass_density=5300., acoustic_deformation_potential=8.,
                    S3_step=check.STEP, M6_step=check.STEP, k_nm_inv=k, radial_weights=wk,
                    faces_nm=check.FACES.copy(), interfaces_nm=check.FACES[[0, 1, 3, 4, 5, 6, 8, 9]])
        check.verify_grid(grid, 16)
        for key in ("k_nm_inv", "radial_weights", "faces_nm", "interfaces_nm"):
            bad = copy.deepcopy(grid)
            bad[key][1] *= 1.01
            with self.subTest(case=key), self.assertRaises(ValueError):
                check.verify_grid(bad, 16)


if __name__ == "__main__":
    unittest.main()
