"""Контроли знаков, меры и реальной передачи между двумя каталогами."""
import json

import numpy as np
import pytest
from test_modular import _base, _sha, _toml

from qcl_negf_results.modular_phase_drift import phase_drift, phase_projection


def _stage(path, states, *, parent=None, **changes):
    cfg, base, passport, axes = _base(path.parent/"base", 3)
    rule = dict(nodes=[-.375, .125], weights=[.25, .75], bounds=[-.5, -.25, .5], transfer="resolved")
    t = dict(schema="qcl-modular-phases/v1", process="completed", diagnostic_only=True,
             request=dict(schema="qcl-modular-input/v1", shift=1, free=len(states)),
             operator=dict(rule=rule, quadrature="fixed_phases"), axes=axes, mode_endian="little",
             model=dict(id="S3"), versions=dict(tree_verified=True), configuration=cfg,
             passport=passport, kernel_witness={}, units={}, measure={}, source_identity={},
             base_sha256=base, shift=1, voltage=axes["step"], mu=.1, checks=[],
             phase_budget=dict(history=0),
             iteration=dict(free=len(states), prepare="none", steps=0, blend=.5, check_pairs=True))
    if parent:
        t.update(previous_sha256=parent[1], restart_mode="fresh")
    t.update(changes)
    for i, state in enumerate(states, 1):
        root = path/f"step_{i}"
        root.mkdir(parents=True)
        a = np.ones((3, 5, 2, 2))
        arrays = dict(L=a, P=a, used_n=a*.25, used_p=a*.25, fresh_n=a*.25, fresh_p=a*.25,
                      used_U=np.zeros(3), fresh_U=np.zeros(3), sigma=-.25j*a,
                      face_current=np.zeros((4, 5, 2, 2)), mass=np.zeros((3, 3, 2), complex))
        files = {}
        for key, x in arrays.items():
            y = np.broadcast_to(np.asarray(state.get(key, x), dtype=x.dtype), x.shape)
            raw = y.tobytes(order="F")
            (root/(key+".bin")).write_bytes(raw)
            files[key] = dict(element="ComplexF64" if np.iscomplexobj(x) else "Float64",
                              shape=x.shape, sha256=_sha(raw))
        rows = [dict(phase=x, weight=w) for x, w in zip(rule["nodes"], rule["weights"])]
        t["checks"].append(dict(i=i, files=files, rows=rows, metrics=dict(I=1.)))
    raw = _toml(t)
    (path/"summary.toml").write_bytes(raw)
    return path, _sha(raw), 1


def _unit():
    return .1835/np.pi/.0003*.01/(4*np.pi)*15


def test_drift_signs_and_absolute_before_phase_average(tmp_path):
    a = _stage(tmp_path/"TC1", [{}])
    b = _stage(tmp_path/"TC7", [dict(L=[1.75, .75], P=[.25, 1.25])], parent=a)
    d = phase_drift(a, b)
    json.dumps(d, allow_nan=False)
    scale = _unit()
    assert [r["delta"] for r in d["phases"]] == pytest.approx([.75*scale, -.25*scale])
    assert d["absolute"]["filling"] == pytest.approx(.375*scale)
    assert d["total"]["delta"] == pytest.approx(0., abs=1.e-15)
    assert d["total"]["spectrum"] == 0.
    for row in d["phases"]:
        assert row["collision"] == pytest.approx(50*row["delta"])
        assert row["width"] == pytest.approx(-49*row["delta"])
        assert row["closure6"] == pytest.approx(0., abs=1.e-14)
    zka = np.asarray(d["profiles"]["delta"]["signed"])
    assert zka.shape == (3, 2, 2)
    np.testing.assert_allclose(zka[:, 1], 3*zka[:, 0])
    np.testing.assert_allclose(zka.sum(axis=(0, 1)), [.75*scale, -.25*scale])


