"""Мера по площади II, контроль группировки и обмен с обоими направлениями."""
from copy import deepcopy

import numpy as np
import pytest
from test_modular import _publish, _read
from test_modular_kernels import _kernel, _raw, _sample
from test_modular_s import _seal

from qcl_negf_results.modular import _fresh_rings, verify_modular
from qcl_negf_results.modular_impurity import _coefficients, impurity_report
from qcl_negf_results.modular_kernels import Kernel, _groups
from qcl_negf_results.modular_models import kernel_scratch, model, request_model
from qcl_negf_results.modular_phase_run import _kernels

_M6 = ("M6IIAngle", "M6IIArea", "M6IIPairs")


def passport():
    # Четыре кольца с разными площадями, один источник на первой ячейке.
    edges = np.array([0., 1., 9., 25., 36.])
    return dict(k_nm_inv=np.sqrt((edges[1:]+edges[:-1])/2)/10,
                radial_weights=np.diff(edges)/(4*np.pi), L0_m=1.e-8, E0_eV=.1,
                faces_nm=[0., 4.4, 33.11, 36.16], donor_cells_cm2=[3.25e10, 0., 0.],
                q_s_nm_inv=.01801321110906021,
                resolved_physics={'physical': {'static_relative_permittivity': 12.9}})


def test_controlled_profiles():
    coarse = model("S3IIArea")
    pairs = request_model(dict(model="S3IIPairs", impurity_pair_order=24))
    assert pairs == dict(coarse, id="S3IIPairs", groups="impurity_rings")
    assert _groups(pairs, "impurity", 4) == ([1, 2, 3, 4], 10)
    for channel in ("LO", "acoustic"):
        assert _groups(pairs, channel, 4) == ([1]*4, 1)
    assert _groups(coarse, "impurity", 4) == ([1]*4, 1)
    channels = ["LO", "acoustic", "impurity"]
    difference = kernel_scratch(11, 4, 2, channels, pairs)-kernel_scratch(11, 4, 2, channels, coarse)
    assert difference == 8*11*10
    for name in ("S1", "S3", "M6", "S3IIAngle", "M6IIAngle", "M6II", "M7IIArea"):
        with pytest.raises(ValueError):
            request_model(dict(model=name, impurity_pair_order=24))
    for options in (dict(impurity_pair_order=True), dict(impurity_pair_order=15),
                    dict(impurity_pair_order=129), dict(impurity_angular_order=32),
                    dict(representation="wannier_5")):
        with pytest.raises(ValueError):
            request_model(dict(model="S3IIArea", **options))


