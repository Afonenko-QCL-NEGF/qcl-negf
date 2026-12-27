"""Подписанный перенос заполнения и отрицательные контроли его происхождения."""
from copy import deepcopy
import json
import shutil

import numpy as np
import pytest

from qcl_negf_results.modular import _inputs, _model, _restart, verify_modular
from qcl_negf_results.modular_group_start import _base_plan, verify_group_plan, verify_group_start
from qcl_negf_results.modular_history import solver_failures
from qcl_negf_results.modular_kernels import Kernel, read_kernels
from qcl_negf_results.modular_offgrid import verify_offgrid
from test_modular import _point, _publish, _read, _series, _sha, _toml
from test_modular_fill_start import _get
from test_modular_green import _dense
from test_modular_group_response import fixture
from test_modular_kernels import _raw
from test_modular_offgrid import _point as _subcentres


def _start(tmp_path, *, sign=1, shift=2, want=1.2, fraction=.01, prepare=False, free=1, save=False):
    t, fresh, files, info = fixture(tmp_path, shift, sign, want, float(fraction))
    a = t["axes"]
    t["operator"].update(phases=17)
    mode, steps = ("transfer", 1) if prepare else ("none", 0)
    opts = dict(a=1, b=2, sign=sign, fraction=fraction)
    req = dict(model="M3", shift=shift, group_start=opts, steps=steps, free=free, save_free=save, prepare=mode)
    it = dict(prepare=mode, steps=steps, free=free, check_pairs=True, blend=.5)
    first = dict(metrics=dict(I=info["I_start"]), mu=t["mu"])
    root = tmp_path/"result"
    area = root/"group_start"
    area.mkdir(parents=True)
    records = {name: _raw(area/(name+".bin"), x) for name, x in files.items()}
    old = dict(shift=0, mu=t["mu"], mode_files=dict(fresh_U=records["U"]))
    t.update(request=req, iteration=it, restart_mode="fresh", previous_sha256="b"*64,
             preparation=[first] if prepare else [], checks=[deepcopy(first) for _ in range(free)],
             group_start=dict(info=info, files=records))
    # Упругая карта связывает оба кольца, карта LO с шагом один
    # тождественно нулевая. Полевые швы дают две компоненты.
    directory = root/"kernels"
    directory.mkdir()
    kernels, transfers = {}, []
    bose = t["passport"]["bose"]
    for name, m, c in (("LO", 1, 0.), ("acoustic", 0, 1.)):
        values = np.full((3, 1, 1, 1), c)
        kernels[name] = dict(group=[1, 1], shifts=[m], emission=[1.+bose if m else .5],
                             absorption=[bose if m else .5], covariance=_raw(directory/(name+"_covariance.bin"), values))
        transfers.append(dict(channel=name, shift=m, within_window=True, active=not m, mutual=not m,
                              ring_pairs=0 if m else 4, covariance_weight=c*3*float(sum(a["wk"]))**2,
                              absorption_weight=0., emission_weight=0., thermal_error=0., edges=0, observed_edges=0))
    t.update(kernel_witness=kernels, channels=dict.fromkeys(kernels))
    old["kernel_witness"] = deepcopy(kernels)
    t["metrics"] = dict(I=info["I_start"])
    errors = {k: dict(energy_index=2, group=2) for k in ("used_rows", "fresh_rows", "pair_rows")}
    errors["I"] = sum(info["start"])-info["I_start"]
    t["groups"] = dict(n=5, stride=shift, shifts=[0, 1], active=[True, False], offsets=[2], period=2,
                       groups=2, labels=[1, 2], planned_groups=2, gcd_offset=2, plan_matches=True,
                       sizes=[3, 2], rings=dict(groups=2, split=False, labels=[]), transfers=transfers,
                       charge=info["start"].copy(), errors=errors)
    # Пять энергий. Для двух классов нужны рамы на 6 и 7 периодов,
    # один рабочий буфер и 6000 байт на срезы и оси.
    chain = 59472+67920+67920+3024+6000
    array_bytes = 19*1440+3744+3520
    required = array_bytes+chain+6696+16128+2**20
    group = dict(extra_bytes=8808, disk_bytes=139096)
    t["plan"].update(nz=3, ne=5, nk=2, step=a["step"], shift=shift, voltage=t["voltage"], periods=5,
                     modes=0, history=0, chain_bytes=chain, classes=2, lengths=[2, 3], matrix=1440,
                     kernel_bytes=6696, required_bytes=required, group_start=group)
    t["storage"] = dict(matrix=1440, history=0, required_bytes=array_bytes+chain+1776, kernel_bytes=1776)
    disk = (free if save else 1)*76032+6696+2**24+2048*14+(steps+free)*(2**15+384)
    t["environment"] = dict(julia_threads=1, required_memory_bytes=required+8808, required_disk_bytes=disk+139096)
    work = dict(used_n=files["n"], used_p=files["p"], used_U=files["U"], L=np.zeros_like(files["n"]),
                P=np.zeros_like(files["n"]), G=np.zeros_like(files["n"]), face_current=np.zeros((4, 5, 2)))
    for e, k in np.ndindex(5, 2):
        _dense(t, work, e, k)
    folder = root
    if save and free > 1:
        folder = root/"free_1"
        folder.mkdir()
    meta = {key: _raw(folder/(key+".bin"), x) for key, x in work.items()}
    t["mode_files"] = meta if free == 1 and not prepare else {}
    if save:
        t["free_files"] = [meta] if free > 1 else []
    return root, t, (old, fresh)


