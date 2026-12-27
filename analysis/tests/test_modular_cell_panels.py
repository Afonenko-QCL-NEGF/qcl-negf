"""Малые независимые правила открытой квадратуры на переменных панелях."""
from copy import deepcopy
import hashlib
import math

import numpy as np
import pytest

from qcl_negf_results.modular import _arrays, _inputs, _model
from qcl_negf_results.modular_cell_consistency import verify_cell_centre, verify_cell_consistency
from qcl_negf_results.modular_cell_history import verify_cell_history
from qcl_negf_results.modular_cell_panels import check_panel_measure, panel_layout, panel_rules, verify_panels
from qcl_negf_results.modular_cells import verify_cell_plan, verify_cells
from qcl_negf_results.modular_observables import _REQUIRED
from test_modular_cell_candidates import _atom, _case, _point, _record
from test_modular_cell_consistency import _distance, _node, _sample, _sum
from test_modular_cell_moments import _summary
from test_modular_cells import _plan
from test_modular_kernels import _raw


def _fejer(bounds, orders, factor):
    # Прямые тригонометрические суммы, перенос относительно середины.
    values = []
    for a, b, order in zip(bounds[:-1], bounds[1:], orders, strict=True):
        n = (order+1)//factor
        for i in range(1, n):
            u = i*math.pi/n
            x = 0. if 2*i == n else -.5*math.cos(u)
            w = (2./n)*math.sin(u)*sum(math.sin(j*u)/j for j in range(1, n, 2))
            values.append(((a+b)/2+(b-a)*x, (b-a)*w))
    return values


def _entry(phi=.1):
    c = dict(kind="line", phase=phi, spread=.001, score=.09, e=2, k=1)
    summary = dict(status=0, count=1, retained=1, dropped=0, edge=0, invalid=0, ambiguous=0,
                   cells=3, excluded_mass=0., arc_difference=0., score_sum=.09, score_max=.09, top=[c])
    return dict(summary=summary, chosen=[deepcopy(c)], bounds=[-.5, -.49609375, phi-.002, phi+.002, .49609375, .5],
                orders=[3, 7, 7, 7, 3], omitted=0, unresolved=0, distinct=60 if phi else 59, reason="planned")


def _synthetic(phi=.1, shift=1, *, exhausted=True):
    t, row, direct, record = _sample(shift=shift)
    t["operator"].update(cell_rule="resonance", cell_level=5, cell_moments=True, axes=t["axes"])
    cell, v, p = row["cell"], .25*shift, _entry(phi)
    rows, low = ([_node(x, w, v) for x, w in _fejer(p["bounds"], p["orders"], factor)] for factor in (1, 2))
    centre = _node(0., 1., v)
    mean, count = _sum(rows), 71 if phi else 69
    peak = dict(e=1, k=1, value=0.)
    moment = dict(rings=[0.], guard_rings=[0.], peak=peak, kinetic=0., contour=0.)
    edge = dict(rings=[0.], risk=0., low_height=.02, high_height=.01, peak=peak)
    both = dict(L1=0., L2=0., P1=0., P2=0.)
    moments = dict(m1=moment, m2=deepcopy(moment), edge=edge, nested=both, shifted=both.copy())
    change = _distance(mean, _sum(low))
    failed = ["nested"]
    if not exhausted:
        # В отличие от правила формального согласия здесь обнуляем
        # журнал только для проверки статуса на краткой подготовке.
        change = dict.fromkeys(change, 0.)
        failed = []
    entry = dict(level=5, count=count, mass=deepcopy(cell["centre_mass"]), change=change, moments=moments,
                 failures=failed, shifted=dict.fromkeys(change, 0.))
    energy = dict(balance=mean["balance"], powers=mean["powers"], pair_error=0., channel_gap=0.)
    gates = ["quadrature"] if failed else []
    gates += ["phase_"+k for k in ("field_plus_used", "field_plus_fresh", "energy_continuity", "seam_power")
              if abs(mean["balance"][k]) > 5.e-5]
    if max(mean["balance"]["seam_L1"], mean["balance"]["continuity_L1"]) > .05:
        gates.append("phase_continuity")
    cell.update(panels=p, level=5, count=count, history=[entry], gates=gates, rows=rows,
                nodes=[r["phase"] for r in rows], weights=[r["weight"] for r in rows],
                energy=energy, reason="level_limit" if failed else "consistent", direct=_distance(centre, mean))
    field = v*mean["current"][0]
    row["metrics"].update(field=field, seam_power=field, field_plus_used=field, field_plus_fresh=field-.2,
                          I=sum(mean["profile"]), seam_L1=2*mean["current"][0] if v else 0.)
    row.update(profile=mean["profile"], current=mean["current"])
    return t, row, direct, record


