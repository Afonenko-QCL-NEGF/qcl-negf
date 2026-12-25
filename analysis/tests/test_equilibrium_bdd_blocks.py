import numpy as np
import pytest

from qcl_negf_results.equilibrium_bdd_blocks import HermitianBlocks, verify_transfer


def test_packed_ring_and_position():
    raw = np.arange(9*67*2*4, dtype="<f8").reshape((3, 3, 67, 2, 4), order="F")
    blocks = HermitianBlocks(raw)
    for j in range(4):
        for k in range(2):
            ring = blocks[..., k, j]
            np.testing.assert_array_equal(ring, blocks[..., j][:, :, :, k])
            for e in (0, 63, 64, 66):
                a, b, c, d, f, g, h, m, n = raw[:, :, e, k, j].ravel(order="F")
                expected = [[a, d+1j*f, g+1j*h], [d-1j*f, b, m+1j*n], [g-1j*h, m-1j*n, c]]
                np.testing.assert_array_equal(ring[:, :, e], expected)


def test_transfer_requires_each_position():
    row = dict(j=1, phase=0.25, tile=255, rn=0., rp=0., density=0., power=0., current=0., passed=True)
    t = dict(causal=dict(verify_transfer=True, mode="free"), previous_sha256="x",
             transfer=dict(rows=[row], stride=0, correction=False, passed=True),
             rule=dict(length=776, pad=8, phase=0.))
    nodes = [dict(phase=0.25)]
    verify_transfer(t, nodes, plan=False)
    for key, value in (("current", 2.e-9), ("rn", 1.e-11), ("phase", 0.125),
                       ("tile", 255.), ("correction", True)):
        other = dict(t, transfer=dict(t["transfer"], rows=[dict(row, **{key: value})]))
        with pytest.raises(ValueError):
            verify_transfer(other, nodes, plan=False)


@pytest.mark.parametrize("b,thermal,channel,response,amount", [
    (.25, .7, "occupied", 1.25, -.2), (-.25, .5, "thermal", .5, .5), (0., .3, "none", 0., 0.)])
def test_prepared_drive_roundtrip(b, thermal, channel, response, amount):
    from qcl_negf_results.equilibrium_bdd_causal_direct import _charge_check, _prepared_pair

    weights = np.array([.25, .75])
    f = np.array([.875, .125])
    x = np.arange(1, 5).reshape(1, 1, 2, 2).astype(complex)
    old = dict(n=.2*x, p=.8*x)
    step = amount*(old["n"] if b > 0 else f[None, None, :, None]*old["p"])
    new = dict(n=old["n"]+step, p=old["p"]-step)
    q = dict(before=b, thermal=thermal, channel=channel, response=response, amount=amount,
             raw_n=.4, raw_p=.1)
    fp, norms = _prepared_pair(old, new, f, q, weights)
    np.testing.assert_array_equal(fp, f[None, None, :, None]*old["p"])
    assert norms["width"] < 1e-14
    q.update(delta_n=norms["wn"], delta_p=norms["wp"])
    row = dict(j=1, phase=0.25, tile=255, rn=0., rp=0., density=0., power=0., current=0., passed=True)
    t = dict(causal=dict(verify_transfer=True, mode="driven", drive_shift=4, prepare_charge=True),
             previous_sha256="x", transfer=dict(rows=[row], stride=4, correction=True, passed=True, charge=q),
             rule=dict(length=776, pad=8, phase=0.))
    nodes = [dict(phase=0.25)]
    verify_transfer(t, nodes, plan=False)
    sample = dict(thermal=thermal, raw_n=.4, raw_p=.1, delta_n=q["delta_n"], delta_p=q["delta_p"])
    samples = [(.25, dict(sample, direct=.25+b)), (.75, dict(sample, direct=1.25+b))]
    assert _charge_check(q, samples, 1.)["direct"] == 1.+b
    with pytest.raises(ValueError):
        _prepared_pair(old, dict(new, n=new["n"]+.01, p=new["p"]-.01), f, q, weights)
    with pytest.raises(ValueError):
        _charge_check(q, samples, 1.+1e-8)
    with pytest.raises(ValueError):
        _charge_check(dict(q, raw_n=.3), samples, 1.)
    for op in (dict(t["causal"], mode="free"), dict(t["causal"], prepare_charge=1),
               dict(mode="driven", drive_shift=4, verify_transfer=True)):
        with pytest.raises(ValueError):
            verify_transfer(dict(t, causal=op), nodes, plan=False)
    for k, v in (("amount", 1.5), ("channel", "invalid"), ("response", -1.),
                 ("thermal", np.inf), ("delta_n", False), ("other", 0.)):
        bad = dict(t["transfer"], charge=dict(q, **{k: v}))
        with pytest.raises(ValueError):
            verify_transfer(dict(t, transfer=bad), nodes, plan=False)
