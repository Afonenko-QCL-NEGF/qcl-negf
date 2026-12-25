"""Контроль рабочего окна при неизменных температуре, шаге и падении на период."""
from copy import deepcopy
import shutil
import tomllib

import pytest
import test_equilibrium_bdd_export as sample
from test_equilibrium_bdd_layout import _case
from test_equilibrium_bdd_sensitivity import _classify, _sample

from qcl_negf_results.equilibrium import _E, _KB, _bdd_basis_options
from qcl_negf_results.equilibrium_bdd_checkpoint import checkpoint
from qcl_negf_results.equilibrium_bdd_field import _card_options, _reference
from qcl_negf_results.equilibrium_bdd_identity import identities
from qcl_negf_results.equilibrium_bdd_layout import _extended_settings, _layout, _window, verify_layout
from qcl_negf_results.equilibrium_bdd_record import _identity
from qcl_negf_results.equilibrium_bdd_storage import _causal_storage, _thermal
from qcl_negf_results.equilibrium_contour import contour_dimensions, contour_shapes

exported = sample.exported


@pytest.mark.parametrize(("temp", "lo", "auto", "span", "length"), [
    (50, 64, 7, 8, 1088), (200, 19, 27, 27, 1045), (200, 38, 23, 27, 2090),
])
def test_span_at_fixed_step(temp, lo, auto, span, length):
    args = (.367, lo, _KB*temp/(_E*.1))
    legacy = contour_dimensions(*args)
    assert legacy["span"] == auto and legacy == contour_dimensions(*args, span=auto)
    assert contour_dimensions(*args, span=span) == dict(legacy, span=span, length=length)
    for bad in (True, 1.5, auto-1, 2**62):
        with pytest.raises(ValueError, match="contour span"):
            contour_dimensions(*args, span=bad)


def test_span_passport_and_options(exported):
    t = sample._read(exported)
    cfg = dict(t["configuration"], bdd_contour_span=74)
    p = dict(t["passport"], bdd_contour_span=74)
    _card_options(cfg)
    _bdd_basis_options(cfg, p)
    for change in (dict(matsubara_contour=False), dict(bdd_refinement={}), dict(bdd_quadrature={}),
                   dict(bdd_contour_span=True), dict(bdd_contour_span=74.), dict(bdd_contour_span=-1)):
        with pytest.raises(ValueError):
            _card_options(cfg | change)
    for wrong in (t["passport"], dict(p, bdd_contour_span=73), dict(p, bdd_contour_span=74.)):
        with pytest.raises(ValueError, match="passport"):
            _bdd_basis_options(cfg, wrong)


def test_extended_axes_and_measured_line_history(exported, tmp_path):
    _, t, given, measure, files = _case(exported, tmp_path)
    old = verify_layout(t, given, measure, files)
    assert old["working_nodes"] == 882 and old["pad"] == 6
    before = _identity(t)
    cfg, p = t["configuration"], t["passport"]
    for data in (given, cfg, p):
        data["bdd_contour_span"] = 74
    assert before == _identity(t)
    t["identities"] = identities(t)
    assert t["identities"]["model"] == old["identities"]["model"]
    assert t["identities"]["algorithm"] != old["identities"]["algorithm"]
    with pytest.raises(ValueError, match="contour first"):
        contour_shapes(t, cfg, measure)
    b = t["matsubara"]
    for line in [*b["contour"]["rules"], b["continuation"]["rule"]]:
        line.update(first=-444, length=894)
        line["cut"] -= 6*line["step"]
    layout = _layout(cfg, given, p, measure, t["dimensions"])
    layout.update(centres_L0=[.5, 1.5, 2.5], widths_L0=[1., 1., 1.])
    _extended_settings(layout, cfg, given, p, schema="qcl-negf-bdd-layout/v3")
    assert layout["settings"]["bdd_contour_span"] == dict(
        requested=74, derived=74, applied=74, unit="LO", source="card", reason="direct", stage="energy")
    t["bdd_layout"] = layout
    t["bdd_applied"]["window"] = _window(t, measure, layout["axes"])
    assert "bdd_contour_span" not in t["bdd_applied"]
    t = tomllib.loads(sample._toml(t).decode())
    wide = verify_layout(t, given, measure, files)
    assert wide["working_nodes"] == 894 and wide["first"] == -444 and wide["shift"] == old["shift"]
    assert set(contour_shapes(t, cfg, measure).values()) == {(3, 3, 894, 2)}
    _reference(t, t["matsubara"]["continuation"], old["shift"], 0., 3)
    assert (_causal_storage(t, wide, 2, 1)["single_matrix"]
            - _causal_storage(t, old, 2, 1)["single_matrix"] == 16*3*3*2*2*12)
    assert (_thermal(t, wide, {"kernel": 0}, 16, 1, 1)["dump"]
            - _thermal(t, old, {"kernel": 0}, 16, 1, 1)["dump"] == 6*16*3*3*2*12)
    for key in ("first", "length", "pad"):
        altered = deepcopy(t)
        altered["matsubara"]["contour"]["rules"][1][key] += 1
        with pytest.raises(ValueError, match="contour "+key):
            verify_layout(altered, given, measure, files)
    t["bdd_layout"]["settings"]["bdd_contour_span"]["applied"] -= 1
    with pytest.raises(ValueError, match="bdd_contour_span"):
        verify_layout(t, given, measure, files)


