"""Спектральные массы двух колец. На грубом контуре ошибки лучей взаимно сокращаются."""
import json
import math

import numpy as np
import pytest
from test_modular import _point, _publish, _read, _series, _sha, _toml
from test_modular_kernels import _raw

from qcl_negf_results.equilibrium import _measure
from qcl_negf_results.equilibrium_matsubara import _bdd, _open_chain
from qcl_negf_results.modular import _arrays, verify_modular
from qcl_negf_results.modular_mass import verify_mass


def _mass(tmp_path, *, wannier=False, negative=False, defect=0., delta=.0001):
    nz = 6 if wannier else 3
    _, root = _point(tmp_path, 0, model="M1" if wannier else "M3", nz=nz)
    t = _read(root)
    files = _arrays(root, t)
    t["configuration"]["bdd_periods"] = 3
    t.update(request=dict(shift=0, mass_order=3), operator=dict(periods=3, quadrature="centres"),
             plan=dict(pad=0, lengths=[1], classes=5), storage=dict(required_bytes=12345), mass={},
             environment=dict(julia_threads=3, additional_safe_bytes=10**6))
    step = t["axes"]["step"]
    eye = np.eye(nz, dtype=complex)
    pi = eye.copy()
    if wannier:
        pi *= .65
        pi[0, 1], pi[1, 0] = .05j, -.05j
        t.update(projector_re=pi.real.flatten("F").tolist(), projector_im=pi.imag.flatten("F").tolist())
    node = 5*step/(2*np.pi)*eye
    window = float(np.linalg.norm(node-pi)/np.linalg.norm(pi))
    t["window"].update(by_ring=[window]*2, trace=float(np.trace(pi).real))
    t["metrics"]["window"] = window
    p = t["passport"]
    _, diagonal, links, ends = _bdd(p, _measure(t["configuration"], p, planned=True))
    radii = [float(np.linalg.norm(_open_chain(d+files["used_U"], links, ends, 3), np.inf)
                   + math.sqrt(2.5*step/(2*np.pi))) for d in diagonal.T]
    bound = 2*max(radii)
    panels = 20+4*(2+math.ceil(math.log(8*bound/step, 3)))
    buffers = 9*nz**2+2*(48*nz**2+80)
    capacity = 26+4*(6+math.ceil(math.log2(bound/step)))
    for label, order in (("low", 3), ("high", 6)):
        folder = root/"mass"/label
        folder.mkdir(parents=True)
        rows, matrices = [], []
        for k in (1, 2):
            perturb = np.zeros_like(eye)
            if label == "low":
                perturb[0, 1], perturb[1, 0] = 1j*k*delta, -1j*k*delta
            left = (pi-node)/3+perturb
            if negative and k == 1 and label == "low":
                left[2, 2] = -.01
            right = pi-node-left+(defect if k == 1 else 0.)*pi
            inner = node+2*perturb
            values = dict(node=node, inner=inner, left=left, right=right)
            matrices.append(values)
            size = np.linalg.norm(perturb)/np.linalg.norm(pi)
            row = dict(k=k, radius=radii[k-1], window=window, node_inner=float(2*size),
                       spectral=defect if k == 1 else 0., dyson=k*1.e-14, mismatch=2.e-15,
                       closure=float(np.linalg.norm(inner+left+right-pi)/np.linalg.norm(pi)),
                       minimum_psd=float(min(np.linalg.eigvalsh(a)[0] for a in values.values())))
            row.update({name+"_trace": float(np.trace(a).real) for name, a in values.items()})
            rows.append(row)
        records = {key: _raw(folder/(key+".bin"), np.stack([m[key] for m in matrices], axis=2))
                   for key in matrices[0]}
        records["projector"] = _raw(folder/"projector.bin", pi)
        metrics = dict(inside=order, outside=order, slots=2, points=panels*order, bound=bound,
                       lo=-2.5*step, hi=2.5*step,
                       required_bytes=12345+16*buffers+512+192*capacity*order+64*order**2)
        for key in ("radius", "window", "node_inner", "spectral", "closure", "dyson", "mismatch"):
            metrics[key] = max(x[key] for x in rows)
        metrics["minimum_psd"] = min(x["minimum_psd"] for x in rows)
        t["mass"][label] = dict(metrics=metrics, by_ring=rows, fileset=records)
    return root, t, files


@pytest.mark.parametrize("wannier", [False, True])
def test_two_orders_and_equal_traces(tmp_path, wannier):
    root, t, files = _mass(tmp_path, wannier=wannier)
    r = verify_mass(root, t, files)
    json.dumps(r, allow_nan=False)
    assert r["status"] == "checked" and r["diagnostic_failures"] == []
    assert not r["external_rays_recomputed"] and "outer_ray_integration" in r["unverified"]
    assert r["high"]["metrics"]["window"] > .5 and r["high"]["metrics"]["closure"] < 1.e-14
    assert r["low"]["worst_ring"]["node_inner"] == r["worst_ring"] == 2
    scale = math.sqrt(6*.65**2+2*.05**2 if wannier else 3)
    change = .0002*math.sqrt(2)/scale
    assert r["by_ring"][1]["left"] == pytest.approx(change)
    assert r["by_ring"][1]["right"] == pytest.approx(change)
    assert r["quadrature"] == pytest.approx(2*change)
    assert r["spectral_plus_change"] == pytest.approx(2*change)
    assert r["closure_plus_change"] == pytest.approx(4*change)
    for key in ("left_trace", "right_trace", "inner_trace"):
        assert r["low"]["by_ring"][1][key] == r["high"]["by_ring"][1][key]


