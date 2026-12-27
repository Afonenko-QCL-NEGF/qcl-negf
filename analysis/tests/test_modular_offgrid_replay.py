"""Независимые синтетические опоры нормы L1 и парного переноса."""
from copy import deepcopy
import math

import numpy as np
import pytest

from qcl_negf_results.modular_offgrid_replay import _check, _differences, _point, offgrid_replay


def _data(n):
    x = np.ones((3, 3, n, 2), dtype=complex, order="F")
    data = {k: x.copy() for k in ("G", "L", "P", "fresh_n", "fresh_p", "used_n", "used_p")}
    return dict(data, current=np.zeros(4), profile=np.array([.2, .4, .4]), fresh_U=np.zeros(3))


@pytest.mark.parametrize("factor", [1, 3, 5, 15])
def test_local_difference_cannot_cancel(factor):
    a = dict(nz=3, ne=2*factor, nk=2, wk=[.125, .375], spin=2., target_dimless=2., step=.04/factor)
    left, right = _data(2), _data(2*factor)
    right["L"][0, 0, (0, factor), 1] += [.5, -.5]
    right["P"][0, 1, factor, 0] += 2.j
    right["fresh_n"][1, 1, factor, 0] += .2
    right["current"][-1] += 1.e-3
    right["fresh_U"][:2] += [1.e-7, -2.e-8]
    d = _differences(a, left, right, factor, -2.e-4)
    assert d["number"] == d["G"] == d["used_p"] == d["used_n"] == d["fresh_p"] == 0.
    assert d["profile"] == pytest.approx(.375*.04/(factor*2*math.pi))
    assert d["L"] == pytest.approx(math.sqrt(.1875/(9.*factor+.1875)))
    assert d["P"] == pytest.approx(math.sqrt(.5/(9.*factor+.5)))
    assert d["fresh_n"] == pytest.approx(math.sqrt(.005/(9.*factor+.055)))
    assert d["power"] == 2.e-4 and d["current"] == 1.e-3 and d["potential"] == 1.e-7
    assert _check(dict(integral=d), "integral", d) == d
    for key in d:
        changed = deepcopy(d)
        changed[key] += .002
        with pytest.raises(ValueError):
            _check(dict(integral=changed), "integral", d)


def test_reject_unrequested_evidence(tmp_path):
    assert offgrid_replay(tmp_path, {}, {}, None) is None
    with pytest.raises(ValueError):
        offgrid_replay(tmp_path, {"offgrid_controls": {}}, {}, None)
    (tmp_path/"offgrid").mkdir()
    with pytest.raises(ValueError):
        offgrid_replay(tmp_path, {}, {}, None)


def test_reject_mixed_records():
    t = dict(offgrid_controls={"centres": dict(metrics={}, channels={}, window={})},
             metrics=dict(I=1.), channels={})
    with pytest.raises(ValueError):
        _point(t, "centres", 3)
