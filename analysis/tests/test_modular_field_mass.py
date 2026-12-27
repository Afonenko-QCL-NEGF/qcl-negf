"""Независимые матричные примеры для общих торцов и отдельной опорной цепи."""
import json
import math

import numpy as np
import pytest
from qcl_negf_results.equilibrium import _measure
from qcl_negf_results.equilibrium_matsubara import _bdd, _open_chain
from qcl_negf_results.modular import _arrays, verify_modular
from qcl_negf_results.modular_field_mass import _hamiltonian_norm, verify_field_mass
from qcl_negf_results.modular_field_mass_plan import _bands, _fixed_bytes
from test_modular import _point, _publish, _read, _series, _sha, _toml
from test_modular_kernels import _raw


def _radii(t, files):
    p, a = t["passport"], t["axes"]
    _, diagonal, links, ends = _bdd(p, _measure(t["configuration"], p, planned=True))
    v, step = t["voltage"], a["step"]
    faces = np.array(a["faces_nm"])
    x = ((faces[1:]+faces[:-1])/2-.3)/faces[-1]
    result = []
    for d in diagonal.T:
        base = d+files["used_U"]+v*(.5-x)
        h = _open_chain(base, links, ends, 3)-np.diag(np.repeat([-v, 0., v], len(d)))
        result.append(float(max(np.linalg.norm(h, np.inf), 2.5*step+abs(v))+math.sqrt(2.5*step/(2*np.pi))))
    return result


def _lanes(shift, order):
    """Перебор исходных индексов в физических классах без формулы длины полосы."""
    result = []
    for r in range(1, abs(shift)+1):
        ids = list(range(r, 6, abs(shift)))
        if shift < 0:
            ids.reverse()
        if result and result[-1]["count"] == len(ids):
            result[-1]["last"] = r
            continue
        mid = len(ids)//2
        result.append({"first": r, "last": r, "count": len(ids), "first_centre": -mid, "last_centre": len(ids)-mid-1,
                       "origin": ids[mid], "periods": len(ids)+2, "method": "direct", "points": 18*order})
    return result


def _level(t, root, pi, fixed, radii, name, order, *, negative, defect):
    shift = t["shift"]
    step = t["axes"]["step"]
    nz = len(pi)
    node = 5*step/(2*np.pi)*np.eye(nz, dtype=complex)
    area = root/"mass"/name
    area.mkdir(parents=True)
    records = {key: _raw(area/(key+".bin"), value)
               for key, value in (("projector", pi), ("reference_projector", fixed))}
    rings, blocks = [], []
    for k in (1, 2):
        delta = np.zeros_like(pi)
        if name == "low":
            delta[0, 1], delta[1, 0] = 1j*k*.0001, -1j*k*.0001
        inner = node+2*delta
        ref = node+.01*fixed-delta
        left = (fixed-node-.01*fixed)/3+2*delta
        right = fixed-ref-left+(defect if k == 1 else 0)*fixed
        if negative and k == 2 and name == "low":
            left[2, 2] = -.01
        blocks.append({"node": node, "inner": inner, "reference_inner": ref,
                       "reference_left": left, "reference_right": right})

        def norm(matrix, divisor=pi):
            return float(np.linalg.norm(matrix)/np.linalg.norm(divisor))

        def minimum(*matrices):
            return float(min(np.linalg.eigvalsh(matrix)[0] for matrix in matrices))

        fixed_row = {"enabled": True, "radius": radii[k-1], "window": norm(ref-fixed, fixed),
                     "closure": norm(ref+left+right-fixed, fixed), "inner_difference": norm(inner-ref),
                     "minimum_psd": minimum(ref, left, right), "dyson": 2.e-15,
                     "inner_trace": float(ref.trace().real), "left_trace": float(left.trace().real),
                     "right_trace": float(right.trace().real)}
        rings.append({"k": k, "dyson": 1.e-15, "mismatch": 2.e-14, "sigma_error": 3.e-15,
                      "piece_error": 3*norm(delta), "node_inner": 2*norm(delta), "window": norm(node-pi),
                      "minimum_psd": minimum(node, inner), "node_trace": float(node.trace().real),
                      "inner_trace": float(inner.trace().real), "reference": fixed_row})
    for key in blocks[0]:
        records[key] = _raw(area/(key+".bin"), np.stack([r[key] for r in blocks], axis=2))
    t["window"].update(by_ring=[r["window"] for r in rings], trace=float(pi.trace().real))
    t["metrics"]["window"] = rings[0]["window"]
    t["checks"][-1]["metrics"]["window"] = rings[0]["window"]
    bound = 2*max(radii)
    bands = _lanes(shift, order)
    panels = 20+4*(2+math.ceil(math.log(8*bound/step, 3)))
    length = max(b["periods"] for b in bands)
    # Дополнение FFT не нужно ни на одной из коротких цепей.
    working = nz**2*(10+4*length+64)+200
    base = 12345+16*(2*working+20*nz**2)+512*(length+2)+_fixed_bytes(t)
    capacity = (26+4*(6+math.ceil(math.log2(bound/step))))*order
    ref = {"enabled": True, "periods": 3, "bound": bound, "points": panels*order, "method": "direct",
           "projector_trace": float(fixed.trace().real), "projector_gap": norm(fixed-pi)}
    metrics = {"domain": "shared_inner", "full_sum_rule": False, "inside": order, "outside": order,
               "lo": -2.5*step, "hi": 2.5*step, "slots": 2, "points": 18*order*len(bands),
               "required_bytes": base+192*capacity*(len(bands)+1)+64*order**2, "variation": 0.,
               "projector_trace": float(pi.trace().real), "reference": ref}
    for k in ("window", "node_inner", "piece_error", "dyson", "mismatch", "sigma_error"):
        metrics[k] = max(r[k] for r in rings)
    for k in ("window", "closure", "inner_difference", "dyson", "radius"):
        ref[k] = max(r["reference"][k] for r in rings)
    metrics["minimum_psd"] = min(r["minimum_psd"] for r in rings)
    ref["minimum_psd"] = min(r["reference"]["minimum_psd"] for r in rings)
    return {"by_ring": rings, "metrics": metrics, "bands": bands, "fileset": records}