@pytest.mark.parametrize("phi", [0., .1, -.1])
@pytest.mark.parametrize("shift", [-1, 0, 1])
def test_direct_centre_is_a_separate_observation(phi, shift):
    t, row, direct, record = _synthetic(phi, shift)
    gates = verify_cell_history(t["operator"], row, free=True, compact=False)
    assert gates == row["cell"]["gates"]
    result = verify_cell_consistency(t, row)
    assert result["centre_in_rule"] is (phi == 0.)
    assert result["nested_nodes"] == 11 and result["shifted_nodes"] == 32
    assert result["shifted_values_verified"] is False
    assert result["used_shift_W_cm2"] == pytest.approx(.25*.3/12)
    verify_cell_centre(t, row, direct, record)
    if phi:
        # Ближайшая фаза не заменяет прямой выход. Даже если заменить
        # саму запись о мощности, её расстояние до среднего изменится.
        substitute = min(row["cell"]["rows"], key=lambda r: abs(r["phase"]))
        record["metrics"]["used"] = substitute["balance"]["used"]+1.
        with pytest.raises(ValueError, match="separate centre power"):
            verify_cell_centre(t, row, direct, record)
    else:
        direct["profile"][0] += 1.e-3
        with pytest.raises(ValueError, match="centre profile"):
            verify_cell_centre(t, row, direct, record)


@pytest.mark.parametrize("level", [5, 6, 7, 8])
def test_local_moments_and_split_gauss_against_polynomials(level):
    points = [dict(phase=x, spread=.004, score=1.-abs(x)) for x in (-.35, -.11, .13, .22, .41)]
    b, o, chosen, omitted = panel_layout(points, level)
    rules = panel_rules(b, o, level)
    assert sorted(chosen+omitted) == list(range(len(points)))
    assert sum(o)+len(o) == 1 << level and len(rules.shifted) == 1 << level
    assert len(rules.high) == sum(o) and rules.max_real <= 1+5*(1 << (level-1))
    assert [rules.high[j][0] for j in rules.low_index] == [x for x, _ in rules.low]
    assert set(x for x, _ in rules.shifted).isdisjoint(x for x, _ in rules.high)
    for rule in (rules.low, rules.high, rules.shifted):
        assert min(w for _, w in rule) > 0.
        assert math.fsum(w for _, w in rule) == pytest.approx(1., abs=1.e-14)
        assert abs(math.fsum(x*w for x, w in rule)) < 1.e-14
    i = 0
    for a, c, order in zip(b[:-1], b[1:], o, strict=True):
        end = i+order+1
        middle = a+7*(c-a)/16
        split = (i+end)//2
        for lo, hi, rule in ((a, middle, rules.shifted[i:split]), (middle, c, rules.shifted[split:end])):
            assert all(lo < x < hi for x, _ in rule)
            for power in range(4):
                exact = (hi**(power+1)-lo**(power+1))/(power+1)
                assert abs(math.fsum(w*x**power for x, w in rule)-exact) < 1.e-14
        i = end


@pytest.mark.parametrize("compact", [False, True])
def test_single_level_preparation_and_nonzero_candidate_status(compact):
    t, row, _, _ = _synthetic(exhausted=False)
    cell = row["cell"]
    for k in ("rows", "nodes", "weights", "gates", "energy", "roundoff"):
        del cell[k]
    entry = cell["history"][0]
    if compact:
        cell["compact"] = True
        for target in (cell["centre_mass"], entry["mass"]):
            del target["green_error"]
        for target in (cell["direct"], entry["change"], entry["shifted"]):
            for k in ("channel", "power", "current"):
                del target[k]
    assert verify_cell_history(t["operator"], row, free=False, compact=compact) == []
    cell["panels"]["summary"].update(status=2, ambiguous=1)
    with pytest.raises(ValueError, match="failures"):
        verify_cell_history(t["operator"], row, free=False, compact=compact)
    entry["failures"].append("panel_resolution")
    cell["reason"] = "level_limit"
    assert verify_cell_history(t["operator"], row, free=False, compact=compact) == []


