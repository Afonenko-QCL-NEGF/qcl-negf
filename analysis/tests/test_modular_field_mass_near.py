"""Две внешние полосы в ненулевом поле. Только малые синтетические данные."""
import json
import math

import numpy as np
import pytest

from qcl_negf_results.modular import _mass as dispatch, verify_modular
from qcl_negf_results.modular_field_mass import verify_field_mass
from qcl_negf_results.modular_field_mass_near import near_layout
from qcl_negf_results.modular_field_mass_plan import _bands, _near_admission
from test_modular import _point, _publish, _read, _sha, _toml
from test_modular_field_mass import _mass
from test_modular_kernels import _raw


def _near(tmp_path, shift=-2, *, wannier=False, negative=False, previous=None):
    root, t, files = _mass(tmp_path, shift, wannier=wannier, previous=previous)
    t["request"]["mass_near"] = True
    card = tmp_path/f"card{shift}.toml"
    card.write_bytes(_toml(t["request"]))
    t.update(input_sha256=_sha(card.read_bytes()))
    z = t["axes"]["nz"]
    # Два кольца, три работника, один добавленный период с каждой стороны.
    extra, output = 16*z*z*12+1024, 64*z*z*2
    p = t["plan"]
    p.update(mass_near=dict(extra_bytes=extra, disk_bytes=output), required_bytes=2_000_000,
             chain_bytes=1_000_000, kernel_bytes=1000)
    # При пяти энергиях верхние длины свёртки равны 11, 13 и 17.
    periods, padded = {1: (7, 12), 2: (5, 15), 4: (4, 18)}[abs(shift)]
    working = z*z*(74+4*periods)+(z*z+4)*padded+200
    memory = 3_000_000+16*(2*working+z*z*20)+512*(periods+2)+3*192*4146*6+64*36+extra
    disk = 7*p["matrix"]+80*(z+1)+32*z+2**16+1000+2**24+2048*(5+z*z)+2**15+128*z
    disk += 32*z*z*12+2*2**17+output
    t["environment"].update(required_memory_bytes=memory, required_disk_bytes=disk,
                            additional_safe_bytes=memory+3, available_disk_bytes=disk+3)
    for name in ("low", "high"):
        folder = root/"mass"/name
        level = t["mass"][name]
        rows = level["by_ring"]
        pi = np.fromfile(folder/"projector.bin", "<c16").reshape(z, z, order="F")
        scale = np.linalg.norm(pi)
        inner = np.fromfile(folder/"inner.bin", "<c16").reshape(z, z, 2, order="F")
        west, east = [], []
        for i, row in enumerate(rows):
            # Приращения полностью компенсируются в сумме двух сторон.
            small = (.01*(i+1) if name == "low" else 0.)*np.eye(z)
            left = (.12-i*.05)*pi+small
            right = (.24+i*.03)*pi-small
            if negative and i == 1 and name == "low":
                left[-1, -1] = -.02
            west.append(left)
            east.append(right)
            row["near"] = dict(left_trace=float(left.trace().real), right_trace=float(right.trace().real),
                               left_norm=float(np.linalg.norm(left)/scale), right_norm=float(np.linalg.norm(right)/scale),
                               minimum_psd=float(min(np.linalg.eigvalsh(left)[0], np.linalg.eigvalsh(right)[0])),
                               extended_window=float(np.linalg.norm(inner[:, :, i]+left+right-pi)/scale))
        for key, values in (("near_left", west), ("near_right", east)):
            level["fileset"][key] = _raw(folder/(key+".bin"), np.stack(values, axis=-1))
        m = level["metrics"]
        m["required_bytes"] += extra
        start = m["lo"]-abs(t["voltage"])
        end = m["hi"]+abs(t["voltage"])
        near = dict(lo=start, hi=end, periods=1, cells=abs(shift), variation=.13 if wannier else 0.)
        for k in ("minimum_psd", "left_norm", "right_norm", "extended_window"):
            near[k] = (min if k == "minimum_psd" else max)(r["near"][k] for r in rows)
        m["near"] = near
    _publish(root, t)
    return root, _read(root), files


