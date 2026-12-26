"""Продолжение постоянных ячеек против явных интегралов и всей конечной цепи."""
from copy import deepcopy

import numpy as np
import pytest
from test_equilibrium_bdd_export import _save, _sha, _toml
from test_equilibrium_bdd_shared import _example

from qcl_negf_results.equilibrium_bdd_cell_replay import (
    _axes, _header, _line, _PARENT, _SEALED, _state_digest, cell_input, check_lines, check_state,
)
from qcl_negf_results.equilibrium_bdd_chain import _project
from qcl_negf_results.equilibrium_bdd_measurement import _array


def _direct(width, height, d):
    n = width.shape[-1]
    result = []
    for i in range(-d, n+d):
        z = i+1j*height
        values = np.log(z-np.arange(n)+.5)-np.log(z-np.arange(n)-.5)
        result.append(width @ (values if height else values.real))
    return np.stack(result, axis=2)/(2*np.pi)


@pytest.mark.parametrize("height", [0., .051, 11.5])
@pytest.mark.parametrize("depth", [0, 1, 5, 37])
def test_cell_cauchy_integrals(height, depth):
    _, _, _, used, _ = _example()
    width = (used["n"]+used["p"]).transpose(1, 2, 0)
    actual = _line(width, height, depth)
    np.testing.assert_allclose(actual, _direct(width, height, depth), atol=2e-15, rtol=2e-14)
    if height:
        jump = 1j*(actual-actual.swapaxes(0, 1).conj())
        assert np.min(np.linalg.eigvalsh(jump.transpose(2, 0, 1))) > 0


@pytest.mark.parametrize("shift", [1, -2, 3])
@pytest.mark.parametrize("shared", [False, True])
def test_upper_complete_contacts(shift, shared):
    z, h, q, used, ends = _example()
    y = z+.045j
    width = (used["n"]+used["p"]).transpose(1, 2, 0)
    radius = 2
    d = 1+abs(shift)*radius
    sigma = _direct(width, .045/.041, d).transpose(2, 0, 1)
    out = np.empty((len(y), 2, 2), complex)
    moments = np.full((3, len(width[0, 0]), len(h)), np.nan, complex)
    diag, _, error = _project(y, h, q, sigma, ends, radius, shift, .041, out,
                               upper=True, source=moments, shared=shared)
    assert error < 1e-13 and np.all(np.isfinite(moments[2]))
    for e in range(len(y)):
        lane = [i for i in range(len(y)) if (i-e) % shift == 0] if shared else [e]
        if shift < 0:
            lane.reverse()
        indices = list(range(lane[0]-radius*shift, lane[-1]+(radius+1)*shift, shift))
        a = np.zeros((3*len(indices),)*2, complex)
        for i, j in enumerate(indices):
            block = slice(3*i, 3*i+3)
            a[block, block] = ((y[0]+j*.041)*np.eye(3)-h-q @ sigma[j+d-1] @ q.T)
            if i:
                a[3*i-1, 3*i] = a[3*i, 3*i-1] = -ends[0]
        a[0, 0] -= ends[1]
        a[-1, -1] -= ends[2]
        j = indices.index(e)*3
        g = np.linalg.inv(a)[j:j+3, j:j+3]
        np.testing.assert_allclose(out[e], q.T @ g @ q, atol=2e-12)
        np.testing.assert_allclose(diag[e], np.diag(g), atol=2e-12)
        if 1 <= e <= 5:
            s = q @ sigma[e+d-1] @ q.T
            np.testing.assert_allclose(moments[2, e-1], np.diag(s @ g-g @ s), atol=2e-13)


def test_typed_restart_julia():
    # QCLNEGF._bdd_replay_hash на том же входе с Julia и ComplexF64.
    n = np.arange(1, 41).reshape(2, 2, 5, 2, order="F")*(1-1j)
    fresh = dict(n=n, p=2*n, U=np.array([-.0, .125, 1.]))
    key = "a"*64
    meta = dict(cell=dict(input_sha256=key, state_sha256="28af98e22941828aa1945d0838b79736"
                                                        "2d61ef847c82ac30f47767bf77924e45"), mode_endian="little")
    check_state(meta, fresh)
    fresh["U"][0] = 0.
    with pytest.raises(ValueError, match="state SHA"):
        check_state(meta, fresh)


