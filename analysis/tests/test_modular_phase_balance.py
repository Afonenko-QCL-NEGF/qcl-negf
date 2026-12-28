import math

import numpy as np
import pytest

from qcl_negf_results.modular_phase_balance import check_phase_audit, phase_collision, phase_residual, phase_transport


def fixture():
    axes = dict(spin=2, step=np.pi, wk=[1., 3.], current_scale=1., kT=1., faces_nm=[0., 1., 4.])
    v = {k: np.ones((2, 2, 2, 2)) for k in ("used_n", "used_p", "fresh_n", "fresh_p")}
    v.update(used_U=np.zeros(2), fresh_U=np.array([0., .5]))
    v["fresh_n"][-1, -1, -1, -1] = 2.
    return v, axes, np.array([-.34, .19]), np.array([.4, .6])


def test_metric_includes_last_phase_and_only_one_potential():
    v, a, nodes, w = fixture()
    r = phase_residual(v, a, w)
    n = math.sqrt(1.8/(16+5.4))
    u = math.sqrt(.75)*.5
    assert r == pytest.approx(dict(n=n, p=0., U=u, residual=math.hypot(n, u)))
    rows = [dict(phase=x, weight=y) for x, y in zip(nodes, w)]
    t, row = dict(axes=a), dict(rows=rows)
    assert check_phase_audit(t, row, v, nodes, w, ["lo"]) == r
    row.update(phase_audit=r.copy())
    with pytest.raises(ValueError, match="unversioned"):
        check_phase_audit(t, row, v, nodes, w, ["lo"])
    t.update(phase_audit_version=1)
    with pytest.raises(ValueError, match="incomplete"):
        check_phase_audit(t, row, v, nodes, w, ["lo"])
    for rec in rows:
        rec["collisions"] = dict(lo=0.)
    assert check_phase_audit(t, row, v, nodes, w, ["lo"]) == r
    row["phase_audit"]["n"] = 0.
    with pytest.raises(ValueError, match="metric n"):
        check_phase_audit(t, row, v, nodes, w, ["lo"])


def test_cancellation_between_phases_requires_exchange_and_correct_weights():
    v, a, _, w = fixture()
    x = v["used_n"]
    y = x*np.array([1.3, .8])
    args = y, x, x, x, a
    r = phase_collision(*args, w, coupled=True, reported=[4.8, -3.2])
    assert abs(r["weighted"]) < 1e-12 and r["absolute"] == pytest.approx(3.84)
    with pytest.raises(ValueError, match="isolated"):
        phase_collision(*args, w, coupled=False)
    with pytest.raises(ValueError, match="weighted"):
        phase_collision(*args, w[::-1], coupled=True)
    with pytest.raises(ValueError, match="channel"):
        phase_collision(*args, w, coupled=True, reported=[0., 0.])


def test_phase_transport_keeps_local_defects_and_rejects_compensated_currents():
    v, a, nodes, w = fixture()
    a.update(target_dimless=16.)
    v.update(L=v["used_n"], P=v["used_p"], face_current=np.zeros((3, 2, 2, 2)))
    v["face_current"][1, 0, 0] = [3., -2.]
    rates = phase_collision(v["L"], v["P"], v["L"], v["P"], a, w, coupled=False)
    rows = [dict(profile=[.5, .5], current=[0., q, 0.], balance=dict(collision_used=0., collision_fresh=0.))
            for q in (3., -2.)]
    r = phase_transport(v, a, rows, dict(lo=rates))
    assert r["continuity"] == [0., 0.] and r["continuity_L1"] == [6., 4.]
    for row in rows:
        row["current"][1] = 0.
    with pytest.raises(ValueError, match="resolved current"):
        phase_transport(v, a, rows, dict(lo=rates))
