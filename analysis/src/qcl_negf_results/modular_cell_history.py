"""История выбора общей фазовой меры и независимые суммы по её узлам."""
from __future__ import annotations

import math

from .equilibrium import _EPS, _require
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_replay import _AMPS, _CURRENT, _NUMBER, _POWER, _gap
from .modular_cell_panels import (
    DEFAULT_CANDIDATE_LIMIT, candidate_option, check_panel_measure, open_fejer, verify_panels,
)
from .modular_cell_support import verify_support_history
from .modular_models import _S_CHANNELS

_WITNESS = {"level", "count", "compact", "reason", "coverage_verified", "guard", "centre_mass", "history", "direct"}
_FREE = {"nodes", "weights", "energy", "rows", "roundoff", "gates"}
_PAIR = ("L", "P", "wn", "wp", "width")
_BALANCE_GATES = ("field_plus_used", "field_plus_fresh", "energy_continuity", "seam_power")
_BALANCE = {*_AMPS, *_BALANCE_GATES, "field", "used", "fresh"}
# Наборы S покрывают также E0 и M. При двух каналах возможны
# как LA с LO, так и LA с примесью (S2).
_CHANNEL_SETS = frozenset(frozenset(("acoustic", *extra)) for extra in _S_CHANNELS.values())


def _number(x):
    return type(x) is float and math.isfinite(x)


def _fields(record, keys, label):
    _require(isinstance(record, dict) and record.keys() == keys, "modular cell "+label)


def _integer(x, minimum=0):
    return type(x) is int and x >= minimum


def _nonnegative(*values):
    return all(_number(x) and x >= 0. for x in values)


def _guard(guard, order):
    _fields(guard, {"guard_error", "minimum_psd", "hermitian_error", "weak", "empty_rings",
                    "dyson", "points", "scale"}, "guard fields")
    _require(identical(guard["points"], 6*order) and _integer(guard["weak"]) and _integer(guard["empty_rings"])
             and _number(guard["minimum_psd"]) and _number(guard["scale"]) and guard["scale"] > 0
             and _nonnegative(guard["guard_error"], guard["dyson"], guard["hermitian_error"]), "modular cell guard")
    checks = (("contour", guard["guard_error"] > 1.e-5), ("contour_dyson", guard["dyson"] > 1.e-8),
              ("contour_psd", guard["minimum_psd"] < -1.e-10),
              ("contour_hermitian", guard["hermitian_error"] > 1.e-10),
              ("empty_width", guard["empty_rings"] > 0), ("weak_width", guard["weak"] > 0))
    return [name for name, failed in checks if failed]


def _mass(mass, compact, guard_error):
    fields = {"mass_error", "peak"}
    _fields(mass, fields if compact else fields | {"green_error"}, "mass fields")
    p = mass["peak"]
    _fields(p, {"e", "k", "value"}, "peak fields")
    _require(_integer(p["e"], 1) and _integer(p["k"], 1)
             and _nonnegative(p["value"], mass["mass_error"], mass.get("green_error", 0.))
             and p["value"] <= mass["mass_error"], "modular cell mass")
    failed = ["kinetic_mass"] if mass["mass_error"]+guard_error > 1.e-3 else []
    if not compact and mass["green_error"]+guard_error > 1.e-3:
        failed.append("green_mass")
    return failed


def _agree(values, compact):
    fields = {"profile", *_PAIR}
    _fields(values, fields if compact else fields | {"current", "power", "channel"}, "comparison fields")
    _require(_nonnegative(*values.values()), "modular cell comparison")
    return (values["profile"] <= 1.e-10 and max(values[key] for key in _PAIR) <= 1.e-8
            and values.get("current", 0.) <= .05 and max(values.get("power", 0.), values.get("channel", 0.)) <= 5.e-5)


def _moment_gates(m, axes):
    from .modular_cell_moments import validate_moment_summary

    ne, nk = axes["ne"], axes["nk"]
    validate_moment_summary(m, ne, nk)
    gates = []
    for j, name in enumerate(("m1", "m2", "edge"), 1):
        row = m[name]
        peak, rings = row["peak"], row["rings"]
        _require(peak["value"] <= rings[peak["k"]-1] and max(rings) <= ne*peak["value"]*(1+4*ne*_EPS),
                 "modular cell moment peak bound")
        if name == "edge":
            _require(row["risk"] == max(rings) and row["low_height"] > row["high_height"] > 0.,
                     "modular cell moment edge consistency")
            if row["risk"] > 1.e-3:
                gates.append("edge_risk")
        else:
            _require(row["kinetic"] == max(rings) and row["contour"] == max(row["guard_rings"]),
                     "modular cell moment ring consistency")
            if row["contour"] > 1.e-5:
                gates.append("contour_m"+str(j))
            if row["contour"]+row["kinetic"] > 1.e-3:
                gates.append("moment_"+str(j))
    for label in ("nested", "shifted"):
        if max(m[label].values()) > 1.e-3:
            gates.append("kinetic_"+label)
    return gates


