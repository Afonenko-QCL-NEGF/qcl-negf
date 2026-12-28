"""Малые контроли вычитания тепловых опор и диапазона чётной части."""
import unittest
if __package__:
    from . import weak_field as wf
else:
    import weak_field as wf


def row(h, flux, zero, x, y, app):
    return dict(h=h, mV=h*.5734375, flux=flux, zero_sha256=app, source=dict(app=app),
                Z=dict(J=zero, J_range=[zero-.1,zero+.1]), diagnostic=dict(stable=False),
                arms={"H":{"J":x},"C":{"J":y}}, J_range=sorted([x,y]))


class WeakTest(unittest.TestCase):
    def test_separate_baselines(self):
        a,b = row(-1,0,1,-9,-8,"a"), row(1,0,3,14,13,"b")
        p = wf.pair(a,b)
        self.assertEqual(p["even_by_start"],dict(H=.5,C=.5))
        self.assertAlmostEqual(p["even_envelope"][0],-.1)
        self.assertAlmostEqual(p["even_envelope"][1],1.1)
        self.assertEqual(p["flags"],["screen","zero","different_runs"])
        self.assertAlmostEqual(p["slope_after_zero"]["H"],21/1.146875)

    def test_mixed_preparation(self):
        a,b = row(-1,0,0,-10,-9,"a"), row(1,16,0,11,11,"a")
        p = wf.pair(a,b)
        self.assertEqual(p["flags"],["screen","flux"])
        self.assertEqual(p["even_C_minus_H"],.5)
        with self.assertRaises(ValueError):
            wf.pair(a,dict(b,h=2))

    def test_receipts_and_preparation(self):
        import json
        from pathlib import Path
        import tempfile
        if __package__:
            from .test_channels import fixture
        else:
            from test_channels import fixture
        with tempfile.TemporaryDirectory() as root:
            def save(key, app, h, flux, model="S3", history=16):
                a = fixture(model, h, h*32.)
                a["identity"]["versions"]["julia"] = "1.13.4"
                a["identity"]["field_rule"]["flux_steps"] = flux
                for arm in wf.d.ARMS:
                    a["stages"][arm].update(flux_steps=flux, history=history)
                if app != wf.PILOT:
                    a["summaries"]["Z"] = "c"*64
                d = Path(root)/key
                d.mkdir()
                p = d/f"point{h}.json"
                p.write_text(json.dumps(a))
                (d/"app.rev").write_text(app)
                (d/"receipt").write_text(wf.d.read.digest(p)+"  "+p.name+"\n")
                return p
            base = [save("neg",wf.PILOT,-1,0),save("pos",wf.PILOT,1,16)]
            ctrl = save("ctrl",wf.NO_FLUX,1,0)
            report = wf.compare(base,[ctrl])
            self.assertFalse(report["accepted"])
            self.assertEqual(report["missing"],["M6","M8"])
            self.assertEqual(report["models"]["S3"]["unbalanced"]["flags"],["zero","different_runs"])
            for p in (save("special",wf.NO_FLUX,1,16), save("history",wf.NO_FLUX,1,0,history=20),
                      save("wrong",wf.PILOT,1,0)):
                with self.assertRaises(ValueError):
                    wf.compare(base,[p])
            ctrl.write_text(ctrl.read_text()+" ")
            with self.assertRaises(ValueError):
                wf.compare(base,[ctrl])