def _mass(tmp_path, shift=-2, *, wannier=False, backend="band", negative=False, defect=0., previous=None):
    nz, modes = (6, 5) if wannier else (3, 0)
    card, root = _point(tmp_path, shift, previous, model="M1" if wannier else "M3", nz=nz)
    t = _series(card, root, mode="used" if previous else None)
    files = _arrays(root, t)
    t["configuration"]["bdd_periods"] = 3
    t["passport"]["resolved_physics"]["physical"]["position_origin"] = "0.3e-9 m"
    t["request"].update(mass_order=3, backend=backend)
    card.write_bytes(_toml(t["request"]))
    base = tmp_path/"base"/"equilibrium.toml"
    base.write_bytes(_toml(t["configuration"]))
    stride = abs(shift)
    counts = sorted({len(range(r, 6, stride)) for r in range(1, stride+1)})
    t.update(input_sha256=_sha(card.read_bytes()), base_sha256=_sha(base.read_bytes()), mass={},
             operator={"periods": 3, "quadrature": "centres", "dispersion": "causal", "tails": int(wannier),
                       "phases": 17, "backend": backend},
             plan={"nz": nz, "nk": 2, "ne": 5, "step": t["axes"]["step"], "periods": 3, "modes": modes,
                   "matrix": 16*nz**2*5*2, "shift": shift, "voltage": t["voltage"], "pad": stride,
                   "classes": stride, "lengths": counts, "history": 0},
             storage={"required_bytes": 12345}, environment={"julia_threads": 3, "additional_safe_bytes": 10**7})
    pi = np.eye(nz, dtype=complex)
    if wannier:
        pi *= .65
        pi[0, 1], pi[1, 0] = .05j, -.05j
    t.update(projector_re=pi.real.flatten("F").tolist(), projector_im=pi.imag.flatten("F").tolist())
    fixed = .90*pi if wannier and counts[0] > 1 else pi
    radii = _radii(t, files)
    for name, order in (("low", 3), ("high", 6)):
        t["mass"][name] = _level(t, root, pi, fixed, radii, name, order, negative=negative, defect=defect)
    _publish(root, t)
    return root, _read(root), files


@pytest.mark.parametrize("shift", [-4, -2, -1, 1, 2, 4])
@pytest.mark.parametrize("backend,wannier,expected", [
    ("band", False, 34128), ("band", True, 853312), ("direct", False, 36000), ("direct", True, 99744)])
