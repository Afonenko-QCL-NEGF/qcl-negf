"""Независимые контроли меры |κ−κ′| и среднего примесной ковариации."""
import hashlib
import math

import numpy as np
import pytest
from test_equilibrium import _fixture
from test_equilibrium_matsubara_sources import _case, _slab

from qcl_negf_results import equilibrium_matsubara_sources as ms
from qcl_negf_results.equilibrium import _E, _EPS0, _impurity_mode, _radial, verify_equilibrium
from qcl_negf_results.equilibrium_annular import _gauss48, _overlap, annular_faces, annular_transfer
from qcl_negf_results.equilibrium_contour import _vertices


def _moment(a, b, power):
    # Равномерная мера по κ² даёт геометрическую сумму без разности близких степеней.
    return sum(a**(2*s)*b**(2*(power-s)) for s in range(power+1))/(power+1)


@pytest.mark.parametrize("gauss", [False, True])
def test_even_moments_and_swapped_rings(gauss):
    options = dict(gauss_edges=[0., 1/36, 1/9, .25, 1.], gauss_orders=[2, 2, 2, 3]) if gauss else {}
    k, wk = _radial(dict(rings=9 if gauss else 7, kmax_nm_inv=6., **options))
    faces = annular_faces(k, wk)
    for i, j in zip(*np.triu_indices(len(k)), strict=True):
        a, b = faces[i:i+2]
        c, d = faces[j:j+2]
        q, w = annular_transfer(faces, i, j)
        np.testing.assert_array_equal((q, w), annular_transfer(faces, j, i))
        assert np.all(w > 0) and max(0., c-b) < min(q) and max(q) < b+d
        for n in range(5):
            # В разложении |κ−κ′ exp(iφ)|^{2n} остаются только парные степени.
            exact = sum(math.comb(n, h)**2*_moment(a, b, h)*_moment(c, d, n-h) for h in range(n+1))
            assert math.isclose(w @ q**(2*n), exact, rel_tol=1e-12)


def test_overlapping_disks_and_concentric_annuli():
    q = np.linspace(.001, 3.999, 300)
    # Два равных круга радиуса 2 дают удвоенный круговой сегмент.
    exact = 8*np.arccos(q/4)-.5*q*np.sqrt((4-q)*(4+q))
    np.testing.assert_allclose(_overlap(0., 2., 0., 2., q), exact, rtol=2e-13, atol=1e-14)
    # Меньшее кольцо полностью лежит внутри большего.
    np.testing.assert_allclose(_overlap(.5, 1., .2, 2., q[q < .3]), .75*np.pi, rtol=5e-15)


def test_one_disk_scattering_channels_and_contour():
    sample = _case()
    cfg, p = sample["cfg"], sample["p"]
    cfg["impurity_radial"] = p["impurity_radial"] = "cell_pair"
    with pytest.raises(ValueError, match="fresh impurity"):
        ms.verify_matsubara_scattering(**sample)
    # Независимая плотность расстояний в диске. q = 2 R sin(φ).
    z, w = np.polynomial.legendre.leggauss(80)
    phi, radius = (z+1)*np.pi/4, math.sqrt(4*math.pi*.015)
    s, c = np.sin(phi), np.cos(phi)
    measure = 4*w*s*c*(np.pi/2-phi-s*c)
    assert math.isclose(measure.sum(), 1., rel_tol=1e-14)
    factor = measure @ (.4/(.4+2*radius*s))**2
    assert 0 < factor < .5
    sample["fresh"][..., 2] *= factor
    out = ms.verify_matsubara_scattering(**sample)
    assert out["impurity_radial"] == "cell_pair"
    assert max(out["channel_residuals"].values()) < 1e-12
    # Вещественная и верхняя линии должны получить тот же единственный вес.
    shifts, *_ = _vertices(p, cfg, sample["measure"], sample["frame"], sample["kT"], 1)
    assert shifts[0][0] == 0
    np.testing.assert_allclose(shifts[0][2].item()*sample["green"], sample["fresh"][..., 2], rtol=1e-12)