def test_maximum_is_taken_after_adding_changes_per_ring(tmp_path):
    r = verify_mass(*_mass(tmp_path, defect=.0004))
    assert r["worst_ring"] == 1
    assert r["spectral_plus_change"] == pytest.approx(.0004+.0002*math.sqrt(2/3))
    assert r["closure_plus_change"] == pytest.approx(.0004+.0004*math.sqrt(2/3))


def test_negative_coarse_mass_is_diagnostic(tmp_path):
    r = verify_mass(*_mass(tmp_path, negative=True))
    assert r["minimum_psd"] == pytest.approx(-.01)
    assert r["high"]["metrics"]["minimum_psd"] > 0.
    assert {"mass_psd", "mass_spectral", "mass_closure"} <= set(r["diagnostic_failures"])


@pytest.mark.parametrize("key", ["k", "radius", "window", "node_inner", "spectral", "closure",
                                 "minimum_psd", "mismatch", "node_trace", "inner_trace", "left_trace", "right_trace"])
def test_row_corruption(tmp_path, key):
    root, t, files = _mass(tmp_path)
    t["mass"]["low"]["by_ring"][0][key] += 1
    with pytest.raises(ValueError, match="mass"):
        verify_mass(root, t, files)


@pytest.mark.parametrize("key", ["inside", "outside", "bound", "slots", "points", "required_bytes",
                                 "lo", "hi", "dyson", "radius", "minimum_psd", "spectral", "closure"])
def test_aggregate_corruption(tmp_path, key):
    root, t, files = _mass(tmp_path)
    t["mass"]["high"]["metrics"][key] += 1
    with pytest.raises(ValueError, match="mass"):
        verify_mass(root, t, files)


@pytest.mark.parametrize("order", [True, 1, 3., 65])
def test_order_contract(tmp_path, order):
    root, t, files = _mass(tmp_path)
    t["request"]["mass_order"] = order
    with pytest.raises(ValueError, match="mass order"):
        verify_mass(root, t, files)


@pytest.mark.parametrize("key", ["shift", "voltage", "pad", "classes", "lengths"])
def test_zero_field_only(tmp_path, key):
    root, t, files = _mass(tmp_path)
    (t if key in t else t["plan"])[key] = 1
    with pytest.raises(ValueError, match="mass"):
        verify_mass(root, t, files)


@pytest.mark.parametrize("key", ["G", "used_n", "used_U", "node", "projector", "left", "shape", "sha256"])
def test_matrix_corruption(tmp_path, key):
    root, t, files = _mass(tmp_path)
    records = t["mass"]["high"]["fileset"]
    if key in ("G", "used_n", "used_U"):
        files[key] = files[key].copy()
        files[key].flat[0] += 100j if key == "G" else 100.
    elif key in ("shape", "sha256"):
        records["right"][key] = [3, 2, 3] if key == "shape" else "0"*64
    else:
        path = root/"mass"/"high"/(key+".bin")
        a = np.fromfile(path, dtype="<c16").reshape(records[key]["shape"], order="F")
        a.flat[1 if key == "left" else 0] += .1
        records[key] = _raw(path, a)
    with pytest.raises(ValueError, match="mass|SHA-256"):
        verify_mass(root, t, files)


@pytest.mark.parametrize("where", ["mass", "mass/low", "mass/high"])
def test_unknown_entries(tmp_path, where):
    root, t, files = _mass(tmp_path)
    (root/where/"ignored.txt").touch()
    with pytest.raises(ValueError, match="mass"):
        verify_mass(root, t, files)


@pytest.mark.parametrize("key", ["julia_threads", "additional_safe_bytes"])
def test_admission(tmp_path, key):
    root, t, files = _mass(tmp_path)
    t["environment"][key] = 1
    with pytest.raises(ValueError, match="mass"):
        verify_mass(root, t, files)


def test_reader_binds_mass_to_request_and_summary(tmp_path):
    root, example, _ = _mass(tmp_path, defect=.01)
    card, base = tmp_path/"card0.toml", tmp_path/"base"/"equilibrium.toml"
    t = _series(card, root)
    for key in ("configuration", "plan", "operator", "environment", "storage", "mass"):
        t[key] = example[key]
    t["request"].update(mass_order=3)
    t["operator"].update(tails=0, phases=17, backend="band", dispersion="causal")
    t["plan"].update(nz=3, ne=5, nk=2, step=t["axes"]["step"], periods=3, modes=0, voltage=0.,
                     shift=0, history=0, matrix=16*9*5*2)
    card.write_bytes(_toml(t["request"]))
    base.write_bytes(_toml(t["configuration"]))
    t.update(input_sha256=_sha(card.read_bytes()), base_sha256=_sha(base.read_bytes()))
    _publish(root, t)
    report = verify_modular(card, root)
    assert report["mass_replay"]["status"] == "checked"
    assert "mass_spectral" in report["diagnostic_failures"] and "outer_ray_integration" in report["unverified"]
    t.pop("mass")
    _publish(root, t)
    with pytest.raises(ValueError, match="mass order"):
        verify_modular(card, root)
