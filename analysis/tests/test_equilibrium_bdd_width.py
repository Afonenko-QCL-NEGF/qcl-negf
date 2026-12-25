"""Подготовка на повторной мере и прямое восстановление линий по Γ."""
from copy import deepcopy

import numpy as np
import pytest

from qcl_negf_results.equilibrium_bdd_area import area_lines
from qcl_negf_results.equilibrium_bdd_smooth import hermite_lines
from qcl_negf_results.equilibrium_bdd_storage import _causal_storage
from qcl_negf_results.equilibrium_bdd_width import unpack_width, width_controls
from qcl_negf_results.equilibrium_matsubara import _poisson


def _plan():
    op = dict(mode="neutral", interpolation="hermite5", area_order=2, area_rule="midpoint",
              area_stencil=5, prepare_steps=6, prepare_history=3)
    return dict(causal=op, previous_sha256="a"*64, rule=dict(length=6, y=.57),
                nodes=[dict(phase=(i+.5)/4-.5, weight=.25) for i in range(4)],
                passport=dict(acoustic=dict(shifts=5)), environment=dict(field_storage=dict(flow_buffers=0)))


def test_preparation_plan():
    t = _plan()
    assert width_controls(t, plan=True)
    layout = dict(dimensions=dict(rank=7, cells=7, rings=4), working_nodes=776, pad=8)
    p = _causal_storage(t, layout, 2, 2)
    assert p["prepare_triangle"] == 8*1552*4*28*4
    assert p["prepare_buffers"] == 41135640 and p["memory"] == 273959144 and p["disk"] == 122435312
    for k, v in (("prepare_steps", True), ("prepare_steps", 0), ("prepare_history", 7),
                 ("prepare_history", -1), ("prepare_history", 0.), ("area_rule", "gauss"),
                 ("mode", "free"), ("area_refine", True), ("width_mix", .5)):
        with pytest.raises(ValueError, match="preparation"):
            width_controls(dict(t, causal=dict(t["causal"], **{k: v})), plan=True)
    with pytest.raises(ValueError, match="presence"):
        width_controls(t, plan=False)
    del t["causal"]["prepare_history"]
    with pytest.raises(ValueError, match="presence"):
        width_controls(t, plan=True)


def _preparation():
    t = _plan()
    t["causal"].update(prepare_steps=3)
    layer = dict(thickness="2e-9 m", relative_permittivity=12.)
    p = t["passport"] = dict(resolved_physics=dict(physical=dict(layers=[layer])), cells=[2],
                             E0_eV=.2, L0_m=1e-9, donor_cells_cm2=[2e10, 1e10], sheet_cm2=3e10)
    t["dimensions"] = dict(cells=2, rings=1)
    log, mixed = [], []
    u = np.zeros(2)
    mu = .1
    t["preparation"] = dict(log=log, initial_mu=mu, initial_U=u.tolist())
    for j, c in enumerate(([1.], [0., 1.], [.25, -.5, 1.25]), 1):
        profile = [.5-.02*j, .5+.02*j]
        delta, g = _poisson(p, u, profile)
        raw = u+delta
        mixed.append(.5*(u+raw))
        u = np.asarray(c) @ np.asarray(mixed)
        log.append(dict(j=j, c=c, accepted=j == 3, extra=j > 1, mu_in=mu, mu=mu+.01, check=0.,
                        limited=12, Iold=.8, I=1., psd=.01, residual=.1, rP=g["r_P"],
                        profile=profile, raw_U=raw.tolist(), U=u.tolist()))
        mu += .01
    return t


def test_preparation_log():
    t = _preparation()
    assert width_controls(t, plan=False)
    for k, v in (("j", True), ("mu_in", .5), ("U", [0., 0.]), ("raw_U", [0., 0.]), ("rP", 1.5),
                 ("psd", -.5), ("limited", 25), ("accepted", True), ("c", [.5, .5]),
                 ("profile", [.6, .4]), ("check", 1e-6), ("residual", float("nan"))):
        bad = deepcopy(t)
        bad["preparation"]["log"][1][k] = v
        with pytest.raises(ValueError, match="preparation"):
            width_controls(bad, plan=False)


