"""Малые искусственные сводки в формате полей Runner и Analysis, без расчёта."""

import json
import math
import subprocess
import sys
import tempfile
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


def fixture(plan, label):
    values = {k: v[int(k in g.cases(plan["axes"])[label])] for k, v in plan["axes"].items()}
    nz, nk = values["coordinates"], values["rings"]
    cells = [nz//8]*8
    faces = [0.]
    for n, a, b in zip(cells, g.EDGES, g.EDGES[1:]):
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
                           cells=cells, faces_nm=faces, required_faces_nm=g.EDGES, interfaces_nm=g.EDGES[:-1],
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
    cuts = [i*cells[0] for i in range(9)]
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
        self.plan = g.example()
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
        for edit in (lambda p: p["axes"].update(coordinates=[11, 576]),
                     lambda p: p["axes"].update(rings=[4, 32]),
                     lambda p: p["axes"].update(la_order=[16, 16]),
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


if __name__ == "__main__":
    unittest.main()