def test_tensor_product_of_radii_and_azimuth_before_projection():
    p, raw, x, widths, _ = _slab()
    faces = np.array([0., .125, .375, .5])
    k, wk = np.array([0., .25, .5]), np.diff(faces**2)/(4*math.pi)
    p.update(radial_weights=wk.tolist(), k_nm_inv=(k/2).tolist())
    frame = np.array([[1., 1.], [1., -1.], [0., 2.]])/np.sqrt([2., 6.])
    node, *rough = ms._elastic(p, raw, x, widths, frame, k, 8)
    p["impurity_radial"] = "cell_pair"
    grid, *again = ms._elastic(p, raw, x, widths, frame, k, 8)
    for before, after in zip(rough, again, strict=True):
        np.testing.assert_array_equal(before, after)
    # Первое и последнее кольца разделены зазором. Считаем прямую
    # тройную квадратуру без перехода к мере длины вектора передачи.
    z, w = np.polynomial.legendre.leggauss(32)
    a, b = faces[:2]
    c, d = faces[-2:]
    r = np.sqrt(.5*((1-z)*a*a+(1+z)*b*b))[:, None, None]
    s = np.sqrt(.5*((1-z)*c*c+(1+z)*d*d))[None, :, None]
    q = np.sqrt(r*r+s*s-2*r*s*np.cos(.5*math.pi*(1+z))).ravel()
    weight = (w[:, None, None]*w[None, :, None]*w[None, None, :]/8).ravel()
    dist = abs(x[:, None]-x[:2])
    strength = _E*np.sqrt([1e14, 2e14])/(2*_EPS0*12*.2)
    amplitude = np.exp(-q[:, None, None]*dist)*strength/(q[:, None, None]+.4)
    expected = np.einsum("q,qis,qjs->ij", weight, amplitude, amplitude, optimize=True)
    mean = np.einsum("q,qis->is", weight, amplitude)
    assert np.linalg.norm(expected-mean@mean.T) > 1e-4*np.linalg.norm(expected)
    assert np.linalg.norm(expected-node[0, 2]) > 1e-4*np.linalg.norm(expected)
    for measured in (grid[0, 2], grid[2, 0]):
        np.testing.assert_allclose(measured, expected, rtol=1e-12)
        np.testing.assert_allclose(frame.T@measured@frame, frame.T@expected@frame, rtol=1e-12)
    assert np.linalg.eigvalsh(grid).min() >= -1e-12*np.max(abs(grid))


def test_radial_nodes_must_lie_in_their_cells():
    w = np.array([.25, .75])/(4*np.pi)
    tol = 64*np.finfo(float).eps
    annular_faces([0., 1.+tol], w)
    for k, weights in (([0., 1.+2*tol], w), ([0., .4], w), ([.2, .2], w),
                       ([0., 1.], [0., 1.]), ([0., 1.], [1.])):
        with pytest.raises(ValueError):
            annular_faces(k, weights)