def test_preparation_backtracks():
    t = _preparation()
    rows = t["preparation"]["log"]
    for row, n in zip(rows, (0, 4, 2)):
        row["backtracks"] = n
    assert width_controls(t, plan=False)
    for j, bad in ((0, 1), (1, 2), (2, True), (2, 1.), (2, -1), (2, 5), (2, 4)):
        changed = deepcopy(t)
        changed["preparation"]["log"][j]["backtracks"] = bad
        with pytest.raises(ValueError, match="preparation backtracks"):
            width_controls(changed, plan=False)
    for j in range(len(rows)):
        changed = deepcopy(t)
        del changed["preparation"]["log"][j]["backtracks"]
        with pytest.raises(ValueError, match="preparation step"):
            width_controls(changed, plan=False)


def _joint_preparation():
    t = _preparation()
    t["causal"]["prepare_metric"] = "joint"
    u = np.zeros(2)
    # Для двух равных ячеек оба стыка дают одинаковую проводимость.
    # Восстанавливаем лист из входного U явно, без функции чтения журнала.
    factor = 2*12.*8.8541878128e-12*.2/(1e-9*1.602176634e-19*3e14)
    for row, n in zip(t["preparation"]["log"], (0, 4, 2)):
        predicted = [2/3, 1/3]+factor*(u-u[::-1])
        row.update(wn_thermal=.2, wp_thermal=.3, dU=float(max(abs(row["raw_U"]-u))), backtracks=n,
                   profile_L1=float(sum(abs(row["profile"]-predicted))))
        u = np.array(row["U"])
    return t


def test_joint_preparation():
    plan = _plan()
    op = plan["causal"]
    op["prepare_metric"] = "joint"
    assert width_controls(plan, plan=True)
    for metric, depth in (("width", 2), ("bad", 2), (True, 2), ("joint", 0), ("guarded", 0)):
        with pytest.raises(ValueError, match="preparation metric"):
            width_controls(dict(plan, causal=dict(op, prepare_metric=metric, prepare_history=depth)), plan=True)
    with pytest.raises(ValueError, match="preparation metric"):
        width_controls(dict(causal={"prepare_metric": "joint"}), plan=True)

    t = _joint_preparation()
    assert width_controls(t, plan=False)
    for k, v in (("wn_thermal", True), ("wp_thermal", 2.5), ("profile_L1", .01),
                 ("dU", .4), ("wn_thermal", float("nan")), ("wp_thermal", -.1)):
        changed = deepcopy(t)
        changed["preparation"]["log"][1][k] = v
        with pytest.raises(ValueError, match="preparation"):
            width_controls(changed, plan=False)
    for key in ("wn_thermal", "wp_thermal", "profile_L1", "dU", "backtracks"):
        changed = deepcopy(t)
        for row in changed["preparation"]["log"]:
            del row[key]
        with pytest.raises(ValueError, match="preparation step"):
            width_controls(changed, plan=False)
    del t["causal"]["prepare_metric"]
    with pytest.raises(ValueError, match="preparation step"):
        width_controls(t, plan=False)


def test_guarded_preparation():
    plan = _plan()
    plan["causal"]["prepare_metric"] = "guarded"
    assert width_controls(plan, plan=True)
    t = _joint_preparation()
    t["causal"]["prepare_metric"] = "guarded"
    first, rejected, accepted = t["preparation"]["log"]
    first.update(guard_reference=[], guard_proposal=[])
    rejected.update(guard_reference=[], guard_proposal=[])
    accepted.update(guard_reference=[1.]*7, guard_proposal=[1.]*7)
    assert width_controls(t, plan=False)
    rejected["backtracks"] = 2
    with pytest.raises(ValueError, match="preparation backtracks"):
        width_controls(t, plan=False)
    rejected["guard_reference"] = [1.]*7
    worse = float(np.nextafter(1., 2.))
    for i in range(7):
        trial = [.5]*7
        trial[i] = worse
        rejected["guard_proposal"] = trial
        assert width_controls(t, plan=False)
        accepted["guard_proposal"] = trial
        with pytest.raises(ValueError, match="preparation guard"):
            width_controls(t, plan=False)
        accepted["guard_proposal"] = [1.]*7
    for n in range(5):
        rejected["backtracks"] = n
        assert width_controls(t, plan=False)
    for j, changes in (
        (0, dict(guard_reference=[1.]*7, guard_proposal=[2.]*7)),
        (1, dict(guard_proposal=[1.]*7)), (1, dict(guard_reference=[])),
        (1, dict(guard_reference=[1.]*6)), (1, dict(guard_proposal=[2.]*8)),
        (1, dict(guard_reference=[-1.]*7)), (1, dict(guard_proposal=[float("nan")]*7)),
        (1, dict(guard_proposal=[2]*7)), (1, dict(guard_proposal=[True]*7)),
        (1, dict(c=[.25, .75])), (2, dict(guard_reference=[], guard_proposal=[])),
        (2, dict(guard_proposal=[-1.]*7)), (2, dict(guard_reference=[float("inf")]*7)),
    ):
        changed = deepcopy(t)
        changed["preparation"]["log"][j].update(changes)
        with pytest.raises(ValueError, match="preparation"):
            width_controls(changed, plan=False)
    for key in ("guard_reference", "guard_proposal", "backtracks"):
        changed = deepcopy(t)
        del changed["preparation"]["log"][0][key]
        with pytest.raises(ValueError, match="preparation step"):
            width_controls(changed, plan=False)
    t["causal"]["prepare_metric"] = "joint"
    with pytest.raises(ValueError, match="preparation step"):
        width_controls(t, plan=False)


