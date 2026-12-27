"""Носитель LA до усреднения по кольцам на двух мерах одной точки."""
from __future__ import annotations

import math

from .equilibrium import _E, _EPS, _HBAR, _require, _same, _unit
from .equilibrium_bdd_checkpoint import _digest, identical
from .modular import _axes, _model
from .modular_groups import _graph
from .modular_offgrid import offgrid_factor


def _header(meta):
    t, r = meta["plan"], meta["result"]
    _require(meta["schema"] == "m27/la-group/v1" and meta["process"] == "completed"
             and t["schema"] == "qcl-modular/v1" and t["process"] == "checked"
             and meta["physical_validation"] == t["physical_validation"] == "pending"
             and t["diagnostic_only"] is True, "LA support format")
    p, a, cfg = t["passport"], t["axes"], t["configuration"]
    op, s = t["operator"], offgrid_factor(t)
    old = t["plan"]["offgrid"]
    _require(r["model"] == meta["recipe"]["id"] == t["request"]["model"] in ("M5", "M8")
             and identical(t["model"], _model(r["model"]))
             and cfg["bdd_coordinates"] is True and op["dispersion"] == "causal"
             and op["quadrature"] == "centres" and cfg["eta_meV"] == 0.
             and s in (3, 5) and all(identical(x, s) for x in (r["factor"], op["offgrid"], old["factor"]))
             and identical(t["request"]["shift"], old["shift"]) and type(old["shift"]) is int
             and 0 < abs(old["shift"]) < old["ne"]
             and all(identical(x, s*old["shift"]) for x in (t["shift"], r["shift"], t["plan"]["shift"]))
             and t["voltage"] == t["shift"]*a["step"], "LA support model or field")
    la = p["acoustic"]
    _require(la["model"] == "inelastic" and la["vertex"] == "cell" and la["algorithm"] == "direct"
             and type(la["nangle"]) is int and la["nangle"] > 0 and p["lattice_K"] > 0.
             and identical(old["ne"], len(p["energy_meV"])) and identical(a["ne"], old["ne"]*s)
             and identical(meta["terms"]["original"], meta["kernel_witness"]["acoustic"])
             and identical(meta["kernel_witness"]["LO"]["shifts"], [p["lo_steps"]*s]),
             "LA support operator or original kernel")
    # Штатная независимая проверка граней БДД, LO, T, подцентров, узлов
    # k и весов, восстановленных из параметров квадратуры карточки.
    _axes(t)
    _same([r["parent_step"], old["step"], r["step"]*s, a["step"]*s],
          [la["step"]]*4, "LA support steps")
    _same([r["energy_scale_eV"], r["cutoff_eV"]], [p["E0_eV"], la["cutoff_meV"]*1.e-3],
          "LA support scales")
    _require(all(r["units"][k] == "E₀" for k in ("upper", "min_energy", "step"))
             and r["units"]["energy"] == "эВ", "LA support units")
    return t, r, s


def _pairs(p):
    """Два порога в E₀. Угол первого узла средней прямоугольной формулы π/(2N)."""
    raw = p["resolved_physics"]["physical"]
    v = _unit(raw["sound_velocity"], "m/s")
    _require(v > 0, "LA sound velocity")
    k, wk = p["k_nm_inv"], p["radial_weights"]
    hv = _HBAR*v*1.e9/(_E*p["E0_eV"])
    angle = math.sin(math.pi/(4*p["acoustic"]["nangle"]))
    norm = math.fsum(wk)**2
    pairs = []
    for j, b in enumerate(k):
        for i, a in enumerate(k[:j+1]):
            weight = wk[i]*wk[j]*(1 if i == j else 2)/norm
            pairs.append(dict(i=i+1, j=j+1, id=len(pairs)+1, weight=weight, min_energy=hv*abs(b-a),
                              sampled=hv*math.hypot(b-a, 2*math.sqrt(a*b)*angle)))
    _same(math.fsum(x["weight"] for x in pairs), 1., "LA pair normalization")
    return pairs, hv


def _minimum_angles(p, pairs, hv, step, cap):
    """Минимум углов, при котором представлен каждый разрешённый блок.

    Достаточно проверить первую разрешённую оболочку каждой пары.
    Это условие существования узла, погрешность интеграла оно не оценивает.
    """
    k = p["k_nm_inv"]
    needed = 1
    for pair in pairs:
        start = pair["min_energy"]
        span = 2*hv*math.sqrt(k[pair["i"]-1]*k[pair["j"]-1])
        if start >= cap or span == 0.:
            continue
        upper = min(cap, (math.floor(start/step)+1)*step)
        limit = math.sqrt((upper-start)*(upper+start))/span
        # sin(π/(4N)) < limit. Касание в q_z=0 имеет нулевой вес.
        if limit < 1.:
            needed = max(needed, 1+math.floor(math.pi/(4*math.asin(limit))))
    return needed