def _history(cell, compact, limit, order, *, axes=None, cell_candidate_limit=DEFAULT_CANDIDATE_LIMIT):
    level, guard, history = cell["level"], cell["guard"], cell["history"]
    panels = cell.get("panels")
    start = limit if "panels" in cell else 2
    _require(_integer(level, 2) and level <= limit and cell["compact"] is compact
             and cell["coverage_verified"] is False and type(history) is list and 0 < len(history) == level-start+1
             and ("panels" not in cell or type(panels) is dict),
             "modular cell history or coverage")
    permanent = _guard(guard, order)
    _mass(cell["centre_mass"], compact, guard["guard_error"])
    count = 1
    rules = None
    for j, entry in enumerate(history, start):
        expected = {"level", "count", "change", "shifted", "mass", "failures"}
        if axes is not None:
            expected.add("moments")
        _fields(entry, expected, "level fields")
        failed = permanent+_mass(entry["mass"], compact, guard["guard_error"])
        if axes is not None:
            failed.extend(_moment_gates(entry["moments"], axes))
        for key, name in (("change", "nested"), ("shifted", "shifted")):
            if not _agree(entry[key], compact):
                failed.append(name)
        if panels is None:
            count += (1 << (j+1))-2
        else:
            rules = verify_panels(panels, axes, level, moments=entry["moments"], guard=guard,
                                  cell_candidate_limit=cell_candidate_limit)
            count = rules.max_real
            if panels["summary"]["status"] or panels["reason"] != "planned":
                failed.append("panel_resolution")
            if "refinement" in cell:
                from .modular_cell_refinement import pilot_history

                rules = pilot_history(cell, axes, cell_candidate_limit=cell_candidate_limit)
            if "support" in cell:
                failed.extend(verify_support_history(cell, axes, rules))
            if "refinement" in cell and cell["refinement"]["decision"]["action"] in ("invalid", "blocked"):
                failed.append("pilot_resolution")
        _require(identical(entry["level"], j) and identical(entry["count"], count), "modular cell level count")
        _require(identical(entry["failures"], failed), "modular cell level failures")
        _require((j == level) == (not failed or j == limit), "modular cell stopping level")
    _agree(cell["direct"], compact)
    _require(level != 2 or identical(cell["direct"], history[0]["change"]), "modular cell direct comparison")
    reason = "level_limit" if failed else "consistent"
    _require(cell["reason"] == reason and identical(cell["count"], count), "modular cell reason or count")
    return rules


def _fejer(level):
    """Правило Фейера II на всём интервале фаз."""
    return open_fejer(1 << level)


def _cell_rule(level, rule):
    base = _fejer(level)
    if rule == "fejer2":
        return base
    _require(rule == "edge_cubic", "modular cell variable transformation")
    # Интеграл полинома 15(1-u²)²/16 на [-1,u] c вычитанием 1/2.
    # Форму по степеням u используем независимо от вычисления с края в Solver.
    u = [2*x for x, _ in base]
    nodes = [x*(15.+x*x*(3.*x*x-10.))/16. for x in u]
    weights = [w*(1.-x*x)**2 for (_, w), x in zip(base, u, strict=True)]
    scale = math.fsum(weights)
    return tuple((x, w/scale) for x, w in zip(nodes, weights, strict=True))


def _vectors(row, nz):
    for key, size in (("profile", nz), ("current", nz+1)):
        v = row[key]
        _require(type(v) is list and len(v) == size and all(map(_number, v)), "modular cell "+key)


def _moments(row, channels):
    balance, powers = row["balance"], row["powers"]
    _fields(balance, _BALANCE, "balance fields")
    _fields(powers, channels, "channel fields")
    _require(all(map(_number, balance.values())) and all(map(_number, powers.values()))
             and _nonnegative(row["pair_error"], balance["spread"], balance["seam_L1"], balance["continuity_L1"]),
             "modular cell balance")


