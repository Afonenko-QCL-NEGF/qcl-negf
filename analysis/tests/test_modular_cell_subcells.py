"""Подцентры БДД. Цена рабочих буферов, привязка опор и выбор срезов."""
from copy import deepcopy

import numpy as np
import pytest
from test_modular_offgrid import _point
from test_modular_phase_transfer import _write_files

from qcl_negf_results.modular import _arrays
from qcl_negf_results.modular_cells import (
    _subcentre_probes,
    cell_centre,
    cell_storage,
    centre_operator,
    verify_cell_plan,
)
from qcl_negf_results.modular_observables import _REQUIRED


def _plan(s, shift, model, method):
    """Пять исходных энергий, две радиальные ячейки, четыре потока."""
    t, *_ = _point(s, shift, model)
    e, pad, matrix = 5*s, 2*abs(shift)*s, 1440*s
    plan = t["plan"]
    t["configuration"] = {"periods": 3, "qz_nodes": 3, "bdd_periods": 5}
    support = method in ("audit", "refine")
    rule, level = ("resonance", 5) if support else (method, 2)
    controls = {"quadrature": "adaptive", "guard_order": 2, "cell_level": level, "cell_rule": rule}
    if method != "fejer2":
        controls["cell_moments"] = True
    if support:
        controls["cell_support"] = method
    t["operator"].update(controls, phases=17, tails=0, backend="band")
    t["iteration"].update(controls, steps=3, free=2, prepare="damped")
    t["request"].update(controls, steps=3, free=2, prepare="damped", save_free=True)
    inputs = [{k: {"sha256": str(i)*64} for k in ("used_n", "used_p", "used_U")} for i in (1, 2)]
    t.update(mode_files=inputs[-1], free_files=inputs[:-1],
             cell_files=[{"step": i, "mode_files": deepcopy(x)} for i, x in enumerate(inputs, 1)])
    for channel, witness in t["kernel_witness"].items():
        pairs = 3 if channel == "LO" and model in ("M5", "M6", "M7", "M8") else 1
        witness["covariance"] = {"shape": [3, 1, len(witness["shifts"]), pairs]}
    # По 24 байта на диагональный блок. Число оболочек LA не умножается на s.
    blocks = {"M3": 2, "M5": 6, "M6": 7, "M7": 8, "M8": 9,
              "S0": 3, "S1": 4, "S2": 4, "S3": 5, "S4": 6, "S5": 7}[model]
    kernel = 24*blocks+8*(4*3*(3+256)+(0 if model == "S0" else 54)+(4 if model in ("M8", "S5") else 0))
    # При шаге ±1 две независимые цепи используют два буфера.
    length, slots = (9, 2) if shift else (5, 4)
    frame = 16*(549+528*length)
    chain = 1200*e+frame+slots*(432*length+frame)
    arrays = (15+2*len(t["kernel_witness"]))*matrix+288*(e+2*pad)+704*e
    fixed = arrays+chain+plan["offgrid"]["extra_bytes"]
    t["storage"].update(required_bytes=fixed+2048)
    base = fixed+kernel+16*9*9*12+64*3*3+2**20
    # БПФ для линейной свёртки на фактической оси. В контуре доступны
    # все четыре потока и при нуле, и в поле.
    fft = {3: (30, 45), 5: (50, 72)}[s][int(bool(shift))]
    contour = 16*(36*(e+pad)+17*fft+848)+5120
    extra = contour+36*176*2*e+32*e+128*4**level+2**20
    cell = {"level": level, "guard_order": 2, "rule": rule, "check": "split_gauss_7_16",
            "max_nodes": 2**level-1, "max_real": 81 if support else 7, "max_complex": 12}
    saved = 9*matrix+64*e+96+65536
    logs = 5*(level+1)*16384+2*(2**level-1)*(16384+768)
    if method != "fejer2":
        moment = 28*matrix+64*e+256*(1+level)+144
        cell.update(moment_bytes=moment, cell_moments=True)
        extra += moment
        saved += 8*matrix+32*e+16384
        logs += 5*level*4608
    if support:
        capacity = 22*e
        candidate = 2**20+16*(64*9+512*3)+1024*capacity
        guard = 2**20+512*e
        extra += candidate+guard
        cell.update(candidate_capacity=capacity, candidate_bytes=candidate, cell_support=method, support_bytes=guard)
        saved += 256*e+16384
        logs += 5*(32768+16384)
        if method == "refine":
            pilot = 128*e*15+256*capacity+2**21
            cell.update(pilot_nodes=15, pilot_bytes=pilot)
            extra += pilot
            saved += 64*e*15+48*capacity+16384
            logs += 5*(16384+512*15)
    cell["extra_bytes"] = extra
    plan.update(cell=cell, chain_bytes=chain, kernel_bytes=kernel, modes=0, required_bytes=base+extra+3*logs)
    t["environment"].update(julia_threads=4, required_memory_bytes=plan["required_bytes"],
                            additional_safe_bytes=2**30, required_disk_bytes=2**29, available_disk_bytes=2**30)
    return t, (extra, saved, logs)