@pytest.mark.parametrize("core,runner,order", [
    ("eef9a99163f2ad29a9ba8df3721d638db544b206e3c1ab661cca4bb9bd05d4b5",
     "17a11cadd6d0684772bfaa627b2fcc72bebb173ea63554f5703bf1be258540eb", 24),
    ("0e9584a35aecfa270b1e68a228ce8fbaadf8b7bb78f55f61ac2369e69d5fec22",
     "424957f3f4860ceb44f2e0c5b9931151b4c3ad36bc191394e4f374fd2e7b3f8a", 32),
])
def test_archived_impurity_angular_rule(core, runner, order):
    source = dict(core=dict(source_tree_sha256=core), runner=dict(source_tree_sha256=runner))
    sample = _case()
    checked = ms.verify_matsubara_scattering(**sample, source=source)
    assert checked["impurity_angular_order"] == order
    assert "impurity_angular_order" not in ms.verify_matsubara_scattering(**sample)
    p, raw, x, widths, _ = _slab()
    k = np.array([0., .25, .5])
    args = (p, raw, x, widths, np.eye(3), k, 8)
    node, *rough = ms._elastic(*args)
    grid, *again = ms._elastic(*args, source=source)
    for before, after in zip(rough, again, strict=True):
        np.testing.assert_array_equal(before, after)
    np.testing.assert_array_equal(node[0], grid[0])
    np.testing.assert_array_equal(grid.swapaxes(0, 1), grid)
    assert np.linalg.eigvalsh(grid).min() >= -1e-12*np.max(abs(grid))
    # Контроль другой заменой переменной φ = πt³, включая совпадающие радиусы.
    z, w = np.polynomial.legendre.leggauss(96)
    t = (1+z)/2
    dist = abs(x[:, None]-x[:2])
    strength = _E*np.sqrt([1e14, 2e14])/(2*_EPS0*12*.2)
    for i, j in ((1, 1), (1, 2), (2, 2)):
        q = np.abs(k[i]-k[j]*np.exp(1j*np.pi*t**3))[:, None, None]
        amplitude = np.exp(-q*dist)*strength/(q+.4)
        expected = np.einsum("q,qis,qjs->ij", 1.5*w*t*t, amplitude, amplitude)
        np.testing.assert_allclose(grid[i, j], expected, rtol=1e-12)
        assert np.linalg.norm(expected-node[i, j]) > 1e-4*np.linalg.norm(expected)
    assert ms._impurity_order(dict(p, impurity_radial="cell_pair"), source) is None
    assert ms._impurity_order(p, dict(source, core=dict(source_tree_sha256="0"*64))) is None
    with pytest.raises(ValueError, match="unverified impurity angle"):
        ms._elastic(*args, source=dict(source, runner=dict(source_tree_sha256="0"*64)))
    with pytest.raises(ValueError, match="radial bounds"):
        annular_transfer([0., 1., 1.], 0, 1)


def test_rule_switch_and_same_size_new_rings_do_not_reuse_impurity():
    p, raw, x, widths, _ = _slab()
    k = np.array([0., .25, .5])

    def covariance(mode, faces):
        wk = np.diff(np.square(faces))/(4*math.pi)
        p.update(radial_weights=wk.tolist(), impurity_radial=mode)
        return ms._elastic(p, raw, x, widths, np.eye(3), k, 8)[0]

    first, other = [0., .125, .375, .5], [0., .09, .38, .5]
    original = covariance("node", first)
    one = covariance("cell_pair", first)
    two = covariance("cell_pair", other)
    assert not np.allclose(one, two) and not np.allclose(one, original)
    np.testing.assert_array_equal(original, covariance("node", first))
    np.testing.assert_array_equal(one, covariance("cell_pair", first))
    assert all(not value.flags.writeable for value in _gauss48())
    _gauss48.cache_clear()
    np.testing.assert_array_equal(two, covariance("cell_pair", other))
    np.testing.assert_array_equal(original, covariance("node", other))


def test_only_matsubara_accepts_explicit_impurity_rule():
    assert _impurity_mode({}, {}) == "node"
    thermal = dict(matsubara_grid="standard")
    for mode in ("node", "cell_pair"):
        explicit = dict(impurity_radial=mode)
        assert _impurity_mode(thermal | explicit, explicit) == mode
        for cfg, p in ((explicit, explicit), (thermal, explicit), (thermal | explicit, {})):
            with pytest.raises(ValueError, match="impurity radial rule"):
                _impurity_mode(cfg, p)
    for mode in ("cell", "NODE", True, None):
        with pytest.raises(ValueError, match="impurity radial rule"):
            _impurity_mode(dict(thermal, impurity_radial=mode), dict(impurity_radial=mode))


@pytest.mark.parametrize("mode", ["node", "cell_pair"])
def test_real_axis_public_card_rejects_impurity_option(tmp_path, mode):
    card, summary, _ = _fixture(tmp_path)
    before = hashlib.sha256(card.read_bytes()).hexdigest()
    extra = f'impurity_radial="{mode}"\n'
    card.write_text(card.read_text()+extra)
    after = hashlib.sha256(card.read_bytes()).hexdigest()
    text = summary.read_text().replace(before, after)
    for tag in ("[configuration]\n", "[passport]\n"):
        text = text.replace(tag, tag+extra, 1)
    summary.write_text(text)
    with pytest.raises(ValueError, match="impurity radial rule"):
        verify_equilibrium(card, tmp_path)