@pytest.mark.parametrize("shift", [-4, -2, -1, 1, 2, 4])
@pytest.mark.parametrize("wannier", [False, True])
def test_extended_window_keeps_sides_separate_and_reference_unchanged(tmp_path, shift, wannier):
    root, t, files = _near(tmp_path, shift, wannier=wannier)
    result = verify_field_mass(root, t, files)
    json.dumps(result, allow_nan=False)
    assert result["diagnostic_failures"] == [] and result["checked_arrays"] == 18
    assert result["full_sum_rule"] is False and result["domain"] == "shared_inner"
    assert result["reference_closure_plus_change"] < .001
    assert "shared_near_integration" in result["unverified"]
    assert ("near_projector_variation" in result["unverified"]) is wannier
    expected = .02*math.sqrt(6/(6*.65**2+2*.05**2)) if wannier else .02
    for side in ("near_left", "near_right"):
        assert result[side] == pytest.approx(expected)
        assert result["worst_ring"][side] == 2
    for name in ("low", "high"):
        level = result[name]
        assert level["worst_ring"]["near"]["left_norm"] == 1
        assert level["worst_ring"]["near"]["right_norm"] == 2
        assert level["metrics"]["near"]["cells"] == abs(shift)
        assert level["metrics"]["near"]["variation"] == (.13 if wannier else 0.)
    for row, high in zip(result["by_ring"], result["high"]["by_ring"], strict=True):
        change = row["inner"]+row["near_left"]+row["near_right"]
        assert row["extended_window_plus_change"] == pytest.approx(high["near"]["extended_window"]+change)


def test_negative_near_low_is_diagnostic_and_does_not_change_inner(tmp_path):
    result = verify_field_mass(*_near(tmp_path, negative=True))
    assert result["minimum_psd"] > 0. and result["reference_minimum_psd"] > 0.
    assert result["near_minimum_psd"] == -.02
    assert result["worst_ring"]["near_minimum_psd"] == 2
    assert result["diagnostic_failures"] == ["field_mass_near_psd"]


@pytest.mark.parametrize("side", ["near_left", "near_right"])
@pytest.mark.parametrize("what", ["digest", "shape", "changed", "nonhermitian", "missing", "resigned_swap"])
def test_corrupt_extra_files(tmp_path, side, what):
    root, t, files = _near(tmp_path)
    records = t["mass"]["low"]["fileset"]
    folder = root/"mass"/"low"
    path = folder/(side+".bin")
    if what == "digest":
        records[side]["sha256"] = "0"*64
    elif what == "shape":
        records[side]["shape"] = [2, 3, 3]
    elif what == "missing":
        path.unlink()
    elif what == "resigned_swap":
        other = "near_right" if side == "near_left" else "near_left"
        p = folder/(other+".bin")
        x, y = path.read_bytes(), p.read_bytes()
        path.write_bytes(y)
        p.write_bytes(x)
        records[side], records[other] = records[other], records[side]
    else:
        matrix = np.fromfile(path, "<c16").reshape(3, 3, 2, order="F")
        matrix[0, int(what == "nonhermitian"), 1] += .2
        records[side] = _raw(path, matrix)
    with pytest.raises(ValueError, match="mass|SHA-256"):
        verify_field_mass(root, t, files)


@pytest.mark.parametrize("where", [
    "request.mass_near", "plan.mass_near", "plan.mass_near.extra_bytes", "plan.mass_near.disk_bytes",
    "mass.high.metrics.near", "mass.low.by_ring.1.near", "mass.low.metrics.required_bytes",
    "environment.required_memory_bytes", "environment.required_disk_bytes", "environment.julia_threads",
    *("mass.high.metrics.near."+k for k in ("cells", "periods", "lo", "hi", "variation",
                                          "minimum_psd", "extended_window", "left_norm", "right_norm")),
    *("mass.low.by_ring.0.near."+k for k in ("left_trace", "right_trace", "left_norm", "right_norm",
                                             "minimum_psd", "extended_window"))])
def test_changed_strips_cost_or_rings(tmp_path, where):
    root, t, files = _near(tmp_path, wannier=True)
    obj = t
    *path, key = where.split(".")
    for p in path:
        obj = obj[int(p) if p.isdigit() else p]
    if key in ("mass_near", "near"):
        del obj[key]
    elif key == "julia_threads":
        obj[key] = 1
    else:
        obj[key] -= 1
    with pytest.raises(ValueError, match="mass"):
        verify_field_mass(root, t, files)


@pytest.mark.parametrize("shift", [0, -1])
@pytest.mark.parametrize("enabled", [False, 1, True])
def test_near_requires_true_nonzero_field_and_positive_order(tmp_path, shift, enabled):
    t = dict(request=dict(mass_near=enabled), plan=dict(mass_near={}), shift=shift)
    with pytest.raises(ValueError, match="mass near"):
        dispatch(tmp_path, t, {})
    if not shift or enabled is not True:
        t["request"]["mass_order"] = 2
        t["mass"] = {}
        with pytest.raises(ValueError, match="mass near"):
            dispatch(tmp_path, t, {})