def test_compare_measured_window_and_resolution():
    a, b = _sample(), _sample()
    b["cfg"]["bdd_contour_span"] = 7
    assert _classify(a, b) == ([], ["inactive_energy_window"])
    b["cfg"]["bdd_contour_span"] = 8
    assert "contour_span_mismatch" in _classify(a, b)[1]
    r = b["axes"]["rule"]
    r.update(first=-512, length=1088, cut=r["cut"]-64*r["step"])
    assert _classify(a, b) == (["energy_window"], [])
    for data, lo, field in ((a, 19, 29), (b, 38, 58)):
        data["cfg"].update(field_stride=field, lo_steps=lo)
        data["voltage_mV"] = field*36.7/lo
        h = .367/lo
        data["axes"]["rule"].update(first=-29*lo, length=55*lo, pad=lo, cut=(-29*lo+144)*h,
                                    step=h, tau=4*h)
    b["cfg"]["bdd_contour_span"] = 27
    assert _classify(a, b) == (["energy_step"], [])
    r.update(first=-28*38, cut=(-28*38+144)*r["step"])
    assert _classify(a, b) == (["energy_step", "energy_window"], [])


def test_restart_rejects_relabelled_span(exported, tmp_path):
    source, replay = tmp_path/"source", tmp_path/"replay"
    shutil.copytree(exported, source)
    sample._resume(source, replay)
    original, t = sample._read(source), sample._read(replay)
    files = sample._files(replay, t)
    assert checkpoint(replay, t, t["configuration"], files, source)["restart_origin_checked"]
    original["passport"]["bdd_contour_span"] = 73
    raw = sample._toml(original)
    (source/"summary.toml").write_bytes(raw)
    t["restart_sha256"] = sample._sha(raw)
    with pytest.raises(ValueError, match="passport bdd_contour_span"):
        checkpoint(replay, t, t["configuration"], files, source)


def test_extended_checkpoint_and_free_history(tmp_path):
    source, replay = tmp_path/"source", tmp_path/"replay"
    source.mkdir()
    state = sample._model_bdd(source, contour_span=74)
    sample._state(*state)
    sample._publish(source, state[0], state[3])
    sample._resume(source, replay)
    t = sample._read(replay)
    matrices = sample._files(replay, t)
    assert matrices["bdd_lower"].shape == (3, 3, 894, 2)
    checked = checkpoint(replay, t, t["configuration"], matrices, source)
    assert checked["restart_origin_checked"] and checked["repeated_free_steps"] == 8
    t["environment"]["field_storage"]["disk"] -= 1
    with pytest.raises(ValueError, match="field storage"):
        sample._files(replay, t)
