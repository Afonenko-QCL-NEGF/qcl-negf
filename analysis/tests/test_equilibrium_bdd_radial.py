"""Независимая сверка двух потребителей одной радиальной карты."""

import hashlib

import numpy as np
import pytest

from qcl_negf_results.equilibrium_bdd_radial import verify_radial_sources


def _hash(a):
    return hashlib.sha256(a.tobytes()).hexdigest()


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