def _mask(support, pairs, shifts, step, cap, *, observed_zeros=None):
    """Проверяем все нули, в том числе не открывшиеся в среднем ядре."""
    for a, b in zip(support["pairs"], pairs, strict=True):
        _require(all(identical(a[k], b[k]) for k in ("id", "i", "j")), "LA support pair index")
        _same([a["weight"], a["min_energy"]], [b["weight"], b["min_energy"]], "LA pair weight or threshold")
    zero_ids, active, opened_weights = [], [], []
    angular_only = kinematic = opened_count = unresolved = 0
    for m, (h, row) in enumerate(zip(shifts, support["rows"], strict=True)):
        upper = min(cap, (m+1)*step)
        lower = max(0., (m-1)*step)
        _require(upper > lower or (observed_zeros is not None and abs(upper-lower) <= 128*_EPS*upper),
                 "LA empty end shell")
        _same(row["upper"], upper, "LA upper shell edge")
        # При касании края вес нулевой, но положение машинного порога
        # неустойчиво. По одним сводкам вывода нет. При наличии бинарных
        # матриц проверяем фактические нули и маркируем неопределённые.
        near_kin = {p["id"] for p in pairs if abs(p["min_energy"]-upper) <= 128*_EPS*upper}
        near_angle = {p["id"] for p in pairs if abs(p["sampled"]-upper) <= 128*_EPS*upper}
        close = near_kin | near_angle
        if observed_zeros is None:
            _require(not close, "LA unresolved threshold at shell edge")
            blocked = [x["id"] for x in pairs if x["min_energy"] >= upper]
            zeros = [x["id"] for x in pairs if x["sampled"] >= upper]
        else:
            thin = upper-lower <= 128*_EPS*upper
            if thin:
                close.update(p["id"] for p in pairs)
            unresolved += len(close)
            zeros = observed_zeros[m]
            empty = set(zeros)
            for pair in pairs:
                # Касание одного порога не отменяет проверку второго.
                # У очень узкой шляпки неизвестна положительность веса,
                # но явный запрет остаётся в силе даже в этом случае.
                if pair["id"] not in near_angle and (not thin or pair["sampled"] > upper):
                    _require((pair["id"] in empty) == (pair["sampled"] >= upper),
                             "LA pair support or missing shell")
            blocked = [x["id"] for x in support["pairs"] if x["id"] in empty and x["min_energy"] >= row["upper"]]
        blocked_ids = set(blocked)
        if observed_zeros is not None:
            _require(all((x["id"] in blocked_ids) == (x["min_energy"] >= upper)
                         for x in pairs if x["id"] not in near_kin), "LA kinematic threshold")
        angular = [i for i in zeros if i not in blocked_ids]
        opened = zeros if len(zeros) < len(pairs) else []
        if len(zeros) < len(pairs):
            active.append(h)
        fields = dict(native_shift=m, shift=h, kinematic=blocked, other_zeros=angular,
                      opened_ids=opened, opened_count=len(opened))
        _require(all(identical(row[k], v) for k, v in fields.items()), "LA support shell or forbidden pairs")
        for key, ids in (("opened_weight", opened), ("zero_weight", zeros), ("kinematic_weight", blocked)):
            value = math.fsum(pairs[i-1]["weight"] for i in ids)
            _same(row[key], value, "LA support "+key, rtol=128*_EPS*len(pairs))
            if key == "opened_weight":
                opened_weights.append(value)
        angular_only += sum(i not in close for i in angular)
        kinematic += len(blocked)
        opened_count += len(opened)
        zero_ids.append(zeros)
    result = dict(zero_ids=zero_ids, active=active, opened_weight=opened_weights,
                  angular_only=angular_only, kinematic=kinematic, opened_count=opened_count)
    if observed_zeros is not None:
        result["unresolved"] = unresolved
    return result