@pytest.mark.parametrize("shift", [-27, -2, -1, 1, 2, 27])
def test_end_bands_cover_all_extended_classes(shift):
    t = dict(shift=shift, voltage=shift*.01, axes=dict(ne=1793), operator=dict(periods=9))
    width = 4*abs(t["voltage"])
    m = dict(lo=-9., hi=8., near=dict(lo=-9.-width, hi=8.+width, periods=4, cells=4*abs(shift), variation=0.))
    bands = _bands(1793, shift, 9, 3)
    assert near_layout(t, m, bands) == m["near"]
    bands[0]["origin"] += 1
    with pytest.raises(ValueError, match="mass near bands"):
        near_layout(t, m, bands)


def test_legacy_card_cannot_hide_new_option(tmp_path):
    card, root = _point(tmp_path, 1)
    raw = card.read_bytes()+b"\nmass_near = true\n"
    card.write_bytes(raw)
    t = _read(root)
    t["input_sha256"] = _sha(raw)
    _publish(root, t)
    with pytest.raises(ValueError, match="mass near request"):
        verify_modular(card, root)


def test_public_reader_rechecks_near_parent_after_field_reversal(tmp_path):
    parent, prior, _ = _near(tmp_path, 2)
    root, t, _ = _near(tmp_path, -1, previous=parent)
    card = tmp_path/"card-1.toml"
    report = verify_modular(card, root, restart=parent)
    assert "shared_near_integration" in report["unverified"]
    assert report["mass_replay"]["high"]["metrics"]["near"]["cells"] == 1
    prior["mass"]["low"]["metrics"]["near"]["cells"] = 1
    _publish(parent, prior)
    t["previous_sha256"] = _sha((parent/"summary.toml").read_bytes())
    _publish(root, t)
    with pytest.raises(ValueError, match="mass near edges"):
        verify_modular(card, root, restart=parent)


@pytest.mark.parametrize("key", ["used_n", "used_p", "used_U", "mu"])
def test_external_centre_state_is_bound_to_mass_inputs(tmp_path, key):
    root, t, _ = _near(tmp_path, 1)
    card = tmp_path/"card1.toml"
    records = {k: t["mode_files"][k].copy() for k in ("used_n", "used_p", "used_U")}
    t.update(external_used=dict(files=records, mu=t["mu"], summary_sha256="b"*64))
    _publish(root, t)
    result = verify_modular(card, root)
    assert result["mass_replay"]["checked_arrays"] == 18 and result["external_used"] == t["external_used"]
    assert "original_external_state" in result["unverified"]
    if key == "mu":
        t["external_used"]["mu"] += .001
    else:
        records[key]["sha256"] = "0"*64
    _publish(root, t)
    with pytest.raises(ValueError, match="external input"):
        verify_modular(card, root)


def test_wannier_outer_projectors_must_match_between_orders(tmp_path):
    root, t, files = _near(tmp_path, wannier=True)
    t["mass"]["low"]["metrics"]["near"]["variation"] += .01
    with pytest.raises(ValueError, match="variation between orders"):
        verify_field_mass(root, t, files)


@pytest.mark.parametrize("workers,slots", [(1, 1), (2, 2), (6, 4)])
def test_nine_period_plan_counts_two_orders_but_one_working_set(workers, slots):
    # 17 энергий, сдвиг −3. В длинном классе 6 внутренних периодов
    # и 4+4 внешних, свёртка имеет длину 56 с дополнением до 60.
    z, z2 = 11, 121
    matrix = 16*z2*17*4
    extra = 16*z2*(12+8*slots)+2048
    output = 4*16*z2*4
    fill = 2*matrix+8*z
    working = z2*(34+56+64)+(z2+4)*60+40*17
    memory = 10**8+10**6+16*(slots*working+z2*32)+512*18+576*4150*8+64*8*8+extra+fill
    disk = 3*(7*matrix+8*12*17*4+32*z+2**16)+21_000+2**24+2048*(17+z2)+7*(2**15+128*z)
    disk += 32*z2*22+2**17*4+output+2*2500+12_000+fill+2**16
    plan = dict(nz=z, ne=17, nk=4, periods=9, matrix=matrix, required_bytes=10**8,
                chain_bytes=10**6, kernel_bytes=21_000, anderson=dict(log_bytes=2500),
                history_window=dict(disk_bytes=12_000), mass_near=dict(extra_bytes=extra, disk_bytes=output))
    env = dict(julia_threads=workers, required_memory_bytes=memory, required_disk_bytes=disk,
               additional_safe_bytes=memory, available_disk_bytes=disk)
    request = dict(mass_near=True, save_free=True, free=3, steps=4, start_fraction=.5)
    t = dict(shift=-3, request=request, storage=dict(required_bytes=2**24), environment=env, plan=plan)
    _near_admission(t, 4)
    for key in ("required_memory_bytes", "required_disk_bytes", "additional_safe_bytes", "available_disk_bytes"):
        env[key] -= 1
        with pytest.raises(ValueError, match="near admission"):
            _near_admission(t, 4)
        env[key] += 1
