"""Разрешимая цепь с невидимыми полюсами и прежний обрыв самоэнергии."""

import hashlib
import json

import numpy as np
import pytest
from qcl_negf_results import equilibrium_bdd_mass as mass
from qcl_negf_results.equilibrium import _read_modes

_W = .019


def _known_bound(*args, source):
    assert source is None
    return np.array([[[_W]]])


def _case(shift=3, cut=False):
    """Три периода с двумя узлами и одной боковой орбиталью в каждом."""
    n, pad, guard, step = 64, 8, 32, .08
    eta = 5.75*step
    q = np.array([.8, .6])
    pole = -.155
    field = shift*step
    rule = dict(first=-n//2, length=n, pad=pad, step=step, phase=.5, y=5.75, cut=-1., tau=.1)
    diagonal = np.array([.163, 3.40])
    pot = np.array([.03, -.01])
    link, hop, left, right = -.17, -.08, .022, -.014
    x = np.arange(-n//2-guard, n//2+guard)*step+.5*step
    full = _W/(x+1j*eta-pole)
    if cut:
        full[:guard] = full[-guard:] = 0.
    centre = slice(guard, -guard)
    lower = _W/(x[centre]-pole)
    m = dict(kind="extended-line-v1", source="used", status="conditional", first=-n//2-guard,
             length=n+2*guard, phase=.5, step=step, y=5.75, guard=guard, thermal_steps=10,
             thermal_free=8, steps=12, free_count=9, r_sigma=1e-13, r_green=2e-13, r_inner=1e-12,
             r_inner_weighted=1e-13, number=1., profile_L1=0., minimum_psd=float(-full.imag.max()),
             jump_error=0.)
    f = dict(shift=shift, voltage=field, potential=[0., 0.], rule=rule, status="unbalanced", mass=m)
    b = dict(periods=3, kT=.02, hop=hop, left=left, right=right, continuation=f)
    t = dict(passport={}, matsubara=b, mode_endian="little", mode_files={})
    cfg = dict(rank=1, rings=1)
    measure = np.array([0., .5, 1.]), np.ones(2), step, np.ones(1)
    files = dict(bdd_frame=q[:, None], bdd_diagonal=diagonal[:, None], bdd_links=np.array([link]),
                 bdd_used_U=pot, bdd_mass_h=full[None, None, :, None])
    for name, vec in (("r", lower), ("h", full[centre]), ("n", 0.*lower), ("p", 0.*lower)):
        files["bdd_used_"+name] = vec[None, None, :, None].astype(complex)

    # Эталон целиком в пространстве исходных координат и орбиталей.
    # Оператор эрмитов, в том числе при ненулевом смещении поля.
    base = np.diag(np.r_[diagonal+pot+field*np.array([.25, -.25]), pole])
    base[0, 1] = base[1, 0] = link
    base[:2, 2] = base[2, :2] = q*np.sqrt(_W)
    dense = np.kron(np.eye(3), base)-np.diag(field*np.repeat([-1., 0., 1.], 3))
    dense[0, 0] += left
    dense[7, 7] += right
    dense[1, 3] = dense[3, 1] = dense[4, 6] = dense[6, 4] = hop
    roots, vectors = np.linalg.eigh(dense)
    weights = (q @ vectors[3:5])**2
    total = 0.
    for j in range(n):
        live = dense.copy()
        for i in range(3):
            if cut and not 0 <= j+(i-1)*shift < n:
                v = slice(3*i, 3*i+2)
                live[v, 3*i+2] = live[3*i+2, v] = 0.
        g = np.linalg.inv((x[guard+j]+1j*eta)*np.eye(9)-live)
        total -= step*(q @ g[3:5, 3:5] @ q).imag/np.pi
    files["bdd_mass_Y0"] = np.array([[[total]]], complex)
    edge = n*step/2.
    tails = [np.arctan2(eta, roots+edge) @ weights/np.pi, np.arctan2(eta, edge-roots) @ weights/np.pi]
    return (t, cfg, measure, files), tails


@pytest.mark.parametrize("shift", [3, -3])
def test_mass_with_unresolved_real_poles(tmp_path, monkeypatch, shift):
    """Γ=0 в каждом узле нижней оси, спектр полной цепи имеет девять полюсов."""
    args, exact = _case(shift)
    t, cfg, _, files = args
    t["mode_endian"] = "little" if shift > 0 else "big"
    monkeypatch.setattr(mass, "_bound", _known_bound)
    shapes = mass.mass_shapes(t, cfg)
    for name, shape in shapes.items():
        raw = files[name].astype("<c16" if shift > 0 else ">c16").tobytes(order="F")
        (tmp_path/(name+".bin")).write_bytes(raw)
        t["mode_files"][name] = dict(element="ComplexF64", shape=list(shape),
                                     sha256=hashlib.sha256(raw).hexdigest())
        files[name] = _read_modes(tmp_path, t, name, shape)
    result = mass.replay_mass(*args)
    json.dumps(result, allow_nan=False)
    assert result["status"] == "conditional" and result["scope"] == "upper_line_only"
    row = result["rings"][0]
    assert row["lower"]["raw_error"] == pytest.approx(1.)
    upper = row["upper"]
    assert upper["residual"] <= upper["budget"] < upper["worst"] <= 1e-3
    assert exact[1] > .2
    for target, part in zip(exact, upper["sides"], strict=True):
        assert abs(target-part["trace"]) <= part["budget"]
    name = "bdd_mass_h"
    t["mode_files"][name]["sha256"] = "0"*64
    with pytest.raises(ValueError, match="SHA-256"):
        _read_modes(tmp_path, t, name, shapes[name])


def test_cut_h_breaks_pick_despite_correct_centre(monkeypatch):
    args, _ = _case(cut=True)
    monkeypatch.setattr(mass, "_bound", _known_bound)
    report = mass.replay_mass(*args)
    row = report["rings"][0]
    assert report["status"] == "unresolved" and "upper" not in row
    assert row["Y0_error"] < 1e-12 and row["h_psd"] >= 0.
    assert "h_pick" in row["reasons"] and "Y_pick" in row["reasons"]


@pytest.mark.parametrize("key, value", [("free_count", 7), ("thermal_free", 0), ("guard", 16),
                                         ("source", "fresh"), ("y", 1.), ("r_green", 1e-5),
                                         ("r_inner", 1e-7), ("r_inner_weighted", 1e-7),
                                         ("profile_L1", 1e-9), ("jump_error", 1e-9),
                                         ("number", 1.002), ("minimum_psd", -1e-9)])
def test_mass_card_refusal(key, value):
    (t, cfg, _, _), _ = _case()
    t["matsubara"]["continuation"]["mass"][key] = value
    with pytest.raises(ValueError, match="BDD mass"):
        mass.mass_shapes(t, cfg)


def test_card_absent_and_unresolved():
    args, _ = _case()
    t, cfg, _, files = args
    f = t["matsubara"]["continuation"]
    m = f.pop("mass")
    assert mass.mass_shapes(t, cfg) == {}
    f["mass"] = {k: m[k] for k in ("kind", "source", "first", "length", "phase", "step", "y", "guard")}
    f["mass"].update(status="unresolved", reason="history")
    with pytest.raises(ValueError, match="BDD unresolved matrices"):
        mass.replay_mass(*args)
    for name in ("bdd_mass_h", "bdd_mass_Y0"):
        del files[name]
    assert mass.replay_mass(*args) == dict(status="unresolved", reason="history")


def test_bad_centre(monkeypatch):
    args, _ = _case()
    monkeypatch.setattr(mass, "_bound", _known_bound)
    args[-1]["bdd_mass_Y0"][0, 0, 0] += .001
    with pytest.raises(ValueError, match="BDD mass saved Y0"):
        mass.replay_mass(*args)


@pytest.mark.parametrize("key", ["bdd_mass_h", "bdd_mass_Y0"])
def test_wrong_shape(key):
    args, _ = _case()
    args[-1][key] = args[-1][key].reshape(-1)
    with pytest.raises(ValueError, match="BDD mass file"):
        mass.replay_mass(*args)


def test_wrong_minimum(monkeypatch):
    args, _ = _case()
    monkeypatch.setattr(mass, "_bound", _known_bound)
    args[0]["matsubara"]["continuation"]["mass"]["minimum_psd"] += .001
    with pytest.raises(ValueError, match="BDD mass minimum_psd"):
        mass.replay_mass(*args)


def test_disc_contains_known_matrix_measure():
    """Проверка сопряжения для некоммутирующих комплексных вычетов."""
    from qcl_negf_results.equilibrium_bdd_mass_contour import _Disc

    j = np.arange(19)
    vectors = np.stack((.07+.024j*np.cos(1.7*j), .045*np.sin(j)+.08j*np.cos(.3*j)), axis=-1)
    residues = vectors[:, :, None]*vectors[:, None, :].conj()
    poles = .29*j-1.6

    def exact(z):
        return np.einsum("ij,jab->iab", 1./(z[:, None]-poles), residues)

    sites = np.linspace(-1.3, 2.8, 6)+.27j
    target = np.array([-.91+.36j, .53+.83j, 1.07+3.1j, 2.17+12.j])
    delta = 1e-9
    sampled = exact(sites)+np.array([[.4j, -.1j], [.03, .15]])*delta
    disc = _Disc(sites, sampled, residues.sum(0), delta)
    centre, a, b, _ = disc.evaluate(target)
    d = exact(target)-centre
    slack = a-d @ np.linalg.solve(b, d.swapaxes(1, 2).conj())
    assert np.linalg.eigvalsh(slack).min() >= -1e-12
    with pytest.raises(np.linalg.LinAlgError):
        _Disc(sites, sampled, .001*residues.sum(0), delta)