@pytest.mark.parametrize("name", _M6)
def test_m6_impurity_keeps_two_lo_groups(name):
    profile = request_model(dict(model=name))
    angle, paired = name == "M6IIAngle", name == "M6IIPairs"
    expected = dict(model("M6"), id=name, impurity_radial="node" if angle else "cell_pair")
    if angle:
        expected["impurity_angular_order"] = 64
    else:
        expected["impurity_pair_order"] = 24
    if paired:
        expected["groups"] = "two_lo_impurity_rings"
    assert profile == expected
    for count in (4, 5, 16, 32):
        half = count//2
        assert _groups(profile, "LO", count) == ([1]*half + [2]*(count-half), 3)
        assert _groups(profile, "acoustic", count) == ([1]*count, 1)
        assert _groups(profile, "impurity", count) == (
            (list(range(1, count+1)), count*(count+1)//2) if paired else ([1]*count, 1))
    order = "impurity_angular_order" if angle else "impurity_pair_order"
    assert request_model(dict(model=name, **{order: 48}))[order] == 48
    for options in (dict(representation="bdd_coordinates"), dict(representation="wannier_11"),
                    dict(impurity_pair_order=24, impurity_angular_order=64),
                    {order: True}, {order: 128.}, {order: 129}, {order: 1 if angle else 15}):
        with pytest.raises(ValueError):
            request_model(dict(model=name, **options))


@pytest.mark.parametrize("key", ["fresh_n", "fresh_p"])
def test_m6_two_lo_blocks_only_when_impurity_averaged(key):
    files = {k: np.array([1., 1., 2., 2., 2.], complex).reshape(1, 1, 1, 5) for k in ("fresh_n", "fresh_p")}
    for name in _M6:
        _fresh_rings(name, files, 5)
    files[key][..., -1] = complex(2., -0.)
    for name in ("M6IIAngle", "M6IIArea"):
        with pytest.raises(ValueError, match="M rings "+key):
            _fresh_rings(name, files, 5)
    _fresh_rings("M6IIPairs", files, 5)


def test_annular_vs_disk():
    p = passport()
    gaps = []
    for order in (16, 24, 48):
        c, weights, disk = _coefficients(p, model("S3IIArea", impurity_pair_order=order))
        assert c.shape == (3, 10) and np.all(c > 0) and np.all(weights > 0)
        gaps.append(np.max(abs(c @ weights/disk-1)))
    assert gaps[0] > gaps[1] > gaps[2] and gaps[1] < 1.e-9 and gaps[2] < 1.e-12
    angle, fractions, ref = _coefficients(p, model("S3IIAngle"))
    assert ref is None and np.array_equal(fractions, weights) and not np.allclose(angle, c)


@pytest.mark.parametrize("name", ["S3IIAngle", "S3IIArea", "S3IIPairs", *_M6])
def test_detailed_exchange_and_resealed_error(name):
    p, spec = passport(), model(name)
    c, weights, _ = _coefficients(p, spec)
    groups, pairs = _groups(spec, "impurity", 4)
    if pairs == 1:
        c = (c @ weights)[:, None]
    kernel = Kernel(groups, [0], [.5], [.5], c[:, None, None, :], None)
    a = dict(wk=p["radial_weights"], current_scale=1., spin=2., step=np.pi)
    t = dict(axes=a, model=spec, passport=p)
    fields = {k: np.zeros((3, 3, 1, 4)) for k in ("L", "P")}
    w = a["wk"]
    for k in range(4):
        fields['L'][0, 0, 0, k] = k+1
        fields['P'][0, 0, 0, k] = 4-k
    report = impurity_report(t, fields, kernel)
    assert abs(report['sum_A_cm2']) < 1.e-13 and len(report['pairs']) == 6
    for row in report['pairs']:
        i, j = row['i']-1, row['j']-1
        factor = c[0, kernel.pair(i, j)]*w[i]*w[j]
        assert row['forward_A_cm2'] == pytest.approx(factor*(i+1)*(4-j))
        assert row['reverse_A_cm2'] == pytest.approx(factor*(j+1)*(4-i))
    kernel.covariance[-1, 0, 0, -1] *= 1.01
    with pytest.raises(ValueError, match="II covariance"):
        impurity_report(t, fields, kernel)


def _m6_kernel(root, t, name, amplitude):
    """Малая точка с двумя кольцами. Для LO и II заданы независимые метки."""
    spec, p = t["model"], t["passport"]
    if name != "impurity":
        if name == "LO":
            t = dict(t, model=dict(spec, groups="two_lo_one_elsewhere"))
        return _kernel(root, t, name, amplitude)
    p["resolved_physics"]["physical"]["static_relative_permittivity"] = 12.
    c, weights, _ = _coefficients(p, spec)
    paired = spec["id"] == "M6IIPairs"
    cov = (c if paired else (c @ weights)[:, None])[:, None, None, :]
    row = dict(group=[1, 2] if paired else [1, 1], shifts=[0], emission=[.5], absorption=[.5],
               covariance=_raw(root/"kernels"/"impurity_covariance.bin", cov))
    return row, cov, None


@pytest.mark.parametrize("name", _M6)
def test_m6_signed_point_and_resealed_substitutions(tmp_path, name):
    card, root = _sample(tmp_path, name, -1, kernel=_m6_kernel)
    t = _read(root)
    t["configuration"]["bdd_periods"] = 3
    t["operator"] = dict(phases=17, tails=0, dispersion="causal", periods=3, backend="band",
                         quadrature="centres")
    t["iteration"] = dict(prepare="none", steps=0, free=1, blend=.5, check_pairs=True)
    z, k = 3, 2
    angle, paired = name == "M6IIAngle", name == "M6IIPairs"
    raw = 8*z*(3+2+(3 if paired else 1))
    n = 64 if angle else 24
    reserve = 4*n*n+(64 if angle else 1024)*n+4*k+(3*z if paired else 0)
    scratch = 8*(z*(z+256)+6*z*z+reserve)
    t["environment"] = dict(julia_threads=1)
    t["storage"] = dict(kernel_bytes=raw+1024)
    t["plan"] = dict(nz=z, ne=5, nk=k, step=t["axes"]["step"], periods=3, modes=0,
                     voltage=t["voltage"], shift=-1, history=0, pad=1, matrix=16*z*z*5*k, kernel_bytes=raw+scratch)
    _seal(root, t)
    report = verify_modular(card, root)
    assert report["impurity_replay"]["coefficient_relative"] < 1.e-12
    assert ("disk_relative" in report["impurity_replay"]) == (not angle)
    assert max(report["kernel_replay"]["fresh_relative"].values()) < 2.e-14
    assert "fresh_identical_by_ring" not in report
    signed = _read(root)
    phase = dict(signed, operator={"rule": {}})
    assert _kernels(root, phase)["LO"].group == [1, 2]
    for channel, group in (("LO", [1, 1]), ("LO", [True, 2]), ("impurity", [1, 1] if paired else [1, 2])):
        broken = deepcopy(signed)
        broken["kernel_witness"][channel]["group"] = group
        _publish(root, broken)
        with pytest.raises(ValueError, match="kernel indices"):
            verify_modular(card, root)
        with pytest.raises(ValueError, match="phase shifts"):
            _kernels(root, dict(broken, operator={"rule": {}}))
    for section, key, wrong in (("plan", "kernel_bytes", raw+scratch-8*z*2),
                                ("model", "groups", "one_per_channel"),
                                ("model", "id", "S3"+name[2:])):
        broken = deepcopy(signed)
        broken[section][key] = wrong
        _publish(root, broken)
        with pytest.raises(ValueError):
            verify_modular(card, root)