@pytest.mark.parametrize("s,shift,model", [(3, 0, "M3"), (5, -1, "M5"), (3, 1, "M8")])
@pytest.mark.parametrize("method", ["fejer2", "edge_cubic", "audit", "refine"])
def test_joint_plan_and_each_saved_input(s, shift, model, method):
    t, storage = _plan(s, shift, model, method)
    assert cell_storage(t) == storage
    verify_cell_plan(t)
    op = centre_operator(t)
    assert op == {"phases": 17, "tails": 0, "periods": 5, "backend": "band", "dispersion": "causal",
                      "offgrid": s, "quadrature": "centres"}
    assert t["operator"]["quadrature"] == "adaptive"
    for where, key in (("plan", "chain_bytes"), ("plan", "required_bytes"), ("storage", "required_bytes"),
                       ("environment", "required_memory_bytes"), ("plan", "kernel_bytes")):
        for delta in (-1, 1):
            bad = deepcopy(t)
            bad[where][key] += delta
            with pytest.raises(ValueError):
                verify_cell_plan(bad)
    for pos in (0, 1):
        for name in ("used_n", "used_p", "used_U"):
            bad = deepcopy(t)
            bad["cell_files"][pos]["mode_files"][name]["sha256"] = "0"*64
            with pytest.raises(ValueError, match="centre inputs"):
                verify_cell_plan(bad)


@pytest.mark.parametrize("key", ["ne", "classes", "step", "shift", "matrix", "pad", "factor", "extra_bytes"])
def test_coarse_and_fine_scales_are_distinct(key):
    t, _ = _plan(5, -1, "M5", "refine")
    t["plan"]["offgrid"][key] += 1
    with pytest.raises(ValueError, match="subcell"):
        verify_cell_plan(t)


def test_resigned_workspace_and_missing_previous_copy():
    t, _ = _plan(3, 1, "M8", "fejer2")
    # Согласованная поправка всех сумм под четыре одновременные цепи.
    bad = deepcopy(t)
    extra = 2*(432*9+16*(549+528*9))
    bad["plan"]["chain_bytes"] += extra
    for name in ("storage", "plan"):
        bad[name]["required_bytes"] += extra
    bad["environment"]["required_memory_bytes"] += extra
    with pytest.raises(ValueError, match="chain budget"):
        verify_cell_plan(bad)
    bad = deepcopy(t)
    bad["plan"]["history_window"] = {}
    with pytest.raises(ValueError, match="plan fields"):
        verify_cell_plan(bad)
    del t["free_files"]
    with pytest.raises(ValueError, match="centre inputs"):
        verify_cell_plan(t)


