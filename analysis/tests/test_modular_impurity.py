"""Мера по площади II, контроль группировки и обмен с обоими направлениями."""
import numpy as np
import pytest

from qcl_negf_results.modular_impurity import _coefficients, impurity_report
from qcl_negf_results.modular_kernels import Kernel, _groups
from qcl_negf_results.modular_models import kernel_scratch, model, request_model


def passport():
    # Четыре кольца с разными площадями, один источник на первой ячейке.
    edges = np.array([0., 1., 9., 25., 36.])
    return dict(k_nm_inv=np.sqrt((edges[1:]+edges[:-1])/2)/10,
                radial_weights=np.diff(edges)/(4*np.pi), L0_m=1.e-8, E0_eV=.1,
                faces_nm=[0., 4.4, 33.11, 36.16], donor_cells_cm2=[3.25e10, 0., 0.],
                q_s_nm_inv=.01801321110906021,
                resolved_physics={'physical': {'static_relative_permittivity': 12.9}})


def test_controlled_profiles():
    coarse = model("S3IIArea")
    pairs = request_model(dict(model="S3IIPairs", impurity_pair_order=24))
    assert pairs == dict(coarse, id="S3IIPairs", groups="impurity_rings")
    assert _groups(pairs, "impurity", 4) == ([1, 2, 3, 4], 10)
    for channel in ("LO", "acoustic"):
        assert _groups(pairs, channel, 4) == ([1]*4, 1)
    assert _groups(coarse, "impurity", 4) == ([1]*4, 1)
    channels = ["LO", "acoustic", "impurity"]
    difference = kernel_scratch(11, 4, 2, channels, pairs)-kernel_scratch(11, 4, 2, channels, coarse)
    assert difference == 8*11*10
    for name in ("S1", "S3", "M6", "S3IIAngle"):
        with pytest.raises(ValueError):
            request_model(dict(model=name, impurity_pair_order=24))
    for options in (dict(impurity_pair_order=True), dict(impurity_pair_order=15),
                    dict(impurity_pair_order=129), dict(impurity_angular_order=32),
                    dict(representation="wannier_5")):
        with pytest.raises(ValueError):
            request_model(dict(model="S3IIArea", **options))


def test_annular_vs_disk():
    p = passport()
    gaps = []
    for order in (16, 24, 48):
        c, weights, disk = _coefficients(p, model("S3IIArea", impurity_pair_order=order))
        assert c.shape == (3, 10) and np.all(c > 0) and np.all(weights > 0)
        gaps.append(np.max(abs(c @ weights/disk-1)))
    assert gaps[0] > gaps[1] > gaps[2] and gaps[1] < 1.e-9 and gaps[2] < 1.e-12
    angle, fractions, ref = _coefficients(p, model("S3IIAngle"))
    assert ref is None and np.array_equal(fractions, weights) and not np.allclose(angle, c)


@pytest.mark.parametrize("name", ["S3IIAngle", "S3IIArea", "S3IIPairs"])
def test_detailed_exchange_and_resealed_error(name):
    p, spec = passport(), model(name)
    c, weights, _ = _coefficients(p, spec)
    groups, pairs = _groups(spec, "impurity", 4)
    if pairs == 1:
        c = (c @ weights)[:, None]
    kernel = Kernel(groups, [0], [.5], [.5], c[:, None, None, :], None)
    a = dict(wk=p["radial_weights"], current_scale=1., spin=2., step=np.pi)
    t = dict(axes=a, model=spec, passport=p)
    fields = {k: np.zeros((3, 3, 1, 4)) for k in ("L", "P")}
    w = a["wk"]
    for k in range(4):
        fields['L'][0, 0, 0, k] = k+1
        fields['P'][0, 0, 0, k] = 4-k
    report = impurity_report(t, fields, kernel)
    assert abs(report['sum_A_cm2']) < 1.e-13 and len(report['pairs']) == 6
    for row in report['pairs']:
        i, j = row['i']-1, row['j']-1
        factor = c[0, kernel.pair(i, j)]*w[i]*w[j]
        assert row['forward_A_cm2'] == pytest.approx(factor*(i+1)*(4-j))
        assert row['reverse_A_cm2'] == pytest.approx(factor*(j+1)*(4-i))
    kernel.covariance[-1, 0, 0, -1] *= 1.01
    with pytest.raises(ValueError, match="II covariance"):
        impurity_report(t, fields, kernel)
