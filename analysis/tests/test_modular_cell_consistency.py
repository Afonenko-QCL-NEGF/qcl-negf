"""Одна занятая энергия, знакопеременный ток и квадратичная мощность."""
import math

import numpy as np
import pytest

from qcl_negf_results.modular_cell_consistency import verify_cell_centre, verify_cell_consistency
from qcl_negf_results.modular_cell_history import verify_cell_history


def _rule(level, rule):
    n = 1 << level
    theta = np.pi*np.arange(1, n//2+1)/n
    w = 2/n*np.sin(theta)*sum(np.sin(k*theta)/k for k in range(1, n, 2))
    x = -.5*np.cos(theta)
    x[-1] = 0.
    if rule == "edge_cubic":
        d = 1.+2*x
        w *= (d*(2.-d))**2
        x = -.5+d**3*(20.-15.*d+3.*d**2)/16.
    weights = np.r_[w, w[-2::-1]]
    return zip(np.r_[x, -x[-2::-1]].tolist(), (weights/weights.sum()).tolist(), strict=True)


def _node(x, w, v):
    # Единица энергии 0.5 эВ, шаг 0.25 эВ. Только одно E = 0 занято.
    e = .25*x-.5*v
    j = 2.+.5*x+x*x
    current = [j, j+x, j+.7*x]
    profile = [.45+.08*x*x+.1*x, .55+.15*x**4-.04*x]
    used, fresh = e*.3*x, -.2*(1.+.8*x)**2+e*.1*x
    field, flux = v*j, e*.7*x
    b = dict(spread=max(current)-min(current), seam_L1=abs(j)+abs(current[-1]) if v else abs(.7*x),
             continuity_L1=abs(.4*x), collision_used=.3*x, collision_fresh=.1*x,
             energy_continuity=flux-used, seam_power=field+flux, field=field, used=used, fresh=fresh,
             field_plus_used=field+used, field_plus_fresh=field+fresh)
    return dict(phase=x, weight=w, profile=profile, current=current, balance=b,
                powers=dict(LO=fresh, acoustic=0.), dyson=1.e-13, pair_error=0.)


def _sum(rows):
    def mean(group, i):
        return math.fsum(t["weight"]*t[group][i] for t in rows)

    return dict(profile=[mean("profile", i) for i in range(2)], current=[mean("current", i) for i in range(3)],
                powers={k: mean("powers", k) for k in rows[0]["powers"]},
                balance={k: mean("balance", k) for k in rows[0]["balance"]})


def _distance(a, b):
    # Отдельная невязка wn удерживает все уровни диагностическими.
    watts = ("used", "fresh", "field_plus_used", "field_plus_fresh", "energy_continuity", "seam_power")
    return dict(profile=sum(abs(x-y) for x, y in zip(a["profile"], b["profile"], strict=True)),
                current=max(abs(x-y) for x, y in zip(a["current"], b["current"], strict=True)),
                power=max(abs(a["balance"][k]-b["balance"][k]) for k in watts),
                channel=abs(a["powers"]["LO"]-b["powers"]["LO"]), L=0., P=0., wn=.1, wp=0., width=0.)


def _sample(level=3, rule="fejer2", shift=1):
    op = dict(quadrature="adaptive", cell_level=level, guard_order=2)
    if rule != "fejer2":
        op["cell_rule"] = rule
    axes = dict(step=.5, en=[-.5, 0., .5], energy_scale_eV=.5, ne=3, nz=2, nk=1, faces_nm=[0., .5, 2.])
    t = dict(axes=axes, operator=op, voltage=shift*.5, shift=shift, iteration=dict(check_pairs=True),
             kernel_witness=dict(acoustic=dict(shifts=[0]), LO=dict(shifts=[1])))
    v = .25*shift
    guard = dict(guard_error=0., minimum_psd=0., hermitian_error=0., weak=0, empty_rings=0,
                 dyson=0., scale=1., points=12)
    mass = dict(mass_error=0., green_error=0., peak=dict(e=1, k=1, value=0.))
    centre = previous = _node(0., 1., v)
    count, history = 1, []
    for j in range(2, level+1):
        count += 2**(j+1)-2
        rows = [_node(x, w, v) for x, w in _rule(j, rule)]
        mean = _sum(rows)
        change = _distance(previous, mean)
        history.append(dict(level=j, count=count, change=change, mass=mass, failures=["nested"],
                            shifted=dict.fromkeys(change, 0.)))
        previous = mean
    b, current = mean["balance"], mean["current"]
    energy = dict(balance=b, powers=mean["powers"], pair_error=0., channel_gap=0.)
    gates = ["quadrature"]
    gates += ["phase_"+k for k in ("field_plus_used", "field_plus_fresh", "energy_continuity", "seam_power")
              if abs(b[k]) > 5.e-5]
    if max(b["seam_L1"], b["continuity_L1"]) > .05:
        gates.append("phase_continuity")
    cell = dict(level=level, count=count, reason="level_limit", compact=False, guard=guard, centre_mass=mass,
                history=history, direct=_distance(centre, mean), energy=energy, rows=rows, gates=gates,
                nodes=[r["phase"] for r in rows], weights=[r["weight"] for r in rows],
                roundoff=0., coverage_verified=False)
    # Средняя фаза нулевая. Средний ток на всех гранях равен 2+⟨φ²⟩.
    field = v*current[0]
    m = dict(centre["balance"], field=field, seam_power=field, field_plus_used=field, field_plus_fresh=field-.2,
             I=sum(mean["profile"]), dyson=centre["dyson"], seam_L1=2*current[0] if v else 0.)
    row = dict(cell=cell, current=current, profile=mean["profile"], metrics=m)
    direct = {k: np.array(centre[k]) for k in ("current", "profile")}
    channels = {k: dict(power=p, pairs=dict(power=p, power_error=0.)) for k, p in centre["powers"].items()}
    record = dict(metrics=dict(centre["balance"], dyson=centre["dyson"], I=1., current_mean=2.), channels=channels)
    return t, row, direct, record


@pytest.mark.parametrize("shift", [-1, 0, 1])
@pytest.mark.parametrize("level,rule", [(2, "fejer2"), (3, "fejer2"), (3, "edge_cubic"), (8, "edge_cubic")])
def test_shifted_measure_and_quadratic_exchange(level, rule, shift):
    t, row, direct, record = _sample(level, rule, shift)
    verify_cell_history(t["operator"], row, free=True, compact=False)
    t.update(metrics={"fresh": 42.}, checks=[{}])  # Читаем свой шаг, не последний.
    y = verify_cell_consistency(t, row)
    var = sum(w*x*x for x, w in _rule(level, rule))
    assert y["used_shift_W_cm2"] == pytest.approx(.25*.3*var)
    assert y["seam_shift_W_cm2"] == pytest.approx(.25*.7*var)
    assert y["fresh_shift_W_cm2"] == pytest.approx(.25*.1*var)
    assert y["fresh_covariance_W_cm2"] == pytest.approx(-.2*.8**2*var)
    assert y["fresh_difference_W_cm2"] == pytest.approx((.25*.1-.2*.8**2)*var)
    assert y["mean_fresh_W_cm2"] != y["fresh_of_means_W_cm2"]
    verify_cell_centre(t, row, direct, record)


@pytest.mark.parametrize("what", ["swap", "field", "support", "elastic", "profile", "pairs", "triangle",
                                  "power", "channel", "current", "charge", "convex", "used", "collision"])
def test_changes_that_preserve_recorded_averages_and_gates(what):
    t, row, *_ = _sample(shift=0)
    c, m = row["cell"], row["metrics"]
    left, right = c["rows"][0], c["rows"][-1]
    if what == "swap":
        for key in left.keys()-{"phase", "weight"}:
            left[key], right[key] = right[key], left[key]
    elif what in ("field", "support", "elastic"):
        for r, d in ((left, 2.), (right, -2.)):
            if what == "elastic":
                r["powers"]["acoustic"] += d
                r["powers"]["LO"] -= d
            else:
                keys = ("seam_power", "energy_continuity") if what == "support" else (
                    "field", "field_plus_used", "field_plus_fresh")
                for key in keys:
                    r["balance"][key] += d
    elif what == "profile":
        row["profile"][0] += 6.e-11
        row["profile"][1] -= 6.e-11
    elif what == "pairs":
        t["iteration"]["check_pairs"] = False
        left["pair_error"] = c["energy"]["pair_error"] = 1.e-7
    elif what == "triangle":
        c["history"][0]["change"]["current"] += .25
    elif what in ("power", "channel", "current", "charge"):
        key = "profile" if what == "charge" else what
        c["history"][0]["change"][key] = 0.
    else:
        m[dict(convex="seam_L1", used="used", collision="collision_used")[what]] += 1.
    verify_cell_history(t["operator"], row, free=True, compact=False)
    with pytest.raises(ValueError, match="cell"):
        verify_cell_consistency(t, row)


@pytest.mark.parametrize("what", ["profile", "current", "dyson", "balance", "channel", "pair", "presence",
                                  "I", "current_mean"])
def test_centre_tied_to_own_record_even_on_parent(what):
    t, row, direct, record = _sample()
    if what in direct:
        direct[what][0] += 1.e-14
    elif what in ("dyson", "balance"):
        record["metrics"]["dyson" if what == "dyson" else "collision_fresh"] += 1.e-14
    elif what in ("I", "current_mean"):
        record["metrics"][what] += .1
    elif what == "channel":
        record["channels"]["LO"]["power"] += .01
    elif what == "pair":
        record["channels"]["LO"]["pairs"].update(power=0., power_error=-.2)
    else:
        t["iteration"]["check_pairs"] = False
    with pytest.raises(ValueError, match="centre"):
        verify_cell_centre(t, row, direct, record)


@pytest.mark.parametrize("shift", [-2, 2])
def test_shifted_seam_includes_zero_padded_endpoints(shift):
    # Весь левый ток на крайнем узле. После сдвига шов лежит вне [Emin,Emax].
    from qcl_negf_results.equilibrium_bdd_chain import _moments

    t, row, *_ = _sample(2, shift=shift)
    c, a = row["cell"], t["axes"]
    j = np.zeros((3, 3))
    j[0 if shift > 0 else -1, 0] = 1.

    def flow(x):
        ev = (np.array(a["en"])+x*a["step"]-.5*t["voltage"])*a["energy_scale_eV"]
        report = _moments(j, j.sum(0), np.zeros((3, 2)), ev, shift, t["voltage"]*a["energy_scale_eV"])
        return {k: float(v) for k, v in report["balance"].items()}

    for r in c["rows"]:
        r.update(balance=flow(r["phase"]), current=[1., 0., 0.], powers=dict(LO=0., acoustic=0.))
    mean = _sum(c["rows"])
    row.update(current=mean["current"])
    row["metrics"].update(flow(0.))
    c["energy"].update(balance=mean["balance"], powers=mean["powers"])
    c["direct"] = c["history"][0]["change"] = _distance(c["rows"][1], mean)
    verify_cell_consistency(t, row)
