"""Размеры матриц и проверка четырёх возвращённых планов без расчёта Solver.

QCL_IV50_RETURNS=/path/to/return python3 lab/next/test_iv50_budget.py
"""

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

import iv50_budget as ib

RETURNS = os.environ.get("QCL_IV50_RETURNS")


class StageBudget(unittest.TestCase):
    def test_explicit_moment_order_and_actual_zero_input(self):
        cfg = {}
        plan = dict(configuration=cfg, input_sha256="b"*64, zero=dict(prepare_history=3),
                    passport=dict(lattice_K=50., voltage_per_period_V=0.))
        origin = dict(radial_order=0, input_sha256="b"*64, prepare_history=3,
                      lattice_K=50., voltage_per_period_V=0.)
        ib.check_origin({}, plan)
        ib.check_origin(origin, plan)
        for key, value in (("prepare_history", 0), ("input_sha256", "a"*64), ("lattice_K", 140.),
                           ("voltage_per_period_V", 0.01), ("radial_order", 2), ("radial_order", False)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                ib.check_origin(origin | {key:value}, plan)
        cfg["bdd_radial_order"] = 2
        ib.check_origin(dict(radial_order=2), plan)
        ib.check_origin(origin | {"radial_order":2}, plan)
        with self.assertRaises(ValueError):
            ib.check_origin(origin, plan)

    def test_fresh_gl2_packet_with_root_and_free(self):
        def step(prev, mode, **kwargs):
            options = dict(mode=mode, packed_area=True, area_order=4, area_rule="midpoint",
                           area_stencil=7, thermal_scattering="direct", **kwargs)
            return dict(previous=prev, options=options, memory_bytes=5, disk_bytes=3000,
                        storage=dict(single_matrix=64, area_positions=8))

        stages = dict(
            fine=step("", "neutral", area_refine=True, compare_refinement=True),
            reclosed=step("fine", "neutral", prepare_steps=6, prepare_history=3, prepare_metric="root"),
            free=step("reclosed", "free"),
        )
        plan = dict(configuration=dict(cells=[2, 1], bdd_radial_order=2),
                    environment=dict(required_memory_bytes=6, required_disk_bytes=2),
                    zero=dict(stages=stages, mass_storage=dict(memory_bytes=4, disk_bytes=3),
                              required_memory_bytes=9, required_disk_bytes=9005))
        sizes = ib.stage_budget(plan)
        payload = 8 * 64 + 8 * 3
        self.assertEqual(sizes["transport_arrays"], dict(reclosed=payload, free=payload))
        self.assertEqual(sizes["peak_workspace"], 6005)
        self.assertEqual(sizes["peak_without_receipts"], 3005 + payload)
        self.assertEqual(sizes["disk"], 9005)
        for key, change in (("prepare_metric", "guarded"), ("area_refine", True),
                            ("width_mix", .5), ("prepare_steps", 2), ("packed_area", False),
                            ("area_stencil", 5), ("thermal_scattering", "real")):
            with self.subTest(key=key):
                dst = dict(stages["reclosed"])
                dst["options"] = {**dst["options"], key: change}
                self.assertIsNone(ib._fresh_transport(plan, stages["fine"], dst))
        plan["configuration"]["bdd_radial_order"] = 4
        self.assertNotIn("transport_arrays", ib.stage_budget(plan))

    def test_free_mass_and_restart_parent(self):
        def step(previous, disk, free=True):
            return dict(
                options=dict(mode="free" if free else "neutral"),
                previous=previous, memory_bytes=5, disk_bytes=disk,
            )

        stages = dict(
            fine=step("", 7, False), reclosed=step("fine", 20, False),
            free=step("reclosed", 10), replay=step("reclosed", 10),
        )
        for j in range(2, 6):
            stages[f"free{j}"] = step("free" if j == 2 else f"free{j-1}", 10)
        plan = dict(
            environment=dict(required_memory_bytes=6, required_disk_bytes=2),
            zero=dict(
                stages=stages, mass_storage=dict(memory_bytes=4, disk_bytes=3),
                required_memory_bytes=9, required_disk_bytes=2 + 7 + 20 + 6 * 13,
            ),
        )
        result = ib.stage_budget(plan)
        disk = result["workspace_by_stage"]
        self.assertEqual(disk["free5"], 2 + 13 + 13)
        self.assertEqual(disk["replay"], disk["free"])
        self.assertEqual(result["peak_workspace"], 2 + 20 + 13)
        plan["zero"]["required_disk_bytes"] -= 4 * 3
        with self.assertRaisesRegex(ValueError, "сумма по этапам"):
            ib.stage_budget(plan)


class Columns(unittest.TestCase):
    def test_refine_uses_parent(self):
        for workers, memory in ((1, 62881344), (4, 144124992), (8, 252449856)):
            self.assertEqual(ib.column_work(1920 * 24, 72, 2, workers, True), memory)

    def test_free_uses_all_positions(self):
        for workers, memory in ((1, 94215744), (4, 241814592), (8, 438613056)):
            self.assertEqual(ib.column_work(1920 * 48, 72, 2, workers), memory)
        self.assertEqual(ib.column_work(16, 3, 7, 1), ib.column_work(16, 3, 6, 1))


class EnergyStrips(unittest.TestCase):
    def test_strip_arrays_keep_all_scalar_energies(self):
        # Q23 не меняет число координат токов и профилей.
        n, pad, z, r, k = 1920, 128, 72, 23, 23
        small, whole = (ib.strip_arrays(n, pad, t, z, r, k) for t in (57, n))
        self.assertEqual(small["moment_arrays_bytes"], whole["moment_arrays_bytes"])
        self.assertEqual(small["transfer"], whole["transfer"])
        for key, rows in (("direct", 313), ("transfer", 511)):
            window = small[key]
            self.assertEqual(window["green_bytes"], 4 * 16 * r**2 * rows * k)
            self.assertEqual(window["diagonal_anti_bytes"], 32 * (2 * z - 1) * rows * k)
            self.assertEqual(window["density_flow_bytes"], 16 * (2 * z + 1) * rows * k)
            self.assertEqual(
                window["window_bytes"], rows * k * (64 * r**2 + 96 * z - 16)
            )
        expected = 8 * k * (4 * z + 2 * r**2 + (3 * z + 3) * n)
        self.assertEqual(small["moments_bytes"], expected)
        self.assertEqual(ib.strip_arrays(9, 2, 1, z, r, k)["transfer"]["tile"], 8)

    def test_exact_input_coverage(self):
        for n, pad in ((131, 128), (1920, 128), (16, 1), (17, 4), (1, 1)):
            for tile in {1, min(n, 57), n, max(1, n // 2)}:
                report = ib.energy_strips(n, pad, tile, 72, 23)
                ranges = [range(i, min(i + tile, n) + 2 * pad) for i in range(0, n, tile)]
                kept, new = set(), []
                for rows in ranges:
                    new.extend(e for e in rows if e not in kept)
                    kept = set(rows)
                self.assertEqual(new, list(range(n + 2 * pad)))
                self.assertEqual(report["input_rows_with_reuse"], len(new))
                self.assertEqual(report["input_rows_without_reuse"], sum(map(len, ranges)))
                self.assertEqual(report["last_tile"], len(ranges[-1]) - 2 * pad)
                self.assertEqual(report["strip_field_bytes"], 16 * 72**2 * 23 * max(map(len, ranges)))
                self.assertEqual(report["full_field_bytes"], 16 * 72**2 * 23 * len(new))
        for tile in (0, 132, True, 1.5):
            with self.assertRaises(ValueError):
                ib.energy_strips(131, 128, tile, 72, 23)


class ReplayData(unittest.TestCase):
    def test_packed_get_and_repeated_full_sources(self):
        matrix = 16 * 3**2 * 11 * 2
        packed = (3 * 8 + 16) * 3**2 * 11 * 2
        width = 8 * 6 * 11 * 2 * 24
        for batch in (1, 7, 8, 10, 47, 48):
            with self.subTest(batch=batch):
                data = ib.replay_data(matrix, 24, 48, batch, width)
                sizes = [min(batch, 48 - j) for j in range(0, 48, batch)]
                self.assertEqual(data["last_batch"], sizes[-1])
                self.assertEqual(data["batches_per_stage"], len(sizes))
                self.assertEqual(data["dispersion_reads_total_bytes"], len(sizes) * 60 * matrix)
                self.assertEqual(data["free_injection_reads_bytes"], sum(sizes) * matrix)
                self.assertEqual(data["initial_pair_reads_bytes"], 24 * matrix)
                self.assertEqual(data["initial_gamma_write_bytes"], 12 * matrix)
                restart = 72 * (packed + matrix) + width
                references = (5 + 6) * 48 * matrix
                hashes = (12 + 24 + 48) * matrix
                self.assertEqual(data["check_reads_total_bytes"], restart + references + hashes)
                self.assertEqual(data["complex_batch_memory_bytes"], 4 * batch * matrix)
                disk = data["packed_file_scenario"]
                self.assertEqual(disk["batch_disk_bytes"], max(sizes) * packed)
                self.assertEqual(disk["writes_bytes"], 2 * sum(sizes) * packed)
                self.assertEqual(disk["fine_get_bytes"], sum(sizes) * packed)
                self.assertEqual(disk["free_get_bytes"], 2 * sum(sizes) * packed)
                self.assertEqual(disk["reads_bytes"], 3 * sum(sizes) * packed)
                self.assertEqual(disk["extra_hash_reads_bytes"], 0)
                position = data["fresh_position_scenario"]
                self.assertEqual(position["position_disk_bytes"], matrix)
                self.assertEqual(position["writes_bytes"], 2 * 48 * matrix)
                self.assertEqual(position["reads_bytes"], (3 + 4) * 48 * matrix)
                self.assertEqual(position["replaced_reference_reads_bytes"], references)
                self.assertEqual(position["check_reads_total_bytes"], restart + hashes + position["reads_bytes"])

    def test_one_position_in_measured_axes(self):
        for r, n, k, measured in [(23, 1920, 11, 178759680), (7, 1552, 4, 4867072)]:
            data = ib.replay_data(16 * r**2 * n * k, 24, 48, 10, 8 * r * (r + 1) // 2 * n * k * 24)
            self.assertEqual(data["fresh_position_scenario"]["position_disk_bytes"], measured)


@unittest.skipUnless(RETURNS, "Укажите QCL_IV50_RETURNS с возвращёнными suite1…suite4")
class ReturnedPlans(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        paths = patch.object(sys, "path", [str(ib.ROOT / "analysis/src"), *sys.path])
        paths.start()
        cls.addClassCleanup(paths.stop)
        cls.files = [
            Path(RETURNS) / f"suite{i}/result/plan/check.toml" for i in range(1, 5)
        ]
        cls.plans = [ib.checked_plan(path)[0] for path in cls.files]

    def test_runner_and_packed_arrays(self):
        # У возвратов qc5 и qc11/qc31 разные размеры буферов по потокам.
        # Оси и поля на диске от числа потоков не зависят.
        threads = {p["environment"]["julia_threads"] for p in self.plans}
        self.assertIn(threads, ({2}, {8}), "ожидались четыре плана одной серии на 2 или 8 потоков")
        ram = {
            2: (331437669120, 359409535776, 364328722464, 42738695760),
            8: (340006306176, 368024244768, 383686964064, 45566802832),
        }[next(iter(threads))]
        expected = (
            (2634445560568, 175814737920, 22282076160),
            (2978053968184, 198747095040, 25188433920),
            (2634445562872, 175814737920, 22282076160),
            (269051871560, 17940971520, 2340126720),
        )
        for p, memory, (disk, required_pair, width) in zip(
            self.plans, ram, expected, strict=True
        ):
            result = ib.budget(p)
            a, d = result["runner"], result["disk_bytes"]
            self.assertEqual((a["memory"], a["disk"]), (memory, disk))
            self.assertEqual(d["free_input"], required_pair)
            self.assertEqual(d["free_output"], required_pair)
            self.assertEqual(
                d["archive_two_pairs"] - d["archive_one_pair"], required_pair
            )
            self.assertEqual(d["prepared_gamma24"], width)
            self.assertEqual(d["direct_hermitian_gamma24"], required_pair // 4)
            self.assertGreaterEqual(d["archive_one_pair"], required_pair * 5 // 4)
            self.assertEqual(48 * d["six_fields_per_phase"], 7 * required_pair // 2)
            self.assertEqual(a["stages"]["free"], a["stages"]["replay"])
            self.assertEqual(
                a["stages"]["free"]["memory"],
                p["zero"]["stages"]["free"]["memory_bytes"]
                + p["zero"]["mass_storage"]["memory_bytes"],
            )

    def test_history_and_unmixed_return(self):
        a, b = (ib.budget(self.plans[i]) for i in (0, 2))
        w = a["disk_bytes"]["prepared_gamma24"]
        self.assertEqual(
            b["active_bytes"]["prepare"] - a["active_bytes"]["prepare"], 4 * w
        )
        self.assertEqual(b["disk_bytes"]["history_spill"], 3 * w)
        self.assertEqual(
            b["active_bytes"]["prepare_history_on_disk"],
            a["active_bytes"]["prepare"] + w,
        )
        self.assertEqual(
            a["active_bytes"]["free_transfer"], b["active_bytes"]["free_transfer"]
        )
        self.assertGreater(
            a["active_bytes"]["free_transfer"], a["active_bytes"]["free_direct"]
        )

    def test_batch_does_not_change_physics_or_runner(self):
        a, b = (ib.budget(self.plans[0], batch=j) for j in (1, 5))
        self.assertEqual(a["runner"], b["runner"])
        self.assertEqual(a["active_bytes"], b["active_bytes"])
        self.assertEqual(a["disk_bytes"]["free_input"], b["disk_bytes"]["free_input"])
        self.assertEqual(
            a["disk_bytes"]["batch_scratch"] * 5, b["disk_bytes"]["batch_scratch"]
        )
        self.assertEqual(b["split_storage"]["batches"], 10)
        for kwargs in ({"batch": 49}, {"block": 0}, {"workers": 9}, {"workers": True}):
            with self.assertRaises(ValueError):
                ib.budget(self.plans[0], **kwargs)

    def test_replay_charges_existing_generation_and_all_real_positions(self):
        for plan in self.plans:
            a = ib.budget(plan, batch=1)
            b = ib.budget(plan, batch=7)
            r, s = a["batch_replay"], b["batch_replay"]
            k = a["axes"]["rings"]
            single = a["disk_bytes"]["free_input"] // 48
            self.assertTrue(r["requires_reference"])
            self.assertEqual(r["memory_bytes"], sum(r["parts_bytes"].values()))
            self.assertEqual(r["additional_disk_bytes"], single * 12 + 2**20)
            self.assertEqual(r["additional_disk_bytes"], s["additional_disk_bytes"])
            self.assertEqual((r["ring_passes_per_stage"], s["ring_passes_per_stage"]), (48 * k, 7 * k))
            self.assertEqual(s["memory_bytes"] - r["memory_bytes"], 24 * (single + single // k))

    def test_cli_documents_limit(self):
        output = io.StringIO()
        args = ["iv50_budget.py", str(self.files[0]), "--batch", "3"]
        with patch.object(sys, "argv", args), contextlib.redirect_stdout(output):
            ib.main()
        data = json.loads(output.getvalue())
        self.assertFalse(data["admission"])
        self.assertFalse(data["rss_measured"])
        self.assertFalse(data["io_measured"])
        case = data["cases"][0]
        self.assertEqual(
            case["batch_replay"]["data"]["dispersion_reads_bytes"]["fine_gamma24"],
            16 * case["disk_bytes"]["direct_hermitian_gamma24"],
        )
        self.assertEqual(case["strip_arrays"]["moments_bytes"], 79329024)
        strips = case["energy_strips"]
        self.assertEqual((strips["strips"], strips["last_tile"]), (34, 39))
        self.assertEqual(strips["input_rows_without_reuse"], 10624)
        self.assertEqual(strips["input_rows_with_reuse"], 2176)
        self.assertEqual(strips["full_field_bytes"], case["components_bytes"]["padded"])
        self.assertEqual(ib.budget(self.plans[0], tile=1920)["runner"], case["runner"])
        self.assertEqual(case["split_storage"]["batches"], 16)
        self.assertEqual(
            case["analysis_arrays_bytes"]["ring_comparison"],
            6 * 16 * 72 * 72 * 1920 * 48,
        )
        self.assertGreater(case["analysis_arrays_bytes"]["direct_phase"], 31 * 2**30)

    def test_archive_binding(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "plan"
            shutil.copytree(self.files[0].parent, root)
            path = root / "check.toml"
            origin = root / "origin.toml"
            self.assertEqual(tomllib.loads(origin.read_text())["measure"], "M")
            origin.write_text(
                origin.read_text().replace('measure = "M"', 'measure = "F"')
            )
            with self.assertRaisesRegex(ValueError, "роль плана"):
                ib.estimate(path)
            path.write_bytes(path.read_bytes() + b"\n")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                ib.estimate(path)


if __name__ == "__main__":
    unittest.main()