@pytest.mark.parametrize("what", [
    "count", "level", "distinct", "nested", "weight", "grid", "zero", "summary", "rule", "low",
    "missing", "omitted", "unresolved", "candidate", "flags", "first", "coverage", "status", "last", "order",
    "bounds", "peak", "measurement", "moment", "surplus", "total", "disabled", "hidden"])
def test_negative_panel_controls(what):
    t, row, _, _ = _synthetic()
    op, cell = t["operator"], row["cell"]
    p, e = cell["panels"], cell["history"][0]
    s = p["summary"]
    if what == "count":
        e["count"] = cell["count"] = 60
    elif what == "level":
        op["cell_level"] = 6
    elif what == "distinct":
        p["distinct"] += 1
    elif what == "nested":
        e["change"]["power"] += .001
    elif what == "weight":
        for i in (0, 1):
            cell["weights"][i] += (-1)**i*1.e-9
            cell["rows"][i]["weight"] = cell["weights"][i]
    elif what == "grid":
        cell["rows"][2]["phase"] = cell["nodes"][2] = cell["nodes"][1]
    elif what == "zero":
        cell["rows"][13]["phase"] = cell["nodes"][13] = 0.
    elif what == "summary":
        s["count"] = True
    elif what == "rule":
        op["cell_rule"] = "fejer2"
    elif what == "low":
        op["cell_level"] = cell["level"] = e["level"] = 4
    elif what == "missing":
        del cell["panels"]
    elif what in ("omitted", "unresolved"):
        p[what] = 1
        p["reason"] = "resolution"
        e["failures"].append("panel_resolution")
    elif what == "candidate":
        p["chosen"][0]["e"] = True
    elif what == "flags":
        e["failures"].append("panel_resolution")
    elif what == "first":
        cell["history"].insert(0, deepcopy(e))
    elif what == "coverage":
        cell["coverage_verified"] = True
    elif what == "status":
        s["status"] = 1
    elif what == "last":
        p["reason"] = "no_candidates"
    elif what == "order":
        p["orders"][1] -= 4
    elif what == "bounds":
        p["bounds"][2] += 1.e-8
    elif what == "peak":
        s["score_max"] = .1
    elif what == "measurement":
        s["arc_difference"] = 1.e-4
        s["status"] = 16
        e["failures"].append("panel_resolution")
    elif what == "moment":
        del e["moments"]
    elif what == "surplus":
        p["bounds"].insert(2, p["bounds"][2])
    elif what == "total":
        s["score_sum"] = .01
    elif what == "disabled":
        del op["cell_moments"]
    else:
        s["top"] = []
    with pytest.raises(ValueError, match="cell"):
        verify_cell_history(op, row, free=True, compact=False)
        verify_cell_consistency(t, row)


def test_no_candidates_uses_the_two_edges_and_background():
    p = _entry()
    p["summary"].update(count=0, retained=0, score_sum=0., score_max=0., top=[])
    p.update(chosen=[], reason="no_candidates", omitted=0, unresolved=0,
             bounds=[-.5, -.49609375, .49609375, .5], orders=[3, 23, 3], distinct=61)
    rules = verify_panels(p, dict(nz=2, ne=3, nk=1), 5)
    assert len(rules.high) == 29 and len(rules.low) == 13 and rules.max_real == 73
    p["reason"] = "planned"
    with pytest.raises(ValueError, match="panel reason"):
        verify_panels(p, dict(nz=2, ne=3, nk=1), 5)


def test_missing_request_cannot_masquerade_as_a_legacy_result(tmp_path):
    card = tmp_path/"point.toml"
    raw = b'schema="qcl-modular-input/v1"\nshift=1\nbase="B"\nmodel="M8"\ncell_rule="resonance"\n'
    card.write_bytes(raw)
    t = dict(shift=1, model=_model("M8"), input_sha256=hashlib.sha256(raw).hexdigest())
    with pytest.raises(ValueError, match="cell resonance request"):
        _inputs(card, t)
    t.update(operator=dict(cell_rule="resonance"))
    with pytest.raises(ValueError, match="unexpected cell data"):
        verify_cells(tmp_path, t, {}, 1, None)


