"""Общий контакт в Analysis против инверсии всей цепи в координатах."""
import numpy as np
import pytest

from qcl_negf_results.equilibrium_bdd_causal import _drive, _drive_previous
from qcl_negf_results.equilibrium_bdd_causal_direct import _paired
from qcl_negf_results.equilibrium_bdd_chain import _contacts, _kinetics, _project
from qcl_negf_results.equilibrium_bdd_storage import _causal_storage


def _example():
    q = np.array([[1., 0.], [0., .8], [0., .6]])
    h = np.array([[.13, -.09, 0.], [-.09, .24, -.1], [0., -.1, .2]])
    energies = (.065+np.arange(-2, 5)*.041).astype(complex)
    index = np.arange(1, 6)[:, None, None]
    n = np.array([[.016, .003j], [-.003j, .020]])*index
    p = np.array([[.038, .013], [.013, .04]])*(6.-index)
    r = np.broadcast_to(np.array([[.005, .006j], [-.006j, -.012]]), n.shape)
    return energies, h, q, dict(r=r, n=n, p=p), (-.087, .016, -.013)


def _dense(lane, z, h, q, ends, radius, shift, sigma, rates):
    size = len(h)
    length = size*(len(lane)+2*radius)
    a = np.zeros((length, length), complex)
    b = np.zeros((len(rates), length, length), complex)
    for i, e in enumerate(range(lane[0]-radius*shift, lane[-1]+(radius+1)*shift, shift)):
        block = slice(i*size, (i+1)*size)
        a[block, block] = (z[0]+e*(z[1]-z[0]))*np.eye(size)-h
        if i:
            a[i*size-1, i*size] = a[i*size, i*size-1] = -ends[0]
        if 1 <= e <= len(sigma):
            a[block, block] -= q @ sigma[e-1] @ q.T
            for j, rate in enumerate(rates):
                b[j, block, block] = q @ rate[e-1] @ q.T
    a[0, 0] -= ends[1]
    a[-1, -1] -= ends[2]
    g = np.linalg.inv(a)
    return g, g @ b @ g.conj().T


@pytest.mark.parametrize("shift", [1, -2, 2, -3, 5, -6, 7])
@pytest.mark.parametrize("radius", [1, 2])
def test_shared_physical_chain(shift, radius):
    z, h, q, used, ends = _example()
    n, p = used["n"], used["p"]
    fresh = dict(n=.79*n+.2*p, p=.89*p+.11*n)
    rates = (n, p, fresh["n"], fresh["p"])
    sigma = used["r"]-.5j*(n+p)
    out = {k: np.empty((len(z), 2, 2), complex) for k in ("G", "L", "P", "Y")}
    repeat = np.empty((2, len(z), 2, 2), complex)
    diag, flow, seam, _, err = _kinetics(z, h, q, ends, radius, shift, .041, used, fresh, out,
                                         repeated=repeat, shared=True)
    top = z+.045j
    upper, _, gap = _project(top, h, q, sigma, ends, radius, shift, .041, out["Y"], upper=True, shared=True)
    assert max(gap, err) < 1e-13
    for start in range(abs(shift)):
        lane = list(range(start, len(z), abs(shift)))[::1 if shift > 0 else -1]
        g, b = _dense(lane, z, h, q, ends, radius, shift, sigma, rates)
        y, _ = _dense(lane, top, h, q, ends, radius, shift, sigma, ())
        for j, e in enumerate(lane, radius):
            sl = slice(j*3, j*3+3)
            for actual, expected in ((out["G"][e], q.T @ g[sl, sl] @ q),
                                     (out["Y"][e], q.T @ y[sl, sl] @ q),
                                     (upper[e], np.diag(y[sl, sl])),
                                     (out["L"][e], q.T @ b[0, sl, sl] @ q),
                                     (out["P"][e], q.T @ b[1, sl, sl] @ q),
                                     (repeat[:, e], q.T @ b[2:, sl, sl] @ q),
                                     (diag[:, e], b[:2, sl, sl].diagonal(axis1=1, axis2=2).real),
                                     (flow[:, e], b[:2, sl, sl].diagonal(1, 1, 2).imag)):
                np.testing.assert_allclose(actual, expected, rtol=2e-11, atol=2e-12)
            if j < radius+len(lane)-1:
                assert seam[e, 1] == pytest.approx(seam[e+shift, 0], abs=3e-12)
    total = sum(np.vdot(n[i], out["P"][i+1])-np.vdot(p[i], out["L"][i+1]) for i in range(len(n)))
    assert abs(total) < 3e-12


def test_window_breaks_seam_and_zero_bias_preserves_original_path():
    z, h, q, used, ends = _example()
    out = {k: np.empty((len(z), 2, 2), complex) for k in ("G", "L", "P")}
    _, _, seam, _, _ = _kinetics(z, h, q, ends, 1, 1, .041, used, used, out)
    assert max(abs(seam[:-1, 1]-seam[1:, 0])) > 1e-3
    rates = (used["n"], used["p"])
    args = (z, h, q, used["r"]-.5j*sum(rates), ends, 1, 0, .041, rates)
    for a, b in zip(_contacts(*args), _contacts(*args, shared=True), strict=True):
        np.testing.assert_array_equal(a, b)


@pytest.mark.parametrize("boundary", ["shared", "shared_paired", "window_paired"])
@pytest.mark.parametrize("charge", [True, False])
def test_boundary_cost_and_restart(boundary, charge):
    base = dict(mode="driven", subdivisions=2, drive_shift=-12, voltage=-.75,
                area_format="hermitian-v1", area_rule="midpoint", limiter="continuous", verify_transfer=True,
                area_order=4, interpolation="hermite5")
    if charge:
        base["prepare_charge"] = True
    op = dict(base, drive_boundary=boundary)
    seed = dict(shift=-6, voltage=-.75, rule=dict(length=64))
    src = dict(configuration=dict(field_stride=-3, bdd_periods=9), bdd_layout=dict(axes=dict(contour=dict(stride=2))),
               matsubara=dict(continuation=seed), passport=dict(acoustic=dict(shifts=2)))
    t = dict(src, causal=op, rule=dict(step=.0625))
    assert "drive_boundary" in _drive(t, src, (1,))
    assert _paired(t) == boundary.endswith("_paired")
    _drive_previous(dict(mode="free", area_format="hermitian-v1"), op)
    _drive_previous(op, dict(op))
    for old, new in ((base, op), (op, base), (dict(op, mode="free"), op)):
        with pytest.raises(ValueError):
            _drive_previous(old, new)
    for invalid in ("window", False, 1, None, "tiled"):
        with pytest.raises(ValueError):
            _drive(dict(t, causal=dict(op, drive_boundary=invalid)), src, (1,))
    layout = dict(dimensions=dict(rank=7, cells=7, rings=4), working_nodes=776, pad=8)
    original, actual = (_causal_storage(dict(t, causal=opts), layout, 2, 2) for opts in (base, op))
    extra = 0
    if boundary.startswith("shared"):
        channels = 4 if charge else 2
        extra += 1584*4*(32+16*channels)+2*(16*7+8*channels)
    if boundary.endswith("_paired"):
        extra += 32*1584*4*7**2
    assert actual["disk"] == original["disk"]
    assert actual["memory"]-original["memory"] == actual["thread_contacts"]-original["thread_contacts"] == extra
