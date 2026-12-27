"""Контроль выборочного обращения на трёх ячейках прямой инверсией всей цепи."""
import math

import numpy as np
import pytest

from test_modular import _base, _model, _sha

from qcl_negf_results.equilibrium import _E, _HBAR, _M0
from qcl_negf_results.equilibrium_bdd_measurement import _array
from qcl_negf_results.modular_green import _sigma, verify_green


@pytest.mark.parametrize("pad", [0, 3])
def test_constant_density_cauchy_integral_including_exterior(pad):
    width = np.array([[.25, .02j], [-.02j, .7]])
    n = np.repeat(width[:, :, None], 5, axis=2)
    rows = np.arange(-4, 9)
    sigma = _sigma(n, np.zeros_like(n), rows, pad, 16, 1)
    for e, value in zip(rows, sigma, strict=True):
        # Интеграл по одной непрерывной полосе от -1/2 до 9/2.
        h = math.log(abs((e+.5)/(e-4.5)))/(2*math.pi) if -pad <= e < 5+pad else 0.
        expected = width*(h-(.5j if 0 <= e < 5 else 0.))
        np.testing.assert_allclose(value, expected, atol=2e-16, rtol=2e-15)


def _point(tmp_path, shift, dispersion="causal"):
    cfg, _, passport, axes = _base(tmp_path/"base", 3)
    cfg["bdd_periods"] = 5
    passport["resolved_physics"]["physical"]["position_origin"] = "0.3e-9 m"
    op = dict(periods=5, tails=0, dispersion=dispersion, quadrature="centres", backend="band")
    t = dict(axes=axes, model=_model("M3"), shift=shift, voltage=shift*axes["step"], operator=op,
             passport=passport, configuration=cfg, mu=.02)
    files = {name: np.zeros((3, 3, 5, 2), complex) for name in ("used_n", "used_p", "G", "L", "P")}
    files.update(face_current=np.zeros((4, 5, 2)), used_U=np.array([.02, -.04, .03]))
    for e, k in np.ndindex(5, 2):
        x = np.array([.4+.03*e, .18j, .12-.03j*k])
        y = np.array([-.10j, .15+.08*k, .36-.04*e])
        files["used_n"][:, :, e, k] = .08*np.eye(3)+np.outer(x, x.conj())
        files["used_p"][:, :, e, k] = .12*np.eye(3)+np.outer(y, y.conj())
    return t, files


def _dense(t, files, e, k, *, phase=0., hilbert_phase=None):
    """Собираем цепь от целевой энергии, без выбора начала класса и поверхностных блоков."""
    shift, voltage = t["shift"], t["voltage"]
    a = t["axes"]
    if hilbert_phase is None:
        hilbert_phase = phase
    if shift:
        inside = [i for i in range(5) if (i-e) % shift == 0]
        if shift < 0:
            inside.reverse()
    else:
        inside = [e]
    target = inside.index(e)+2
    rows = [inside[0]-2*shift, inside[0]-shift, *inside, inside[-1]+shift, inside[-1]+2*shift]
    # Геометрия известного образца в единицах E0, L0. Проводимость задаём
    # на правой грани ячейки, условия Дирихле меняют только две диагонали.
    w, mass = np.array([1., 2., 2.]), np.array([.067, .09, .09])
    kinetic = _HBAR**2/(2*_M0*_E*.2*1e-18)
    conductance = 2*kinetic/(w*mass+np.roll(w*mass, -1))
    links = -conductance/np.sqrt(w*np.roll(w, -1))
    diagonal = (conductance+np.roll(conductance, 1))/w + np.array([0., .75, .75])
    diagonal += kinetic*(.1*k)**2/mass+files["used_U"]
    diagonal += voltage*(.5-(np.array([.5, 2., 4.])-.3)/5.)
    off = np.tile(links, len(rows))[:-1]
    B = -np.diag(off.astype(complex), 1)-np.diag(off, -1)
    N, P = np.zeros_like(B), np.zeros_like(B)
    for period, row in enumerate(rows):
        sl = slice(3*period, 3*period+3)
        energy = a["en"][e]+(period-target)*voltage+phase*a["step"]
        B[sl, sl] += np.diag(energy-diagonal)
        if 0 <= row < 5:
            N[sl, sl] = files["used_n"][:, :, row, k]
            P[sl, sl] = files["used_p"][:, :, row, k]
            B[sl, sl] += .5j*(N[sl, sl]+P[sl, sl])
        elif t["operator"]["dispersion"] == "truncated":
            continue
        for i in range(5):
            ratio = abs(((row-i+.5)+hilbert_phase)/((row-i-.5)+hilbert_phase))
            width = files["used_n"][:, :, i, k]+files["used_p"][:, :, i, k]
            B[sl, sl] -= width*(math.log(ratio)/(2*math.pi))
    for edge in (0, -1):
        B[edge, edge] -= (kinetic/(mass[edge]*w[edge])-conductance[-1])/w[edge]
    G = np.linalg.inv(B)
    L = G@N@G.conj().T
    row = 3*target
    sl = slice(row, row+3)
    for name, value in (("G", G), ("L", L), ("P", G@P@G.conj().T)):
        files[name][:, :, e, k] = value[sl, sl]
    files["face_current"][:, e, k] = 2*off[row-1:row+3]*np.diag(L, 1)[row-1:row+3].imag


