"""Лёгкие проверки читателя. Синтетические числа не являются опорами V843."""

import copy
import itertools
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import collect
import verify


def small_grid(order):
    spec = verify.reference()
    cells = spec["v1_cells"]
    layers = list(itertools.accumulate(spec["layers_nm"], initial=0.))
    faces = [layers[i] + j*spec["layers_nm"][i]/n
             for i, n in enumerate(cells) for j in range(n)] + layers[-1:]
    widths = [b-a for a, b in itertools.pairwise(faces)]
    centres = [(a+b)/2 for a, b in itertools.pairwise(faces)]
    # Табличное правило на [-1,1] с нормировкой весов к 1.
    nodes = [0.] if order == 1 else [-.8611363115940526, -.3399810435848563,
                                      .3399810435848563, .8611363115940526]
    weights = [1.] if order == 1 else [.1739274225687269, .3260725774312731,
                                        .3260725774312731, .1739274225687269]
    k, wk = [], []
    for a, b in itertools.pairwise([0., .1, .3, .5, .6]):
        k.extend(math.sqrt(a*a+(b*b-a*a)*(x+1)/2) for x in nodes)
        wk.extend(w*(b*b-a*a)*100/(4*math.pi) for w in weights)
    m = [.067 if i % 2 else .08775 for i, n in enumerate(cells) for _ in range(n)]
    return dict(cells=cells, lattice_K=140, lo_K=140, lo_meV=36.7, sheet_cm2=3.25e10,
                spin=2, voltage_per_period_V=0., Eref_eV=0., E0_eV=.1, L0_m=1.e-8,
                device_sha256=spec["input_sha256"]["examples/v843-spectrum/dupont-v843.yaml"],
                study_sha256=spec["input_sha256"]["examples/v843-spectrum/zero-140K.yaml"],
                donor_center_nm=2.2, donor_centroid_nm=2.2, interfaces_nm=layers[:-1],
                required_faces_nm=layers, faces_nm=faces, widths_nm=widths, centres_nm=centres,
                mass_z=m, mass_parallel=m, band_meV=[0. if x == .067 else 217.5 for x in m],
                tolerance_nm=16*sys.float_info.epsilon*36.16, error_nm=0.,
                radial_method="gauss_k_squared", k_nm_inv=k, radial_weights=wk)


def ring(index, gap, weight=1.):
    rows = []
    for h in range(44, 77):
        state = dict(gap_meV=gap, isolated=True, detuning_meV=0., coverage=1.)
        if h in verify.AT:
            state["vertex"] = dict(full=.08, diagonal=.09)
        rows.append(dict(mV=h*.5734375/2, **{name: state for name in verify.NAMES}))
    summary = {k: verify.compare_scan(rows, k, .01) for k in verify.NAMES}
    return dict(rows=rows, index=index, weight=weight, k_nm_inv=index*.02, summary=summary)


class ScanTests(unittest.TestCase):
    def test_nodes_weights_geometry(self):
        for order in (1, 4):
            p = small_grid(order)
            verify.axes(p, p["cells"], order, verify.reference())
            for key in ("k_nm_inv", "radial_weights", "faces_nm", "mass_parallel"):
                altered = copy.deepcopy(p)
                altered[key][-1] += .0001
                with self.subTest(key=key, order=order), self.assertRaises(ValueError):
                    verify.axes(altered, p["cells"], order, verify.reference())

    def test_source_before_projection(self):
        # Две ячейки, противоположные амплитуды, полная ковариация
        # подавляет переход, отбрасывание её недиагональной части меняет ответ.
        cov = [[1., .75], [.75, 1.]]
        selected = dict(levels=[4, 5])
        v = dict(**selected, real=[.5, -.5]+[0]*16, imag=[0]*18, full=.125, diagonal=.5)
        self.assertEqual(verify.vertex(v, selected, cov), dict(full=.125, diagonal=.5))
        for key, val in (("levels", [1, 2]), ("full", .5), ("diagonal", 0.),
                         ("real", [.5, .5]+[0]*16)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                verify.vertex(dict(v, **{key: val}), selected, cov)

    def test_common_panel(self):
        coarse = [ring(1, 2.)]
        fine = [ring(1, 1., 1.), ring(2, 2.5, 2.)]
        result = collect.differences(coarse, fine, "W5", "W5", by_area=True)
        self.assertTrue(result["within_pair_tolerance"])
        fine[1]["rows"][4]["W5"]["isolated"] = False
        result = collect.differences(coarse, fine, "W5", "W5", by_area=True)
        self.assertFalse(result["within_pair_tolerance"])
        self.assertEqual(result["ambiguous"], 1)

    @patch.object(collect, "verify")
    def test_partial_and_duplicate(self, replay):
        frames = [dict(modes=m, rank=9*m, tails=4, phases=19, nested=0 if m == 5 else 5,
                       required_bytes=500, max_bytes=2*1024**3, gaps_meV=[.2] if m == 5 else [.2, .4],
                       overlap=1., singular=1., lost=0., orthogonality=0., W5_loss=0.,
                       previous_loss=0. if m < 11 else .03) for m in verify.MODES]
        sw = dict(application="a"*40, solver="b"*40, tree="c"*40)
        doc = dict(schema="ms30-spectrum-verified/v1", **sw, diagnostic_only=True,
                   transport=False, nz=576, phases=19, tails=4, panel=0, frames=frames,
                   sequential_nested=False, tolerance_meV=.01, rings=[ring(i, 2.) for i in range(1, 5)])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            replay.return_value = copy.deepcopy(doc)
            raw = path/"scan.toml"
            raw.write_text("test = true\n")
            doc["sha256"] = verify.digest(raw)
            (path/"scan.json").write_text(json.dumps(doc))
            raw.rename(path/"partial.toml")
            self.assertEqual(collect.collect(path, sw)["received"], 0)
            raw.write_text("test = false\n")
            self.assertEqual(collect.collect(path, sw)["received"], 0)
            replay.assert_not_called()
            (path/"partial.toml").replace(raw)
            # Подмена вершины не меняет статистику зазоров или хеш TOML.
            altered = copy.deepcopy(doc)
            altered["rings"][0]["rows"][8]["BDD"]["vertex"]["full"] = .34
            (path/"scan.json").write_text(json.dumps(altered))
            self.assertEqual(collect.collect(path, sw)["received"], 0)
            replay.assert_called_once_with({"test": True}, sw["application"], 576, 19, 4, 0)
            (path/"scan.json").write_text(json.dumps(doc))
            result = collect.collect(path, sw)
            self.assertFalse(result["complete"])
            self.assertEqual(result["received"], 1)
            self.assertEqual(len(result["missing"]), 59)
            self.assertFalse(result["cases"][0]["sequential_nested"])
            self.assertEqual(len(result["contrasts"]), 15)
            lo = [r for r in result["contrasts"] if r["axis"] == "LO_full_minus_diagonal"]
            self.assertEqual(len(lo), 6)
            self.assertAlmostEqual(lo[0]["max_abs_at"]["delta"], -.01)
            (path/"other").mkdir()
            (path/"other/scan.toml").write_bytes(raw.read_bytes())
            (path/"other/scan.json").write_text(json.dumps(doc))
            result = collect.collect(path, sw)
            self.assertEqual(result["received"], 0)
            self.assertEqual(len(result["invalid"]), 1)


if __name__ == "__main__":
    unittest.main()