def _check(root, t, source):
    return verify_group_start(root, t, read_kernels(root, t), source=source)


@pytest.mark.parametrize("sign", [-1, 0, 1])
@pytest.mark.parametrize("shift,want,fraction", [(2, 1.2, 1), (-2, .8, .01), (2, 1., .3)])
def test_group_transfer_both_directions_and_neutral_control(tmp_path, sign, shift, want, fraction):
    root, t, source = _start(tmp_path, shift=shift, sign=sign, want=want, fraction=fraction)
    report = _check(root, t, source)
    json.dumps(report, allow_nan=False)
    assert report["a"] == 1 and report["b"] == 2 and report["sign"] == sign
    assert report["groups"] == 2 and report["graph_verified"] and not report["convergence_assessed"]
    assert report["first_free_verified"] and report["first_charge_error"] < 1.e-14
    assert report["I_before"] == pytest.approx(want) and report["I_start"] == pytest.approx(1.)
    assert report["start"][0]-report["base"][0] == pytest.approx(sign*report["t"], abs=1.e-12)
    assert report["start"][1]-report["base"][1] == pytest.approx(-sign*report["t"], abs=1.e-12)
    assert report["source_verified"] and report["response"]["source_verified"]
    parent = _check(root, t, None)
    assert parent["graph_verified"] and parent["first_free_verified"] and not parent["source_verified"]
    assert not parent["response"]["source_verified"] and parent["final_gamma_error"] is None


@pytest.mark.parametrize("prepare,save", [(False, False), (False, True), (True, False)])
def test_first_saved_free_and_preparation_are_separate(tmp_path, prepare, save):
    root, t, source = _start(tmp_path, free=2, prepare=prepare, save=save)
    report = _check(root, t, source)
    assert report["first_free_after_preparation"] is prepare
    assert report["first_free_verified"] is save
    if save:
        rec = t["free_files"][0]
        old = rec["used_p"]
        rec["used_p"] = rec["used_n"]
        with pytest.raises(ValueError, match="first free p"):
            _check(root, t, source)
        rec["used_p"] = old
        folder = root/"free_1"
        l = _get(folder, rec, "L")
        # Номер один получает заряд от номера два при том же полном числе.
        l[0, 0, 0, 0] += .01
        l[0, 0, 1, 0] -= .01
        rec["L"] = _raw(folder/"L.bin", l)
        with pytest.raises(ValueError, match="first charges"):
            _check(root, t, source)
    initial = (t["preparation"] or t["checks"])[0]
    initial["metrics"]["I"] += 1.e-6
    with pytest.raises(ValueError, match="first number"):
        _check(root, t, source)


@pytest.fixture(scope="module")
def reference(tmp_path_factory):
    return _start(tmp_path_factory.mktemp("signed"), prepare=True)


