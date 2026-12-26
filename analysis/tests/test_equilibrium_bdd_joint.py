"""Две ячейки, два кольца и два знака сдвига. Без запуска транспортной задачи."""
from copy import deepcopy
import hashlib
import json
import math

import numpy as np
import pytest

from qcl_negf_results.equilibrium import _E, _EPS0, _KB
from qcl_negf_results.equilibrium_bdd_joint import verify_joint


def _step(q, order, index, shift, u):
    # Две одинаковые ячейки в периоде. Обе грани между ячейками имеют ε=12.
    # Уравнение скачка даёт 24(U₂−U₁)=C, а U₁+U₂=0 фиксирует калибровку.
    refine = int(order != 0)
    profile = np.array([.5, .5]) + (q+index+q*refine)*np.array([1., -1.])/64
    by_ring = np.asfortranarray(np.outer(profile, [.25, .75]))
    coefficient = _E/(_EPS0*.2*1e-9)
    c = coefficient*.01*profile[1]
    fresh = np.array([-c/48, c/48])
    residual = abs(24*(u[1]-u[0])-c)/(abs(c)+coefficient*1e-14/math.sqrt(2))
    gauss = dict(r_P=float(residual), mean=0., delta_U=float(max(abs(u-fresh))), linear=0., neutrality=0.)
    # Смешанная разность токов равна номеру подстановки.
    j = float(2+q+(3+q*index)*refine)
    field = shift*.005*.2*j
    balance = dict(spread=.01, seam_L1=0., continuity_L1=0., collision_used=0., collision_fresh=0.,
                   energy_continuity=0., seam_power=0., field=field, used=-field, fresh=-field,
                   field_plus_used=0., field_plus_fresh=0.)
    axis = dict(q=q, n=636*q, pad=12*q, first=-312*q, phase=.5 if q == 1 else 0., y=5.75*q,
                shift=q*shift, step=.005/q, voltage=shift*.005, offsets=q*np.array([0, 2, 12]),
                shifts=np.array([0., .01, .06]), wk=np.array([.25, .75])/(4*np.pi))
    faces = np.array([0., .5, 1.])
    weights = np.array([.5, .5] if order else [1.])
    nodes = ([np.array([0., .25])+t*np.array([.25, .75])
              for t in ((1-1/math.sqrt(3))/2, (1+1/math.sqrt(3))/2)] if order else [np.array([0., 1.])])
    samples = [dict(J=j+x, H=1.+x, I=1.-x, flux=j/4+x) for x in ([-.125, .125] if order else [0.])]
    check = dict(r_K_n=0., r_K_p=0., r_identity=0., minimum_psd=np.zeros(7), spectral_error_by_ring=np.zeros(2))
    errors = dict.fromkeys(("r_sigma", "r_n", "r_p", "r_width", "r_excess", "r_upper"), 0.)
    errors.update(dict.fromkeys(("r_green", "r_l", "r_u"), 1. if index == 1 else 0.))
    return dict(q=q, order=order, index=index, axis=axis, cutoff=2.875/q, faces=faces, weights=weights,
                nodes=nodes, samples=samples, consistent=True, err=0., has_previous=index == 2,
                J=j, Jright=j, current=np.array([j, j+.01, j]), direct=np.array([j, j-.02, j]),
                flux=np.array([j/4, 0., j/4-field]), number=1., direct_number=1., direct_difference=0.,
                profile=profile, by_ring=by_ring, U=u.copy(), next_U=fresh, gauss=gauss, check=check,
                closure=dict(J=0., number=0., direct=0., flux=0., neutrality=0.),
                transfer=dict(amount=0., response=0., before=0.), jump_error=0., balance=balance,
                balances=dict(particles=True, energy=True), numerical=False, equations=False, errors=errors,
                boundary=dict(n=0., p=0., dispersion=0., removed_current=0.))


def _interaction(rows, index):
    a, c, b, d = rows[index-1::2]
    result = dict(index=index)
    for k in ("J", "Jright", "profile", "by_ring", "current", "direct", "flux", "number",
              "direct_number", "U", "next_U"):
        result[k] = d[k]-b[k]-c[k]+a[k]
    for k in ("field", "used", "fresh"):
        result[k if k == "field" else k+"_power"] = (
            d["balance"][k]-b["balance"][k]-c["balance"][k]+a["balance"][k])
    for k in ("by_ring", "profile"):
        result[k+"_L1"] = float(abs(result[k]).sum())
    return result