def test_spectrum_and_zero_convention_within_stage(tmp_path):
    a = _stage(tmp_path/"chain", [{}, dict(L=2., P=2.), dict(L=0., P=0.)])
    b, c = (*a[:2], 2), (*a[:2], 3)
    d = phase_drift(a, b, gamma=.5)["total"]
    assert d["filling"] == d["width"] == d["collision"] == 0.
    assert d["source"] == d["spectrum"] == pytest.approx(_unit())
    assert phase_drift(a, b)["reader_minus_solver"]["delta"] == pytest.approx(_unit())
    d = phase_drift(b, c)["total"]
    assert d["zero_filling"] == d["zero_spectrum"] == pytest.approx(-_unit())
    assert d["closure7"] == 0.
    with pytest.raises(ValueError, match="adjacent"):
        phase_drift(a, c)
    with pytest.raises(ValueError, match="gamma"):
        phase_drift(a, b, gamma=0)


@pytest.mark.parametrize("name", ["n", "p", "U"])
def test_drift_rejects_bad_transfer_and_changed_bytes(tmp_path, name):
    a = _stage(tmp_path/"TH1", [{}])
    b = _stage(tmp_path/"TH7", [{"used_"+name: .5}], parent=a)
    with pytest.raises(ValueError, match="discontinuous"):
        phase_drift(a, b)
    c = _stage(tmp_path/"linked", [{}], parent=a)
    path = c[0]/"step_1"/("used_"+name+".bin")
    raw = path.read_bytes()
    path.write_bytes(bytes([raw[0] ^ 1])+raw[1:])
    with pytest.raises(ValueError, match="SHA-256"):
        phase_drift(a, c)


@pytest.mark.parametrize("change", [dict(mu=.2), dict(shift=2), dict(previous_sha256="b"*64),
                                     dict(restart_mode="used"), dict(replay=True), dict(exchange={}),
                                     dict(preparation=[{}]), dict(versions=dict(tree_verified=False))])
def test_drift_refuses_wrong_lineage(tmp_path, change):
    a = _stage(tmp_path/"a", [{}])
    b = _stage(tmp_path/"b", [{}], parent=a, **change)
    with pytest.raises(ValueError):
        phase_drift(a, b)


def test_projection_uses_one_fixed_row_in_each_direction(tmp_path):
    a = _stage(tmp_path/"H", [dict(L=.5, P=.5)])
    b = _stage(tmp_path/"C", [dict(L=.4, P=.6, used_n=.4, used_p=.6, fresh_n=.5, fresh_p=.75)])
    d = phase_projection(a, b)
    json.dumps(d, allow_nan=False)
    f = d["forward"]["total"]
    assert f["before"] == pytest.approx(-.1*_unit())
    assert f["rhs"] == pytest.approx(-.025*_unit())
    assert abs(f["change"]) <= f["bound"]
    assert f["closure13"] == pytest.approx(0., abs=1.e-15)
    assert d["reverse"]["total"]["change"] == pytest.approx(0., abs=1.e-15)


def test_tiny_delta_is_not_the_difference_of_rounded_totals(tmp_path):
    a = _stage(tmp_path/"H", [{}])
    changed = np.ones((3, 5, 2, 2))
    changed[0, 0, 0, 0] = np.nextafter(1., 2.)
    b = _stage(tmp_path/"next", [dict(L=changed)], parent=a)
    out = phase_drift(a, b)
    delta = _unit()*np.spacing(1.)*.25*.25/15
    assert out["total"]["delta"] == pytest.approx(delta, abs=1.e-30)
    assert out["total"]["cf_products"] > abs(out["total"]["cf"])
    assert out["mantissa_bits"] >= 53


def test_projection_reports_nonzero_individual_residuals(tmp_path):
    a = _stage(tmp_path/"H", [dict(fresh_n=.75)])
    b = _stage(tmp_path/"C", [dict(fresh_n=.5)])
    d = phase_projection(a, b)["forward"]["total"]
    assert d["rhs"] == 0.
    assert d["closure13"] == pytest.approx(d["residual_second"]-d["residual_first"])
    assert d["residual_first"] == pytest.approx(.5*_unit())
