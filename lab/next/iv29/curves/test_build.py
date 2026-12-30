"""Контракты для малых синтетических отчётов. Физических расчётов здесь нет."""
import hashlib
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from xml.etree import ElementTree

if __package__:
    from . import build
else:
    import build

bind, read = build.bind, build.read


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def fixture(h, model="S3", *, preview=True, la="aligned", zero="z", j=None):
    spec = build.settings(model, preview, la)
    m, n = spec["midpoints"], spec["lo_steps"]
    rule = dict(nodes=[(j+.5)/m-.5 for j in range(m)], weights=[1./m]*m, transfer="resolved",
                phase_la=la, gamma_degree=7, real_history=True, regularize=False, flux_steps=0,
                reduce_la=True, grouped_free_la=True)
    versions = dict(core_revision=bind.CORE, core_git_tree_sha1=bind.TREE,
                    tree_verified=True, runner=dict(commit=bind.APP))
    identity = dict(model=model, variant=model if la == "aligned" else model+"+LA-overlap-v1",
                    base_sha256=build.BASE[n], profile_sha256=build.PROFILE, temperature_K=140,
                    lo_steps=n, offgrid=3, phase_rule=rule, faces_nm=list(build.FACES), versions=versions)
    summaries, stages, records = {}, {}, {}
    for key, parent, mode, count, repeat in read.stages(h):
        role = key.split("-")[-1]
        summaries[key] = digest(model+zero+key)
        transfer = role in ("H", "C")
        prepare = "transfer" if transfer else "thermal" if role == "Z" else "none"
        requested = 1040 if transfer else spec["thermal_steps"] if role == "Z" else 0
        prepared = 48 if requested else 0  # Допустимая ранняя остановка подготовки
        history = spec["field_history"] if transfer else 10
        flux = 16 if transfer and h > 0 else 0
        route = dict(start=mode or "seed", origin_seed_factor=1., model=model,
                     groups="one_per_channel" if model.startswith("S") else "two_lo_one_elsewhere",
                     representation="bdd_coordinates", la="inelastic_paired", periods=9,
                     shift=0 if role.startswith("Z") else h*(n//64)*3, prepare=prepare, steps=requested,
                     history=history if requested else 0, free=count, check_pairs=True, accelerator="diagonal",
                     phase_la=la, free_transfer="resolved", flux_steps=flux)
        if role == "Z":
            route["seed_meV"] = .5
        if transfer:
            route["charge_method"] = "legacy"
        if role == "C0":
            route["exchange_fraction"] = .01
        usage = dict(requested_steps=requested, preparation_steps=prepared, inherited=0, free_steps=count,
                     history_depth=history, history_steps=prepared-flux, blend_steps=prepared-flux,
                     linear_steps=0, combined_steps=0,
                     flux_steps=flux, phase=dict(operator_counts="recorded" if prepared else "no_preparation"))
        if prepared:
            usage["phase"].update(common_la_calls=prepared*(m if la == "aligned" else 1),
                                  blocked_la_calls=0, reused_pairs=0)
        records[key] = dict(series_stage=key, summary_sha256=summaries[key],
                            previous_sha256=summaries.get(parent), execution_route=route, method_usage=usage)
        if repeat:
            continue
        current = 0. if role == "Z" else float(h) if j is None else j
        if role == "C":
            current += .001
        failures = ["direct_number"] if transfer else []
        steps = [dict(i=i, N=1., reported_N=1., J=current, faces=[current]*12, B0_max=0., Bphi_max=0.,
                      continuity=0., phase_continuity=0., failures=failures, channels=dict.fromkeys(bind.CHANNELS),
                      independent=dict(failed=failures, disagreements={}, unchecked=["psd"]))
                 for i in range(1, count+1)]
        stages[role] = dict(steps=steps, requested=requested, prepared=prepared, history=history, prepare=prepare,
                            blend=.5, transfers=3*(count-1), la_check="direct", flux_steps=flux,
                            first_failure=[1, failures[0]] if failures else None)
    comp, diag = None, None
    if h:
        identity["field_rule"] = dict(rule, regularize=True, charge_method="legacy",
                                      flux_steps=16 if h > 0 else 0)
        prefix = ("m" if h < 0 else "p")+f"{abs(h):02}-"
        diff = dict(lines={f"used_{k}": dict(relative=0.) for k in ("n", "p", "width")},
                    potential_max=dict(used=0.), phases=[0.]*m, profile_L1=0., occupied_L1=0.,
                    number=0., face_max=.001)
        comp = dict(diagnostic_only=True, sources=[summaries[prefix+k] for k in ("F", "C0", "H", "C")],
                    shift=h*(n//64)*3, exchange=dict(fraction=.01), initial=diff, free=[diff]*8)
        diag = read.screen({k: stages[k]["steps"] for k in ("H", "C")}, h)
    return dict(schema=read.SCHEMA, h=h, mV=h*read.UNIT_MV, verified=True, accepted=False,
                diagnostic_only=True, diagnostic=diag, pending=list(build.PENDING), index_sha256=digest("idx"),
                identity=identity, summaries=summaries, stages=stages, comparison=comp,
                execution=dict(app=bind.APP, preview=preview, settings=spec, stages=records))


def iv6_fixture(plan, h, model):
    row = fixture(h, model, preview=False, la="overlap")
    row["identity"]["versions"].update(core_revision=plan["solver"], core_git_tree_sha1=plan["tree"],
                                       runner=dict(commit=plan["app"]))
    row["execution"].update(app=plan["app"], iv6_sha256=plan["sha256"])
    row["index_sha256"] = plan["indexes"][model]
    for rec in row["execution"]["stages"].values():
        rec["execution_route"]["discretization_version"] = 1
    for stage in row["stages"].values():
        for step in stage["steps"]:
            step["window"] = [1.e-6]*4
            if model in ("S4", "S5", "M7", "M8"):
                step["channels"]["alloy"] = 0.
            if model in ("S5", "M8"):
                step["channels"]["IFR"] = 0.
    return row


class Curves(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def receipt(self, *points):
        folder = Path(tempfile.mkdtemp(dir=self.root))
        lines = []
        for data in points:
            path = folder/f"point{data['h']}.json"
            path.write_text(json.dumps(data))
            lines.append(f"{read.digest(path)}  {path.name}\n")
        receipt = folder/"receipt"
        receipt.write_text("".join(lines))
        return receipt

    def test_iv6_plan_and_receipts(self):
        manifest = self.root/"inputs.json"
        manifest.write_text(json.dumps(dict(schema="qcl-iv6-inputs/v1", app="e"*40, solver=bind.IV6_CORE,
                tree=bind.IV6_TREE, diagnostic_only=True, indices=list(build.FIELDS),
                indexes={k: digest(k) for k in bind.IV6})))
        with self.assertRaises(ValueError):
            bind.iv6_plan((manifest, "0"*64))
        plan = bind.iv6_plan((manifest, read.digest(manifest)))
        receipts = [self.receipt(*(iv6_fixture(plan, h, model) for h in build.FIELDS))
                    for model in bind.IV6]
        result = build.collect(receipts, la="overlap", iv6=plan)
        self.assertFalse(result["exclusions"])
        self.assertEqual(set(result["models"]), {"S3", "S4", "S5", "M6", "M7", "M8"})
        for part in result["models"].values():
            self.assertTrue(part["J35_minus_J27"]["available"])
            self.assertEqual([p["status"] for p in part["points"]], ["zero"]+["screen_pass"]*4)
        self.assertFalse(result["accepted"])
        build.save(self.root/"iv6", result)
        self.assertTrue(build.collect(receipts, la="overlap")["exclusions"])
        for change in (lambda r: r.update(index_sha256=plan["indexes"]["M7"]),
                       lambda r: r["execution"].update(iv6_sha256="b"*64),
                       lambda r: r["identity"]["versions"].update(core_revision=bind.CORE),
                       lambda r: r["stages"]["H"]["steps"][-1]["channels"].pop("IFR"),
                       lambda r: r["stages"]["C"]["steps"][2]["window"].__setitem__(1, .0011),
                       lambda r: r["stages"]["Z"]["steps"][0]["faces"].__setitem__(3, .051)):
            data = iv6_fixture(plan, 1, "M8")
            change(data)
            with self.assertRaises(ValueError):
                build.describe(data, {}, False, "overlap", iv6=plan)

    def test_empty(self):
        maps = build.collect([])
        out = self.root/"empty"
        build.save(out, maps)
        for model in build.MODELS:
            points = maps["models"][model]["points"]
            self.assertEqual([p["status"] for p in points], ["missing"]*5)
            ElementTree.parse(out/f"{model}.svg")
            self.assertIn("нет сопоставимых данных", (out/f"{model}.svg").read_text())
            self.assertEqual((out/f"{model}.md").read_text().count("нет отчёта"), 5)
        self.assertEqual(json.loads((out/"strict.json").read_text())["points"], [])

    def test_explicit_cli_options(self):
        target = self.root/"map"
        for invalid in (["--la", "aligned", "--la", "overlap"], ["--pre"], ["--preview"]*2):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                build.main([str(target), *invalid])
            self.assertFalse(target.exists())
        receipt = self.receipt(fixture(0, la="overlap"))
        status = build.main([str(target), "--la", "overlap", "--preview", "--receipt", str(receipt)])
        self.assertEqual(status, 0)
        report = json.loads((target/"map.json").read_text())
        self.assertEqual(report["models"]["S3"]["points"][0]["status"], "zero")

    def test_complete(self):
        for preview, la in ((False, "aligned"), (True, "overlap")):
            sources = [self.receipt(*(fixture(h, model, preview=preview, la=la)
                                     for h in build.FIELDS)) for model in build.MODELS]
            maps = build.collect(sources, preview=preview, la=la)
            self.assertEqual(maps["exclusions"], [])
            out = self.root/la
            build.save(out, maps)
            for model, report in maps["models"].items():
                ElementTree.parse(out/f"{model}.svg")
                row = report["points"][3]["reports"][0]
                self.assertEqual(row["violations"]["H"]["first"], [1, "direct_number"])
                self.assertTrue(row["diagnostic"]["stable"])
                self.assertFalse(row["accepted"])
                change = report["J35_minus_J27"]
                self.assertAlmostEqual(change["delta_J"][0], 7.999)
                self.assertAlmostEqual(change["delta_J"][1], 8.001)
                self.assertEqual(report["weak"]["flags"], ["flux"])
            self.assertEqual(json.loads((out/"strict.json").read_text())["points"], [])

    def test_distinct_zeros_and_gaps(self):
        zero = self.receipt(fixture(0))
        a = self.receipt(fixture(27))
        b = self.receipt(fixture(35, zero="other"))
        for sources in ([a, b], [zero, a], [zero, a, b], [zero, a, b, self.receipt(fixture(35))]):
            part = build.collect(sources, preview=True)["models"]["S3"]
            self.assertFalse(part["J35_minus_J27"]["available"])
        self.assertEqual(part["points"][-1]["status"], "ambiguous")
        pair = build.collect([zero, zero, a, a, self.receipt(fixture(35))], preview=True)
        self.assertTrue(pair["models"]["S3"]["J35_minus_J27"]["available"])

    def test_soft_failure_keeps_range(self):
        data = fixture(35)
        data["stages"]["H"]["steps"][5]["faces"][8] = 45.
        data["diagnostic"] = read.screen({k: data["stages"][k]["steps"] for k in ("H", "C")}, 35)
        src = self.receipt(fixture(0), fixture(27), data)
        part = build.collect([src], preview=True)["models"]["S3"]
        self.assertEqual(part["points"][-1]["status"], "screen_fail")
        self.assertEqual(part["J35_minus_J27"]["flags"], ["screen"])
        self.assertEqual(part["J35_minus_J27"]["delta_J"][1], 18.)

    def test_partial_return_keeps_independent_points(self):
        broken = fixture(1)
        broken["execution"]["stages"].pop("p01-Cr")
        src = self.receipt(fixture(0), broken, fixture(35))
        missing = self.root/"pending"/"receipt"
        maps = build.collect([src, missing], preview=True)
        self.assertEqual(len(maps["exclusions"]), 2)
        part = maps["models"]["S3"]
        self.assertEqual([p["status"] for p in part["points"]],
                         ["zero", "missing", "excluded", "missing", "screen_pass"])
        self.assertFalse(part["J35_minus_J27"]["available"])
        output = self.root/"partial"
        build.save(output, maps)
        svg = (output/"S3.svg").read_text()
        self.assertEqual(svg.count("stroke-dasharray"), 3)
        self.assertIn("incomplete execution", svg)
        self.assertIn("нет отчёта", svg)

    def test_preview_pilot_and_shortened_budget(self):
        source = self.receipt(fixture(1))
        self.assertIn("preview", build.collect([source])["exclusions"][0]["reason"])
        pilot = fixture(1)
        pilot["execution"]["settings"]["transfer_steps"] = 17
        for preview in (True, False):
            part = build.collect([self.receipt(pilot)], preview=preview)["models"]["S3"]
            self.assertEqual(part["points"][2]["status"], "excluded")
        shortened = fixture(1)
        shortened["stages"]["C"]["requested"] = 17
        self.assertTrue(build.collect([self.receipt(shortened)], preview=True)["exclusions"])

    def test_invalid_point(self):
        for change in (
            lambda x: x["execution"]["stages"]["p01-H"].update(previous_sha256=x["summaries"]["p01-C0"]),
            lambda x: x["execution"]["stages"]["p01-C"].update(series_stage="p01-H"),
            lambda x: x["execution"]["stages"]["p01-C"]["method_usage"].update(free_steps=1),
            lambda x: x["execution"]["stages"]["p01-H"]["method_usage"].update(blend_steps=0),
            lambda x: x["execution"]["stages"]["p01-C"]["method_usage"]["phase"].update(common_la_calls=0),
            lambda x: x["execution"]["stages"]["p01-C"]["execution_route"].update(start="fresh"),
            lambda x: x["execution"]["stages"]["p01-C0"]["execution_route"].update(exchange_fraction=.1),
            lambda x: x["execution"]["stages"].pop("p01-Hr"),
            lambda x: x["execution"].update(app="0"*40),
            lambda x: x["identity"]["versions"].update(core_revision="0"*40),
            lambda x: x["identity"]["faces_nm"].__setitem__(1, 4.401),
            lambda x: x["identity"].update(temperature_K=50),
            lambda x: x["identity"]["phase_rule"].update(gamma_degree=0),
            lambda x: x["stages"]["C"]["steps"].pop(),
            lambda x: x["stages"]["H"]["steps"][0]["channels"].pop("LO"),
            lambda x: x["stages"]["H"]["steps"][0]["independent"].update(disagreements={"rP": {}}),
            lambda x: x["stages"]["H"]["steps"][0].update(J=float("nan")),
            lambda x: x["comparison"]["sources"].reverse(),
            lambda x: x.update(mV=1.),
            lambda x: x.update(accepted=True),
        ):
            with self.subTest(change=change):
                point = fixture(1)
                change(point)
                maps = build.collect([self.receipt(point)], preview=True)
                self.assertEqual(len(maps["exclusions"]), 1)
                self.assertFalse(maps["models"]["S3"]["points"][2]["reports"])

    def test_receipt(self):
        receipt = self.receipt(fixture(1))
        (receipt.parent/"point1.json").write_text("{}")
        self.assertIn("changed", build.collect([receipt], preview=True)["exclusions"][0]["reason"])
        receipt.write_text(receipt.read_text()*2)
        self.assertIn("duplicate", build.collect([receipt], preview=True)["exclusions"][0]["reason"])

    def test_bind_reports_to_summaries(self):
        # Минимальные TOML для связи проверенного JSON с SHA, без имитации чтения матриц.
        def inline(obj):
            if isinstance(obj, dict):
                return "{"+", ".join(f"{k}={inline(v)}" for k, v in obj.items())+"}"
            if isinstance(obj, list):
                return "["+", ".join(map(inline, obj))+"]"
            return json.dumps(obj)

        def store(path, obj):
            path.write_text("".join(f"{k} = {inline(v)}\n" for k, v in obj.items()))
            return read.digest(path)

        data = fixture(1)
        execution = data.pop("execution")
        cards, batch = self.root/"cards", self.root/"batch"
        cards.mkdir()
        batch.mkdir()
        info, hashes = data["identity"], data["summaries"]
        info["profile_sha256"] = store(cards/"profile.toml", dict(test="profile"))
        info["base_sha256"] = store(cards/"expanded.toml", dict(test="base"))
        idx = dict(schema="qcl-v843-phase-cards/v1", model=info["model"], preview=True,
                   profile_sha256=info["profile_sha256"], base_sha256=info["base_sha256"],
                   settings=execution["settings"], cards={})
        for key, parent, mode, count, repeat in read.stages(1):
            h = 0 if key.startswith("Z") else 1
            card = dict(series_stage=key, shift=h)
            sha = store(cards/(key+".toml"), card)
            idx["cards"][key] = dict(sha256=sha, parent=parent, repeat=repeat, index=h,
                                     shift=h, mV=h*read.UNIT_MV, **{"from": mode or "fresh"})
            rec = execution["stages"][key]
            t = dict(input_sha256=sha, request=card, versions=info["versions"], model=dict(id="S3"),
                     base_sha256=info["base_sha256"], axes=dict(faces_nm=info["faces_nm"]),
                     kernel_witness=dict.fromkeys(bind.CHANNELS, {}), process="completed",
                     execution_route=rec["execution_route"], method_usage=rec["method_usage"])
            if mode:
                t.update(previous_sha256=hashes[parent], restart_mode=mode)
            if repeat:
                last = execution["stages"][parent]["method_usage"]["free_steps"]
                t.update(replay=[dict(summary_sha256=hashes[parent], step=last)], checks=[{}])
            else:
                rows = data["stages"][key.split("-")[-1]]["steps"]
                t["checks"] = [dict(i=r["i"], current=r["faces"], metrics=dict(I=r["reported_N"]),
                                    failures=r["failures"]) for r in rows]
            (batch/key).mkdir()
            hashes[key] = store(batch/key/"summary.toml", t)
        data["index_sha256"] = store(cards/"index.toml", idx)
        manifest = batch/"summaries.sha256"
        manifest.write_text("".join(f"{s}  {k}/summary.toml\n" for k, s in hashes.items()))
        data["manifest_sha256"] = read.digest(manifest)
        app, point = self.root/"app.rev", self.root/"point1.json"
        app.write_text(bind.APP+"\n")
        point.write_text(json.dumps(data))
        record = bind.bind(cards, batch, point, app)
        self.assertEqual(record["execution"]["stages"]["p01-C"]["previous_sha256"], hashes["p01-C0"])
        data["stages"]["H"], data["stages"]["C"] = data["stages"]["C"], data["stages"]["H"]
        point.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "changed report"):
            bind.bind(cards, batch, point, app)
        (cards/"profile.toml").write_text("different = true")
        with self.assertRaisesRegex(ValueError, "profile"):
            bind.bind(cards, batch, point, app)


if __name__ == "__main__":
    unittest.main()