def _case(sign=1):
    shift = 2*sign
    rule = dict(first=-312, length=636, step=.005, phase=.5, pad=12, y=5.75, cut=-168*.005, tau=.02)
    cfg = dict(cells=[2], rank=2, rings=2, bdd_periods=3, field_stride=sign, matsubara_grid="standard",
               kmax_nm_inv=1.)
    radial = dict(nodes=[0., 1.], weights=(np.array([.25, .75])/(4*np.pi)).tolist(), measure="k_dk_over_2pi")
    axes = dict(k=radial, k_prime=deepcopy(radial), la=dict(shifts=[0, 1]), shift=shift, voltage=shift*.005)
    layers = [dict(thickness="2e-9 m", relative_permittivity=12.)]
    p = dict(E0_eV=.2, L0_m=1e-9, lo_meV=12., width_meV=2., lo_steps=6, lattice_K=.02*.2*_E/_KB,
             voltage_per_period_V=0., k_nm_inv=[0., 1.], radial_weights=radial["weights"], cells=[2],
             resolved_physics=dict(physical=dict(layers=layers)), donor_cells_cm2=[1e12, 0.], sheet_cm2=1e12,
             acoustic=dict(emission=[.5, .2], absorption=[.5, .1], shifts=1, step=.01))
    control = dict(order=2, max_steps=8, max_bytes=2**28, max_dress=12, max_upper=15)
    memory = dict(field=9480192, scattering=761856, contour=36194240, report=697088, required_bytes=47133376)
    plan = dict(control, rule=rule, shift=shift, voltage=.005*shift, workers=2, method="paired_phases",
                grid="standard", steps=8, samples=12, bytes=memory, required_bytes=47133376, fits=True)
    env = dict(julia_threads=2, required_memory_bytes=2**26, additional_safe_bytes=2**29,
               available_disk_bytes=2**29)
    t = dict(replay=dict(mode="joint", state="used", control=control, joint_plan=deepcopy(plan),
                         controls=[], required_memory_bytes=2**26+2**28, required_disk_bytes=270623776),
             rule=rule, shift=shift, mu=0., environment=env, configuration=cfg,
             dimensions=dict(cells=2, rings=2, rank=2), bdd_layout=dict(axes=axes), passport=p)
    u = np.zeros(2)
    rows = []
    for q in (1, 2):
        for order in (0, 2):
            rows.append(_step(q, order, 1, shift, u))
            rows.append(_step(q, order, 2, shift, rows[-1]["next_U"]))
    support = [dict(line="lower", passed=True, free_count=8, steps=10, phase=0.,
                    last=dict(step=10, mode="free", free_count=8, r_green=0., r_sigma=0.,
                              minimum_S=0., minimum_G=0., fraction=1.)),
               dict(line="upper", passed=True, free_count=8, steps=9, phase=0.,
                    last=dict(step=9, rs=0., rg=0., free=8))]
    audit = dict(status="complete", reason="measured", plan=plan, method="paired_phases", mu=0.,
                 physical_validation="pending", rows=rows, support=support,
                 interaction=dict(before=_interaction(rows, 1), after=_interaction(rows, 2)))
    original = rows[0]
    history = [dict(step=i, mode=mode, current=original["J"], flux=original["J"]/4,
                    number=1., direct_number=1., direct_difference=0., boundary=dict(original["boundary"]),
                    **original["balance"], **original["errors"])
               for i, mode in enumerate(("prepare", "free"), 1)]
    history[1]["check"] = {k: a.tolist() if isinstance(a, np.ndarray) else a
                           for k, a in original["check"].items()}
    currents = {k: original[k].tolist() for k in ("current", "direct", "flux")}
    currents["balance"] = deepcopy(original["balance"])
    f = dict(rule=rule, shift=shift, mu=0., voltage=shift*.005, history=history, resume=False,
             currents=currents, charge=dict(by_ring=original["by_ring"].T.tolist()))
    contour = dict(rules=[rule, dict(rule, phase=0., y=5.25, cut=-176*.005)])
    b = dict(kT=.02, history=[dict(mu=0.)], contour=contour, continuation=f)
    source = dict(deepcopy(t), matsubara=b, mode_endian="little",
                  mode_files=dict(bdd_used_U=dict(sha256=hashlib.sha256(u.tobytes()).hexdigest())))
    return t, source, audit