@pytest.mark.parametrize("case", [
    "a", "b", "bounds", "fraction", "option", "sign", "count", "shift", "used", "start_fraction",
    "save_history", "radial_rule", "offset", "mass_order", "quadrature", "accelerator", "dispersion",
    "model", "pairs", "operator", "missing", "extra", "integer", "labels", "stride", "support", "mutual",
    "rings", "sizes", "edges", "collision", "final", "capacity", "amount", "sum", "H", "t", "direction",
    "gamma", "delta", "stage",
    "memory", "disk", "double", "buffer", "shape", "files", "extra_file", "U", "mu", "parent", "kernels"])
def test_changed_record_cannot_pass_even_after_resealing(reference, case):
    root, original, source = reference
    t, source = deepcopy((original, source))
    old, _ = source
    req, g, env, p = t["request"], t["groups"], t["environment"], t["plan"]
    q, witness = req["group_start"], t["group_start"]
    h, f = witness["info"], witness["files"]
    if case in ("a", "sign", "fraction"):
        q[case] = True
    elif case == "b":
        q["b"] = 1
    elif case == "bounds":
        h["b"] = q["b"] = 3
    elif case == "option":
        q["other"] = 0
    elif case == "count":
        h["groups"] = 1
    elif case == "shift":
        req["shift"] = -2
    elif case == "used":
        t["restart_mode"] = "used"
    elif case in ("start_fraction", "save_history", "radial_rule", "offset", "mass_order"):
        req[case] = dict(start_fraction=.5, save_history=True, radial_rule="gauss", offset=True, mass_order=2)[case]
    elif case in ("quadrature", "accelerator", "dispersion"):
        req[case] = dict(quadrature="adaptive", accelerator="block", dispersion="truncated")[case]
    elif case == "model":
        t["model"] = _model("M2")
        req["model"] = "M2"
    elif case == "pairs":
        req["check_pairs"] = t["iteration"]["check_pairs"] = False
    elif case == "operator":
        t["operator"]["group_start"] = q
    elif case == "missing":
        del t["group_start"]
    elif case == "extra":
        witness["label"] = 3
    elif case == "integer":
        h["fraction"] = 1
    elif case == "labels":
        h["labels"] = [2, 1, 2, 1, 2]
        g["labels"] = [2, 1]
    elif case == "stride":
        g["stride"] = -2
    elif case == "support":
        g["transfers"][1]["covariance_weight"] *= 1.01
    elif case == "mutual":
        g["transfers"][1]["mutual"] = False
    elif case == "rings":
        g["rings"]["split"] = True
    elif case == "sizes":
        g["sizes"].reverse()
    elif case == "edges":
        g["transfers"][0]["observed_edges"] = 1
    elif case == "collision":
        g["errors"]["pair_rows"]["group"] = 1
    elif case == "final":
        g["charge"][0] += 1.e-11
    elif case in ("capacity", "amount", "t"):
        h[case] += 1.e-7
    elif case == "sum":
        h["before"][0] += .001
    elif case == "H":
        h["H"][int(np.argmax(h["H"]))] += .001
    elif case == "direction":
        h["sign"] = q["sign"] = -1
    elif case == "gamma":
        h["gamma_error"] = 2.e-15
    elif case == "delta":
        h["group_error"] += 1.e-15
    elif case == "stage":
        req["prepare"] = t["iteration"]["prepare"] = "transfer_newton"
    elif case in ("memory", "disk"):
        env["required_"+case+"_bytes"] -= 1
    elif case == "double":
        p["required_bytes"] += h["extra_bytes"]
        env["required_memory_bytes"] += h["extra_bytes"]
    elif case == "buffer":
        h["extra_bytes"] += 1
        p["group_start"]["extra_bytes"] += 1
        env["required_memory_bytes"] += 1
    elif case == "shape":
        f["n"]["shape"][-2:] = [2, 5]
    elif case == "files":
        f["n"]["sha256"] = f["p"]["sha256"]
    elif case == "extra_file":
        f["G"] = f["n"]
    elif case == "U":
        old["mode_files"]["fresh_U"] = dict(f["U"], sha256="d"*64)
    elif case == "mu":
        old["mu"] += 1.e-6
    elif case == "parent":
        old["shift"] = 1
    elif case == "kernels":
        old["kernel_witness"]["LO"]["shifts"] = [2]
    with pytest.raises(ValueError, match="group|SHA-256"):
        _check(root, t, source)


