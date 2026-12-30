"""Малые искусственные сводки в формате полей Runner и Analysis, без расчёта."""

import json
import math
import subprocess
import sys
import tempfile
import tomllib
import unittest
from copy import deepcopy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import grid_check as g


def toml(v):
    if isinstance(v, dict):
        return "{" + ",".join(f"{key}={toml(item)}" for key, item in v.items()) + "}"
    if isinstance(v, list):
        return "[" + ",".join(map(toml, v)) + "]"
    return json.dumps(v)


def fixture(plan, label, cells=None):
    values = {k: v[int(k in g.cases(plan["axes"])[label])] for k, v in plan["axes"].items()}
    nz, nk = values["coordinates"], values["rings"]
    cells = cells or [nz//8]*8
    faces = [0.]
    edges = g.EDGES if plan["device"] == "dupont-v843" else [*g.EDGES[:-1], 37.]
    for n, a, b in zip(cells, edges, edges[1:]):
        faces.extend(a+(b-a)*i/n for i in range(1, n+1))
    cap = values["kmax_nm_inv"]
    half = nk//2
    wk = [(.3**2)/(4*math.pi*half)]*half + [(cap**2-.3**2)/(4*math.pi*half)]*half
    steps = values["lo_steps"]
    ne = 1 + steps*(values["energy_lo_max"]-values["energy_lo_min"])
    sub, count = values["subcentres"], values["fixed_phase_nodes"]
    t = dict(schema="qcl-modular-phases/v1", process="completed", diagnostic_only=True,
             physical_validation="pending", versions=dict(tree_verified=True, runner=dict(commit="a"*40), core_revision="b"*40,
                                                           core_git_tree_sha1="c"*40),
             voltage=.367, shift=steps*sub, source_identity={"runner": "test"}, checks=[dict(failures=[], metrics=dict(current_mean=100.))],
             units=dict(energy="E0", voltage="E0/e", current="A/cm^2", power="W/cm^2", profile="N0"),
             measure="spin dE/(2pi) k dk/(2pi)", energy_origin="Eref",
             model=dict(id=plan["model"], representation=plan["representation"], impurity_pair_order=values["impurity_order"]),
             request=dict(model=plan["model"], shift=steps, offgrid=sub, impurity_pair_order=values["impurity_order"]),
             operator=dict(rule=dict(weights=[1./count]*count, nodes=[(i+.5)/count-.5 for i in range(count)])),
             execution_route=dict(start="seed", origin_seed_factor=1., discretization_version=1),
             configuration=dict(eta_meV=0., la_cutoff_meV=19., angles=values["angles"], rings=nk, lo_steps=steps,
                                energy_lo_min=values["energy_lo_min"], energy_lo_max=values["energy_lo_max"],
                                bdd_periods=values["bdd_periods"], kmax_nm_inv=values["kmax_nm_inv"],
                                cells=cells, la_nangle=values["la_angles"], la_order=values["la_order"]),
             axes=dict(nz=nz, nk=nk, ne=ne*sub, faces_nm=faces),
             passport=dict(L0_m=1.e-9, radial_weights=wk, k_nm_inv=[cap*(j+.5)/nk for j in range(nk)],
                           cells=cells, faces_nm=faces, required_faces_nm=edges, interfaces_nm=edges[:-1],
                           lo_steps=steps, energy_meV=list(range(ne)), study_sha256="a"*64, device_sha256="d"*64,
                           device=plan["device"], resolved_physics={"light": False}, error_nm=1e-15,
                           tolerance_nm=1e-13, E0_eV=.1, lattice_K=140., lo_K=140., sheet_cm2=3.25e10,
                           spin=2, donor_center_nm=2.2, lo_meV=36.7),
             discretization=dict(schema="qcl-modular-discretization/v1", model=plan["model"],
                                 representation=plan["representation"], energy_rule=plan["quadrature"],
                                 covariance="D", groups=dict(LO=[1]*half+[2]*half), radial_method="gauss_k_squared", wannier_modes=0,
                                 cells=cells, free_steps=1, energy_centres=ne*sub, coordinates=nz,
                                 kmax_nm_inv=values["kmax_nm_inv"], rings=nk, bdd_periods=values["bdd_periods"],
                                 subcentres=sub, fixed_phase_nodes=count, lo_steps=steps,
                                 acoustic=dict(cutoff_meV=19., angles=values["la_angles"], order=values["la_order"]),
                                 impurity=dict(order=values["impurity_order"])), **plan["inputs"][label])
    cuts = [sum(cells[:i]) for i in range(9)]
    t["operator"]["rule"]["bounds"] = [i/count-.5 for i in range(count+1)]
    t["execution_route"]["shift"] = t["shift"]
    t["plan"] = {"shift": t["shift"]}
    edges = [faces[i] for i in cuts]
    t["discretization"]["layers"] = dict(face_indices_zero_based=cuts, faces_nm=edges,
        widths_nm=[b-a for a, b in zip(edges, edges[1:])], tolerance_nm=t["passport"]["tolerance_nm"])
    a = dict(variant=plan["model"], diagnostic_only=True, physical_validation="pending",
             steps=[dict(failures=[], direct_checks=dict(failed=[], disagreements={}, unchecked=["dyson"]), current=100.,
                         number=1., spread=.001, rP=1.e-14, wn=0., wp=0., Bphi=0.)])
    return t, a


class GridCheckTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.file = self.root / "check.json"
        # Компактный сквозной тест v1 на другом приборе. У V843 есть собственная проверка ниже.
        self.plan = g.example()
        self.plan["device"] = "test"
        del self.plan["temperature_K"], self.plan["gamma_degree"]
        self.plan["conditions_sha256"] = g.digest(b"example")
        for pair in self.plan["inputs"].values():
            del pair["card"]
        self.plan["controls"] = sorted(g.required(self.plan)[1])
        self.plan["axes"].update(coordinates=[16, 24], lo_steps=[64, 256], energy_lo_max=[2, 3], energy_lo_min=[-1, -2])
        self.doc = dict(schema=g.CHECK, plan=self.save("plan", self.plan),
                        conditions=self.save("conditions", b"example"), runs={})
        self.review = dict(schema="qcl-grid-review/v1", plan_sha256=self.doc["plan"]["sha256"],
                           app="a"*40, reviewer="Test", analyses={}, residual=dict.fromkeys(g.UNITS, 0.),
                           controls={key: dict(status="verified", evidence=self.save(key+".txt", key.encode()))
                                     for key in self.plan["controls"]})
        for name in self.plan["inputs"]:
            self.run_data(name, *fixture(self.plan, name))
        self.commit_review()

    def save(self, name, obj):
        data = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
        (self.root / name).write_bytes(data)
        return dict(path=name, sha256=g.digest(data))

    def run_data(self, label, t, a):
        body = "\n".join(f"{key}={toml(item)}" for key, item in t.items()).encode()
        s = self.save(label+".toml", body)
        report = self.save(label+".json", dict(a, summary_sha256=s["sha256"]))
        self.doc["runs"][label] = dict(summary=s, analysis=report)
        self.review["analyses"][label] = report["sha256"]

    def commit_review(self):
        self.doc["review"] = self.save("review", self.review)
        self.save(self.file.name, self.doc)

    def test_cli(self):
        def run(*args):
            return subprocess.run([sys.executable, "-B", g.__file__, *args], capture_output=True, text=True)
        self.assertEqual(json.loads(run(self.root/"plan").stdout)["status"], "plan_checked")
        r = run(self.file, "--plan-sha256", self.doc["plan"]["sha256"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        result = json.loads(r.stdout)
        self.assertEqual(result["status"], "grid_evidence_checked")
        self.assertNotEqual(run(self.file).returncode, 0)
        self.assertEqual(json.loads(run(self.file).stdout)["status"], "unanchored_comparison")
        self.assertEqual(result["physical_validation"], "pending")
        diagnostic = run(self.file, "--diagnostic", "--plan-sha256", self.doc["plan"]["sha256"])
        self.assertEqual(json.loads(diagnostic.stdout)["status"], "diagnostic_comparison")
        self.assertIn("joint", result["comparisons"])
        self.assertNotEqual(run(self.file, "--plan-sha256", "0"*64).returncode, 0)
        self.assertEqual(json.loads(run("--example").stdout), g.example())

    def test_mandatory(self):
        for key in self.plan["axes"]:
            p = deepcopy(self.plan)
            del p["axes"][key], p["inputs"][key]
            p["excluded"][key] = "Нам не хватило времени"
            with self.assertRaises(ValueError):
                g.validate(p)
        for edit in (lambda p: p["axes"].update(la_order=[16, 16]),
                     lambda p: p["axes"].update(energy_lo_min=[-8, -4]),
                     lambda p: p["excluded"].update(tails=""),
                     lambda p: p["versions"].update(app="abc"),
                     lambda p: p["controls"].remove("radial_groups"),
                     lambda p: p["inputs"].pop("joint"),
                     lambda p: p["inputs"].pop("e_k"),
                     lambda p: p["inputs"].pop("k_la"),
                     lambda p: p["criteria"]["number"].update(atol=True),
                     lambda p: p["criteria"]["current"].update(unit="A"),
                     lambda p: p["criteria"].pop("wp")):
            p = deepcopy(self.plan)
            edit(p)
            with self.assertRaises(ValueError):
                g.validate(p)

    def test_malformed(self):
        for raw in (b'{"x":0,"x":1}', b'[1e700]', b'{"a":NaN}', b'-Infinity'):
            with self.assertRaises(ValueError):
                g.load(raw)

    def test_resealed_changes(self):
        for edit in (lambda t, a: t["passport"]["interfaces_nm"].pop(),
                     lambda t, a: t["discretization"]["layers"]["widths_nm"].__setitem__(6, .99),
                     lambda t, a: t["passport"]["faces_nm"].__setitem__(2, 4.41),
                     lambda t, a: t["versions"].update(tree_verified=1),
                     lambda t, a: t["versions"].update(core_revision="d"*40),
                     lambda t, a: t["passport"].update(lattice_K=50),
                     lambda t, a: t.update(voltage=.02),
                     lambda t, a: t["operator"]["rule"].update(gamma_degree=7),
                     lambda t, a: t["operator"]["rule"]["weights"].pop(),
                     lambda t, a: t["passport"]["energy_meV"].pop(),
                     lambda t, a: t["execution_route"].update(phase_la="overlap"),
                     lambda t, a: t["execution_route"].update(shift=0),
                     lambda t, a: t["operator"]["rule"]["nodes"].__setitem__(0, -.5+1.1/len(t["operator"]["rule"]["nodes"])),
                     lambda t, a: t["request"].update(phase_rule=dict(nodes=[0.], weights=[1.])),
                     lambda t, a: t["versions"]["runner"].update(commit="c"*40),
                     lambda t, a: t.update(input_sha256="f"*64),
                     lambda t, a: t["checks"][0].update(failures=["failed"]),
                     lambda t, a: t["request"].update(impurity_pair_order=96),
                     lambda t, a: t["units"].update(current="A/m^2"),
                     lambda t, a: t["checks"][0]["metrics"].update(current_mean=3e9),
                     lambda t, a: t["discretization"].update(lo_steps=4),
                     lambda t, a: a["steps"][0]["direct_checks"].update(failed=["I"]),
                     lambda t, a: a["steps"][0].update(current=110.01),
                     lambda t, a: a["steps"][0].update(number=False),
                     lambda t, a: a["steps"][0].pop("wn")):
            t, a = fixture(self.plan, "joint")
            edit(t, a)
            self.run_data("joint", t, a)
            self.commit_review()
            with self.assertRaises(ValueError):
                g.check(self.file)

    def test_other_mesh_and_budget(self):
        t, a = fixture(self.plan, "la_order")
        t["operator"]["rule"]["nodes"][0] += .01
        self.run_data("la_order", t, a)
        self.commit_review()
        with self.assertRaisesRegex(ValueError, "fixed_phase_nodes"):
            g.check(self.file)
        self.run_data("la_order", *fixture(self.plan, "la_order"))
        self.review["residual"]["current"] = 11.
        self.commit_review()
        with self.assertRaisesRegex(ValueError, "погрешности"):
            g.check(self.file)

    def test_tolerance(self):
        for delta, accepted in ((10., True), (10.01, False)):
            t, a = fixture(self.plan, "rings")
            t["checks"][0]["metrics"]["current_mean"] = a["steps"][0]["current"] = 100. + delta
            self.run_data("rings", t, a)
            self.commit_review()
            if accepted:
                self.assertEqual(g.check(self.file, self.doc["plan"]["sha256"])["status"], "grid_evidence_checked")
            else:
                with self.assertRaisesRegex(ValueError, "отклонение"):
                    g.check(self.file)

    def test_receipts(self):
        for target in ("conditions", "plan", "review", "spectrum.txt", "joint.json", "joint.toml"):
            path = self.root / target
            old = path.read_bytes()
            path.write_bytes(old+b" ")
            with self.assertRaises(ValueError):
                g.check(self.file)
            path.write_bytes(old)
        self.review["controls"]["spectrum"]["status"] = "pending"
        self.commit_review()
        with self.assertRaises(ValueError):
            g.check(self.file)

    def test_ordinary_analysis(self):
        t, _ = fixture(self.plan, "base")
        a = dict(kind="modular_point", process="completed", diagnostic_only=True,
                 physical_validation="pending", author_chain={"status": "checked"}, diagnostic_failures=[],
                 history=dict(status="checked", matrix_steps_checked=1), mean_current_A_cm2=3.,
                 metrics=dict(I=1., spread=.001, wn=0., wp=0., rP=0., field_plus_fresh=1e-9))
        a.update({key: t[key] for key in ("input_sha256", "base_sha256", "versions", "model")})
        self.assertEqual(g.observe(t, a, False)["current"], 3.)
        a["diagnostic_failures"] = ["continuity_L1"]
        with self.assertRaises(ValueError):
            g.observe(t, a, False)


class V843Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "example"
        self.plan = g.example(directory=self.root)
        self.path = self.root / "plan.json"

    def test_examples(self):
        for model, n, phases in (("S3", 192, 12), ("S4", 192, 12), ("S5", 192, 12),
                                 ("M6", 256, 9), ("M7", 256, 9), ("M8", 256, 9),
                                 ("S3IIArea", 192, 12), ("M6IIArea", 256, 9)):
            path = self.root / model
            result = subprocess.run([sys.executable, "-B", g.__file__, "--example", path, "--model", model],
                                    text=True, capture_output=True, check=True)
            plan = json.loads((path / "plan.json").read_text())
            receipt = json.loads(result.stdout)
            self.assertEqual(receipt["status"], "plan_checked")
            self.assertTrue(receipt["template"])
            self.assertEqual(receipt["physical_validation"], "pending")
            self.assertEqual(g.check(path / "plan.json", receipt["plan_sha256"])["cases"], 17 if "II" in model else 16)
            self.assertEqual(plan["model"], model)
            self.assertIn("channels", plan["controls"])
            base, joint = (g.setting(plan, k) for k in ("base", "joint"))
            self.assertEqual((base["lo_steps"], base["subcentres"], base["fixed_phase_nodes"]), (n, 3, phases))
            self.assertEqual((plan["gamma_degree"], base["energy_lo_min"], base["energy_lo_max"]), (7, -8, 36))
            self.assertEqual((joint["energy_lo_min"], joint["energy_lo_max"]), (-12, 44))
            self.assertGreater(joint["fixed_phase_nodes"], phases)
            self.assertGreater(joint["lo_steps"], n)
            card = tomllib.loads((path/plan["inputs"]["base"]["card"]).read_text())
            self.assertEqual(card["model"], model)
            self.assertEqual(card["phase_rule"]["phase_la"], "overlap")
            with self.assertRaises(FileExistsError):
                g.example(model, path)

    def test_iv_channels(self):
        for model in ("S3", "S4", "S5", "M6", "M7", "M8"):
            alloy, ifr = model not in ("S3", "M6"), model in ("S5", "M8")
            channels = dict(LO=0., acoustic=0., impurity=0.)
            if alloy:
                channels["alloy"] = 0.
            if ifr:
                channels["IFR"] = 0.
            row = dict(powers=channels.copy(), energy=dict(powers=channels.copy()))
            t = dict(model=dict(id=model, lo="bulk_single_mode", la="inelastic_paired", impurity=True,
                                alloy=alloy, ifr=ifr),
                     discretization=dict(groups=dict.fromkeys(channels, [1]), acoustic=dict(model="inelastic_paired"),
                                         roughness="exponential" if ifr else "off"),
                     checks=[deepcopy(row) for _ in range(8)])
            report = dict(steps=[dict(channels=dict.fromkeys(channels, [0., 0.])) for _ in range(8)])
            g.iv_channels(model, t, report)
            for table in (t["discretization"]["groups"], t["checks"][3]["powers"],
                          t["checks"][3]["energy"]["powers"], report["steps"][3]["channels"]):
                original = table.copy()
                if ifr:
                    del table["IFR"]
                elif alloy:
                    del table["alloy"]
                else:
                    table["alloy"] = 0.
                with self.subTest(model=model), self.assertRaisesRegex(ValueError, model):
                    g.iv_channels(model, t, report)
                table.clear()
                table.update(original)
            t["model"]["ifr"] = not ifr
            with self.assertRaisesRegex(ValueError, "Состав рассеяния"):
                g.iv_channels(model, t, report)

    def test_legacy_is_diagnostic(self):
        p = self.plan
        del p["temperature_K"], p["gamma_degree"]
        for row in p["inputs"].values():
            del row["card"]
        p["axes"].update(coordinates=[11, 576], rings=[4, 16], lo_steps=[64, 256],
                         energy_lo_max=[20, 36], fixed_phase_nodes=[2, 8])
        self.path.write_text(json.dumps(p))
        with self.assertRaisesRegex(ValueError, "diagnostic"):
            g.check(self.path)
        self.assertEqual(g.check(self.path, diagnostic=True)["status"], "diagnostic_plan_checked")

    def test_weak_axis(self):
        for key, pair in dict(coordinates=[11, 576], rings=[4, 32], energy_lo_max=[20, 36],
                              energy_lo_min=[-7, -12], subcentres=[1, 3], lo_steps=[192, 512],
                              fixed_phase_nodes=[8, 18], la_angles=[16, 128]).items():
            plan = deepcopy(self.plan)
            plan["axes"][key] = pair
            with self.subTest(key=key), self.assertRaises(ValueError):
                g.validate(plan)
        for key, value in (("gamma_degree", 0), ("temperature_K", 50), ("gamma_degree", 7.0)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                g.validate(self.plan | {key: value})
        # То же произведение узлов при другом разбиении не заменяет проверку по осям.
        p = g.example("S3")
        p["axes"].update(lo_steps=[256, 512], fixed_phase_nodes=[9, 18])
        with self.assertRaises(ValueError):
            g.validate(p)

    def test_resealed_inputs(self):
        pair = self.plan["inputs"]["joint"]
        card = self.root / pair["card"]
        base = card.with_name(tomllib.loads(card.read_text())["base"])
        for path, key, old, new in (
                (card, "input_sha256", "gamma_degree = 7", "gamma_degree = 0"),
                (card, "input_sha256", "offgrid = 5", "offgrid = 3"),
                (card, "input_sha256", "nodes = [", "nodes = [-0.499, "),
                (card, "input_sha256", "free = 5", "free = 1"),
                (card, "input_sha256", "steps = 256", "steps = 1049"),
                (card, "input_sha256", "history = 10", "history = 1000"),
                (card, "input_sha256", "shift = 0", "shift = 1"),
                (card, "input_sha256", "impurity_pair_order", "impurity_angular_order"),
                (base, "base_sha256", "donor_center_nm = 2.2", "donor_center_nm = 3.0"),
                (base, "base_sha256", "la_phase_limit = 8.0", "la_phase_limit = 10.0"),
                (base, "base_sha256", "cells = [4, 8,", "cells = [5, 7,"),
                (base, "base_sha256", "gauss_edges = [0.0, 0.015625,", "gauss_edges = [0.0, 0.012,"),
                (card, "input_sha256", 'la_sampling = "resolved"', 'la_sampling = "inherited"'),
                (base, "base_sha256", "lo_steps = 512", "lo_steps = 256"),
                (base, "base_sha256", "energy_lo_max = 44", "energy_lo_max = 36"),
                (base, "base_sha256", "energy_lo_min = -12", "energy_lo_min = -8")):
            original = path.read_text()
            self.assertIn(old, original)
            path.write_text(original.replace(old, new))
            pair[key] = g.digest(path.read_bytes())
            self.path.write_text(json.dumps(self.plan))
            with self.subTest(old=old), self.assertRaisesRegex(ValueError, "joint"):
                g.check(self.path)
            path.write_text(original)
            pair[key] = g.digest(path.read_bytes())

    def test_device_inputs(self):
        for path in self.root.rglob("*.yaml"):
            old = path.read_bytes()
            path.write_bytes(old+b"\n")
            with self.subTest(path=path), self.assertRaises(ValueError):
                g.check(self.path)
            path.write_bytes(old)

    def test_template_has_no_evidence(self):
        check = {"schema": g.CHECK, "plan": {"path": "plan.json", "sha256": g.digest(self.path.read_bytes())},
                 "conditions": {}, "runs": {}, "review": {}}
        path = self.root / "check.json"
        path.write_text(json.dumps(check))
        with self.assertRaisesRegex(ValueError, "Шаблон"):
            g.check(path, check["plan"]["sha256"])
        self.plan["versions"] = dict.fromkeys(("app", "solver", "tree"), "0"*40)
        self.assertTrue(g.is_template(self.plan))
        self.plan["conditions_sha256"] = g.digest(b"conditions")
        self.assertFalse(g.is_template(self.plan))

    def test_different_fields(self):
        for name, pair in self.plan["inputs"].items():
            path = self.root / pair["card"]
            req = tomllib.loads(path.read_text())
            rule = req.pop("phase_rule")
            v = g.setting(self.plan, name)
            req.update(prepare="transfer", steps=1040, free=8, shift=v["lo_steps"]//64)
            path.write_bytes(g.flat_toml(req)+b"[phase_rule]\n"+g.flat_toml(rule))
            pair["input_sha256"] = g.digest(path.read_bytes())
        g.inputs(self.root, self.plan, False)
        pair = self.plan["inputs"]["joint"]
        path = self.root / pair["card"]
        path.write_text(path.read_text().replace("shift = 8", "shift = 4"))
        pair["input_sha256"] = g.digest(path.read_bytes())
        with self.assertRaisesRegex(ValueError, "поле"):
            g.inputs(self.root, self.plan, False)

    def returned(self):
        req, cfg = g.inputs(self.root, self.plan, False)["base"]
        t, a = fixture(self.plan, "base", cfg["cells"])
        t.update(request=deepcopy(req), configuration=deepcopy(cfg), shift=0, voltage=0.)
        sub, n = req["offgrid"], cfg["lo_steps"]
        p = t["passport"]
        hashes = {path.name: sha for path, sha in g.source_hashes().items()}
        p.update(study_sha256=hashes["zero-140K.yaml"], device_sha256=hashes["dupont-v843.yaml"], voltage_per_period_V=0.,
                 author_inputs=[dict(name=k, sha256=hashes[k]) for k in ("reference-2019-70k.yaml", "dupont-v843.yaml")])
        t["axes"].update(wk=p["radial_weights"], spin=2, energy_scale_eV=p["E0_eV"])
        t["plan"].update({k: t["axes"][k] for k in ("nz", "nk", "ne")})
        t["plan"].update(periods=9, shift=0)
        p["width_meV"] = p["lo_meV"]/n
        p["energy_meV"] = [p["lo_meV"]*(cfg["energy_lo_min"]+i/n) for i in range(len(p["energy_meV"]))]
        step = p["width_meV"]/(sub*1000*p["E0_eV"])
        t["plan"]["step"] = t["axes"]["step"] = step
        t["axes"]["en"] = [e/(1000*p["E0_eV"]) + (j-sub//2)*step for e in p["energy_meV"] for j in range(sub)]
        t["operator"].update(quadrature="fixed_phases", la_sampling="resolved", offgrid=sub, periods=9)
        rule = t["operator"]["rule"]
        rule.update(gamma_degree=7, gamma_interpolation="positive_bernstein_v1", transfer="resolved",
                    phase_la="overlap_v1", variant_id=req["model"]+"+LA-overlap-v1",
                    phase_la_plan={"count": len(rule["nodes"])})
        a["variant"] = rule["variant_id"]
        t["discretization"]["acoustic"].update(phase="overlap", sampling="resolved")
        t["iteration"] = {k: req[k] for k in ("steps", "free", "prepare")}
        t["execution_route"].update(t["iteration"], phase_la="overlap", free_transfer="resolved", shift=0)
        t["discretization"]["free_steps"] = req["free"]
        rows = [dict(phase=x, weight=w, wn=0., wp=0.) for x, w in zip(rule["nodes"], rule["weights"])]
        by_ring = [1.e-3] * cfg["rings"]
        t["checks"] = [dict(i=i+1, rows=deepcopy(rows), failures=[], current=[0.]*(cfg["rank"]+1),
                            metrics=dict(window=1.e-3, current_mean=0., maximum_current=0., spread=0., I=1., rP=1.e-14),
                            energy=dict(balance=dict(field_plus_fresh=0.)),
                            window=dict(by_ring=by_ring.copy())) for i in range(req["free"])]
        a["steps"] = [dict(deepcopy(a["steps"][0]), current=0., spread=0., window=by_ring.copy()) for _ in t["checks"]]
        return t, a, (req, cfg)

    def test_phase_receipt(self):
        t, a, pair = self.returned()
        g.phase_return(self.plan, "base", t, a, pair)
        for edit in (lambda t: t["passport"].update(lattice_K=50),
                     lambda t: t["passport"].update(study_sha256="b"*64),
                     lambda t: t["iteration"].update(free=1),
                     lambda t: t["checks"][0].update(i=True),
                     lambda t: t["checks"][0]["current"].__setitem__(1, .051),
                     lambda t: t["passport"]["energy_meV"].__setitem__(-1, 734.),
                     lambda t: t["axes"]["en"].__setitem__(1, 0.),
                     lambda t: t["axes"].update(step=1.),
                     lambda t: t["operator"].update(offgrid=1),
                     lambda t: t["operator"]["rule"].update(gamma_degree=0),
                     lambda t: t["operator"]["rule"].update(gamma_interpolation="constant"),
                     lambda t: t["operator"]["rule"].update(variant_id="changed"),
                     lambda t: t["operator"]["rule"]["phase_la_plan"].update(count=1),
                     lambda t: t["request"]["phase_rule"].update(gamma_degree=0),
                     lambda t: t["request"]["phase_rule"].update(gamma_degree=7.),
                     lambda t: t["operator"]["rule"]["nodes"].__setitem__(0, -.49),
                     lambda t: t["operator"]["rule"]["weights"].__setitem__(0, .1),
                     lambda t: t["checks"][0]["rows"][1].update(weight=.1)):
            bad = deepcopy(t)
            edit(bad)
            with self.assertRaises(ValueError):
                g.phase_return(self.plan, "base", bad, a, pair)

    def test_aligned_return(self):
        t, a, pair = self.returned()
        for key in ("phase_la", "phase_la_plan", "variant_id"):
            del t["operator"]["rule"][key]
        t["discretization"]["acoustic"]["phase"] = t["execution_route"]["phase_la"] = "aligned"
        a["variant"] = self.plan["model"]
        with self.assertRaises(ValueError):
            g.phase_return(self.plan, "base", t, a, pair)
        t["request"]["phase_rule"]["phase_la"] = pair[0]["phase_rule"]["phase_la"] = "aligned"
        g.phase_return(self.plan, "base", t, a, pair)

    def test_one_complete_summary(self):
        t, a, pair = self.returned()
        summary = "\n".join(f"{key}={toml(item)}" for key, item in t.items()).encode()
        (self.root/"summary.toml").write_bytes(summary)
        analysis = json.dumps(a | dict(summary_sha256=g.digest(summary))).encode()
        (self.root/"report.json").write_bytes(analysis)
        files = dict(summary=dict(path="summary.toml", sha256=g.digest(summary)),
                     analysis=dict(path="report.json", sha256=g.digest(analysis)))
        _, bias, values, _, _ = g.point(self.root, self.plan, "base", files, declared=pair)
        self.assertEqual((bias, values["current"]), (0., 0.))

    def test_numeric_failure_with_empty_lists(self):
        t, a, _ = self.returned()
        for key in ("number", "rP", "current", "spread", "wn", "wp", "Bphi"):
            bad = deepcopy(a)
            bad["steps"][0][key] += .1
            with self.subTest(key=key), self.assertRaises(ValueError):
                g.phase_windows(t, bad)
        t["checks"][0]["rows"][-1]["wp"] = .9e-8
        with self.assertRaisesRegex(ValueError, "wp"):
            g.phase_windows(t, a)
        a["steps"][0]["wp"] = .9e-8
        g.phase_windows(t, a)

    def test_window_on_every_step(self):
        original, report, _ = self.returned()
        for i in range(5):
            for change in ("summary", "analysis", "maximum", "unchecked", "short"):
                t = dict(original, checks=deepcopy(original["checks"]))
                a = deepcopy(report)
                step, row = a["steps"][i], t["checks"][i]
                if change == "summary":
                    row["window"]["by_ring"][-1] = row["metrics"]["window"] = math.nextafter(1.e-3, 1.)
                elif change == "analysis":
                    step["window"][0] = math.nextafter(1.e-3, 1.)
                elif change == "maximum":
                    row["metrics"]["window"] = 0.
                elif change == "unchecked":
                    step["direct_checks"]["unchecked"].append("window")
                else:
                    step["window"].pop()
                with self.subTest(i=i, change=change), self.assertRaisesRegex(ValueError, "window"):
                    g.phase_windows(t, a)


if __name__ == "__main__":
    unittest.main()