@pytest.mark.parametrize("sign", [1, -1])
def test_eight_substitutions(sign):
    t, source, audit = _case(sign)
    result = verify_joint(t, source, audit)
    assert result == verify_joint(t, source, audit, expected_u=np.zeros(2))
    assert json.loads(json.dumps(result, allow_nan=False)) == result
    assert result["complete"] and result["steps"] == 8 and result["samples"] == 12
    assert result["input_step"] == 2 and result["physical_validation"] == "pending"
    assert result["voltage_V"] == sign*.002 and result["support"] == audit["support"]
    assert [r["step_eV"] for r in result["rows"]] == [.001]*4+[.0005]*4
    for index, key in enumerate(("before", "after"), 1):
        mixed = result["interaction"][key]
        assert mixed["J"] == mixed["Jright"] == index
        assert mixed["field"] == pytest.approx(sign*.002*index)
        assert mixed["profile_L1"] == mixed["by_ring_L1"] == .03125
    assert not any(row["numerical"] for row in result["rows"])


def test_joint_energy_groups():
    t, source, audit = _case(-1)
    t["replay"]["energy_groups_version"] = 1
    for p in (t["passport"], source["passport"]):
        p["acoustic"]["active"] = [0, 1]
        p["resolved_physics"]["physical"].update(high_frequency_relative_permittivity=10.,
                                                   static_relative_permittivity=12.)
    for row in audit["rows"]:
        a = row["axis"]
        d = abs(a["shift"])
        a["energy_groups"] = dict(n=a["n"], stride=a["shift"], shifts=[0, d, 6*d], active=[True]*3,
                                  offsets=[d, 6*d], period=d, labels=list(range(1, d+1)), groups=d)
    out = verify_joint(t, source, audit)
    assert [row["energy_groups"]["groups"] for row in out["rows"]] == [2]*4+[4]*4
    q = audit["rows"][-1]["axis"]
    q["energy_groups"]["stride"] *= -1
    with pytest.raises(ValueError, match="energy groups"):
        verify_joint(t, source, audit)
    q.pop("energy_groups")
    with pytest.raises(ValueError, match="energy groups presence"):
        verify_joint(t, source, audit)


def test_unequal_gauss_weights():
    t, source, audit = _case()
    t["replay"]["control"]["order"] = 3
    for plan in (audit["plan"], t["replay"]["joint_plan"]):
        plan.update(order=3, samples=16)
        plan["required_bytes"] += 128
        plan["bytes"]["report"] += 128
        plan["bytes"]["required_bytes"] += 128
    for row in audit["rows"]:
        if row["order"] == 0:
            continue
        row["order"] = 3
        row["weights"] = np.array([5/18, 4/9, 5/18])
        row["nodes"] = [np.array([0., .25])+.5*(1+x)*np.array([.25, .75])
                        for x in (-math.sqrt(.6), 0., math.sqrt(.6))]
        # Несимметричный набор 5⋅(−8) + 8⋅5 + 5⋅0 = 0 выявит перестановку узлов.
        j = row["J"]
        row["samples"] = [dict(J=j+x/64, H=1., I=1., flux=j/4) for x in (-8, 5, 0)]
    assert verify_joint(t, source, audit)["samples"] == 16
    samples = audit["rows"][2]["samples"]
    samples[0], samples[1] = samples[1], samples[0]
    with pytest.raises(ValueError, match="closure J"):
        verify_joint(t, source, audit)


def test_input_linkage():
    t, source, audit = _case()
    t["replay"].update(state="prepared")
    assert verify_joint(t, source, audit, expected_u=np.zeros(2))["input_step"] == 1
    t["replay"].update(state="free", step=2)
    assert verify_joint(t, source, audit)["input_step"] == 2
    with pytest.raises(ValueError, match="selected U"):
        verify_joint(t, source, audit, expected_u=np.ones(2))
    t["replay"]["step"] = 1
    with pytest.raises(ValueError, match="free step"):
        verify_joint(t, source, audit)
    t["replay"]["step"] = 2
    source["matsubara"]["continuation"]["history"][-1]["current"] += .001
    with pytest.raises(ValueError, match="source current"):
        verify_joint(t, source, audit)


def test_replay_and_intermediate_free():
    t, source, audit = _case()
    f = source["matsubara"]["continuation"]
    f["resume"] = True
    t["replay"].update(state="prepared")
    with pytest.raises(ValueError, match="prepared step"):
        verify_joint(t, source, audit, expected_u=np.zeros(2))
    f["history"][0]["mode"] = "replay"
    assert verify_joint(t, source, audit, expected_u=np.zeros(2))["input_step"] == 1
    f["history"].append(dict(f["history"][1], step=3))
    t["replay"].update(state="free", step=2)
    assert verify_joint(t, source, audit, expected_u=np.zeros(2))["input_step"] == 2
    with pytest.raises(ValueError, match="requires its index"):
        verify_joint(t, source, audit)
    f["history"][1]["check"]["spectral_error_by_ring"][0] += .003
    with pytest.raises(ValueError, match="spectral_error_by_ring"):
        verify_joint(t, source, audit, expected_u=np.zeros(2))