def test_resealed_binary_files_and_unchanged_width(tmp_path):
    root, t, source = _start(tmp_path, prepare=True)
    folder, meta = root/"group_start", t["group_start"]["files"]
    n, p = (_get(folder, meta, name) for name in ("n", "p"))
    for i, j in ((1, 2), (1, 1)):
        x = n.copy()
        x[i, j, -1, 1] += 1.e-280j
        meta["n"] = _raw(folder/"n.bin", x)
        with pytest.raises(ValueError, match="diagonal"):
            _check(root, t, source)
    x = n.copy()
    x[0, 0, 1, 0] += 1.e-6
    meta["n"] = _raw(folder/"n.bin", x)
    with pytest.raises(ValueError, match="width"):
        _check(root, t, source)
    n[0, 0, 1, 0], p[0, 0, 1, 0] = p[0, 0, 1, 0], n[0, 0, 1, 0]
    meta["n"], meta["p"] = _raw(folder/"n.bin", n), _raw(folder/"p.bin", p)
    for prior in (source, None):
        with pytest.raises(ValueError, match="group response"):
            _check(root, t, prior)


def test_new_active_channel_joins_the_two_groups(tmp_path):
    root, t, source = _start(tmp_path, prepare=True)
    path = root/"kernels"/"LO_covariance.bin"
    t["kernel_witness"]["LO"]["covariance"] = _raw(path, np.full((3, 1, 1, 1), 1.e-99))
    source[0]["kernel_witness"] = deepcopy(t["kernel_witness"])
    with pytest.raises(ValueError, match="components"):
        _check(root, t, source)


def test_componentwise_covariance_must_be_nonnegative_even_if_trace_is_unchanged(tmp_path):
    root, t, source = _start(tmp_path, prepare=True)
    path = root/"kernels"/"acoustic_covariance.bin"
    values = np.array([-.125, 1., 2.125]).reshape((3, 1, 1, 1))
    t["kernel_witness"]["acoustic"]["covariance"] = _raw(path, values)
    source[0]["kernel_witness"] = deepcopy(t["kernel_witness"])
    with pytest.raises(ValueError, match="kernel measure"):
        _check(root, t, source)


def test_first_response_resolves_the_sign_below_the_charge_tolerance(tmp_path):
    root, t, source = _start(tmp_path, fraction=1.e-11)
    info = t["group_start"]["info"]
    assert 0. < info["t"] < 1.e-10
    _check(root, t, source)
    meta = t["mode_files"]
    l = _get(root, meta, "L")
    a = t["axes"]
    dose = 2.*info["t"]*(2.*np.pi*a["target_dimless"])/(a["spin"]*a["wk"][0]*a["step"])
    l[0, 0, 0, 0] -= dose
    l[0, 0, 1, 0] += dose
    meta["L"] = _raw(root/"L.bin", l)
    with pytest.raises(ValueError, match="first direction"):
        _check(root, t, source)


def test_subdivision_keeps_coarse_workspace_count():
    t, _, _, _ = _subcentres(3, shift=1, model="M3")
    t["configuration"] = dict(periods=3, qz_nodes=3)
    p = t["plan"]
    t["environment"]["julia_threads"] = 6
    p.update(modes=0, chain_bytes=280224, kernel_bytes=37776)
    t["storage"]["required_bytes"] = 100416+280224+1153536+2048
    p["required_bytes"] = 100416+280224+1153536+37776+16128+2**20
    kernels = {name: Kernel([1, 1], [d], [1.], [1.], np.ones((3, 1, 1, 1)), None)
               for name, d in (("LO", 6), ("acoustic", 0))}
    _base_plan(t, kernels)
    # При шести потоках и двух исходных классах по кольцам буферов по-прежнему два.
    for obj, key in ((p, "chain_bytes"), (p, "required_bytes"), (t["storage"], "required_bytes")):
        obj[key] += 4*(84816+3888)
    with pytest.raises(ValueError, match="chain budget"):
        _base_plan(t, kernels)


