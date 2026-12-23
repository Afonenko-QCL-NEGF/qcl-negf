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
