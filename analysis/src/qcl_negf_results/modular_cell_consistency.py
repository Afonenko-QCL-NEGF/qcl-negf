"""Связь фазового журнала с подстановкой на средних и с прямым центром."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _current_profile, _require
from .equilibrium_bdd_replay import _CURRENT, _NUMBER, _POWER, _gap
from .modular_cell_history import _cell_rule
from .modular_cell_panels import panel_rules

_WATTS = ("used", "fresh", "field_plus_used", "field_plus_fresh", "energy_continuity", "seam_power")


def _moment(current, power, norm, low, high, name):
    """Моменты одной знакопеременной невязки на конечном окне."""
    _require(abs(current) <= norm+_CURRENT, "modular cell signed "+name)
    # |Σ(E−mid) δ| ≤ (high−low)/2 Σ|δ|. Единицы второго условия — Вт/см².
    mid = .5*(high+low)
    _require(abs(power-mid*current) <= .5*(high-low)*norm+_POWER+abs(mid)*_CURRENT,
             "modular cell energy support "+name)


def _balances(t, row):
    a = t["axes"]
    ev = a["energy_scale_eV"]
    voltage, step = t["voltage"]*ev, a["step"]*ev
    en = a["en"]
    cell, m = row["cell"], row["metrics"]
    phases, b = cell["rows"], cell["energy"]["balance"]
    elastic = {k for k, v in t["kernel_witness"].items() if not any(v["shifts"])}
    pairs = t["iteration"]["check_pairs"]
    max_gap = 0.
    for v in phases:
        j, p = v["current"], v["balance"]
        _gap(p["field"], voltage*j[0], "cell phase field", _POWER)
        _gap(p["seam_power"], p["field_plus_used"]+p["energy_continuity"], "cell phase flux", _POWER)
        delta = v["phase"]*step-.5*voltage
        low, high = en[0]*ev+delta, en[-1]*ev+delta
        # Справа шов сравнивают с левым при E+V. Сдвинутый левый
        # конец за исходным окном тоже входит в норму с нулевым соседом.
        diff = j[-1]-j[0]
        _moment(diff, p["seam_power"], p["seam_L1"], low-max(voltage, 0.), high-min(voltage, 0.), "seam")
        _moment(diff-p["collision_used"], p["energy_continuity"], p["continuity_L1"], low, high, "continuity")

        # При нулевых сдвигах энергия пар тождественно равна нулю.
        powers, error = v["powers"], v["pair_error"]
        if pairs:
            floor = max((abs(powers[k]) for k in elastic), default=0.)
            _require(floor <= error and (elastic != powers.keys() or error == floor),
                     "modular cell elastic pair error")
        else:
            _require(error == 0., "modular cell disabled pairs")
        max_gap = max(max_gap, abs(math.fsum(powers.values())-p["fresh"]))

    def shift(f):
        return step*math.fsum(v["weight"]*v["phase"]*f(v) for v in phases)

    # Исходные n,p фиксированы внутри ячейки. Свёртка с ними линейна
    # по L,P. Энергетический момент меняется ещё на ΔE Σ wφ φ Cφ.
    used = shift(lambda v: v["balance"]["collision_used"])
    seam = shift(lambda v: v["current"][-1]-v["current"][0])
    _gap(b["collision_used"], m["collision_used"], "cell linear collision", _CURRENT)
    for key, correction in (("field", 0.), ("used", used), ("field_plus_used", used),
                            ("seam_power", seam), ("energy_continuity", seam-used)):
        _gap(b[key], m[key]+correction, "cell first moment "+key, _POWER)
    _gap(m["field_plus_fresh"], m["field"]+m["fresh"], "cell mean field plus fresh", _POWER)
    for key in ("spread", "seam_L1", "continuity_L1"):
        _require(0. <= m[key] <= b[key]+_CURRENT, "modular cell convex "+key)

    # После пересборки n,p на каждой фазе остаётся ещё член от
    # произведения флуктуаций. По одним средним он не восстанавливается.
    fresh = shift(lambda v: v["balance"]["collision_fresh"])
    difference = b["fresh"]-m["fresh"]
    report = dict(used_shift_W_cm2=used, seam_shift_W_cm2=seam, fresh_shift_W_cm2=fresh,
                  fresh_of_means_W_cm2=m["fresh"], mean_fresh_W_cm2=b["fresh"],
                  fresh_difference_W_cm2=difference, fresh_covariance_W_cm2=difference-fresh,
                  max_phase_channel_gap_W_cm2=max_gap)
    _require(all(map(math.isfinite, report.values())), "modular cell power difference")
    return report


def _means(cell, level, rule):
    """Ранее взятые узлы вложены в последний набор, веса у каждого уровня свои."""
    stride = 1 << (cell["level"]-level)
    rows = cell["rows"][stride-1::stride]
    weights = (1.,) if level == 1 else tuple(w for _, w in _cell_rule(level, rule))
    return _weighted(cell, rows, weights)


def _weighted(cell, rows, weights):
    nodes = tuple(zip(weights, rows, strict=True))

    def vector(group, indices):
        return [math.fsum(w*v[group][i] for w, v in nodes) for i in indices]

    return dict(profile=vector("profile", range(len(rows[0]["profile"]))),
                current=vector("current", range(len(rows[0]["current"]))),
                power=vector("balance", _WATTS), channel=vector("powers", cell["energy"]["powers"]))


def _panel_means(cell, report):
    p = cell["refinement"]["decision"] if "refinement" in cell else cell["panels"]
    rules = panel_rules(p["bounds"], p["orders"], cell["level"])
    rows = cell["rows"]
    low = _weighted(cell, [rows[i] for i in rules.low_index], (w for _, w in rules.low))
    high = _weighted(cell, rows, cell["weights"])
    _compare(low, high, cell["history"][0]["change"], "cell panel nested")
    centre = [row for row in rows if row["phase"] == 0.]
    if centre:
        _compare(_weighted(cell, centre, (1.,)), high, cell["direct"], "cell panel direct")
    # У сдвинутого правила геометрия известна, значения узлов не записаны.
    report.update(centre_in_rule=bool(centre), nested_nodes=len(rules.low),
                  shifted_nodes=len(rules.shifted), shifted_values_verified=False)
    return high


def _compare(lo, hi, distance, label):
    for name in ("power", "channel", "profile", "current"):
        differences = (abs(x-y) for x, y in zip(lo[name], hi[name], strict=True))
        value = math.fsum(differences) if name == "profile" else max(differences)
        if name in ("power", "channel"):
            _gap(distance[name], value, label+" "+name, _POWER)
        else:
            # В Solver модуль берут до суммирования по энергиям и кольцам.
            limit = _NUMBER if name == "profile" else _CURRENT
            _require(value <= distance[name]+limit, label+" lower bound "+name)


def verify_cell_consistency(t, row):
    """После verify_cell_history для каждой свободной строки, даже без сохранённых матриц."""
    try:
        cell = row["cell"]
        _require(t["operator"]["quadrature"] == "adaptive" and cell["compact"] is False,
                 "modular cell free consistency")
        report = _balances(t, row)
        rule = t["operator"].get("cell_rule", "fejer2")
        if rule == "resonance":
            mean = _panel_means(cell, report)
        else:
            centre = previous = _means(cell, 1, rule)
            for entry in cell["history"]:
                mean = _means(cell, entry["level"], rule)
                _compare(previous, mean, entry["change"], "cell nested "+str(entry["level"]))
                previous = mean
        _gap(row["profile"], mean["profile"], "cell profile L1", _NUMBER, summed=True)
        _gap(row["metrics"]["I"], math.fsum(mean["profile"]), "cell charge", _NUMBER)
        if rule != "resonance" and cell["level"] > 2:
            _compare(centre, mean, cell["direct"], "cell direct")
            for name, tol in (("profile", _NUMBER), ("current", _CURRENT)):
                # Замкнутый путь по уровням и назад к центру. Каждая
                # длина в одной и той же норме ограничена суммой остальных.
                sides = [entry["change"][name] for entry in cell["history"]]+[cell["direct"][name]]
                _require(2*max(sides) <= math.fsum(sides)+tol, "modular cell triangle "+name)
        return report
    except (KeyError, TypeError, ArithmeticError, IndexError) as exc:
        raise ValueError(f"invalid modular cell consistency {exc}") from exc


def verify_cell_centre(t, row, direct, record):
    """Сверить отдельную фазу 0 с прямыми файлами, в том числе у предка."""
    try:
        cell = row["cell"]
        nodes = cell["rows"]
        v = next((node for node in nodes if node["phase"] == 0.), None)
        m, channels = record["metrics"], record["channels"]
        if v is not None:
            _require(v["dyson"] == m["dyson"], "modular cell centre Dyson")
            for key in ("profile", "current"):
                _require(np.array_equal(v[key], direct[key]), "modular cell centre "+key)
            for key, value in v["balance"].items():
                _require(value == m[key], "modular cell centre balance "+key)
            _require(v["powers"].keys() == channels.keys(), "modular cell centre channels")
        else:
            # Нет общей фазы 0. Сравнение строится только по прямому
            # расчёту в собственном каталоге centres, не по ближайшему узлу.
            _require(t["operator"].get("cell_rule") == "resonance" and "panels" in cell
                     and channels.keys() == cell["energy"]["powers"].keys(), "modular cell centre missing")
            centre = dict(profile=direct["profile"], current=direct["current"], power=[m[k] for k in _WATTS],
                          channel=[channels[k]["power"] for k in cell["energy"]["powers"]])
            _compare(centre, _weighted(cell, nodes, cell["weights"]), cell["direct"], "cell separate centre")
        # У предка читают прямые файлы без повторной свёртки их матриц.
        cuts = _current_profile({"current_A_cm2": list(direct["current"])}, t["axes"]["faces_nm"])
        _gap(m["current_mean"], cuts["mean_current_A_cm2"], "cell centre mean current", _CURRENT)
        _gap(m["I"], math.fsum(direct["profile"]), "cell centre charge", _NUMBER)
        pairs = t["iteration"]["check_pairs"]
        maximum = 0.
        for key, data in channels.items():
            _require((v is None or v["powers"][key] == data["power"]) and ("pairs" in data) == pairs,
                     "modular cell centre power "+key)
            if pairs:
                error = data["pairs"]["power_error"]
                _require(error == data["power"]-data["pairs"]["power"], "modular cell centre pair "+key)
                maximum = max(maximum, abs(error))
        _require(v is None or v["pair_error"] == maximum, "modular cell centre pair maximum")
    except (KeyError, TypeError, ArithmeticError, IndexError) as exc:
        raise ValueError(f"invalid modular cell centre {exc}") from exc
