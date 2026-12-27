"""Две меры LA и три подписанные опоры одной точки на малой БДД."""
from copy import deepcopy
from dataclasses import replace
import json
import math

import numpy as np
import pytest

from qcl_negf_results.modular import _model, verify_modular
from qcl_negf_results.modular_history import solver_failures
from qcl_negf_results.modular_kernels import read_kernels
from qcl_negf_results.modular_offgrid_replay import _differences
from qcl_negf_results.modular_resolved_la import _projection
from test_modular import _publish, _read, _sha, _toml
from test_modular_fill_start import _get
from test_modular_kernels import _raw
from test_modular_la_group import _explicit
from test_modular_offgrid import _direct_dispersion, _point
from test_modular_phase_transfer import _resources, _signed_step, _template, _write_files


def _write_kernel(area, t, s, fine, inherited):
    path = area/"kernels"
    path.mkdir(parents=True)
    records = {}
    h = t["plan"]["offgrid"]["step"]
    for key in t["channels"]:
        split = key == "LO" and t["model"]["groups"] == "two_lo_one_elsewhere"
        groups = [1, 2] if split else [1, 1]
        if key == "acoustic":
            if inherited:
                shifts = [0, s]
                c = np.zeros((3, 1, 2, 1))
                for i in range(2):
                    for j in range(s+1):
                        c[:, :, i] += fine[:, :, j]*max(0., 1-abs(i-j/s))
            else:
                shifts = list(range(s+1))
                c = fine
            x = [v*h/(s*t["axes"]["kT"]) for v in shifts]
            em = [.5 if not y else -.5*y/math.expm1(-y) for y in x]
            ab = [m*math.exp(-y) for m, y in zip(em, x, strict=True)]
        elif key == "LO":
            bose = t["passport"]["bose"]
            shifts, em, ab = [s], [bose+1], [bose]
            c = np.full((3, 1, 1, 3 if split else 1), .05)
        else:
            shifts, em, ab = [0], [.5], [.5]
            c = np.full((3, 1, 1, 1), .03)
        record = _raw(path/(key+"_covariance.bin"), c)
        records[key] = dict(group=groups, shifts=shifts, emission=em, absorption=ab, covariance=record)
    return records


def _budget(t, old, s):
    _resources(t, old)
    plan = t["plan"]
    plan.pop("phase_power")
    # nz=3, nk=2, ne=5s, три неупорядоченные пары.
    n = s+1
    extra = 12*1440*s+24*(259+32*n)+(8192+1536)*n+640*s+2**21
    disk = 24*(n+6)+4096*n+2**20
    plan["la_sampling"] = dict(coarse_shifts=1, fine_shifts=s, step=t["axes"]["step"],
                               extra_bytes=extra, disk_bytes=disk)
    t["environment"]["required_memory_bytes"] = plan["required_bytes"]+extra
    t["environment"]["required_disk_bytes"] += 7*1440*s+320*s+96+65536+disk


def _step(t, used, terms, *, dense=False):
    a = _signed_step(t, used, terms, dense=dense)
    # Остальные каналы одночастотны. Для LA независимо перечисляем
    # встречные события, каждая пара несёт свою энергию и знак.
    op = terms["acoustic"]
    _, row = _explicit(t, vars(op), op.covariance, a["L"], a["P"])
    t["channels"]["acoustic"] = row
    return a


