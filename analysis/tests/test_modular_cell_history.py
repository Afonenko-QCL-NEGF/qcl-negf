"""Контроли журнала адаптивной подстановки на малых синтетических суммах."""
from copy import deepcopy
import math

import numpy as np
import pytest

from qcl_negf_results.modular_cell_history import verify_cell_history


def _count(level):
    return 2**(level+2)-2*level-5


def _sample(level=3, *, free=True, compact=False, exhausted=False, bad_balance=False, edge=False):
    order = 8
    op = dict(quadrature="adaptive", cell_level=level if exhausted else min(level+1, 8),
              guard_order=order, axes=dict(ne=5, nk=2, nz=2), channels=["LO", "acoustic"])
    guard = dict(guard_error=1.e-7, minimum_psd=-1.e-11, hermitian_error=1.e-12, weak=0, empty_rings=0,
                 dyson=1.e-12, scale=1., points=6*order)
    mass = dict(mass_error=1.e-4, peak=dict(e=3, k=1, value=9.e-5))
    distance = dict(profile=1.e-10, L=1.e-8, P=1.e-9, wn=0., wp=1.e-8, width=0.)
    if not compact:
        mass.update(green_error=1.e-4)
        distance.update(current=.05, power=5.e-5, channel=0.)
    history = []
    for j in range(2, level+1):
        error = exhausted or j < level
        change = dict(distance, wn=2.e-8 if error else 1.e-8)
        history.append(dict(level=j, count=_count(j), failures=["nested"] if error else [], mass=deepcopy(mass),
                            change=change, shifted=distance.copy()))
    cell = dict(level=level, count=_count(level), compact=compact, reason="level_limit" if exhausted else "consistent",
                guard=guard, centre_mass=mass, coverage_verified=False, history=history,
                direct=history[0]["change"].copy())
    row = dict(cell=cell)
    if not free:
        return op, row
    n = 1 << level
    theta = np.pi*np.arange(1, n)/n
    nodes = (-.5*np.cos(theta)).tolist()
    nodes[n//2-1] = 0.
    weights = (2/n*np.sin(theta)*sum(np.sin(j*theta)/j for j in range(1, n, 2))).tolist()
    if edge:
        op["cell_rule"] = "edge_cubic"
        u = 2*np.array(nodes)
        d = 1.-abs(u)
        nodes = np.copysign(.5-d**3*(20.+d*(3.*d-15.))/16., u).tolist()
        jac = (15./8.)*(d*(1.+abs(u)))**2
        weights = (jac*weights/np.sum(jac*weights)).tolist()
    rows = []
    for j, (x, w) in enumerate(zip(nodes, weights, strict=True)):
        current = [x, 1.+x, -2.*x]
        profile = [.35+x*x, .3-.5*x]
        delta = .01 if bad_balance else 0.
        used, fresh = -x+delta, -x-delta
        balance = dict(spread=max(current)-min(current), seam_L1=9*delta, continuity_L1=0.,
                       collision_used=0., collision_fresh=0., energy_continuity=delta,
                       seam_power=x+used+delta, field=x, used=used, fresh=fresh,
                       field_plus_used=x+used, field_plus_fresh=x+fresh)
        rows.append(dict(phase=x, weight=w, profile=profile, current=current, balance=balance,
                         powers=dict(LO=fresh+.125, acoustic=-.125), pair_error=j*1.e-13+delta, dyson=j*1.e-14))
    energy = {section: {k: math.fsum(t["weight"]*t[section][k] for t in rows) for k in rows[0][section]}
              for section in ("powers", "balance")}
    energy.update(pair_error=rows[-1]["pair_error"],
                  channel_gap=abs(sum(energy["powers"].values())-energy["balance"]["fresh"]))
    gates = ["quadrature"] if exhausted else []
    if bad_balance:
        gates.extend(["phase_field_plus_used", "phase_field_plus_fresh", "phase_energy_continuity",
                      "phase_seam_power", "phase_channel", "phase_continuity"])
    cell.update(nodes=nodes, weights=weights, energy=energy, rows=rows, gates=gates, roundoff=2.e-15)
    for key in ("profile", "current"):
        row[key] = [math.fsum(t["weight"]*t[key][i] for t in rows) for i in range(len(rows[0][key]))]
    row["metrics"] = dict(dyson=rows[-1]["dyson"])
    return op, row


@pytest.mark.parametrize("level", range(2, 9))
def test_edge_rule_rejects_relabelled_nodes_and_preserves_charge(level):
    op, row = _sample(level, edge=True)
    assert verify_cell_history(op, row, free=True, compact=False) == []
    x, w = row["cell"]["nodes"], row["cell"]["weights"]
    assert max(map(abs, x)) < .5 and min(w) > 0
    if level >= 4:
        assert np.dot(w, np.square(x)) == pytest.approx(1/12, abs=1.e-14)
    for other in ("fejer2", "unknown", 1):
        with pytest.raises(ValueError):
            verify_cell_history(dict(op, cell_rule=other), row, free=True, compact=False)


@pytest.mark.parametrize("level", [2, 3, 5, 8])
def test_positive_fejer_rule_and_reused_centre(level):
    operator, row = _sample(level)
    assert verify_cell_history(operator, row, free=True, compact=False) == []
    assert row["cell"]["history"][0]["count"] == 7
    assert row["cell"]["count"] == _count(level)


@pytest.mark.parametrize("compact", [False, True])
@pytest.mark.parametrize("exhausted", [False, True])
def test_preparation_does_not_claim_free_energy_data(compact, exhausted):
    op, row = _sample(free=False, compact=compact, exhausted=exhausted)
    assert verify_cell_history(op, row, free=False, compact=compact) == []
    for free, small in ((False, not compact), (True, compact)):
        with pytest.raises(ValueError):
            verify_cell_history(op, row, free=free, compact=small)
    row["cell"]["gates"] = []
    with pytest.raises(ValueError, match="witness"):
        verify_cell_history(op, row, free=False, compact=compact)


def test_all_contour_mass_and_phase_failures_in_order():
    op, row = _sample(exhausted=True, bad_balance=True)
    cell = row["cell"]
    cell["guard"].update(guard_error=2.e-5, minimum_psd=-1.e-7, hermitian_error=.01, weak=1, empty_rings=2, dyson=.1)
    names = ["contour", "contour_dyson", "contour_psd", "contour_hermitian", "empty_width", "weak_width",
             "kinetic_mass", "green_mass", "nested", "shifted"]
    for entry in cell["history"]:
        entry["mass"].update(mass_error=.00099, green_error=.00099)
        entry["shifted"]["channel"] = .001
        entry["failures"] = names.copy()
    result = verify_cell_history(op, row, free=True, compact=False)
    assert result == cell["gates"] and result[0] == "quadrature" and len(result) == 7
    cell["gates"].reverse()
    with pytest.raises(ValueError, match="cell gates"):
        verify_cell_history(op, row, free=True, compact=False)
    cell["gates"].reverse()
    cell["history"][0]["failures"].remove("weak_width")
    with pytest.raises(ValueError, match="level failures"):
        verify_cell_history(op, row, free=True, compact=False)


@pytest.mark.parametrize("path,value", [
    (("count",), 22), (("reason",), "level_limit"), (("coverage_verified",), True),
    (("guard", "points"), 24), (("guard", "weak"), True), (("guard", "scale"), 0.),
    (("centre_mass", "peak", "k"), 3), (("history", 0, "level"), 3),
    (("history", 0, "count"), 8), (("history", 1, "mass", "peak", "value"), .5),
    (("history", 1, "change", "profile"), 2.e-10), (("direct", "P"), -1.),
    (("roundoff",), math.nan), (("rows", 0, "dyson"), .3), (("rows", 1, "weight"), .5),
    (("rows", 1, "current", 0), 12.), (("rows", 0, "profile", 1), 0.),
    (("energy", "balance", "field"), .1), (("energy", "powers", "LO"), -.001),
    (("energy", "channel_gap"), 1.e-6), (("energy", "pair_error"), 1.e-6),
    (("gates",), ["phase_channel"]),
])
def test_tampering_with_witness_or_averages(path, value):
    op, row = _sample()
    target = row["cell"]
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises(ValueError, match="cell"):
        verify_cell_history(op, row, free=True, compact=False)


def test_normalized_but_wrong_rule_and_phase_order():
    op, row = _sample()
    for mode in ("weights", "nodes"):
        copy = deepcopy(row)
        cell = copy["cell"]
        for i, delta in ((0, .001), (1, -.001)):
            cell[mode][i] += delta
            cell["rows"][i]["weight" if mode == "weights" else "phase"] = cell[mode][i]
        with pytest.raises(ValueError, match="Fejer"):
            verify_cell_history(op, copy, free=True, compact=False)
    row["cell"]["rows"].reverse()
    with pytest.raises(ValueError, match="Fejer"):
        verify_cell_history(op, row, free=True, compact=False)


def test_exact_stop_and_direct_at_first_level():
    op, row = _sample(exhausted=True)
    with pytest.raises(ValueError, match="stopping"):
        verify_cell_history(dict(op, cell_level=4), row, free=True, compact=False)
    op, row = _sample()
    row["cell"]["history"][0]["change"]["wn"] = 0.
    row["cell"]["history"][0]["failures"] = []
    with pytest.raises(ValueError, match="stopping"):
        verify_cell_history(op, row, free=True, compact=False)
    op, row = _sample(2)
    row["cell"]["direct"]["L"] = 0.
    with pytest.raises(ValueError, match="direct"):
        verify_cell_history(op, row, free=True, compact=False)


def test_operator_bounds_channels_and_strict_types():
    op, row = _sample()
    for options in (dict(quadrature="centres"), dict(cell_level=True), dict(cell_level=9), dict(guard_order=1),
                    dict(guard_order=65), dict(guard_order=8.), dict(channels={"acoustic": {}})):
        with pytest.raises(ValueError, match="cell"):
            verify_cell_history(dict(op, **options), row, free=True, compact=False)
    minimal = {k: op[k] for k in ("quadrature", "cell_level", "guard_order")}
    assert verify_cell_history(minimal, row, free=True, compact=False) == []
    row["cell"]["rows"][1]["pair_error"] = 0
    with pytest.raises(ValueError, match="cell"):
        verify_cell_history(op, row, free=True, compact=False)


def _channel_sample(names):
    op, row = _sample(level=2)
    op["channels"] = {name: {} for name in names}
    cell = row["cell"]
    for entry in [cell["energy"], *cell["rows"]]:
        # Нулевая мощность упругого канала не разрешает пропустить его.
        entry["powers"] = dict.fromkeys(names, 0.)
        entry["powers"]["acoustic"] = entry["balance"]["fresh"]
    cell["energy"]["channel_gap"] = 0.
    return op, row


@pytest.mark.parametrize("names", [
    ("acoustic",), ("LO", "acoustic"), ("impurity", "acoustic"),
    ("acoustic", "LO", "impurity"), ("LO", "acoustic", "alloy", "impurity"),
    ("LO", "acoustic", "IFR", "impurity", "alloy"),
])
def test_cell_history_operator_channel_sets(names):
    op, row = _channel_sample(names)
    assert verify_cell_history(op, row, free=True, compact=False) == []


def test_s2_cell_history_requires_ii_without_lo_on_each_phase():
    op, row = _channel_sample(("impurity", "acoustic"))
    for channels in (["acoustic"], ["LO", "acoustic"], ["LO", "acoustic", "impurity"],
                     ["acoustic", "impurity", "impurity"]):
        with pytest.raises(ValueError, match="channel list"):
            verify_cell_history(dict(op, channels=channels), row, free=True, compact=False)
    cell = row["cell"]
    for entry in [cell["energy"], *cell["rows"]]:
        powers = entry["powers"]
        powers["LO"] = powers.pop("impurity")
        with pytest.raises(ValueError, match="channel"):
            verify_cell_history(op, row, free=True, compact=False)
        powers["impurity"] = powers.pop("LO")


@pytest.mark.parametrize("names", [("acoustic", "alloy"), ("acoustic", "wrong"), ("acoustic", "LO", "IFR")])
def test_matching_invalid_channels_in_operator_and_phases(names):
    op, row = _channel_sample(names)
    with pytest.raises(ValueError, match="cell channels"):
        verify_cell_history(op, row, free=True, compact=False)


def test_cannot_cancel_out_of_order_or_mutate_a_phase_pair():
    op, row = _sample()
    cell = row["cell"]
    # Согласие сводной суммы с изменённой мощностью не подтверждает
    # тождество field_plus_used для конкретного узла.
    cell["rows"][0]["balance"]["field_plus_used"] += .25
    cell["rows"][-1]["balance"]["field_plus_used"] -= .25
    with pytest.raises(ValueError, match="phase field"):
        verify_cell_history(op, row, free=True, compact=False)


def test_thresholds_are_inclusive_without_extra_quadrature_gate():
    op, row = _sample(2)
    cell = row["cell"]
    cell["guard"].update(guard_error=1.e-5, minimum_psd=-1.e-10, hermitian_error=1.e-10, dyson=1.e-8)
    cell["history"][0]["mass"].update(mass_error=.001-1.e-5, green_error=.001-1.e-5)
    for v in cell["rows"]:
        v["pair_error"] = 5.e-5
        v["balance"]["continuity_L1"] = .05
    cell["energy"]["pair_error"] = 5.e-5
    cell["energy"]["balance"]["continuity_L1"] = .05
    assert verify_cell_history(op, row, free=True, compact=False) == []


def _with_moments(*, free=False, compact=False):
    op, row = _sample(level=3, free=free, compact=compact, exhausted=True)
    op["cell_moments"] = True
    peak = dict(e=2, k=1, value=.0006)
    for entry in row["cell"]["history"]:
        arc = dict(peak=peak, rings=[.00099, .0003], guard_rings=[.00002, .00001], contour=.00002, kinetic=.00099)
        edge = dict(peak=peak, rings=[.002, .001], risk=.002, low_height=.02, high_height=.01)
        both = dict(L1=.001, L2=.00003, P1=.0, P2=.00101)
        entry["moments"] = dict(m1=deepcopy(arc), m2=deepcopy(arc), edge=deepcopy(edge), nested=both, shifted=both.copy())
        entry["failures"] = ["contour_m1", "moment_1", "contour_m2", "moment_2", "edge_risk",
                             "kinetic_nested", "kinetic_shifted", "nested"]
    return op, row


@pytest.mark.parametrize(("free", "compact"), [(True, False), (False, False), (False, True)])
def test_moment_selection_and_order_of_blocking_errors(free, compact):
    op, row = _with_moments(free=free, compact=compact)
    expected = ["quadrature"] if free else []
    assert verify_cell_history(op, row, free=free, compact=compact) == expected
    for value in (False, 1, None):
        with pytest.raises(ValueError):
            verify_cell_history(dict(op, cell_moments=value), row, free=free, compact=compact)
    del op["cell_moments"]
    with pytest.raises(ValueError):
        verify_cell_history(op, row, free=free, compact=compact)


@pytest.mark.parametrize("kind", ["early", "rings", "summary", "peak", "lower", "count", "hidden",
                                  "height", "positive", "kinetic", "incomplete", "nan", "bool", "order"])
def test_moment_corruption_between_levels(kind):
    op, row = _with_moments()
    entry = row["cell"]["history"][0]
    m = entry["moments"]
    if kind == "early":
        del entry["moments"]
    elif kind == "rings":
        m["m2"]["rings"][1] = -.1
    elif kind == "summary":
        m["m1"]["contour"] = .1
    elif kind == "peak":
        m["m1"]["peak"]["k"] = 2
    elif kind == "lower":
        m["edge"]["peak"]["value"] = .00001
    elif kind == "count":
        m["m2"]["guard_rings"].append(0.)
    elif kind == "hidden":
        entry["failures"].remove("edge_risk")
    elif kind == "height":
        m["edge"]["low_height"] = .01
    elif kind == "positive":
        m["edge"]["high_height"] = 0.
    elif kind == "kinetic":
        m["nested"]["P2"] = .001
    elif kind == "incomplete":
        del m["shifted"]["L2"]
    elif kind == "nan":
        m["m2"]["kinetic"] = float("nan")
    elif kind == "bool":
        m["m2"]["peak"]["e"] = True
    else:
        entry["failures"].reverse()
    with pytest.raises(ValueError):
        verify_cell_history(op, row, free=False, compact=False)


def test_legacy_off_centre_channel_totals_are_checked():
    op, row = _sample()
    nodes = [r for r in row["cell"]["rows"] if r["phase"]]
    for r in nodes:
        r["collisions"] = dict(LO=.2, acoustic=-.2)
    assert verify_cell_history(op, row, free=True, compact=False) == []
    nodes[0]["collisions"]["LO"] = .3
    with pytest.raises(ValueError, match="collision sum"):
        verify_cell_history(op, row, free=True, compact=False)
    del nodes[0]["collisions"]
    with pytest.raises(ValueError, match="node fields"):
        verify_cell_history(op, row, free=True, compact=False)