def test_different_physical_measure():
    t, source, audit = _case()
    t["passport"]["radial_weights"][0] *= 2
    with pytest.raises(ValueError, match="passport"):
        verify_joint(t, source, audit)


def _truncate(t, a, n, reason="steps", status="budget"):
    a.update(status=status, reason=reason, rows=a["rows"][:n])
    del a["interaction"]
    if n <= 4 and reason not in ("lower", "upper"):
        a["support"] = []
    if reason in ("steps", "memory"):
        key = "max_bytes" if reason == "memory" else "max_steps"
        if reason == "memory":
            for k in ("required_memory_bytes", "required_disk_bytes"):
                t["replay"][k] += n-t["replay"]["control"][key]
        t["replay"]["control"][key] = n
        for plan in (a["plan"], t["replay"]["joint_plan"]):
            plan[key] = n
            plan["fits"] = reason != "memory"


@pytest.mark.parametrize("n", range(8))
def test_limited_steps(n):
    t, source, audit = _case()
    _truncate(t, audit, n)
    q = verify_joint(t, source, audit)
    assert q["steps"] == n and q["reason"] == "steps" and not q["complete"] and "interaction" not in q
    audit.update(status="complete", reason="measured", interaction={})
    with pytest.raises(ValueError):
        verify_joint(t, source, audit)


@pytest.mark.parametrize("key", ["r_identity", "r_K_n", "r_K_p"])
def test_stationary_second_step(key):
    t, source, audit = _case()
    _truncate(t, audit, 2)
    first, second = audit["rows"]
    second.update(profile=first["profile"], by_ring=first["by_ring"], next_U=first["next_U"],
                  numerical=True, equations=True)
    second["gauss"].update(delta_U=0., r_P=0.)
    result = verify_joint(t, source, audit)
    assert result["rows"][1]["equations"] and not result["complete"]
    second["check"][key] = 1.e-5
    with pytest.raises(ValueError, match="numerical decision"):
        verify_joint(t, source, audit)


def test_memory_before_first_step():
    t, source, audit = _case()
    _truncate(t, audit, 0, "memory")
    assert verify_joint(t, source, audit)["reason"] == "memory"
    audit["plan"]["fits"] = True
    with pytest.raises(ValueError, match="plan"):
        verify_joint(t, source, audit)


@pytest.mark.parametrize("k", ["required_memory_bytes", "required_disk_bytes"])
def test_runner_limits(k):
    t, source, audit = _case()
    t["replay"][k] -= 1
    with pytest.raises(ValueError, match="Runner budget"):
        verify_joint(t, source, audit)


@pytest.mark.parametrize("k", ["seam_L1", "continuity_L1"])
@pytest.mark.parametrize("sign", [1, -1])
def test_power_outside_current_bound(k, sign):
    t, source, audit = _case(sign)
    _truncate(t, audit, 2)
    r = audit["rows"][1]
    r["flux"][-1] += 1.e-5
    r["balance"].update(seam_power=1.e-5, energy_continuity=1.e-5, seam_L1=.01, continuity_L1=.01)
    assert verify_joint(t, source, audit)["rows"][1]["balances"]["energy"]
    r["balance"][k] = 0.
    with pytest.raises(ValueError, match="energy moment"):
        verify_joint(t, source, audit)


@pytest.mark.parametrize("line", ["lower", "upper"])
def test_failed_support(line):
    t, source, audit = _case()
    _truncate(t, audit, 4, line)
    if line == "lower":
        audit["support"].pop()
        last = dict(step=12, mode="prepare", free_count=0, r_green=.1, r_sigma=.1,
                    minimum_S=0., minimum_G=0., fraction=1.)
    else:
        last = dict(step=15, rs=.1, rg=.1, free=0)
    entry = audit["support"][-1]
    entry.update(passed=False, steps=last["step"], free_count=0, last=last)
    assert verify_joint(t, source, audit)["reason"] == line
    entry["passed"] = True
    with pytest.raises(ValueError):
        verify_joint(t, source, audit)


def test_upper_support_first_step_has_no_previous():
    t, source, audit = _case()
    _truncate(t, audit, 4, "upper")
    for d in (t["replay"]["control"], t["replay"]["joint_plan"], audit["plan"]):
        d["max_upper"] = 1
    entry = audit["support"][-1]
    entry.update(passed=False, steps=1, free_count=0, last=dict(step=1, rs=.01, free=0))
    result = verify_joint(t, source, audit)
    assert json.loads(json.dumps(result, allow_nan=False))["reason"] == "upper"
    entry["last"]["rg"] = 0.
    with pytest.raises(ValueError, match="upper history"):
        verify_joint(t, source, audit)