def test_offgrid_cost_is_based_on_actual_axes():
    t, original, centres, transfer = _subcentres(3)
    t["request"]["group_start"] = dict(a=1, b=2, sign=1, fraction=.01)
    t["plan"]["group_start"] = dict(extra_bytes=24328, disk_bytes=155096)
    env = t["environment"]
    env["required_disk_bytes"] += 155096
    env["required_memory_bytes"] += 24328
    report = verify_offgrid(t, original, centres=centres, transfer=transfer)
    assert report["factor"] == 3 and not report["coverage_verified"]
    t["plan"]["group_start"].update(extra_bytes=8808, disk_bytes=139096)
    env["required_disk_bytes"] += 139096-155096
    env["required_memory_bytes"] += 8808-24328
    with pytest.raises(ValueError, match="group_start plan"):
        verify_group_plan(t)
    with pytest.raises(ValueError, match="group_start plan"):
        verify_offgrid(t, original, centres=centres, transfer=transfer)


def test_legacy_input_cannot_hide_group_start(tmp_path):
    card, root = _point(tmp_path, 1)
    legacy = _read(root)
    verify_modular(card, root)
    folder = root/"group_start"
    folder.mkdir()
    with pytest.raises(ValueError, match="unexpected modular group_start"):
        verify_modular(card, root)
    folder.rename(root/"other")
    _publish(root, dict(legacy, group_start={}))
    with pytest.raises(ValueError, match="unexpected modular group_start"):
        verify_modular(card, root)
    t = _series(card, root)
    t["request"]["group_start"] = dict(a=1, b=2, sign=0, fraction=.01)
    raw = _toml(t["request"])
    card.write_bytes(raw)
    legacy.update(input_sha256=_sha(raw))
    with pytest.raises(ValueError, match="group_start request"):
        _inputs(card, legacy)


def _sealed_pair(tmp_path):
    """Малые каталоги только для проверки подпрограммы чтения рестарта."""
    root, t, (_, fresh) = _start(tmp_path)
    _, parent = _point(tmp_path, 0)
    _, template = _point(tmp_path, 2)
    old, child = _read(parent), _read(template)
    old.update({k: t[k] for k in ("mu", "model", "configuration", "passport", "axes", "operator", "kernel_witness")})
    old["channels"] = t["channels"] = {name: {} for name in t["kernel_witness"]}
    shutil.copytree(root/"kernels", parent/"kernels")
    for key, x in fresh.items():
        old["mode_files"][key] = _raw(parent/(key+".bin"), x)
    _publish(parent, old)
    for name in ("fresh_n", "fresh_p", "fresh_U", "current"):
        t["mode_files"][name] = child["mode_files"][name]
        shutil.copyfile(template/(name+".bin"), root/(name+".bin"))
    metrics = child["metrics"]
    child.update(t, metrics=metrics, previous_sha256=_sha((parent/"summary.toml").read_bytes()))
    metrics.update(I=t["group_start"]["info"]["I_start"], dyson=0., continuity_max=0.)
    profile = np.array([metrics["I"], 0., 0.])
    child["mode_files"]["profile"] = _raw(root/"profile.bin", profile)
    child.update(tail=0, steps=1)
    child["checks"][0].update(step=1, mode="free", metrics=metrics, tail=0,
                               failures=solver_failures(metrics, 2), profile=profile,
                               current=_get(root, child["mode_files"], "current"))
    _publish(root, child)
    return root, parent, _read(root)


@pytest.mark.parametrize("side", ["used", "fresh"])
def test_restart_checks_real_zero_then_does_not_repeat_transfer(tmp_path, side):
    field, zero, t = _sealed_pair(tmp_path)
    report = _restart(field, zero, t, kernels=read_kernels(field, t))
    assert report["input_verified"] and report["group_start"]["source_verified"]
    assert not report["fresh_matches_input"]["n"] and report["fresh_matches_input"]["U"]
    zero.rename(tmp_path/"archived")
    root = tmp_path/"repeat"
    root.mkdir()
    u = deepcopy(t)
    for part in (u, u["request"], u["plan"]):
        del part["group_start"]
    u.update(previous_sha256=_sha((field/"summary.toml").read_bytes()), restart_mode=side)
    for key in ("n", "p", "U"):
        u["mode_files"]["used_"+key] = t["mode_files"][side+"_"+key]
    link = _restart(root, field, u)
    assert "group_start" not in link and link["mode"] == side and link["input_verified"]
    assert not link["parent_group_start"]["source_verified"]
    assert link["parent_group_start"]["first_free_verified"]
    u["mode_files"]["used_p"] = t["mode_files"]["used_n"]
    with pytest.raises(ValueError, match="restart "+side+" p"):
        _restart(root, field, u)