def test_omitted_and_unresolved_are_counted_separately():
    t, row, _, _ = _synthetic()
    cell = row["cell"]
    p = cell["panels"]
    s = p["summary"]
    # Вторая линия вне выбранной панели не разрешается правилами этого бюджета.
    s["top"].append(dict(s["top"][0], e=1, phase=-.1, score=.05))
    s.update(count=2, retained=2, score_sum=.14)
    p.update(omitted=1, unresolved=1, reason="budget")
    cell["history"][0]["failures"].append("panel_resolution")
    assert verify_cell_history(t["operator"], row, free=True, compact=False)[0] == "quadrature"
    # Отклонённая как самостоятельный центр линия может при этом оказаться
    # внутри уточнённой панели. Тогда p.reason всё ещё planned.
    s["top"][1].update(phase=.10001)
    p.update(unresolved=0, reason="planned")
    cell["history"][0]["failures"].pop()
    assert verify_cell_history(t["operator"], row, free=True, compact=False)[0] == "quadrature"
    p.update(omitted=0)
    with pytest.raises(ValueError, match="omitted"):
        verify_cell_history(t["operator"], row, free=True, compact=False)


def test_tiny_panel_requires_its_own_measure():
    p = dict(bounds=[-.5, -.5+2.**-38, .5], orders=[3, 27])
    rules = panel_rules(p["bounds"], p["orders"], 5)
    x, w = [a for a, _ in rules.high], [b for _, b in rules.high]
    check_panel_measure(p, rules.high, x, w)
    # Знак и сумма весов сохранены, абсолютное изменение гораздо меньше eps.
    delta = w[0]*1.e-5
    assert delta < math.ulp(1.)
    w[0] -= delta
    w[1] += delta
    with pytest.raises(ValueError, match="panel measure"):
        check_panel_measure(p, rules.high, x, w)


@pytest.mark.parametrize("kind", ["score", "height", "cell", "missing", "ambiguity", "floor", "invalid"])
def test_edge_pairs_and_cell_ranks(kind):
    data = _case(ne=3, nk=1, level=5)
    a = data[0]["axes"]
    spread = .00025
    pair = [_point(sign*(1-2*spread), .0003, spread, kind="edge") for sign in (-1, 1)]
    moments = dict(m1=dict(contour=0.), m2=dict(contour=0.),
                   edge=dict(high_height=a["step"]*spread, peak=dict(e=1, k=1, value=.0006)))
    params = dict(moments=moments, guard=dict(guard_error=0.))
    verify_panels(_record(data, pair, edge=1), a, 5, **params)
    if kind == "score":
        pair[1]["score"] = .00025
    elif kind == "height":
        moments["edge"]["high_height"] *= 2.
    elif kind == "cell":
        pair[1]["e"] = 2
    elif kind == "missing":
        moments["edge"]["peak"]["e"] = 3
    elif kind == "ambiguity":
        pair.append(_point(.2, .0002, .001, kind="split"))
    elif kind == "floor":
        pair.append(_point(.2, .0002, 1.e-10))
    else:
        pair.append(_point(.2, .0002, .001))
    p = _record(data, pair, edge=1, invalid=3 if kind == "invalid" else 0)
    with pytest.raises(ValueError, match="panel"):
        verify_panels(p, a, 5, **params)


