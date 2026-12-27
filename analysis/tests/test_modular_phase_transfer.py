"""Перенос полных фаз, контроль каждого источника и первой свободной пробы."""
from copy import deepcopy
from dataclasses import replace
import json
import math

import numpy as np
import pytest

from qcl_negf_results.modular import _inputs, _model, _restart, _saved_free, verify_modular
from qcl_negf_results.modular_history import solver_failures
from qcl_negf_results.modular_kernels import _groups, _thermal, read_kernels
from qcl_negf_results.modular_observables import _integrals, _poisson
from qcl_negf_results.modular_offgrid import verify_offgrid
from qcl_negf_results.modular_offgrid_replay import _differences
from qcl_negf_results.modular_phase_transfer import verify_phase_plan, verify_phase_transfer
from test_modular import _point, _publish, _read, _sha, _toml
from test_modular_fill_start import _get
from test_modular_green import _dense
from test_modular_kernels import _explicit, _raw
from test_modular_offgrid import _direct_dispersion, _point as _subcentres
from test_modular_phase_power import _reference


def _mean(values, s):
    result = np.zeros_like(values)
    for i, k, cell in np.ndindex(3, 2, values.shape[2]//s):
        total = 0.
        for j in range(cell*s, (cell+1)*s):
            total += float(values[i, i, j, k].real)
        result[i, i, cell*s:(cell+1)*s, k] = total/s
    return result


def _change(w, x, y):
    def norm(a):
        return math.fsum(w[k]*float(np.vdot(a[..., k], a[..., k]).real) for k in range(len(w)))

    return math.sqrt(norm(x-y)/max(norm(x), norm(y), np.finfo(float).tiny))


def _resources(t, kernels):
    # Две параллельные цепи по девять периодов, две опоры offgrid.
    plan = t["plan"]
    e = plan["ne"]
    matrix = 288*e
    extra = 12*(matrix+1440)+128*(e+5)*2*7+2**20
    record = 7*matrix+64*e+3*32+65536
    copies = t["iteration"]["free"]
    kernel = sum(op.covariance.nbytes for op in kernels.values())
    scratch = 8*(3*777+(54 if {"LO", "impurity", "IFR"}.intersection(kernels) else 0)
                 +(4 if "IFR" in kernels else 0))
    chain = 1200*e+84816+2*(84816+3888)
    buffers = (15+2*len(kernels))*matrix+288*(e+4*t["request"]["offgrid"])+16*e*44
    plan.update(modes=0, chain_bytes=chain, kernel_bytes=kernel+scratch,
                required_bytes=extra+buffers+chain+kernel+scratch+16128+2**20)
    t["storage"].update(kernel_bytes=kernel+1760, required_bytes=extra+buffers+chain+kernel+1760)
    cost = 2*matrix+24+1536*e+1024*e+4096
    plan["phase_power"] = dict(extra_bytes=cost, disk_bytes=0)
    disk = (copies+1)*record+76032+2**20+kernel+scratch+2**24+2048*(e+9)+copies*(32768+384)
    t["environment"] = dict(required_memory_bytes=plan["required_bytes"]+cost, additional_safe_bytes=2**30,
                            required_disk_bytes=disk, available_disk_bytes=2**30, julia_threads=3)


def _start(tmp_path, *, mode="mean", s=3, shift=1, model="M3", free=1):
    root, parent = tmp_path/"field", tmp_path/"previous"
    root.mkdir()
    parent.mkdir()
    area = root if free == 1 else root/"free_1"
    area.mkdir(exist_ok=True)
    t, _, _, _ = _subcentres(s, shift, model)
    t["request"].update(model=model, phase_start=mode, phase_power=True, free=free, save_free=free > 1)
    t["iteration"].update(free=free, blend=.5)
    t["operator"].update(backend="band", tails=0, phases=17)
    t.update(configuration=dict(periods=3, qz_nodes=3, bdd_periods=5),
             previous_sha256="b"*64, restart_mode="fresh", phase_power=dict(factor=s),
             preparation=[], steps=free, checks=[dict(mu=t["mu"], step=j+1, mode="free") for j in range(free)])
    directory = root/"kernels"
    directory.mkdir()
    for name in t["kernel_witness"]:
        group, pairs = _groups(t["model"], name, 2)
        offsets, emission, absorption = _thermal(t, name)
        covariance = np.ones((3, 1, len(offsets), pairs))
        t["kernel_witness"][name] = dict(group=group, shifts=offsets, emission=list(map(float, emission)),
                                         absorption=list(map(float, absorption)),
                                         covariance=_raw(directory/(name+"_covariance.bin"), covariance))
    kernels = read_kernels(root, t)
    _resources(t, kernels)
    old = deepcopy(t)
    for part in (old, old["plan"], old["request"]):
        part.pop("phase_start", None)
        part.pop("phase_power", None)
    old["environment"]["required_memory_bytes"] = old["plan"]["required_bytes"]
    old["mode_files"] = {}
    i, e, k = np.indices((3, 5*s, 2))
    n, p = (1.+i+4*e+8*k)/23., (3.+i+e**2+3*k)/29.
    n[0, :s, 1] = np.arange(s)*np.nextafter(0., 1.)
    p[1, s:2*s, 1] = np.arange(s)*2.**-90
    n[2, -s:, 1] = -0.
    if model in ("S0", "S2"):
        n[:, :, 0] = n[:, :, 1]
        p[:, :, 0] = p[:, :, 1]
    fresh = dict(fresh_U=np.array([.01, -.02, .03]))
    for name, diag in (("n", n), ("p", p)):
        x = np.zeros((3, 3, 5*s, 2), dtype=complex, order="F")
        for j in range(3):
            x[j, j].real = diag[j]
        fresh["fresh_"+name] = x
    new, used = {}, {}
    for key, x in fresh.items():
        name = key.removeprefix("fresh_")
        mean = name != "U" and mode in ("mean", "mean_"+name)
        new["used_"+name] = _mean(x, s) if mean else x.copy()
        old["mode_files"][key] = _raw(parent/(key+".bin"), x)
        used["used_"+name] = _raw(area/("used_"+name+".bin"), new["used_"+name])
    t["mode_files"] = used if free == 1 else {"used_U": {"sha256": "1"*64}}
    if free > 1:
        t["free_files"] = [used]+[{} for _ in range(free-2)]
    a, b = fresh["fresh_n"], fresh["fresh_p"]
    c, d = new["used_n"], new["used_p"]
    w = t["axes"]["wk"]
    change = dict(n=_change(w, a, c), p=_change(w, b, d), width=_change(w, a+b, c+d))
    t["phase_start"] = dict(mode=mode, factor=s, ne=5*s, shift=s*shift, source=deepcopy(old["mode_files"]),
                            files=deepcopy(used), changes=change)
    return root, t, (old, fresh), kernels


def _check(root, t, source, kernels):
    return verify_phase_transfer(root, t, source=source, kernels=kernels)


@pytest.mark.parametrize("s,shift,free,model", [(3, 1, 1, "M3"), (5, -1, 2, "M5"), (15, 1, 3, "M8"),
                                                 (3, -1, 1, "S0"), (5, 1, 2, "S2")])
@pytest.mark.parametrize("mode", ["resolved", "mean", "mean_n", "mean_p"])
def test_witness_and_first_free_step(tmp_path, s, shift, free, model, mode):
    root, t, source, kernels = _start(tmp_path, mode=mode, s=s, shift=shift, free=free, model=model)
    response = _check(root, t, source, kernels)
    assert response == json.loads(json.dumps(response, allow_nan=False))
    assert response["mode"] == mode and response["factor"] == s
    assert response["source_verified"] and response["first_free_verified"]
    assert response["measured_changes"] == pytest.approx(t["phase_start"]["changes"], rel=2.e-15)
    assert max(response["integral_relative"].values()) <= 8*s*np.finfo(float).eps
    assert not response["coverage_verified"]
    assert (response["changes"]["n"] > 0) == (mode in ("mean_n", "mean"))
    assert (response["changes"]["p"] > 0) == (mode in ("mean_p", "mean"))
    assert (response["changes"]["width"] > 0) == (mode != "resolved")
    parent = _check(root, t, None, kernels)
    assert parent["first_free_verified"] and not parent["source_verified"]
    assert parent["measured_changes"] is parent["integral_relative"] is None


def test_four_distinct_widths_and_unchanged_potential(tmp_path):
    states = []
    for mode in ("resolved", "mean", "mean_n", "mean_p"):
        sub = tmp_path/mode
        sub.mkdir()
        root, t, source, kernels = _start(sub, mode=mode)
        _check(root, t, source, kernels)
        states.append(tuple(_get(root, t["mode_files"], "used_"+key) for key in ("n", "p", "U")))
    for i, (n, p, u) in enumerate(states):
        for other_n, other_p, other_u in states[:i]:
            assert np.array_equal(u, other_u)
            assert not np.array_equal(n+p, other_n+other_p)


def test_power_only_also_supports_a_seed(tmp_path):
    root, t, _, kernels = _start(tmp_path, mode="resolved")
    for key in ("phase_start", "previous_sha256", "restart_mode"):
        t.pop(key)
    del t["request"]["phase_start"]
    assert verify_phase_plan(t) == t["plan"]["phase_power"]
    assert _restart(root, None, t, kernels=kernels) is None


def test_do_not_downgrade_to_old_point_without_options(tmp_path):
    card, root = _point(tmp_path, 1)
    legacy = _read(root)
    verify_modular(card, root)
    for key in ("phase_power", "phase_start"):
        req = dict(schema="qcl-modular-input/v1", model="M3", base="base/equilibrium.toml", shift=1)
        req[key] = True if key == "phase_power" else "mean"
        card.write_bytes(_toml(req))
        legacy["input_sha256"] = _sha(card.read_bytes())
        with pytest.raises(ValueError, match="phase request"):
            _inputs(card, legacy)
        with pytest.raises(ValueError, match="phase option"):
            _check(root, dict(legacy, **{key: {}}), None, None)
        folder = root/key
        folder.mkdir()
        with pytest.raises(ValueError, match="phase directory"):
            _check(root, legacy, None, None)
        folder.rmdir()


@pytest.fixture(scope="module")
def original(tmp_path_factory):
    return _start(tmp_path_factory.mktemp("phase"), model="M5", free=2)


@pytest.mark.parametrize("case", [
    "false", "integer", "missing", "no_plan", "orphan", "operator", "iteration", "plan", "storage",
    "wrong_mode", "typo", "no_power", "old", "group_start", "start_fraction", "save_history", "radial_rule",
    "adaptive", "steps", "prepare", "check_pairs", "mass_order", "offset", "accelerator", "model",
    "tails", "backend", "save_free", "missing_first", "missing_check", "wrong_factor", "coarse_axis",
    "parent_factor", "parent_field", "parent_axis", "parent_mu", "parent_U", "parent_kernel", "parent_SHA",
    "used", "first_mu", "wrong_step", "wrong_shape", "unlisted", "missing_source", "unexpected_file",
    "extra", "disk", "double", "short_memory", "short_disk", "chain", "kernel", "partner", "mem_type",
    "cost_type", "headroom", "space", "ref_flag", "ne", "shift", "factor", "extra_norm", "negative_norm",
    "n", "p", "width"])
def test_mixed_requests_plans_or_resealed_sources(original, case):
    root, initial, source, kernels = original
    t, source = deepcopy((initial, source))
    old, _ = source
    info, req, plan = t["phase_start"], t["request"], t["plan"]
    env, cost = t["environment"], plan["phase_power"]
    if case == "false":
        req["phase_power"] = False
    elif case == "integer":
        req["phase_power"] = 1
    elif case == "missing":
        t.pop("phase_start")
    elif case == "no_plan":
        plan.pop("phase_power")
    elif case == "orphan":
        req.pop("phase_start")
    elif case in ("operator", "iteration", "plan", "storage"):
        t[case]["phase_start"] = "mean"
    elif case == "wrong_mode":
        info["mode"] = "resolved"
    elif case == "typo":
        info["mode"] = req["phase_start"] = "Mean"
    elif case == "no_power":
        for part in (req, t, plan):
            del part["phase_power"]
    elif case == "old":
        del t["request"]
    elif case in ("group_start", "start_fraction", "save_history", "radial_rule"):
        req[case] = dict(group_start={}, start_fraction=.5, save_history=True, radial_rule="gauss")[case]
    elif case == "adaptive":
        req["quadrature"] = t["operator"]["quadrature"] = "adaptive"
    elif case in ("steps", "prepare", "check_pairs", "accelerator"):
        req[case] = t["iteration"][case] = dict(steps=1, prepare="charge", check_pairs=False, accelerator="block")[case]
    elif case == "mass_order":
        req["mass_order"] = 4
    elif case == "offset":
        req["offset"] = True
    elif case == "model":
        req["model"] = "M9"
        t["model"] = _model("M9")
    elif case in ("tails", "backend"):
        req[case] = t["operator"][case] = 1 if case == "tails" else "direct"
    elif case == "save_free":
        req["save_free"] = False
        del t["free_files"]
    elif case == "missing_first":
        t["free_files"].clear()
    elif case == "missing_check":
        t["checks"].pop()
    elif case == "wrong_factor":
        req["offgrid"] += 2
    elif case == "coarse_axis":
        plan["offgrid"]["step"] *= .5
    elif case == "parent_factor":
        old["request"]["offgrid"] = 5
    elif case == "parent_field":
        old["shift"] *= -1
    elif case == "parent_axis":
        old["axes"]["wk"].reverse()
    elif case == "parent_mu":
        old["mu"] += .001
    elif case == "parent_U":
        source[1]["fresh_U"][0] += .001
    elif case == "parent_kernel":
        old["kernel_witness"]["acoustic"]["shifts"][1] = 1
    elif case == "parent_SHA":
        old["mode_files"]["fresh_p"]["sha256"] = "e"*64
    elif case == "used":
        t["restart_mode"] = "used"
    elif case == "first_mu":
        t["checks"][0]["mu"] += 1.e-6
    elif case == "wrong_step":
        info["files"]["used_U"] = t["mode_files"]["used_U"]
    elif case == "wrong_shape":
        info["source"]["fresh_p"]["shape"][-2:] = [2, 15]
    elif case == "unlisted":
        info["source"]["fresh_n"]["sha256"] = "z"*64
    elif case == "missing_source":
        del info["source"]["fresh_U"]
    elif case == "unexpected_file":
        info["files"]["G"] = info["files"]["used_n"]
    elif case == "extra":
        cost["extra_bytes"] -= 1
        env["required_memory_bytes"] -= 1
    elif case == "disk":
        cost["disk_bytes"] = 1
        env["required_disk_bytes"] += 1
    elif case == "double":
        plan["required_bytes"] += cost["extra_bytes"]
        env["required_memory_bytes"] += cost["extra_bytes"]
    elif case == "short_memory":
        env["required_memory_bytes"] -= 1
    elif case == "short_disk":
        env["required_disk_bytes"] -= 1
    elif case == "chain":
        plan["chain_bytes"] -= 1
    elif case == "kernel":
        plan["kernel_bytes"] += 1
        env["required_disk_bytes"] += 1
    elif case == "partner":
        t["kernel_witness"]["LO"]["shifts"][0] -= 1
    elif case == "mem_type":
        env["required_memory_bytes"] *= 1.
    elif case == "cost_type":
        cost["disk_bytes"] = False
    elif case == "headroom":
        env["additional_safe_bytes"] = env["required_memory_bytes"]-1
    elif case == "space":
        env["available_disk_bytes"] = env["required_disk_bytes"]-1
    elif case == "ref_flag":
        info["source"]["fresh_n"]["averaged"] = False
    elif case in ("ne", "shift", "factor"):
        info[case] = t["plan"]["offgrid"].get(case, 1) if case != "factor" else 1
    elif case == "extra_norm":
        info["changes"]["relative"] = 0.
    elif case == "negative_norm":
        info["changes"]["n"] = -1.e-90
    else:
        info["changes"][case] *= 1.000001
    with pytest.raises(ValueError):
        _check(root, t, source, kernels)


@pytest.mark.parametrize("mode,case", [
    ("mean", "one_cell"), ("mean", "rotate_cells"), ("mean_n", "frozen_width"), ("mean_p", "copy"),
    ("resolved", "wrong_sign"), ("mean", "negative"), ("mean", "imaginary"), ("mean_n", "offdiagonal"),
    ("mean", "signed_zero"), ("mean_n", "wrong_U"), ("mean", "subnormal"), ("mean", "last_bit"),
    ("mean", "stale"), ("mean", "zero_width"), ("mean", "flat"), ("mean", "discarded_parent")])
def test_changed_first_files_even_after_resealing(tmp_path, mode, case):
    root, t, source, kernels = _start(tmp_path, mode=mode, free=2)
    folder, meta = root/"free_1", t["free_files"][0]
    n, p, u = (_get(folder, meta, "used_"+key) for key in ("n", "p", "U"))
    if case == "one_cell":
        n[0, 0, 0, 0] += .01
        n[0, 0, 1, 0] -= .01
    elif case == "rotate_cells":
        n = np.roll(n, 3, axis=2)
    elif case == "frozen_width":
        p = source[1]["fresh_n"]+source[1]["fresh_p"]-n
    elif case == "copy":
        p = source[1]["fresh_p"].copy()
    elif case == "wrong_sign":
        n[2, 2, -1, 1] = 0.
    elif case == "negative":
        p[0, 0, :3, 0] = -1.e-200
    elif case == "imaginary":
        n[0, 0, :3, 0] += 1.e-250j
    elif case == "offdiagonal":
        p[1, 0, 1, 1] += 1.e-280
    elif case == "signed_zero":
        n[1, 0, 1, 1] = -0.
    elif case == "wrong_U":
        u[:] = u[::-1]
    elif case == "subnormal":
        n[0, 0, :3, 1] = 0.
    elif case == "last_bit":
        n[0, 0, :3, 0].real = np.nextafter(n[0, 0, :3, 0].real, np.inf)
    elif case == "stale":
        n[1, 1, 0, 0] += .01
    elif case == "zero_width":
        n[1, 1, :3, 1] = p[1, 1, :3, 1] = 0.
    elif case == "flat":
        n[1, 1, 0, 0] += .01
        source = None
    elif case == "discarded_parent":
        p[0, 0, :3, 0] += 1.e-8
        # Без исходного предка проверяется лишь постоянство среднего.
        source = None
    for key, x in (("used_n", n), ("used_p", p), ("used_U", u)):
        record = _raw(folder/(key+".bin"), x)
        if case != "stale":
            meta[key] = record
    t["phase_start"]["files"] = deepcopy(meta)
    if case == "discarded_parent":
        report = _check(root, t, source, kernels)
        assert not report["source_verified"] and report["measured_changes"] is None
    else:
        with pytest.raises(ValueError):
            _check(root, t, source, kernels)


def test_offgrid_keeps_all_controls_when_power_is_on(tmp_path):
    root, t, _, _ = _start(tmp_path)
    _, original, centres, transfer = _subcentres(3, 1, "M3")
    result = verify_offgrid(t, original, centres=centres, transfer=transfer)
    assert result["factor"] == 3 and result["partners"]["LO"] == [6]
    t["plan"]["phase_power"]["extra_bytes"] += 1
    with pytest.raises(ValueError, match="phase_power budget"):
        verify_offgrid(t, original, centres=centres, transfer=transfer)
    t["plan"]["phase_power"]["extra_bytes"] -= 1
    transfer["used_n"][0, 0, -1, 1] += .02
    with pytest.raises(ValueError, match="transfer used_n"):
        verify_offgrid(t, original, centres=centres, transfer=transfer)


def _signed_step(t, used, kernels, *, power=False, dense=False):
    """Малый пример для стыков читателя, с прямой инверсией только при dense."""
    ne = t["axes"]["ne"]
    unit = np.eye(3, dtype=complex)[:, :, None, None]*np.ones((ne, 2))
    l = unit*(.25+.012*np.arange(ne)[:, None]+.025*np.arange(2))
    files = dict(used, L=l, P=unit-l, G=-.5j*unit, face_current=np.zeros((4, ne, 2)))
    if dense and ne == 5:
        for e, k in np.ndindex(5, 2):
            _dense(t, files, e, k)
    elif dense:
        # На повторённой паре интеграл по исходной ячейке равен сумме
        # трёх интегралов. Обращаем полную цепь 27×27 на каждой фазе.
        a = dict(t["axes"], ne=5, step=t["plan"]["offgrid"]["step"], en=t["axes"]["en"][1::3])
        coarse = dict(t, shift=1, voltage=a["step"], axes=a)
        for j in range(3):
            part = {key: x[..., j::3, :] if x.ndim > 1 else x for key, x in files.items()}
            for e, k in np.ndindex(5, 2):
                _dense(coarse, part, e, k, phase=(j-1)/3.)
    if power:
        # Эталон произведений перечисляет каждое событие отдельно.
        _reference(t, files, kernels)
    files.update(fresh_n=np.zeros_like(l), fresh_p=np.zeros_like(l))
    t["channels"] = {}
    for key, op in kernels.items():
        n, p, row = _explicit(t, l, files["P"], vars(op), op.covariance, None)
        files["fresh_n"] += n
        files["fresh_p"] += p
        for name in ("absorption_power", "emission_power", "power"):
            row["pairs"][name] *= op.shifts[0]
        t["channels"][key] = row
    # Остальные сводки здесь нужны только для сквозного чтения описи.
    profile, flow, metrics, window = _integrals(t, files, np.eye(3))
    du, gauss = _poisson(t["passport"], used["used_U"], profile)
    files.update(profile=profile, current=np.asarray(flow["current"]), fresh_U=used["used_U"]+du)
    current, widths = files["current"], np.diff(t["axes"]["faces_nm"])
    mean = widths @ (current[:-1]+current[1:])/(2*sum(widths))
    metrics.update(rP=gauss["r_P"], mean=gauss["mean"], dU=gauss["delta_U"], current_mean=mean,
                   dyson=0., continuity_max=0.)
    t.update(metrics=metrics, window=dict(by_ring=window, trace=3., variation=0.))
    return files


def _write_files(root, files):
    root.mkdir(exist_ok=True, parents=True)
    return {key: _raw(root/(key+".bin"), array) for key, array in files.items()}


def _anchors(root, t, files, kernels):
    centre = {key: x[:, :, 1::3, :] if x.ndim == 4 else x for key, x in files.items() if key.startswith("used_")}
    copied = {key: x.repeat(3, axis=2) if x.ndim == 4 else x for key, x in centre.items()}
    coords = dict(t["axes"], ne=5, step=t["plan"]["offgrid"]["step"], en=t["axes"]["en"][1::3])
    small = dict(t, shift=1, voltage=coords["step"], axes=coords)
    point = dict(t)
    a = _signed_step(small, centre, {key: replace(op, shifts=[op.shifts[0]//3]) for key, op in kernels.items()})
    b = _signed_step(point, copied, kernels)
    t["offgrid_resources"] = dict(seconds=0., bytes=0, gc_seconds=0., compile_seconds=0.)
    for name, metadata, data in (("centres", small, a), ("transfer", point, b)):
        t["offgrid_files"][name] = _write_files(root/"offgrid"/name, data)
        t["offgrid_controls"][name] = {key: metadata[key] for key in ("metrics", "channels", "window")}
    fine = point["metrics"]["fresh"]
    t["offgrid"] = dict(dispersion=_direct_dispersion(t, files, b),
                        integral=_differences(t["axes"], a, b, 3, fine-small["metrics"]["fresh"]),
                        sources=_differences(t["axes"], b, files, 1, t["metrics"]["fresh"]-fine))


def _template(tmp_path):
    _, base = _point(tmp_path, 1)
    t = _read(base)
    material = tmp_path/"base/equilibrium.toml"
    material.write_bytes(material.read_bytes()+b"bdd_periods=5\n")
    t["configuration"]["bdd_periods"] = 5
    t["passport"]["resolved_physics"]["physical"]["position_origin"] = "0.3e-9 m"
    t["base_sha256"] = _sha(material.read_bytes())
    fine, _, _, _ = _subcentres(3, 1, "M3")
    for key in ("plan", "storage", "operator", "offgrid_files", "offgrid_controls", "iteration"):
        t[key] = fine[key]
    a = t["axes"]
    h = a["step"]
    t["plan"]["offgrid"]["step"] = h
    t["plan"].update(step=h/3, voltage=3*(h/3))
    en = np.asarray(a["en"])[:, None]+np.array([-1., 0., 1.])*h/3
    a.update(ne=15, en=en.ravel().tolist(), step=h/3)
    t.update(shift=3, voltage=t["plan"]["voltage"], preparation=[], tail=0)
    t["operator"].update(backend="band", phases=17, tails=0)
    t["iteration"].update(blend=.5)
    return t


def _signed(tmp_path, template, label, parent=None, *, mode=None, side="fresh", free=1, dense_first=False,
            power=True):
    """Записать описи, обе опоры и каждую пару на фазах одного поля."""
    t = deepcopy(template)
    root, card = tmp_path/label, tmp_path/(label+".toml")
    area = root/"kernels"
    area.mkdir(parents=True)
    t.update(kernel_witness={}, channels={"LO": {}, "acoustic": {}}, checks=[], steps=free)
    t["iteration"]["free"] = free
    t["request"] = dict(schema="qcl-modular-input/v1", model="M3", base="base/equilibrium.toml",
                        offgrid=3, shift=1, free=free, save_free=free > 1, phase_power=True)
    for name in t["channels"]:
        shifts, em, ab = _thermal(t, name)
        covariance = _raw(area/(name+"_covariance.bin"), np.full((3, 1, 1, 1), .08))
        t["kernel_witness"][name] = dict(group=[1, 1], shifts=shifts, emission=em, absorption=ab, covariance=covariance)
    kernels = read_kernels(root, t)
    _resources(t, kernels)
    if not power:
        del t["request"]["phase_power"]
        t["plan"].pop("phase_power")
        t["environment"]["required_memory_bytes"] = t["plan"]["required_bytes"]
    if parent is None:
        unit = np.eye(3, dtype=complex)[:, :, None, None]*np.ones((15, 2))
        used = dict(used_n=.2*unit, used_p=.3*unit, used_U=np.zeros(3))
    else:
        t.update(previous_sha256=_sha((parent/"summary.toml").read_bytes()), restart_mode=side)
        old = _read(parent)["mode_files"]
        used = {"used_"+key: _get(parent, old, side+"_"+key) for key in ("n", "p", "U")}
        if mode:
            t["request"]["phase_start"] = mode
            x, y = used["used_n"], used["used_p"]
            n = _mean(x, 3) if mode in ("mean", "mean_n") else x
            p = _mean(y, 3) if mode in ("mean", "mean_p") else y
            used.update(used_n=n, used_p=p)
            w = t["axes"]["wk"]
            changes = dict(n=_change(w, x, n), p=_change(w, y, p), width=_change(w, x+y, n+p))
            t["phase_start"] = dict(mode=mode, ne=15, shift=3, factor=3, changes=changes,
                                    source={name: row for name, row in old.items() if name.startswith("fresh_")})
    card.write_bytes(_toml(t["request"]))
    t["input_sha256"] = _sha(card.read_bytes())
    for i in range(1, free+1):
        files = _signed_step(t, used, kernels, power=power and i == free, dense=dense_first and i == 1)
        rec = _write_files(root if i == free else root/f"free_{i}", files)
        if i == free:
            t["mode_files"] = rec
        else:
            t.setdefault("free_files", []).append(rec)
        if mode and i == 1:
            t["phase_start"]["files"] = {name: rec[name] for name in used}
        m = t["metrics"]
        t["checks"].append(dict(step=i, mode="free", mu=t["mu"], profile=files["profile"],
                                current=files["current"], metrics=m, failures=solver_failures(m, 3), tail=0))
        used = {"used_"+key: files["fresh_"+key] for key in ("n", "p", "U")}
    _anchors(root, t, files, kernels)
    _publish(root, t)
    return card, root


def test_signed_phase_replay_retains_both_anchors_and_all_free_steps(tmp_path):
    template = _template(tmp_path)
    card, parent = _signed(tmp_path, template, "original")
    assert verify_modular(card, parent)["phase_power"]["status"] == "checked"
    card, root = _signed(tmp_path, template, "averaged", parent, mode="mean_n", free=2)
    result = verify_modular(card, root, restart=parent)
    info = result["restart"]["phase_start"]
    assert info["mode"] == "mean_n" and info["source_verified"] and info["measured_changes"]["p"] == 0.
    assert result["offgrid_replay"]["checked_arrays"] == 24
    assert result["history"]["matrix_steps_checked"] == 2 and result["phase_power"]["status"] == "checked"
    assert result["restart"]["fresh_matches_input"] == dict(n=False, p=True, U=True)
    assert "parent_phase_power_unverified" in result["unverified"]
    parent.rename(tmp_path/"archived")
    for side in ("used", "fresh"):
        child_card, child = _signed(tmp_path, template, side, root, side=side)
        repeat = verify_modular(child_card, child, restart=root)
        assert "phase_start" not in repeat["restart"]
        assert repeat["restart"]["parent_phase_start"]["source_verified"] is False
        assert "parent_phase_start_source" in repeat["unverified"]
        assert repeat["restart"]["mode"] == side and repeat["restart"]["input_verified"]


def test_signed_resealed_phase_inputs_and_parent_power(tmp_path):
    template = _template(tmp_path)
    _, parent = _signed(tmp_path, template, "original")
    card, root = _signed(tmp_path, template, "averaged", parent, mode="mean", free=2)
    original = _read(root)
    t = deepcopy(original)
    t["phase_start"]["source"]["fresh_p"]["sha256"] = "e"*64
    _publish(root, t)
    with pytest.raises(ValueError, match="phase_start parent"):
        verify_modular(card, root, restart=parent)
    folder = root/"free_1"
    t = deepcopy(original)
    rec = t["free_files"][0]
    n = _get(folder, rec, "used_n")
    rec["used_n"] = _raw(folder/"used_n.bin", np.roll(n, 3, axis=2))
    t["phase_start"]["files"]["used_n"] = rec["used_n"]
    _publish(root, t)
    with pytest.raises(ValueError, match="phase_start mean n"):
        verify_modular(card, root, restart=parent)
    _raw(folder/"used_n.bin", n)
    t = deepcopy(original)
    rec = t["free_files"][0]
    p = _get(folder, rec, "fresh_p")
    rec["fresh_p"] = _raw(folder/"fresh_p.bin", p*1.001)
    _publish(root, t)
    with pytest.raises(ValueError, match="free chain p"):
        verify_modular(card, root, restart=parent)
    _raw(folder/"fresh_p.bin", p)
    old = _read(parent)
    old["phase_power"]["used"]["delta"] += 1.
    _publish(parent, old)
    original["previous_sha256"] = _sha((parent/"summary.toml").read_bytes())
    _publish(root, original)
    with pytest.raises(ValueError, match="phase power"):
        verify_modular(card, root, restart=parent)


def test_parent_without_power_and_resolved_equals_plain_fresh(tmp_path):
    template = _template(tmp_path)
    old_card, parent = _signed(tmp_path, template, "original", power=False)
    assert "phase_power" not in verify_modular(old_card, parent)
    card, resolved = _signed(tmp_path, template, "resolved", parent, mode="resolved")
    ordinary, plain = _signed(tmp_path, template, "plain", parent)
    a = verify_modular(card, resolved, restart=parent)
    b = verify_modular(ordinary, plain, restart=parent)
    assert a["restart"]["phase_start"]["changes"] == dict(n=0., p=0., width=0.)
    assert "phase_start" not in b["restart"] and "parent_phase_power_unverified" not in a["unverified"]
    assert _read(resolved)["mode_files"] == _read(plain)["mode_files"]
    assert a["phase_power"] == b["phase_power"]


def test_green_checked_before_next_free_on_actual_subcentres(tmp_path):
    template = _template(tmp_path)
    _, root = _signed(tmp_path, template, "two", free=2, dense_first=True)
    t = _read(root)
    kernels = read_kernels(root, t)
    row, = _saved_free(root, t, kernels=kernels, green=True)
    check = row["green_samples"]
    assert check["status"] == "checked" and check["max_error"] < 1.e-10
    sample = next(x for x in check["samples"] if x["e"] % 3 != 1)
    first, directory = t["free_files"][0], root/"free_1"
    g = _get(directory, first, "G")
    # Чисто вещественная правка G не меняет спектральную массу i(G−G†).
    g[1, 1, sample["e"], sample["k"]] += 1.e-3
    first["G"] = _raw(directory/"G.bin", g)
    assert "green_samples" not in _saved_free(root, t, kernels=kernels)[0]
    with pytest.raises(ValueError, match="Green G"):
        _saved_free(root, t, kernels=kernels, green=True)
