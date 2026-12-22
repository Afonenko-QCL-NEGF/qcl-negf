"""Независимая сверка двух потребителей одной радиальной карты."""

import hashlib

import numpy as np
import pytest

from qcl_negf_results.equilibrium_bdd_radial import verify_radial_products, verify_radial_sources


def _hash(a):
    return hashlib.sha256(a.tobytes()).hexdigest()


def _products():
    # Две энергии из опоры linked_radial_sources.jl при долях площади 1/4 и 3/4.
    rule = dict(length=2, first=0, step=1., phase=0.)
    c = np.array([34., 12.])
    energy = np.array([-.05, .05])
    products = {k: dict(collision=v[:, None], power=(energy*v)[:, None]) for k, v in
                dict(joint=c.copy(), separate=np.array([40., 15.]), covariance=np.array([-6., -3.])).items()}
    return rule, 1, .1, products, c, -1.1


def test_radial_products():
    args = _products()
    result = verify_radial_products(*args)
    assert result == pytest.approx(dict(covariance_A_cm2=-9., covariance_W_cm2=.15,
                                        covariance_L1_A_cm2=9., covariance_L1_W_cm2=.45))
    with pytest.raises(ValueError, match="uniform"):
        verify_radial_products(*args, uniform=True)


def test_uniform_products_by_parent():
    rule, stride, scale, q, c, w = _products()
    for key, values in q["joint"].items():
        q["joint"][key] = values*[.25, .75]
        q["separate"][key] = q["joint"][key].copy()
        q["covariance"][key] = np.zeros_like(q["joint"][key])
    result = verify_radial_products(rule, stride, scale, q, c, w, uniform=True)
    assert all(value == 0 for value in result.values())
    # Компенсация между родителями не должна скрывать неверное произведение.
    q["separate"]["collision"][0, :] += [.01, -.01]
    with pytest.raises(ValueError, match="covariance"):
        verify_radial_products(rule, stride, scale, q, c, w)


@pytest.mark.parametrize("damage", ["zero_sum", "moment", "phase", "stride", "collision",
                                     "power", "shape", "nan", "weight", "missing"])
def test_radial_products_fail_closed(damage):
    a = list(_products())
    d = a[3]["covariance"]
    if damage == "zero_sum":
        d["collision"][:, 0] += [1., -1.]
    elif damage == "moment":
        d["power"][:, 0] += [1., -1.]
    elif damage == "phase":
        a[0]["phase"] = .5
    elif damage == "stride":
        a[1] = -1
    elif damage == "collision":
        a[4][1] *= 2.
    elif damage == "power":
        a[5] *= -1.
    elif damage == "shape":
        d["power"] = d["power"].T
    elif damage == "nan":
        d["collision"][0, 0] = np.nan
    elif damage == "weight":
        for pair in a[3].values():
            for value in pair.values():
                value *= 2.
    else:
        del d["power"]
    with pytest.raises(ValueError):
        verify_radial_products(*a)


def _input():
    parent = np.array([0., 4., 5.])
    children = np.array([0., 1., 4., 5.])
    wk = np.diff(children)/(4*np.pi)
    matrix = np.array([[[1., 2j], [-2j, 6.]], [[8., 1.], [1., 2.]]])
    fresh = {k: matrix*np.array([2., 6., 7.])[:, None, None, None]*(2**i)
             for i, k in enumerate("rnph")}
    fresh["U"] = np.array([0., .25])
    separate = {k: _hash(v) for k, v in fresh.items()}
    folded = {k: _hash(matrix*np.array([5., 5., 7.])[:, None, None, None]*(2**i))
              for i, k in enumerate("rnph")}
    folded["U"] = separate["U"]
    return parent, children, wk, fresh, separate, folded


def test_repeated_input():
    args = _input()
    assert verify_radial_sources(*args) == tuple("rnph")
    _, _, _, fresh, separate, folded = args
    fresh["r"][:] = 0
    folded["r"] = separate["r"] = _hash(fresh["r"])
    assert verify_radial_sources(*args) == tuple("nph")


@pytest.mark.parametrize("key", list("rnphU"))
def test_foreign_source_or_potential(key):
    args = _input()
    args[-1][key] = args[-2]["p" if key != "p" else "n"]
    with pytest.raises(ValueError, match="digest"):
        verify_radial_sources(*args)


def test_swapped_consumers_and_wrong_measure():
    parent, edges, wk, fresh, separate, folded = _input()
    with pytest.raises(ValueError, match="digest"):
        verify_radial_sources(parent, edges, wk, fresh, folded, separate)
    with pytest.raises(ValueError, match="measure"):
        verify_radial_sources(parent, edges, wk**2, fresh, separate, folded)
    parent[1] = 3.
    with pytest.raises(ValueError, match="partition"):
        verify_radial_sources(parent, edges, wk, fresh, separate, folded)


def test_wrong_orientation_and_invalid_values():
    args = _input()
    x = args[3]
    x["h"] = x["h"].swapaxes(-1, -2)
    with pytest.raises(ValueError, match="digest h"):
        verify_radial_sources(*args)
    x["h"][0, 0, 0, 0] = np.nan
    with pytest.raises(ValueError, match="numeric array"):
        verify_radial_sources(*args)