def test_parent_replays_selection_on_its_own_two_arcs(tmp_path):
    # Узкая линия на t=0.2 существует только на дугах. Все вещественные
    # наблюдения нулевые. Такая точка диагностическая и неприемлема.
    data = _case(ne=3, nk=1, level=5)
    _atom(data, .2)
    t, low, high, moments = data
    scale = math.sqrt(2.)
    c = _point(.2, .44/scale, math.sqrt(256*math.ulp(1.)*scale))
    p = _record(data, [c])
    rules = panel_rules(p["bounds"], p["orders"], 5)
    t["axes"].update(en=[-.25, 0., .25], spin=2., wk=[.5], faces_nm=[0., 1., 2.], links=[-1.],
                     energy_scale_eV=1., current_scale=1., target_dimless=1.)
    t.update(iteration=dict(check_pairs=False), kernel_witness=dict(acoustic=dict(shifts=[0])), voltage=0.)
    arrays = {key: np.zeros_like(high) for key in ("L", "P", "G", "used_n", "used_p", "fresh_n", "fresh_p")}
    arrays.update(current=np.zeros(3), profile=np.zeros(2), face_current=np.zeros((3, 3, 1)),
                  fresh_U=np.zeros(2), used_U=np.zeros(2))
    area = tmp_path/"cell"
    direct = area/"centres"
    direct.mkdir(parents=True)
    files = {k: _raw(direct/(k+".bin"), x) for k, x in arrays.items()}
    balance = dict.fromkeys(_node(0., 1., 0.)["balance"], 0.)
    metrics = dict.fromkeys(_REQUIRED, 0.)
    metrics.update(balance, dyson=0., current_mean=0.)
    channels = dict(acoustic=dict(power=0.))
    record = dict(step=1, mode_files=files, metrics=metrics, channels=channels, window={},
                  low=_raw(area/"low.bin", low), high=_raw(area/"high.bin", high),
                  moments={k: _raw(area/(k+".bin"), x) for k, x in moments.items()})
    summary = _summary((t, arrays, low, high, moments), scale)
    t.update(metrics=metrics, channels=channels, mode_files=files, cell_files=[record])
    template = dict(profile=[0., 0.], current=[0., 0., 0.], balance=balance, powers=dict(acoustic=0.),
                    dyson=0., pair_error=0.)
    rows = [dict(template, phase=x, weight=w) for x, w in rules.high]
    mass = dict(mass_error=1/scale, green_error=1/scale, peak=dict(e=1, k=1, value=1/scale))
    distance = dict.fromkeys(("L", "P", "wn", "wp", "width", "profile", "current", "power", "channel"), 0.)
    bad = ["empty_width", "weak_width", "kinetic_mass", "green_mass", "moment_1", "moment_2"]
    entry = dict(level=5, count=rules.max_real, change=distance, shifted=distance, mass=mass,
                 moments=summary, failures=bad)
    guard = dict(dyson=0., scale=scale, points=48, empty_rings=1, weak=1, minimum_psd=0.,
                 guard_error=0., hermitian_error=0.)
    cell = dict(panels=p, level=5, compact=False, guard=guard, centre_mass=mass, count=rules.max_real,
                coverage_verified=False, history=[entry], reason="level_limit", gates=["quadrature"],
                direct=distance, rows=rows, nodes=[x for x, _ in rules.high], weights=[w for _, w in rules.high],
                energy=dict(balance=balance, powers=template["powers"], pair_error=0., channel_gap=0.), roundoff=0.)
    row = dict(cell=cell, metrics=metrics, current=template["current"], profile=template["profile"])
    t.update(checks=[row])
    op = dict(t["operator"], axes=t["axes"])
    assert verify_cell_history(op, row, free=True, compact=False) == ["quadrature"]
    assert not verify_cell_consistency(t, row)["centre_in_rule"]
    assert verify_cells(tmp_path, t, arrays, 1, _arrays, parent=True) is None

    # Неверный номер энергии согласован и в chosen, и в top. Опора,
    # журнал и все десять подписей при этом остаются согласованными.
    p["chosen"][0]["e"] = p["summary"]["top"][0]["e"] = 2
    assert verify_cell_history(op, row, free=True, compact=False) == ["quadrature"]
    with pytest.raises(ValueError, match="candidate top"):
        verify_cells(tmp_path, t, arrays, 1, _arrays, parent=True)


@pytest.mark.parametrize("kind", ["capacity", "bytes", "disk", "memory", "max_real", "check", "moment", "level"])
def test_candidate_and_journal_plan(kind):
    t = _plan()
    t["iteration"].update(steps=3)
    t["operator"].update(quadrature="adaptive", cell_rule="resonance", cell_level=5, cell_moments=True)
    cell = t["plan"]["cell"]
    moments = 28*1440+32*10+128*2*6+16*9
    candidate = 2**20+16*(64*9+512*3)+110*1024
    extra = 1132384+128*(32**2-4**2)+moments+candidate
    cell.update(level=5, rule="resonance", max_nodes=31, max_real=81, cell_moments=True, moment_bytes=moments,
                candidate_capacity=110, candidate_bytes=candidate, extra_bytes=extra)
    logs = 5*(6*2**14+5*(4096+512)+32768)+2*31*(2**14+768)
    t["plan"]["required_bytes"] = 32000+extra+3*logs
    t["environment"].update(required_memory_bytes=t["plan"]["required_bytes"],
                            required_disk_bytes=2*(24*1440+16*10+2**14)+2*logs)
    verify_cell_plan(t)
    if kind == "capacity":
        cell["candidate_capacity"] += 1
    elif kind == "bytes":
        cell["candidate_bytes"] -= 1
    elif kind == "memory":
        t["plan"]["required_bytes"] -= 1
    elif kind == "disk":
        t["environment"]["required_disk_bytes"] -= 1
    elif kind == "max_real":
        cell["max_real"] -= 1
    elif kind == "check":
        cell["check"] = "gauss"
    elif kind == "moment":
        del t["operator"]["cell_moments"]
    else:
        t["operator"]["cell_level"] = 4
    with pytest.raises(ValueError, match="cell"):
        verify_cell_plan(t)