def test_read_direct_inputs_at_each_free_step(tmp_path):
    t, _ = _plan(3, -1, "M8", "fejer2")
    t["axes"]["faces_nm"] = [0., 1., 3., 5.]
    t["metrics"] = dict.fromkeys(_REQUIRED | {"current_mean", "dyson"}, 0.)
    t["channels"] = {name: {"power": 0., "pairs": {"power": 0., "power_error": 0.}} for name in t["channels"]}
    t["checks"] = []
    for i, folder in enumerate((tmp_path/"free_1", tmp_path), 1):
        names = ("used_n", "used_p", "G", "L", "P", "fresh_n", "fresh_p")
        files = {name: np.zeros((3, 3, 15, 2), complex) for name in names}
        files.update(used_U=np.zeros(3), fresh_U=np.zeros(3), profile=np.zeros(3), current=np.zeros(4),
                     face_current=np.zeros((4, 15, 2)))
        files["used_n"][0, 0, 6, 0] = i
        files["used_p"][1, 1, 8, 0] = 4-i
        meta = _write_files(folder/"cell"/"centres", files)
        t["cell_files"][i-1].update(mode_files=meta, channels=t["channels"], metrics=t["metrics"], window={})
        if i == 1:
            t["free_files"][0] = deepcopy(meta)
        else:
            t["mode_files"] = deepcopy(meta)
        phase = {"phase": 0., "dyson": 0., "profile": [0.]*3, "current": [0.]*4, "balance": {},
                 "powers": dict.fromkeys(t["channels"], 0.), "pair_error": 0.}
        t["checks"].append({"cell": {"rows": [phase]}})
        step = dict(t, mode_files=deepcopy(meta))
        centre, direct = cell_centre(folder, step, i, _arrays)
        assert centre["operator"] == centre_operator(t)
        assert direct["used_n"][0, 0, 6, 0] == i
        assert direct["used_p"][1, 1, 8, 0] == 4-i
    verify_cell_plan(t)
    with pytest.raises(ValueError, match="changed centre input"):
        cell_centre(tmp_path/"free_1", t, 1, _arrays)
    # В ранней опоре переставлены две фазы при нетронутой описи.
    path = tmp_path/"free_1"/"cell"/"centres"/"used_p.bin"
    x = np.fromfile(path, dtype="<c16").reshape((3, 3, 15, 2), order="F")
    x[:, :, [6, 8], :] = x[:, :, [8, 6], :]
    path.write_bytes(x.tobytes(order="F"))
    with pytest.raises(ValueError):
        cell_centre(tmp_path/"free_1", dict(t, mode_files=t["free_files"][0]), 1, _arrays)


@pytest.mark.parametrize("s,shift", [(3, -1), (3, 0), (5, 1)])
def test_probe_both_sides_without_repeating_peak(monkeypatch, s, shift):
    t, _ = _plan(s, shift, "M5", "fejer2")
    centre = 2*s+s//2
    point = dict(t, operator=centre_operator(t))
    direct, averaged = object(), object()
    result = {"samples": {"samples": [{"e": centre-1, "k": 0}]},
              "centre_samples": {"samples": [{"e": centre+1, "k": 0}]},
              "contour_samples": {"samples": [{"e": centre, "k": 0}]}}

    def checked(pairs):
        return {"samples": [{"e": e, "k": k} for e, k in pairs]}

    def probe_centre(p, files, *, samples):
        assert p is point and files is direct and samples == [(centre-1, 0)]
        return checked(samples)

    def probe_real(p, files, nodes, weights, samples, *, moments):
        assert p is t and files is averaged and samples == [(centre+1, 0)]
        assert nodes == [-.2, 0., .2] and weights == [.25, .5, .25] and moments is None
        return checked(samples)

    def probe_contour(p, files, low, high, *, samples, moments):
        assert p is t and files is averaged and samples == [(centre-1, 0), (centre+1, 0)]
        assert (low, high, moments) == ("low", "high", None)
        return checked(samples)

    monkeypatch.setattr("qcl_negf_results.modular_green.verify_green", probe_centre)
    monkeypatch.setattr("qcl_negf_results.modular_cell_green.verify_cell_green_groups", probe_real)
    monkeypatch.setattr("qcl_negf_results.modular_cell_contour.verify_cell_contour_groups", probe_contour)
    info = {"nodes": [-.2, 0., .2], "weights": [.25, .5, .25]}
    out = _subcentre_probes(t, result, point, direct, averaged, info, "low", "high", None)
    assert out["centre"] == centre and out["positions"] == [(centre-1, 0), (centre+1, 0)]
    assert result.keys() <= out.keys()