def test_line_residual_and_outer_row():
    _, _, _, u, _ = _example()
    state = {k: a.transpose(1, 2, 0)[..., None] for k, a in u.items()}
    w = (state["n"]+state["p"])[..., 0]
    state["r"] = _direct(w, 0., 0)[..., None]
    upper = _direct(w, 1.37, 5)[..., None]
    state["h"] = upper[:, :, 5:-5].copy()
    fresh = dict(state, h=.8*state["h"])
    t = dict(cell=dict(depth=5, h_maximum=.2*abs(state["h"]).max(), h_relative=.2),
             rule=dict(length=5, y=1.37))
    _, check = check_lines(t, state, fresh, upper, state["h"], [3.])
    assert max(check["errors"].values()) < 2e-15
    upper[0, 0, -1, 0] += 1.e-5
    with pytest.raises(ValueError, match="cell upper"):
        check_lines(t, state, fresh, upper, state["h"], [3.])


def _small(directory, src, previous=None):
    directory.mkdir()
    t = dict.fromkeys(_PARENT+_SEALED, 1)
    meta = dict(depth=5, cell_continuation="full", drive_boundary="window_paired", radial_order=0,
                index=1, input_sha256="c"*64, h_maximum=0., h_relative=0.)
    if previous:
        meta.update(index=2, previous_sha256=_sha((previous/"summary.toml").read_bytes()))
    t.update(changed="cell_continuation", replay=dict(mode="step", state="used", cell_continuation="full",
                                                     drive_boundary="window_paired"),
             mode_files={}, rule=src["matsubara"]["continuation"]["rule"], shift=-2, cell=meta,
             process="completed", physical_validation="pending", versions=dict(tree_verified=True),
             axis_convention="rank,rank,energy,ring in column-major order, U on spatial cells",
             measure="constant Gamma=n+p per energy cell, E/E0, upper y in steps, g_s deltaE/(2pi) times k dk/(2pi)",
             mode_endian="little", transfer=dict(amount=0.), configuration=dict(rank=2, rings=2, cells=[1, 2]))
    fresh = {}
    for key, (kind, shape) in _axes(t).items():
        a = np.full(shape, 2., dtype=complex if kind == "ComplexF64" else float)
        _save(directory, t, key, a)
        if key.startswith("bdd_fresh_"):
            fresh[key[-1]] = a
    meta.update(state_sha256=_state_digest(meta["input_sha256"], fresh, "little"))
    _seal(directory, t)
    return t


def _seal(directory, t):
    raw = _toml({k: t[k] for k in _SEALED})
    (directory/"cell_seal.toml").write_bytes(raw)
    t["cell_seal_sha256"] = _sha(raw)
    (directory/"summary.toml").write_bytes(_toml(t))


def test_cell_parent_and_tamper(tmp_path):
    src = dict(matsubara=dict(periods=5, continuation=dict(rule=dict(pad=1, length=5), shift=-2)))
    root, parent = tmp_path/"next", tmp_path/"previous"
    old = _small(parent, src)
    t = _small(root, src, parent)
    state = dict.fromkeys("rnphU", 1.)
    assert cell_input(parent, old, src, state, None, _array) == dict.fromkeys("npU", 1.)
    assert np.all(cell_input(root, t, src, state, parent, _array)["U"] == 2.)
    with pytest.raises(ValueError, match="restart required"):
        cell_input(root, t, src, state, None, _array)
    d = deepcopy(t)
    d["cell"]["depth"] += 1
    with pytest.raises(ValueError, match="seal"):
        _header(root, d, src)
    _seal(root, d)
    with pytest.raises(ValueError, match="cell grid"):
        _header(root, d, src)
    _seal(root, t)
    old["cell"]["drive_boundary"] = old["replay"]["drive_boundary"] = "shared_paired"
    _seal(parent, old)
    with pytest.raises(ValueError, match="previous SHA"):
        cell_input(root, t, src, state, parent, _array)
    t["cell"]["previous_sha256"] = _sha((parent/"summary.toml").read_bytes())
    _seal(root, t)
    with pytest.raises(ValueError, match="restart drive_boundary"):
        cell_input(root, t, src, state, parent, _array)