def test_unpack_and_rebuild_lines():
    packed = np.arange(2*6*3).reshape(2, 6, 3)
    unpacked = unpack_width(packed, 1, 2, 3, 0)
    np.testing.assert_array_equal(unpacked[0, 0], [[0, 3, 9], [3, 6, 12], [9, 12, 15]])
    t = _plan()
    shape = (1, 1, 6, 1, 4)
    packed = (.5+.1*np.sin(np.arange(24))).reshape(24, 1, 1)
    earlier = dict(n=np.zeros(shape), p=np.zeros(shape), prepared_width=packed)
    r, h, _ = hermite_lines(packed.astype(complex), 4*.57)
    used = dict(n=.4*packed.reshape(shape), p=.6*packed.reshape(shape), r=r.reshape(shape), h=h.reshape(shape))
    result = area_lines(t, earlier, used)
    assert max(result["causal_lines"][0].values()) < 1e-11
    packed[12, 0, 0] += .001
    with pytest.raises(ValueError, match="Cauchy"):
        area_lines(t, earlier, used)


def test_neutral_root_log():
    t = _preparation()
    t["causal"]["prepare_metric"] = "root"
    p = t["preparation"]
    t["used_mu"] = p["initial_mu"]
    metrics = dict(wn=1e-4, wp=1e-3, width=1e-4, rP=0., psd=.1, I=1., L1=0., kms=0., jump=0., roots=1)
    t["metrics"] = metrics
    row = dict(metrics, mu_in=t["used_mu"], mu=t["used_mu"], direction="initial", j=1, c=[1.], status="continue",
               profile=[2/3, 1/3], U=[0., 0.], raw_U=[0., 0.], reset=False, halvings=0, area=0.)
    p["log"] = [dict(row, wp=.01), dict(row, j=2, direction="direct"),
                dict(row, j=3, status="stalled", direction="stalled", reset=True, halvings=4)]
    assert width_controls(t, plan=False)
    mixed = deepcopy(t)
    mixed["metrics"]["roots"] = 3
    mixed["potential_factors"] = [1., .5]
    for entry in mixed["preparation"]["log"][1:]:
        entry.update(roots=3, potential_factors=[1., .5])
    assert width_controls(mixed, plan=False)
    for invalid in ([True, .5], [1., .04], [1., 1.], [1., 1.01], [.7, .5], [1.], [1., .5, .5],
                    [1., float("nan")], None):
        bad = deepcopy(mixed)
        bad["preparation"]["log"][1]["potential_factors"] = invalid
        with pytest.raises(ValueError, match="BDD root"):
            width_controls(bad, plan=False)
    bad = deepcopy(mixed)
    bad["preparation"]["log"][1]["potential_factors"] = [1., .6]
    with pytest.raises(ValueError, match="BDD restored root"):
        width_controls(bad, plan=False)
    del mixed["potential_factors"]
    with pytest.raises(ValueError, match="BDD root"):
        width_controls(mixed, plan=False)
    for k, v in (("wn", .1), ("wp", .01), ("profile", [.5, .5]), ("raw_U", [0., 1.]), ("U", [.1, -.1]),
                 ("mu_in", .5), ("roots", 0), ("status", "limit"), ("kms", 1e-6), ("halvings", 5),
                 ("reset", True), ("direction", "anderson"), ("rP", 1e-6)):
        bad = deepcopy(t)
        bad["preparation"]["log"][1][k] = v
        with pytest.raises(ValueError, match="BDD root"):
            width_controls(bad, plan=False)
    for k, v in (("prepare_history", 2), ("thermal_scattering", "real")):
        bad = deepcopy(t)
        bad["causal"][k] = v
        with pytest.raises(ValueError, match="BDD root"):
            width_controls(bad, plan=False)
