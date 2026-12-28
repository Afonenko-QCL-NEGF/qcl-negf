"""Явная нумерация пар колец, фаз и энергий для сверки потоков LA."""
import numpy as np
import pytest

from qcl_negf_results.modular_kernels import Kernel
from qcl_negf_results.modular_phase_exchange import acoustic_exchange
from qcl_negf_results.modular_phase_run import OverlapKernel, _scatter


@pytest.mark.parametrize("overlap", [True, False])
def test_pair_currents_and_power(overlap):
    wk = np.array([.25, .75])
    axes = dict(wk=wk, en=[0., .6, 1.2, 1.8], step=.6, spin=2, current_scale=1.5, energy_scale_eV=.2)
    x, w = (np.arange(3)+.5)/3-.5, np.full(3, 1/3)
    rg = np.random.default_rng(814)
    l, p = rg.uniform(size=(2, 2, 4, 2, 3))
    shifts = [0, 1, 2, 3, 5, 11, 12, 14]
    c = rg.uniform(size=(2, 1, len(shifts), 1))
    em = rg.uniform(size=len(shifts))
    ab = rg.uniform(size=len(shifts))
    em[0] = ab[0] = .5
    k = (OverlapKernel if overlap else Kernel)([1, 1], shifts, em, ab, c, None, *([3] if overlap else []))
    en = (np.asarray(axes["en"])[:, None]+x*.6)*.2
    cuts = [-.1, -.02, .001, .074, .2, .4, .45, .5]
    r = acoustic_exchange(k, l, p, axes, (x, w), cuts_meV=np.multiply(cuts, 1.e3))
    up, down = np.zeros((2, 3, 3))
    gross = np.zeros((len(cuts), 2))
    onsite = np.zeros(3)
    for z, i, a, g, h in np.ndindex(2, 4, 3, 2, 2):
        for d, m in enumerate(shifts):
            j, b = divmod(3*i+a+m, 3) if overlap else (i+m, a)
            if j >= 4:
                continue
            weight = 1.5*.6/np.pi*c[z, 0, d, 0]*wk[g]*wk[h]*w[a]
            if not m:
                onsite[a] += weight*l[z, i, g, a]*p[z, j, h, b]
                continue
            u = weight*ab[d]*l[z, i, g, a]*p[z, j, h, b]
            v = weight*em[d]*p[z, i, g, a]*l[z, j, h, b]
            up[a, b] += u
            down[b, a] += v
            for n, cut in enumerate(cuts):
                if en[i, a] < cut <= en[j, b]:
                    gross[n] += [u, v]
    for key, value in (("up", up), ("down", down), ("gross", gross), ("onsite", onsite)):
        np.testing.assert_allclose(r[key], value, atol=1e-14)
    n, h = _scatter(k, l, p, wk)
    s = np.einsum("zeka,k,a->ea", n*p-h*l, wk, w)*1.5*.6/np.pi
    np.testing.assert_allclose(r["incoming"], s.sum(axis=0), atol=1e-14)
    assert abs(r["power"]-(s*en).sum()) < 2e-14
    assert (r["cross"] > 0) == overlap
    if overlap:
        with pytest.raises(ValueError):
            acoustic_exchange(k, l, p, axes, (x, w[::-1]+.1))