def _nodes(row, cell, operator, rules):
    phases = cell["rows"]
    rule = _cell_rule(cell["level"], operator.get("cell_rule", "fejer2")) if rules is None else rules.high
    x, w = cell["nodes"], cell["weights"]
    _require(all(type(v) is list and len(v) == len(rule) for v in (phases, x, w))
             and all(type(v) is float and -.5 < v < .5 for v in x)
             and all(type(v) is float and v > 0 for v in w) and abs(math.fsum(w)-1.) < 2.e-13
             and (rules is not None or x[len(x)//2] == 0.) and _nonnegative(cell["roundoff"]), "modular cell rule")
    if rules is not None:
        panels = cell["refinement"]["decision"] if "refinement" in cell else cell["panels"]
        check_panel_measure(panels, rule, x, w)
    energy = cell["energy"]
    _fields(energy, {"balance", "powers", "pair_error", "channel_gap"}, "energy fields")
    channels = frozenset(energy["powers"])
    _require(channels in _CHANNEL_SETS, "modular cell channels")
    if "channels" in operator:
        expected = operator["channels"]
        _require(len(expected) == len(channels) and channels == set(expected), "modular cell channel list")
    _moments(energy, channels)
    nz = len(row["profile"])
    _require(nz > 0 and ("axes" not in operator or nz == operator["axes"]["nz"]), "modular cell profile size")
    _vectors(row, nz)
    legacy = any("collisions" in v for v in phases)
    for i, (phase, weight) in enumerate(rule):
        v = phases[i]
        fields = {"phase", "weight", "profile", "current", "balance", "powers", "pair_error", "dyson"}
        # Ранее диагональное ускорение сохраняло суммы каналов вне центра.
        if legacy and x[i] != 0.:
            fields.add("collisions")
        _fields(v, fields, "node fields")
        _require(abs(x[i]-phase) <= 8*_EPS and abs(w[i]-weight) <= 8*_EPS
                 and identical(v["phase"], x[i]) and identical(v["weight"], w[i])
                 and _nonnegative(v["dyson"]), "modular cell Fejer node or weight")
        _vectors(v, nz)
        _moments(v, channels)
        b, current = v["balance"], v["current"]
        if "collisions" in v:
            rates = v["collisions"]
            _fields(rates, channels, "collision channels")
            _require(all(map(_number, rates.values())), "modular cell collision rates")
            _gap(b["collision_fresh"], math.fsum(rates.values()), "cell collision sum", _CURRENT)
        _gap(b["spread"], max(current)-min(current), "cell phase spread", _CURRENT)
        for key in ("used", "fresh"):
            _gap(b["field_plus_"+key], b["field"]+b[key], "cell phase field plus "+key, _POWER)
    _require(identical(row["metrics"]["dyson"], max(v["dyson"] for v in phases)), "modular cell Dyson")
    for key, tol in (("profile", _NUMBER), ("current", _CURRENT)):
        expected = [math.fsum(v["weight"]*v[key][j] for v in phases) for j in range(len(row[key]))]
        _gap(row[key], expected, "cell averaged "+key, tol)
    for group in ("balance", "powers"):
        for key, total in energy[group].items():
            terms = [v["weight"]*v[group][key] for v in phases]
            _require(abs(total-math.fsum(terms)) <= 8*len(terms)*_EPS*math.fsum(map(abs, terms)),
                     "modular cell averaged "+key)
    gap = abs(math.fsum(energy["powers"].values())-energy["balance"]["fresh"])
    scale = math.fsum(map(abs, energy["powers"].values()))+abs(energy["balance"]["fresh"])
    _require(_nonnegative(energy["channel_gap"]) and abs(energy["channel_gap"]-gap) <= 64*_EPS*scale
             and identical(energy["pair_error"], max(v["pair_error"] for v in phases)), "modular cell channel errors")


def _bounds(axes, cell):
    guard, ne, nk = cell["guard"], axes["ne"], axes["nk"]
    _require(guard["weak"] <= ne*nk and guard["empty_rings"] <= nk, "modular cell guard counts")
    for mass in (cell["centre_mass"], *(entry["mass"] for entry in cell["history"])):
        p = mass["peak"]
        _require(p["e"] <= ne and p["k"] <= nk, "modular cell peak indices")


def verify_cell_history(operator, row, *, free, compact):
    """Сверить выбор уровня и ограничения по фазам. Возвращает дополнение к отказам свободного шага."""
    try:
        level, order = operator["cell_level"], operator["guard_order"]
        resonance = operator.get("cell_rule") == "resonance"
        _require(operator["quadrature"] == "adaptive" and _integer(level, 2) and level <= 8
                 and (operator.get("cell_rule", "fejer2") in ("fejer2", "edge_cubic")
                      or (resonance and level >= 5 and operator.get("cell_moments") is True))
                 and _integer(order, 2) and order <= 64 and type(free) is bool and type(compact) is bool
                 and not (free and compact), "modular cell operator")
        cell = row["cell"]
        expected = _WITNESS | _FREE if free else _WITNESS
        if "cell_support" in operator:
            _require(resonance and operator["cell_support"] in ("audit", "refine"), "modular cell support option")
            expected = expected | {"support"}
            if operator["cell_support"] == "refine":
                expected = expected | {"refinement"}
        _fields(cell, expected | {"panels"} if resonance else expected, "witness fields")
        axes = None
        if "cell_moments" in operator:
            _require(operator["cell_moments"] is True and type(operator.get("axes")) is dict,
                     "modular cell moment selection")
            axes = operator["axes"]
        rules = _history(cell, compact, level, order, axes=axes, cell_candidate_limit=candidate_option(operator))
        if "axes" in operator:
            _bounds(operator["axes"], cell)
        if not free:
            return []
        _nodes(row, cell, operator, rules)
        energy, b = cell["energy"], cell["energy"]["balance"]
        failures = ["quadrature"] if cell["reason"] != "consistent" else []
        failures.extend("phase_"+key for key in _BALANCE_GATES if abs(b[key]) > 5.e-5)
        if max(energy["channel_gap"], energy["pair_error"]) > 5.e-5:
            failures.append("phase_channel")
        if max(b["seam_L1"], b["continuity_L1"]) > .05:
            failures.append("phase_continuity")
        _require(identical(cell["gates"], failures), "modular cell gates")
        return failures
    except (KeyError, TypeError, ArithmeticError, IndexError) as exc:
        raise ValueError(f"invalid modular cell history {exc}") from exc