def test_two_orders_and_independent_support(tmp_path, shift, backend, wannier, expected):
    root, t, files = _mass(tmp_path, shift, backend=backend, wannier=wannier)
    assert _fixed_bytes(t) == expected
    result = verify_field_mass(root, t, files)
    json.dumps(result, allow_nan=False)
    assert result["diagnostic_failures"] == []
    assert result["scope"] == "saved_matrices_and_centres" and result["checked_arrays"] == 14
    assert not result["full_sum_rule"] and not result["inner_contour_recomputed"]
    assert not result["external_rays_recomputed"] and "shared_inner_integration" in result["unverified"]
    assert ("reference_projector_construction" in result["unverified"]) == wannier
    assert result["high"]["metrics"]["window"] > .5
    assert result["high"]["metrics"]["reference"]["closure"] < 1.e-14
    assert result["worst_ring"]["node_inner_plus_change"] == 2
    assert result["node_inner_plus_change"] == pytest.approx(
        .0004*math.sqrt(2/(6*.65**2+2*.05**2 if wannier else 3)))
    assert result["high"]["metrics"]["reference"]["projector_gap"] == pytest.approx(
        .1 if wannier and abs(shift) <= 2 else 0.)
    assert result["low"]["by_ring"][0]["inner_trace"] == result["high"]["by_ring"][0]["inner_trace"]


def test_separate_closure_and_worst_ring(tmp_path):
    result = verify_field_mass(*_mass(tmp_path, defect=.01))
    assert result["worst_ring"]["reference_closure_plus_change"] == 1
    assert result["reference_closure_plus_change"] == pytest.approx(.01+.0004*math.sqrt(2/3))
    assert result["diagnostic_failures"] == ["field_mass_reference_closure"]
    assert result["worst_ring"]["node_inner_plus_change"] == 2


def test_negative_coarse_mass_stays_visible(tmp_path):
    result = verify_field_mass(*_mass(tmp_path, negative=True))
    assert result["reference_minimum_psd"] == pytest.approx(-.01)
    assert result["minimum_psd"] > 0.
    assert "field_mass_reference_psd" in result["diagnostic_failures"]


@pytest.mark.parametrize("h", [1, 2, 5])
@pytest.mark.parametrize("voltage", [-.4, .4])
def test_fixed_bound_accounts_for_period_tilt_and_end_walls(h, voltage):
    diagonal, links = np.array([-.8, .2, .5]), np.array([-.7, -.35])
    ends = np.array([-.6, .77, -.31])
    direct = _open_chain(diagonal, links, ends, 2*h+1)
    direct -= np.diag(voltage*np.repeat(np.arange(-h, h+1), len(diagonal)))
    assert _hamiltonian_norm(diagonal, links, ends, h, voltage) == pytest.approx(np.linalg.norm(direct, np.inf))


@pytest.mark.parametrize("shift", [-27, -2, -1, 1, 2, 27])
def test_bands_cover_all_energies_once(shift):
    bands = _bands(1793, shift, 11, 6)
    indices = []
    for b in bands:
        assert b["method"] == ("fft" if abs(shift) <= 2 else "direct")
        for r in range(b["first"], b["last"]+1):
            values = [b["origin"]+(r-b["first"])+shift*m for m in range(b["first_centre"], b["last_centre"]+1)]
            expected = list(range(r, 1794, abs(shift)))
            assert values == (expected if shift > 0 else expected[::-1])
            indices.extend(values)
    assert sorted(indices) == list(range(1, 1794))


@pytest.mark.parametrize("level", ["low", "high"])
@pytest.mark.parametrize("key", ["node", "inner", "reference_left", "reference_right", "reference_inner",
                                 "projector", "reference_projector", "shape", "sha256", "element"])
def test_all_matrices_are_read(tmp_path, level, key):
    root, t, files = _mass(tmp_path)
    records = t["mass"][level]["fileset"]
    if key in ("shape", "sha256", "element"):
        records["reference_right"][key] = {"shape": [3, 2, 3], "sha256": "0"*64, "element": "Float64"}[key]
    else:
        path = root/"mass"/level/(key+".bin")
        a = np.fromfile(path, dtype="<c16").reshape(records[key]["shape"], order="F")
        a.flat[0] += .2
        records[key] = _raw(path, a)
    with pytest.raises(ValueError, match="mass|SHA-256"):
        verify_field_mass(root, t, files)