@pytest.mark.parametrize("reason", ["measure", "positivity"])
def test_unresolved(reason):
    t, source, audit = _case()
    _truncate(t, audit, 3, reason, "unresolved")
    r = audit["rows"][-1]
    if reason == "measure":
        r["samples"][0]["J"] += .2
        r["closure"]["J"] = .1
        r["consistent"] = False
    else:
        r["check"]["minimum_psd"][1] = -1.e-7
    assert verify_joint(t, source, audit)["reason"] == reason
    audit["reason"] = "steps"
    with pytest.raises(ValueError):
        verify_joint(t, source, audit)


@pytest.mark.parametrize("path", [
    "mu", "plan.max_bytes", "plan.bytes.field", "plan.samples", "plan.rule.step",
    "support.0.steps", "support.1.last.rg", "support.1.free_count",
    "rows.0.U.0", "rows.0.direct.1", "rows.0.profile.0", "rows.2.q", "rows.2.order",
    "rows.0.check.r_K_p", "rows.0.check.spectral_error_by_ring.0", "rows.0.boundary.removed_current",
    "rows.3.index", "rows.3.U.1", "rows.3.next_U.1", "rows.3.gauss.linear",
    "rows.4.axis.offsets.1", "rows.4.axis.shift", "rows.4.axis.shifts.2",
    "rows.4.axis.voltage", "rows.4.axis.wk.0", "rows.4.axis.phase", "rows.4.axis.y",
    "rows.4.axis.pad", "rows.4.axis.first", "rows.4.axis.n", "rows.4.axis.step",
    "rows.4.cutoff", "rows.4.err", "rows.5.transfer.amount", "rows.5.transfer.response",
    "rows.5.errors.r_l", "rows.5.check.r_identity", "rows.5.jump_error",
    "rows.6.faces.1", "rows.6.nodes.1.1", "rows.6.weights.0", "rows.6.by_ring.0.1",
    "rows.6.samples.0.H", "rows.6.samples.1.I", "rows.6.samples.0.J", "rows.6.samples.1.flux",
    "rows.6.closure.neutrality", "rows.6.closure.direct", "rows.6.balance.field",
    "rows.6.balance.spread", "rows.6.balance.used", "rows.6.balance.fresh",
    "rows.6.balance.collision_used", "rows.6.balance.energy_continuity",
    "rows.6.balance.seam_power", "rows.6.balance.field_plus_fresh", "rows.7.J",
    "rows.7.Jright", "rows.7.flux.2", "rows.7.current.1", "rows.7.direct.0",
    "interaction.before.direct_number", "interaction.before.field", "interaction.before.used_power",
    "interaction.before.U.1", "interaction.before.by_ring.0.1", "interaction.before.flux.0",
    "interaction.after.index", "interaction.after.profile_L1", "interaction.after.by_ring_L1",
    "interaction.after.next_U.0", "interaction.after.profile.1", "interaction.after.fresh_power",
    "interaction.after.direct.0", "interaction.after.J", "interaction.after.Jright",
])
def test_changed_quantity(path):
    t, source, audit = _case()
    *parents, key = [int(k) if k.isdecimal() else k for k in path.split(".")]
    obj = audit
    for part in parents:
        obj = obj[part]
    obj[key] += 3
    with pytest.raises(ValueError):
        verify_joint(t, source, audit)


@pytest.mark.parametrize("key", ["has_previous", "numerical", "equations", "consistent", "energy", "particles"])
def test_changed_decision(key):
    t, source, audit = _case()
    row = audit["rows"][6]
    data = row["balances"] if key in row["balances"] else row
    data[key] = not data[key]
    with pytest.raises(ValueError):
        verify_joint(t, source, audit)


def test_wrong_array_types_and_missing_data():
    t, source, original = _case()
    for change in (dict(index=True), dict(profile=np.array([np.nan, 0.])),
                   dict(by_ring=np.ones((2, 2))), dict(flux=np.ones(4)),
                   dict(weights=np.ones(1, dtype=np.complex128)), dict(samples=[])):
        a = deepcopy(original)
        a["rows"][0].update(change)
        with pytest.raises(ValueError):
            verify_joint(t, source, a)
    for section in ("plan", "support", "rows", "interaction", "physical_validation"):
        audit = deepcopy(original)
        audit.pop(section)
        with pytest.raises(ValueError):
            verify_joint(t, source, audit)
    original["rows"][0]["axis"]["offsets"] = np.array([0., 2., 12.])
    with pytest.raises(ValueError):
        verify_joint(t, source, original)