def _factors(meta, name, shifts, active):
    """Нормировка и детальное равновесие независимо проверяют обе линии."""
    term, r, a = meta["terms"][name], meta["result"][name], meta["plan"]["axes"]
    separate = name.endswith("_rings")
    k = a["nk"]
    pairs = k*(k+1)//2 if separate else 1
    covariance = term["covariance"]
    _digest(covariance["sha256"])
    _require(term.keys() == {"group", "covariance", "shifts", "emission", "absorption"}
             and identical(term["group"], list(range(1, k+1)) if separate else [1]*k)
             and identical(term["shifts"], shifts) and identical(r["shifts"], shifts)
             and identical(r["active_shifts"], active) and covariance["element"] == "Float64"
             and 0. <= r["covariance_weight"] < math.inf and (r["covariance_weight"] > 0) == bool(active)
             and identical(covariance["shape"], [a["nz"], 1, len(shifts), pairs]),
             "LA support indices or kernel dimensions "+name)
    errors = []
    for h, em, ab in zip(shifts, term["emission"], term["absorption"], strict=True):
        _require(all(type(y) is float and 0. < y < math.inf for y in (em, ab)), "LA positive pair")
        if h == 0:
            _require(em == ab == .5, "LA zero shift normalization")
        x = h*a["step"]/a["kT"]
        ratio = math.exp(-x)
        _same(ab/em, ratio, "LA detailed balance "+name)
        _same(em-ab, x/2, "LA Bose normalization "+name, atol=128*_EPS*max(em, ab))
        errors.append(abs(ab/em-ratio))
    return max(errors)


def _measure(meta, name, pairs, hv, step, s, stride):
    t, r = meta["plan"], meta["result"]
    p, a = t["passport"], t["axes"]
    cap = p["acoustic"]["cutoff"]
    m = math.ceil(cap/step)
    plan_key = "coarse_shifts" if name == "original" else "fine_shifts"
    _require(0 < m*stride < a["ne"] and identical(meta["diagnostic_plan"][plan_key], m),
             "LA support cutoff or number of shells")
    shifts = [stride*j for j in range(m+1)]
    mask = _mask(r[name+"_support"], pairs, shifts, step, cap)
    minimum = _minimum_angles(p, pairs, hv, step, cap)
    _require((minimum <= p["acoustic"]["nangle"]) == (mask["angular_only"] == 0), "LA angle bound")
    errors = [_factors(meta, variant, shifts, mask["active"]) for variant in (name, name+"_rings")]
    _same(r[name]["covariance_weight"], r[name+"_rings"]["covariance_weight"],
          "LA average over pairs", rtol=128*_EPS*len(pairs))
    offsets = {p["lo_steps"]*s, *mask["active"]}
    if r["model"] == "M8":
        offsets.add(0)
    graph, _ = _graph(a["ne"], t["shift"], sorted(offsets), [True]*len(offsets))
    if name == "original":
        _require(identical(t["groups"], graph) and graph["groups"] == s
                 and all(identical(r[k], graph[k]) for k in ("period", "labels", "groups")),
                 "LA original labels")
    _require(all(identical(r[variant]["energy_groups"], graph["groups"])
                 for variant in (name, name+"_rings")), "LA energy groups")
    return dict(**mask, shifts=m, step_meV=step*1.e3*p["E0_eV"], energy_groups=graph["groups"],
                min_angles_for_support=minimum,
                cross_shifts=sum(h % s != 0 for h in mask["active"]), max_ratio_error=max(errors))


def _nested(old, fine, s):
    # На каждом узле r тонкой сетки грубая шляпка m имеет положительный
    # вес ровно при |r−sm|<s. Нуль грубой оболочки равен пересечению нулей.
    for m, zeros in enumerate(old["zero_ids"]):
        rows = fine["zero_ids"][max(0, s*m-s+1):s*m+s]
        _require(rows and zeros == sorted(set.intersection(*(set(ids) for ids in rows))),
                 "LA nested shell support")


def verify_la_support(meta) -> dict:
    """Сверить носитель и меры по одному словарю из metrics.toml.

    Пары в zero_ids пронумерованы с 1, список оболочек начинается с m=0.
    Для проверки самих ковариаций и потоков нужны ещё бинарные массивы.
    """
    try:
        t, r, s = _header(meta)
        p = t["passport"]
        pairs, hv = _pairs(p)
        old = _measure(meta, "original", pairs, hv, p["acoustic"]["step"], s, s)
        fine = _measure(meta, "fine", pairs, hv, t["axes"]["step"], s, 1)
        _factors(meta, "elastic", [0], [0] if fine["active"] else [])
        _same(r["elastic"]["covariance_weight"], r["fine"]["covariance_weight"],
              "LA elastic sum", rtol=128*_EPS*len(fine["zero_ids"]))
        _nested(old, fine, s)
        return dict(status="checked", model=r["model"], factor=s, nangle=p["acoustic"]["nangle"],
                    cutoff_meV=p["acoustic"]["cutoff_meV"], pairs=pairs, pair_energy_unit="E₀",
                    original=old, fine=fine, matrix_verified=False, flows_verified=False)
    except (KeyError, AttributeError, IndexError, TypeError, ArithmeticError) as exc:
        raise ValueError(f"invalid LA support summary {exc}") from exc