@pytest.mark.parametrize("path", [
    ("metrics", "full_sum_rule"), ("metrics", "domain"), ("metrics", "required_bytes"), ("metrics", "points"),
    ("metrics", "slots"), ("metrics", "lo"), ("metrics", "hi"), ("metrics", "variation"),
    ("metrics", "reference", "enabled"), ("metrics", "reference", "bound"), ("metrics", "reference", "points"),
    ("metrics", "reference", "periods"), ("metrics", "reference", "projector_gap"), ("metrics", "reference", "method"),
    ("by_ring", 0, "k"), ("by_ring", 0, "node_inner"), ("by_ring", 1, "piece_error"),
    ("by_ring", 0, "reference", "radius"), ("by_ring", 1, "reference", "inner_difference"),
    ("by_ring", 0, "reference", "left_trace"), ("by_ring", 0, "reference", "closure"),
    *(("bands", 0, k) for k in ("first", "last", "first_centre", "last_centre", "origin", "count", "periods",
                                 "points", "method"))])
def test_corrupt_rows_or_plan(tmp_path, path):
    root, t, files = _mass(tmp_path)
    parent = t["mass"]["high"]
    for k in path[:-1]:
        parent = parent[k]
    k = path[-1]
    old = parent[k]
    parent[k] = {bool: lambda: not old, str: lambda: "wrong"}.get(type(old), lambda: old+1)()
    with pytest.raises(ValueError, match="mass"):
        verify_field_mass(root, t, files)


@pytest.mark.parametrize("key,value", [
    ("shift", 0), ("shift", True), ("voltage", 0.), ("plan.pad", 0), ("plan.classes", 1),
    ("plan.lengths", [3, 2]), ("plan.periods", 5), ("axes.step", 0.), ("axes.en", [0.]*5),
    ("request.shift", 2), ("request.mass_order", True), ("request.mass_order", 65),
    ("operator.dispersion", "truncated"), ("operator.periods", 2), ("environment.additional_safe_bytes", 1),
    ("environment.julia_threads", 1)])
def test_degenerate_or_inconsistent_inputs(tmp_path, key, value):
    root, t, files = _mass(tmp_path)
    if "." in key:
        name, subkey = key.split(".")
        t[name][subkey] = value
    else:
        t[key] = value
    with pytest.raises(ValueError, match="mass"):
        verify_field_mass(root, t, files)


@pytest.mark.parametrize("key", ["used_n", "used_p", "used_U", "G", "zero_projector", "left_hermitian", "shape"])
def test_source_and_projector_corruption(tmp_path, key):
    root, t, files = _mass(tmp_path, wannier=True)
    if key in files:
        files[key] = files[key].copy()
        files[key].flat[0] += 100j if key == "G" else 100.
    elif key == "shape":
        files["G"] = files["G"][:, :, :-1]
    else:
        name = "reference_projector" if key == "zero_projector" else "reference_left"
        path = root/"mass"/"high"/(name+".bin")
        records = t["mass"]["high"]["fileset"]
        array = np.fromfile(path, dtype="<c16").reshape(records[name]["shape"], order="F")
        if key == "zero_projector":
            array.fill(0.)
        else:
            array[1, 0, 0] += .1
        records[name] = _raw(path, array)
    with pytest.raises(ValueError, match="mass"):
        verify_field_mass(root, t, files)


def test_public_reader_checks_resealed_parent_and_different_field(tmp_path):
    parent, prior, _ = _mass(tmp_path, 2)
    root, t, _ = _mass(tmp_path, -1, previous=parent)
    card = tmp_path/"card-1.toml"
    report = verify_modular(card, root, restart=parent)
    assert report["restart"]["previous_shift"] == 2
    assert report["mass_replay"]["domain"] == "shared_inner"
    assert "reference_contour_integration" in report["unverified"]
    prior["mass"]["high"]["bands"][0]["first_centre"] -= 1
    _publish(parent, prior)
    t["previous_sha256"] = _sha((parent/"summary.toml").read_bytes())
    _publish(root, t)
    with pytest.raises(ValueError, match="mass bands"):
        verify_modular(card, root, restart=parent)