def _anchors(root, t, files, old, new, s, *, dense=False):
    centre = {k: v[:, :, s//2::s, :] if v.ndim == 4 else v for k, v in files.items() if k.startswith("used_")}
    copied = {k: v.repeat(s, axis=2) if v.ndim == 4 else v for k, v in centre.items()}
    if not t["shift"]:
        width = copied["used_n"]+copied["used_p"]
        for i, en in enumerate(t["axes"]["en"]):
            x = (en-t["mu"])/t["axes"]["kT"]
            y = math.exp(-abs(x))
            for key, sign in (("used_n", 1.), ("used_p", -1.)):
                f = (y if sign*x >= 0 else 1.)/(1.+y)
                copied[key][:, :, i] = f*width[:, :, i]
    coarse = {k: replace(v, shifts=[j//s for j in v.shifts]) for k, v in old.items()}
    points = {}
    for name, terms, inputs in (("centres", coarse, centre), ("transfer", old, copied), ("rebuilt", new, copied)):
        meta = dict(t)
        if name == "centres":
            a = dict(t["axes"], step=t["plan"]["offgrid"]["step"], ne=5, en=t["axes"]["en"][s//2::s])
            meta.update(shift=t["shift"]//s, voltage=(t["shift"]//s)*a["step"], axes=a)
        data = _step(meta, inputs, terms, dense=dense)
        t["offgrid_files"][name] = _write_files(root/"offgrid"/name, data)
        t["offgrid_controls"][name] = {k: meta[k] for k in ("metrics", "channels", "window")}
        points[name] = (data, meta["metrics"]["fresh"])
    t["offgrid_resources"] = dict(seconds=0., bytes=0, gc_seconds=0., compile_seconds=0.)
    t["offgrid"] = dict(dispersion=_direct_dispersion(t, files, points["transfer"][0]))
    points["result"] = (files, t["metrics"]["fresh"])
    for key, left, right in (("integral", "centres", "transfer"), ("exchange", "transfer", "rebuilt"),
                             ("sources", "rebuilt", "result")):
        x, y = points[left], points[right]
        t["offgrid"][key] = _differences(t["axes"], x[0], y[0], s if key == "integral" else 1, y[1]-x[1])


def _signed(tmp_path, template, label="resolved", *, s=3, shift=1, model="M5", parent=None, mode="fresh",
            free=1, perturb=False, dense=False):
    root, card = tmp_path/label, tmp_path/(label+".toml")
    t = deepcopy(template)
    physical = t["axes"]
    h = t["plan"]["offgrid"]["step"]
    centres = np.asarray(physical["en"])[1::3]
    fine, *_ = _point(s=s, shift=shift, model=model)
    physical.update(ne=5*s, step=h/s, en=(centres[:, None]+(np.arange(s)-s//2)*h/s).ravel().tolist())
    for key in ("plan", "storage", "offgrid_files", "offgrid_controls", "iteration"):
        t[key] = fine[key]
    t["iteration"].update(free=free, blend=.5, accelerator="diagonal")
    t["operator"].update(offgrid=s, la_sampling="resolved")
    t["plan"]["offgrid"]["step"] = h
    t["plan"].update(step=h/s, voltage=shift*s*(h/s))
    t.update(checks=[], steps=free, model=_model(model), channels=fine["channels"],
             voltage=shift*s*(h/s), shift=shift*s, preparation=[])
    t["request"] = dict(schema="qcl-modular-input/v1", model=model, base="base/equilibrium.toml",
                        la_sampling="resolved", offgrid=s, shift=shift, check_pairs=True,
                        save_free=free > 1, free=free, accelerator="diagonal")
    # Диагонали зависят и от номера узла, и от сдвига.
    c = .005*(1+np.arange(3*(s+1))).reshape(3, 1, s+1, 1)
    t["inherited_kernels"] = _write_kernel(root/"inherited", t, s, c, True)
    if perturb:
        c[1, 0, 1] *= 1.05
    t["kernel_witness"] = _write_kernel(root, t, s, c, False)
    t["plan"]["la_sampling"] = dict(fine_shifts=s)
    old = read_kernels(root/"inherited", t, inherited=True)
    new = read_kernels(root, t)
    _budget(t, old, s)
    card.write_bytes(_toml(t["request"]))
    t["input_sha256"] = _sha(card.read_bytes())
    if parent is None:
        unit = np.eye(3, dtype=complex)[:, :, None, None]*np.ones((5*s, 2))
        used = dict(used_n=unit*(.05+.01*np.arange(5*s)[:, None]), used_p=.4*unit, used_U=np.zeros(3))
        if dense:
            used["used_n"] = used["used_n"][:, :, s//2::s].repeat(s, axis=2)
    else:
        t.update(previous_sha256=_sha((parent/"summary.toml").read_bytes()), restart_mode=mode)
        modes = _read(parent)["mode_files"]
        used = {"used_"+key: _get(parent, modes, mode+"_"+key) for key in ("n", "p", "U")}
    for step in range(1, free+1):
        files = _step(t, used, new, dense=dense)
        if step == free:
            t["mode_files"] = _write_files(root, files)
        else:
            t.setdefault("free_files", []).append(_write_files(root/f"free_{step}", files))
        m = t["metrics"]
        t["checks"].append(dict(step=step, mode="free", mu=t["mu"], profile=files["profile"],
                                current=files["current"], metrics=m, failures=solver_failures(m, t["shift"]), tail=0))
        used = {"used_"+key: files["fresh_"+key] for key in ("n", "p", "U")}
    _anchors(root, t, files, old, new, s, dense=dense)
    _publish(root, t)
    return card, root


@pytest.mark.parametrize("s,shift,model", [(3, 0, "M5"), (3, -1, "M8"), (5, 1, "M5"), (5, 0, "M8"),
                                          (3, 1, "M6"), (5, -1, "M7")])
def test_three_anchors_and_two_acoustic_measures(tmp_path, s, shift, model):
    card, root = _signed(tmp_path, _template(tmp_path), s=s, shift=shift, model=model)
    checked = verify_modular(card, root)
    anchors = checked["offgrid_replay"]
    la = anchors["la_sampling"]
    assert la["hat_projection"]["verified"] and not la["material_rebuilt"]
    assert la["fine_shifts"] == s and la["coarse_shifts"] == 1
    assert la["inherited"]["energy_groups"] == s and la["resolved"]["energy_groups"] == 1
    assert la["resolved"]["cross_shifts"] == s-1 and la["inherited"]["cross_shifts"] == 0
    assert anchors["checked_arrays"] == 36 and not anchors["coverage_verified"]
    assert anchors["exchange"]["fresh_n"] > 0. and anchors["exchange"]["fresh_p"] > 0.
    assert anchors["exchange"]["power"] > 0.
    assert abs(la["exchange_W_cm2"]) == pytest.approx(anchors["exchange"]["power"], abs=1.e-9)
    before, after = anchors["transfer_replay"], anchors["rebuilt_replay"]
    assert la["exchange_W_cm2"] == pytest.approx(after["la_pair_power_W_cm2"]-before["la_pair_power_W_cm2"],
                                               abs=1.e-9)
    for name in ("G", "L", "P", "current", "number", "potential", "used_n", "used_p", "profile"):
        assert anchors["exchange"][name] == 0.
    assert all(max(anchors[key+"_replay"]["fresh_relative"].values()) < 1.e-12
               for key in ("centres", "transfer", "rebuilt"))
    json.dumps(checked, allow_nan=False)


def _reseal(card, root, t):
    card.write_bytes(_toml(t["request"]))
    t["input_sha256"] = _sha(card.read_bytes())
    _publish(root, t)


def test_projection_has_partial_last_bin_and_an_independent_failure(tmp_path):
    fine = np.arange(1., 19.).reshape(3, 6)
    # Отсечка 4.2*h' при s=3: последняя грубая шляпка существует
    # даже при отсутствии последнего полного тонкого интервала.
    coarse = np.stack([sum(max(0, 3-abs(r-3*m))*fine[:, r]/3 for r in range(6))
                       for m in range(3)], axis=1)
    assert _projection(coarse, fine, 3)["relative"] < 1.e-15
    coarse[:, 2] = 0.
    assert _projection(coarse, fine, 3)["support_mismatches"] == 1
    # Самосогласованные подстановки на обеих мерах остаются читаемы.
    card, root = _signed(tmp_path, _template(tmp_path), perturb=True)
    report = verify_modular(card, root)
    anchors = report["offgrid_replay"]
    assert "la_hat_projection" in report["diagnostic_failures"] and anchors["checked_arrays"] == 36
    assert not anchors["la_sampling"]["hat_projection"]["verified"]
    assert max(anchors["rebuilt_replay"]["fresh_relative"].values()) < 1.e-12


def test_green_checked_on_both_measures_and_parent_centres(tmp_path):
    card, root = _signed(tmp_path, _template(tmp_path), dense=True)
    report = verify_modular(card, root, green=True)
    offgrid = report["offgrid_replay"]
    for key in ("centres", "transfer", "rebuilt"):
        assert offgrid[key+"_replay"]["samples"]["max_error"] < 1.e-10
    assert offgrid["inner_samples"]["max_error"] < 1.e-10 and report["green_samples"]["max_error"] < 1.e-10
    assert offgrid["sources"]["fresh_n"] == offgrid["sources"]["fresh_p"] == 0.
    # Меняем действительную часть G сразу у обеих опор. Общие массивы,
    # кинетики, скачок и относительные разности двух опор всё ещё совпадут.
    t = _read(root)
    sample = offgrid["transfer_replay"]["samples"]["samples"][0]
    for key in ("transfer", "rebuilt"):
        folder = root/"offgrid"/key
        rec = t["offgrid_files"][key]
        x = _get(folder, rec, "G")
        x[0, 0, sample["e"], sample["k"]] += .01
        rec["G"] = _raw(folder/"G.bin", x)
    weights = np.sqrt(t["axes"]["wk"])
    centre = _get(root/"offgrid"/"centres", t["offgrid_files"]["centres"], "G").repeat(3, axis=2)
    for key, a in (("integral", centre), ("sources", _get(root, t["mode_files"], "G"))):
        scale = max(np.linalg.norm(x*weights), np.linalg.norm(a*weights))
        t["offgrid"][key]["G"] = float(np.linalg.norm((a-x)*weights)/scale)
    _publish(root, t)
    assert verify_modular(card, root)["offgrid_replay"]["checked_arrays"] == 36
    with pytest.raises(ValueError, match="Green G"):
        verify_modular(card, root, green=True)


def test_resolved_request_modes_and_conflicts(tmp_path):
    card, root = _signed(tmp_path, _template(tmp_path))
    initial = _read(root)
    t = deepcopy(initial)
    t["request"].update(offset=False, mass_order=0, accelerator="none")
    t["iteration"]["accelerator"] = "none"
    _reseal(card, root, t)
    assert verify_modular(card, root)["offgrid_replay"]["checked_arrays"] == 36
    for key, value in (("la_sampling", "inherited"), ("la_sampling", True), ("check_pairs", False),
                       ("phase_start", "mean"), ("phase_power", False), ("save_history", False),
                       ("group_start", {}), ("start_fraction", 1.), ("mass_near", False),
                       ("mass_order", 4), ("offset", True), ("anderson", "joint"),
                       ("radial_rule", "gauss"), ("prepare", "transfer_newton"),
                       ("quadrature", "adaptive"), ("offgrid", 7), ("model", "M4")):
        t = deepcopy(initial)
        t["request"][key] = value
        _reseal(card, root, t)
        with pytest.raises(ValueError):
            verify_modular(card, root)


def test_resolved_budget_or_missing_evidence(tmp_path):
    card, root = _signed(tmp_path, _template(tmp_path))
    original = _read(root)
    for section, key in (("operator", "la_sampling"), ("request", "la_sampling"),
                         ("plan", "la_sampling"), ("offgrid_files", "rebuilt"),
                         ("offgrid_controls", "rebuilt"), ("offgrid", "exchange")):
        t = deepcopy(original)
        del t[section][key]
        _reseal(card, root, t)
        with pytest.raises(ValueError):
            verify_modular(card, root)
    for key in ("inherited_kernels", "kernel_witness"):
        t = deepcopy(original)
        del t[key]
        _reseal(card, root, t)
        with pytest.raises(ValueError):
            verify_modular(card, root)
    for key in ("coarse_shifts", "fine_shifts", "step", "extra_bytes", "disk_bytes"):
        t = deepcopy(original)
        t["plan"]["la_sampling"][key] += 1
        _reseal(card, root, t)
        with pytest.raises(ValueError, match="LA"):
            verify_modular(card, root)
    for key in ("required_memory_bytes", "required_disk_bytes", "additional_safe_bytes", "available_disk_bytes"):
        t = deepcopy(original)
        env = t["environment"]
        env[key] = env["required_memory_bytes" if "memory" in key or "safe" in key else "required_disk_bytes"]-1
        _reseal(card, root, t)
        with pytest.raises(ValueError, match="budget"):
            verify_modular(card, root)


def test_signed_replacement_of_weights_partner_or_projection(tmp_path):
    card, root = _signed(tmp_path, _template(tmp_path))
    original = _read(root)
    for key in ("inherited_kernels", "kernel_witness"):
        for member in ("group", "emission", "absorption", "shifts"):
            t = deepcopy(original)
            t[key]["acoustic"][member][-1] += 1
            _publish(root, t)
            with pytest.raises(ValueError, match="kernel|partners"):
                verify_modular(card, root)
        folder = (root/"inherited" if key == "inherited_kernels" else root)/"kernels"
        path = folder/"acoustic_covariance.bin"
        raw = path.read_bytes()
        shape = original[key]["acoustic"]["covariance"]["shape"]
        values = np.frombuffer(raw, dtype="<f8").reshape(shape, order="F")
        altered = np.roll(values, 1, axis=2)
        _publish(root, deepcopy(original))
        record = _raw(path, altered)
        with pytest.raises(ValueError, match="SHA-256"):
            verify_modular(card, root)
        t = deepcopy(original)
        t[key]["acoustic"]["covariance"] = record
        _publish(root, t)
        with pytest.raises(ValueError, match="kernel fresh_"):
            verify_modular(card, root)
        path.write_bytes(raw)
    t = deepcopy(original)
    t["inherited_kernels"]["LO"]["covariance"]["sha256"] = "7"*64
    _publish(root, t)
    with pytest.raises(ValueError, match="common kernels"):
        verify_modular(card, root)


def test_only_fresh_n_and_p_may_change_in_rebuilt(tmp_path):
    card, root = _signed(tmp_path, _template(tmp_path))
    original = _read(root)
    folder = root/"offgrid"/"rebuilt"
    for key in ("G", "used_n", "used_p", "fresh_U", "current", "face_current"):
        t = deepcopy(original)
        records = t["offgrid_files"]["rebuilt"]
        x = _get(folder, records, key)
        path = folder/(key+".bin")
        raw = path.read_bytes()
        x.flat[0] += .2
        records[key] = _raw(path, x)
        _publish(root, t)
        with pytest.raises(ValueError, match="LA rebuilt"):
            verify_modular(card, root)
        path.write_bytes(raw)
    t = deepcopy(original)
    t["offgrid_controls"]["rebuilt"]["channels"]["LO"]["gain"] += .001
    _publish(root, t)
    with pytest.raises(ValueError, match="LA rebuilt"):
        verify_modular(card, root)
    for key in ("fresh_n", "fresh_p", "power", "number", "profile"):
        t = deepcopy(original)
        t["offgrid"]["exchange"][key] += .05
        _publish(root, t)
        with pytest.raises(ValueError, match="exchange"):
            verify_modular(card, root)


def test_resolved_parent_discrete_operator_and_three_replays(tmp_path):
    template = _template(tmp_path)
    _, parent = _signed(tmp_path, template, "parent")
    for mode in ("fresh", "used"):
        card, root = _signed(tmp_path, template, mode, parent=parent, mode=mode, free=2)
        result = verify_modular(card, root, restart=parent)
        assert result["history"]["matrix_steps_checked"] == 2
        assert result["restart"]["input_verified"]
        assert result["restart"]["parent_offgrid_replay"]["checked_arrays"] == 36
    old, active = _read(parent), _read(root)
    for key in ("kernel_witness", "inherited_kernels"):
        t = deepcopy(old)
        t[key]["acoustic"]["covariance"]["sha256"] = "8"*64
        _publish(parent, t)
        active["previous_sha256"] = _sha((parent/"summary.toml").read_bytes())
        _publish(root, active)
        with pytest.raises(ValueError, match="SHA-256|restart LA"):
            verify_modular(card, root, restart=parent)
    t = deepcopy(old)
    del t["operator"]["la_sampling"]
    _publish(parent, t)
    active["previous_sha256"] = _sha((parent/"summary.toml").read_bytes())
    _publish(root, active)
    with pytest.raises(ValueError, match="restart operator"):
        verify_modular(card, root, restart=parent)
    # Одной проверки SHA родителя и общей части двух опор недостаточно.
    # Чужие парные потоки должны быть отвергнуты при повторной свёртке.
    t = deepcopy(old)
    t["offgrid_controls"]["rebuilt"]["channels"]["acoustic"]["pairs"]["elastic"] += 1.
    _publish(parent, t)
    active["previous_sha256"] = _sha((parent/"summary.toml").read_bytes())
    _publish(root, active)
    with pytest.raises(ValueError, match="acoustic pairs"):
        verify_modular(card, root, restart=parent)