@pytest.mark.parametrize("dispersion", ["causal", "truncated"])
@pytest.mark.parametrize("shift", [0, 1, -1, 2, -2, 3, -3])
def test_shared_and_even_classes_match_full_inverse(tmp_path, shift, dispersion):
    t, files = _point(tmp_path, shift, dispersion)
    samples = [(0, 0), (1, 0), (3, 0), (4, 0), (2, 1)]
    for e, k in samples:
        _dense(t, files, e, k)
    report = verify_green(t, files, samples)
    assert report["status"] == "checked" and report["max_error"] < 2e-13
    assert [(s["e"], s["k"]) for s in report["samples"]] == samples
    for row in report["samples"]:
        assert row["origin"]+row["offset"]*shift == row["e"]
        assert row["errors"].keys() == {"G", "L", "P", "left", "right"}
    if abs(shift) == 2:
        assert {s["periods"] for s in report["samples"]} == {6, 7}


def test_automatic_selection_and_independent_seams(tmp_path):
    t, files = _point(tmp_path, -2)
    for e, k in np.ndindex(5, 2):
        _dense(t, files, e, k)
    face = files["face_current"]
    peak = np.unravel_index((abs(face[0])+abs(face[-1])).argmax(), (5, 2))
    selected = verify_green(t, files)["samples"]
    assert {(s["e"], s["k"]) for s in selected} == {peak, (2, 0)}
    for name, idx in (("left", 0), ("right", -1)):
        assert abs(face[idx, 2, 1]) > 1e-6
        face[idx, 2, 1] *= -1
        with pytest.raises(ValueError, match="Green "+name):
            verify_green(t, files, [(2, 1)])
        face[idx, 2, 1] *= -1


@pytest.mark.parametrize("name", ["G", "L", "P"])
def test_mismatched_central_block(tmp_path, name):
    t, files = _point(tmp_path, 1)
    _dense(t, files, 2, 1)
    files[name][0, 0, 2, 1] += .001
    with pytest.raises(ValueError, match="Green "+name):
        verify_green(t, files, [(2, 1)])


def test_dispersion_is_not_zero_outside_in_causal_model(tmp_path):
    t, files = _point(tmp_path, 1)
    _dense(t, files, 0, 0)
    t["operator"]["dispersion"] = "truncated"
    with pytest.raises(ValueError, match="Green G"):
        verify_green(t, files, [(0, 0)])


def test_budgets_scope_and_indices(tmp_path):
    t, files = _point(tmp_path, 1)
    for kw in (dict(max_bytes=4096), dict(max_work=1)):
        with pytest.raises(ValueError, match="budget"):
            verify_green(t, files, [(2, 1)], **kw)
    for samples in ([], [(1, 1)]*2, [(5, 0)], [(1, -1)], [(True, 1)]):
        with pytest.raises(ValueError, match="sample|indices"):
            verify_green(t, files, samples)
    t["model"] = _model("M2")
    with pytest.raises(ValueError, match="coordinate operator"):
        verify_green(t, files)


def test_read_only_artifacts_and_explicit_memory_limit(tmp_path):
    t, files = _point(tmp_path, -1)
    _dense(t, files, 1, 0)
    mapped, hashes = {}, {}
    for key, data in files.items():
        path = tmp_path/(key+".bin")
        raw = data.astype("<c16" if np.iscomplexobj(data) else "<f8").tobytes(order="F")
        path.write_bytes(raw)
        hashes[path] = _sha(raw)
        meta = dict(shape=list(data.shape), sha256=hashes[path],
                    element="ComplexF64" if np.iscomplexobj(data) else "Float64")
        mapped[key] = _array(tmp_path, key, meta, "little")
        assert not mapped[key].flags.writeable
    selected = [(np.int64(1), np.int64(0))]
    result = verify_green(t, mapped, selected)
    reduced = verify_green(t, mapped, selected, max_bytes=result["estimated_bytes"]-1)
    assert reduced["estimated_bytes"] < result["estimated_bytes"]
    assert reduced["max_error"] < 2e-13
    assert all(_sha(path.read_bytes()) == digest for path, digest in hashes.items())
