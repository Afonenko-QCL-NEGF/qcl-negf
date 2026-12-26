"""Независимые суммы и смешанные разности четырёх правил БДД при одной μ."""
from __future__ import annotations

import hashlib
import math

import numpy as np

from .equilibrium import _EPS, _radial, _require, _same
from .equilibrium_annular import annular_faces
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_energy_groups import verify_groups
from .equilibrium_bdd_history import AMPS, BALANCE, GAUSS, POWER, _RESIDUALS, _audit, _numbers, _numerical
from .equilibrium_bdd_replay import _CURRENT, _MATRIX, _NUMBER, _POWER, _RATE, _gap, _poisson_step
from .equilibrium_contour import _grid
from .equilibrium_matsubara import _GRIDS, _mesh

_METHOD = "paired_phases"
_MIX = ("J", "Jright", "number", "direct_number", "profile", "by_ring", "current",
        "direct", "flux", "U", "next_U")
_SCALARS = ("J", "Jright", "direct_number", "direct_difference", "number", "jump_error", "cutoff", "err")
_BOUNDARY = ("n", "p", "removed_current", "dispersion")


def _array(a, shape, label, *, integer=False):
    _require(isinstance(a, np.ndarray) and a.shape == shape and a.flags.f_contiguous
             and a.dtype.kind == ("i" if integer else "f") and a.itemsize == 8
             and np.isfinite(a).all(), "BDD joint "+label)
    return np.asarray(a)


def _scalars(data, fields, label):
    _require(set(data) == set(fields), "BDD joint "+label)
    _numbers(data, fields)


def _memory(cfg, rule, workers, groups, shift, opts):
    """Проверяем лимит именно восьми измерений, включая обе дополнительные опоры."""
    z, k, r = sum(cfg["cells"]), cfg["rings"], cfg["rank"]
    m = 2*(rule["length"]+2*rule["pad"])
    span = m+4*abs(shift)*(cfg["bdd_periods"]//2)
    b = z*(z+1)//2
    g = groups+1  # Неупругая LA с нулевой группой и отдельный сдвиг LO.
    grid = _GRIDS[cfg["matsubara_grid"]]
    n = len(_mesh(*grid[:2]))
    field = 16*k*m*(40*r*r+20*z+16)+32*k*span*(r+2)+512*workers*(z+r)**2
    scattering = 8*z*z*(g+1)*k*(k+1)//2+32*g*k*k*b+64*k*m*b+64*g*m
    contour = (64*m*(12+min(32, r*r)*(4*workers+1))+32*m*n+16*n*n*g
               +8*n*(32*(grid[-1]+1)+16384+8*n))
    report = 16*opts["order"]*k*(z+2)+64*(z*k+10*z+8*m+256)+256*opts["max_dress"]
    return dict(field=field, scattering=scattering, contour=contour, report=report,
                required_bytes=field+scattering+contour+report)


def _plan(t, source, audit):
    cfg, p = source["configuration"], source["passport"]
    replay, axes = t["replay"], source["bdd_layout"]["axes"]
    f = source["matsubara"]["continuation"]
    _require(replay["mode"] == "joint" and audit["method"] == _METHOD
             and audit["physical_validation"] == "pending", "BDD joint method")
    for key in ("configuration", "dimensions", "passport"):
        _require(identical(t[key], source[key]), "BDD joint "+key)
    _require(identical(t["bdd_layout"]["axes"], axes), "BDD joint source axes")
    opts = replay["control"]
    _require(set(opts) == {"order", "max_steps", "max_dress", "max_upper", "max_bytes"}
             and all(type(v) is int and v >= 0 for v in opts.values())
             and 2 <= opts["order"] <= 128 and min(opts["max_dress"], opts["max_upper"]) > 0,
             "BDD joint controls")
    env = t["environment"]
    workers = env["julia_threads"]
    _require(type(workers) is int and workers > 0, "BDD joint threads")
    quantum = p["lo_meV"]/(1e3*p["E0_eV"])
    step = p["width_meV"]/(1e3*p["E0_eV"])
    n, stride, mu, _ = _grid(source, (None, None, step, None))
    rule = f["rule"]
    shift = cfg["field_stride"]*stride
    _require(type(cfg["field_stride"]) is int and 0 < abs(shift) < n
             and all(identical(v, shift) for v in (axes["shift"], f["shift"], t["shift"]))
             and identical(rule, t["rule"]) and rule["phase"] == .5
             and all(identical(v, source["matsubara"]["contour"]["rules"][0][k]) for k, v in rule.items()),
             "BDD joint original contour")
    for item in (t, f, audit):
        _numbers(item, ("mu",))
        _same(item["mu"], mu, "BDD joint chemical potential")
    _same([axes["voltage"], f["voltage"]], [shift*rule["step"]]*2, "BDD joint voltage")
    acoustic = p["acoustic"]
    groups = len(acoustic["emission"])
    _require(groups == acoustic["shifts"]+1 == len(acoustic["absorption"])
             and identical(axes["la"]["shifts"], list(range(groups))), "BDD joint LA groups")
    _same(acoustic["step"], step, "BDD joint LA energy")
    # Runner резервирует max_bytes поверх общего входа даже при остановке
    # до первой подстановки. Размер рабочих массивов Solver проверяем ниже.
    memory = env["required_memory_bytes"]+opts["max_bytes"]
    disk = 14*16*cfg["rank"]**2*n*cfg["rings"]+16*sum(cfg["cells"])+2**20+opts["max_bytes"]
    _require(replay["controls"] == [] and "cache_bytes" not in replay
             and identical(replay["required_memory_bytes"], memory)
             and identical(replay["required_disk_bytes"], disk)
             and opts["max_bytes"] <= memory <= env["additional_safe_bytes"]
             and disk <= env["available_disk_bytes"], "BDD joint Runner budget")
    sizes = _memory(cfg, rule, workers, groups, shift, opts)
    size = sizes["required_bytes"]
    plan = dict(**opts, method=_METHOD, workers=workers, grid=cfg["matsubara_grid"], bytes=sizes,
                required_bytes=size, fits=size <= opts["max_bytes"], steps=8,
                samples=4*(1+opts["order"]), rule=rule, shift=shift, voltage=shift*rule["step"])
    _require(identical(plan, replay["joint_plan"]) and identical(plan, audit["plan"]), "BDD joint plan")
    k, wk = _radial(cfg)
    scale = p["L0_m"]*1e9
    k, wk = k*scale, wk*scale**2
    _require(len(k) >= 2 and k[0] == 0 and identical(axes["k"], axes["k_prime"])
             and axes["k"]["measure"] == "k_dk_over_2pi", "BDD joint common radial measure")
    for v in (axes["k"]["nodes"], np.asarray(p["k_nm_inv"])*scale):
        _same(v, k, "BDD joint radii", atol=64*_EPS*max(k))
    for v in (axes["k"]["weights"], p["radial_weights"]):
        _same(v, wk, "BDD joint ring weights", rtol=64*len(k)*_EPS)
    shifts = np.r_[step*np.arange(groups), quantum]
    offsets = np.r_[stride*np.arange(groups), rule["pad"]]
    return plan, (k, wk, annular_faces(k, wk), shifts, offsets)


def _axes(row, plan, radial):
    k, wk, faces, shifts, offsets = radial
    q, order, a, rule = row["q"], row["order"], row["axis"], plan["rule"]
    expected = dict(q=q, first=q*rule["first"], n=q*rule["length"], pad=q*rule["pad"],
                    phase=.5 if q == 1 else 0., step=rule["step"]/q, shift=plan["shift"]*q,
                    voltage=plan["voltage"], y=q*rule["y"])
    _require(identical({key: a[key] for key in expected}, expected)
             and set(a)-{"energy_groups"} == {*expected, "shifts", "offsets", "wk"}, "BDD joint energy axis")
    _same(row["cutoff"], min(math.pi, 2*rule["y"]*rule["step"]/rule["tau"])/q, "BDD joint cutoff")
    _same(_array(a["wk"], wk.shape, "wk"), wk, "BDD joint wk", rtol=64*len(k)*_EPS)
    _same(_array(a["shifts"], shifts.shape, "shifts"), shifts, "BDD joint shifts")
    ids = _array(a["offsets"], offsets.shape, "offsets", integer=True)
    _require(np.array_equal(ids, q*offsets), "BDD joint paired offsets")
    _same(ids*a["step"], shifts, "BDD joint paired energies")
    _same(_array(row["faces"], faces.shape, "faces"), faces, "BDD joint faces", rtol=64*len(k)*_EPS)
    # При порядке 0 используется исходный узел. При GL усредняем
    # равномерную площадь кольца. Вес самого кольца уже включён в каждый узел.
    if order:
        nodes, weights = np.polynomial.legendre.leggauss(order)
        radii = [faces[:-1]**2+.5*(1+x)*np.diff(faces**2) for x in nodes]
        weights *= .5
    else:
        radii, weights = [k*k], np.ones(1)
    w = _array(row["weights"], weights.shape, "weights")
    _require(np.all(w > 0) and len(row["samples"]) == len(row["nodes"]) == len(w),
             "BDD joint sample count")
    _same(w, weights, "BDD joint Gauss weights", atol=256*_EPS)
    _same(math.fsum(w), 1., "BDD joint normalization")
    for x, v in zip(row["nodes"], radii, strict=True):
        _same(_array(x, k.shape, "nodes"), v, "BDD joint squared radii",
              atol=128*_EPS*max(k)**2, rtol=128*len(k)*_EPS)


def _support(series, plan):
    """Сохранён последний шаг каждой опоры. Промежуточных невязок здесь нет."""
    _require(isinstance(series, list) and len(series) <= 2, "BDD joint support count")
    for pos, entry in enumerate(series):
        lower = pos == 0
        name, limit = ("lower", "max_dress") if lower else ("upper", "max_upper")
        last, count, n = entry["last"], entry["free_count"], entry["steps"]
        _require(set(entry) == {"line", "phase", "steps", "free_count", "last", "passed"}
                 and entry["line"] == name and identical(entry["phase"], 0.) and type(n) is int
                 and 1 <= n <= plan[limit] and identical(last["step"], n)
                 and type(count) is int and 0 <= count < n, "BDD joint "+name)
        if lower:
            fields = ("r_sigma", "r_green", "minimum_S", "minimum_G", "fraction")
            _require(set(last) == {"step", "mode", "free_count", *fields}, "BDD joint lower fields")
            _numbers(last, fields)
            rs, rg = last["r_sigma"], last["r_green"]
            _require(identical(last["free_count"], count) and last["fraction"] == 1
                     and last["mode"] in ("free", "prepare") and count <= 8
                     and (n > 1 or (last["mode"] == "prepare" and rg == 1.))
                     and min(last["minimum_S"], last["minimum_G"]) >= -1e-10,
                     "BDD joint lower history")
            free = last["mode"] == "free"
            # На первом шаге r_green=1, переход к свободному режиму
            # возможен лишь после второй подстановки.
            _require(not free or (n >= 3 and count <= n-2), "BDD joint lower free count")
            passed = count == 8
        else:
            fields = ("rs", "rg") if n > 1 else ("rs",)
            _numbers(last, fields)
            _require(identical(last["free"], count) and set(last) == {"step", "free", *fields},
                     "BDD joint upper history")
            rs, rg, free = last["rs"], last.get("rg", 1.), n > 1
            passed = count >= 8 and max(rs, rg) <= 1e-12
        _require(0 <= min(rs, rg) <= max(rs, rg) <= 2+1e-12
                 and (count > 0) == (free and max(rs, rg) <= 1e-8)
                 and entry["passed"] is passed and (passed or n == plan[limit])
                 and (passed or pos == len(series)-1), "BDD joint "+name+" decision")


def _closure(row):
    """Проверка до суммирования по кольцам невозможна без поузловых матриц."""
    samples, w = row["samples"], row["weights"]
    for raw in samples:
        _scalars(raw, ("H", "I", "J", "flux"), "sample")
    saved = row["closure"]
    _scalars(saved, ("J", "number", "direct", "flux", "neutrality"), "closure")
    _require(min(saved.values()) >= 0, "BDD joint closure sign")
    closure = {}
    for key, name, actual in (("J", "J", row["current"][0]), ("flux", "flux", row["flux"][0]),
                              ("number", "H", row["number"]), ("direct", "I", row["direct_number"])):
        terms = [v*a[name] for v, a in zip(w, samples, strict=True)]
        closure[key] = abs(float(actual)-math.fsum(terms))
        rounding = 16*_EPS*len(w)*max(1., math.fsum(map(abs, terms)))
        _same(saved[key], closure[key], "BDD joint closure "+key, atol=rounding)
    closure["neutrality"] = abs(abs(row["number"]-1)-row["gauss"]["neutrality"])
    _same(saved["neutrality"], closure["neutrality"], "BDD joint neutrality", atol=8*_EPS)
    consistent = (max(closure["J"], closure["flux"]) <= 1e-7
                  and max(closure["direct"], closure["number"]) <= 1e-10
                  and closure["neutrality"] <= 1e-12)
    _require(row["consistent"] is consistent, "BDD joint measure decision")
    return closure


def _balances(row, energy):
    b = row["balance"]
    axis = row["axis"]
    volts = axis["voltage"]*energy
    _scalars(b, BALANCE, "balances")
    j, direct, flux = (row[k] for k in ("current", "direct", "flux"))
    _same([row["J"], row["Jright"]], j[[0, -1]], "BDD joint seam current")
    _same(direct[[0, -1]], j[[0, -1]], "BDD joint direct current")
    _same(b["spread"], np.ptp(j), "BDD joint spread")
    # Без спектров шва и столкновений доступны нижние границы норм L¹.
    net = j[-1]-j[0]
    _require(min(b[k] for k in AMPS[:3]) >= 0 and abs(net) <= b["seam_L1"]+_CURRENT
             and abs(net-b["collision_used"]) <= b["continuity_L1"]+_CURRENT,
             "BDD joint particle identities")
    field = volts*j[0]
    power = dict(field=field, seam_power=field+flux[-1]-flux[0],
                 energy_continuity=flux[-1]-flux[0]-b["used"],
                 field_plus_used=field+b["used"], field_plus_fresh=field+b["fresh"])
    for key, val in power.items():
        _same(b[key], val, "BDD joint "+key, atol=32*_EPS*max(1., abs(field), abs(flux[-1]), abs(flux[0])))
    # |Σ(E−с)δJ| ≤ (Emax−Emin)‖δJ‖₁/2 при с в центре окна.
    # На шве вклад слева смещён на −V, окно расширяем с нужного края.
    lo = (axis["first"]+axis["phase"])*axis["step"]*energy-volts/2
    hi = lo+(axis["n"]-1)*axis["step"]*energy
    for left, right, total, moment, norm in (
            (lo, hi, net-b["collision_used"], power["energy_continuity"], b["continuity_L1"]),
            (lo-max(volts, 0), hi-min(volts, 0), net, power["seam_power"], b["seam_L1"])):
        _require(abs(moment-(left+right)*total/2) <= (right-left)*norm/2+_POWER,
                 "BDD joint energy moment bound")
    decisions = dict(particles=max(abs(b[k]) for k in AMPS) <= .05,
                     energy=max(abs(b[k]) for k in POWER) <= 5e-5)
    _require(identical(row["balances"], decisions), "BDD joint balance decisions")
    return decisions


def _row(row, tag, plan, radial, p, initial):
    q, order, index = tag
    nz, nk = len(initial), len(radial[0])
    _require(set(row) == {*_SCALARS, "q", "order", "index", "has_previous", "axis", "faces",
                          "weights", "nodes", "samples", "closure", "consistent", "current", "direct",
                          "flux", "balance", "balances", "profile", "by_ring", "U", "next_U", "gauss",
                          "transfer", "errors", "check", "boundary", "numerical", "equations"},
             "BDD joint row fields")
    _require(all(identical(row[k], v) for k, v in zip(("q", "order", "index"), tag, strict=True))
             and row["has_previous"] is (index == 2), "BDD joint step sequence")
    _numbers(row, _SCALARS)
    _axes(row, plan, radial)
    for name in ("U", "next_U", "profile", "current", "direct", "flux"):
        _array(row[name], (nz+int(name in ("current", "direct", "flux")),), name)
    _require(np.array_equal(initial, row["U"]), "BDD joint input U")
    charge = _array(row["by_ring"], (nz, nk), "by_ring")
    profile = charge.sum(axis=1)
    _same(row["profile"], profile, "BDD joint profile", atol=64*_EPS*nk)
    _same(row["number"], math.fsum(profile), "BDD joint number", atol=64*_EPS*nz)
    _require(row["direct_difference"] >= 0
             and row["direct_difference"]+1e-12 >= abs(row["number"]-row["direct_number"]),
             "BDD joint direct difference")
    _scalars(row["transfer"], ("response", "before", "amount"), "transfer")
    _require(row["transfer"]["before"] == row["number"]-1
             and row["transfer"]["amount"] == row["transfer"]["response"] == 0,
             "BDD joint fixed sources")
    _scalars(row["gauss"], GAUSS, "Gauss")
    _require(min(row["gauss"][k] for k in GAUSS if k != "mean") >= 0, "BDD joint Gauss signs")
    _, error_u = _poisson_step(p, row["U"], row["next_U"], profile, None, row["gauss"])
    closure = _closure(row)
    decisions = _balances(row, p["E0_eV"])
    check = row["check"]
    decoded = dict(check, minimum_psd=_array(check["minimum_psd"], (7,), "PSD").tolist(),
                   spectral_error_by_ring=_array(check["spectral_error_by_ring"], (nk,), "spectrum").tolist())
    _audit(decoded, nk)
    _scalars(row["errors"], _RESIDUALS, "errors")
    _scalars(row["boundary"], _BOUNDARY, "boundary")
    # У r_identity в знаменателе максимум обеих норм. Для r_K_n,p
    # используется только исходная норма, верхней границы 2 у них нет.
    _require(check["r_identity"] <= 2+1e-12 and all(0 <= v <= 2+1e-12 for v in row["errors"].values())
             and (index == 2 or all(row["errors"][k] == 1 for k in ("r_green", "r_l", "r_u")))
             and min(row["boundary"][k] for k in ("n", "p", "dispersion")) >= 0
             and 0 <= row["jump_error"] <= 1e-10 and row["err"] >= 0, "BDD joint residuals")
    metrics = dict(row["errors"], **row["transfer"], **row["gauss"], number=row["number"], check=decoded)
    numerical = bool(_numerical(metrics))
    equations = numerical and all(decisions.values())
    _require(row["numerical"] is numerical and row["equations"] is equations, "BDD joint numerical decision")
    return dict(q=q, order=order, index=index, number=row["number"], direct_number=row["direct_number"],
                step_eV=row["axis"]["step"]*p["E0_eV"], shift=row["axis"]["shift"],
                current_A_cm2=row["current"].tolist(), direct_A_cm2=row["direct"].tolist(),
                flux_W_cm2=row["flux"].tolist(), balance=row["balance"], balances=decisions,
                numerical=numerical, equations=equations, consistent=row["consistent"],
                closure=closure, minimum_psd=min(decoded["minimum_psd"]), poisson_error_E0=error_u)


def _input(t, source, expected_u, rows):
    replay = t["replay"]
    f = source["matsubara"]["continuation"]
    history = f["history"]
    state = replay["state"]
    _require(state in ("free", "used", "prepared") and (state == "free") == ("step" in replay),
             "BDD joint input selector")
    if state == "free":
        index = replay["step"]
        _require(type(index) is int and 1 <= index <= len(history)
                 and history[index-1]["mode"] == "free", "BDD joint free step")
    elif state == "prepared":
        index = 1 if f["resume"] else max(r["step"] for r in history if r["mode"] == "prepare")
        _require(history[index-1]["mode"] == ("replay" if f["resume"] else "prepare"),
                 "BDD joint prepared step")
    else:
        index = len(history)
    before = history[index-1]
    _require(identical(before["step"], index), "BDD joint input step")
    if not rows:
        return index, None
    raw = rows[0]
    nz = sum(source["configuration"]["cells"])
    u = _array(raw["U"], (nz,), "initial U")
    if expected_u is not None:
        _array(expected_u, (nz,), "selected U")
        _require(np.array_equal(u, expected_u), "BDD joint selected U")
    else:
        _require(state != "free" or index == len(history), "BDD joint free U requires its index")
        name = "bdd_prepared_U" if state == "prepared" else "bdd_used_U"
        data = np.asarray(u, dtype={"little": "<f8", "big": ">f8"}[source["mode_endian"]])
        _require(hashlib.sha256(data.tobytes()).hexdigest() == source["mode_files"][name]["sha256"],
                 "BDD joint original U")
    # На первом исходном узле известны также результаты из журнала.
    for key, value, tol in (("current", raw["J"], _CURRENT), ("flux", raw["flux"][0], _POWER),
                            ("number", raw["number"], _NUMBER),
                            ("direct_number", raw["direct_number"], _NUMBER),
                            ("direct_difference", raw["direct_difference"], _NUMBER)):
        _same(before[key], value, "BDD joint source "+key, atol=tol)
    for key in BALANCE:
        _same(before[key], raw["balance"][key], "BDD joint source "+key,
              atol=_CURRENT if key in AMPS else _POWER)
    # У первого измерения нет предыдущих G, L, P. Остальные невязки
    # относятся к одному X на исходной оси и сопоставимы с историей.
    for key in _RESIDUALS:
        if key not in ("r_green", "r_l", "r_u"):
            _gap(before[key], raw["errors"][key], "joint source "+key, _MATRIX)
    for key in _BOUNDARY:
        _gap(before["boundary"][key], raw["boundary"][key], "joint source "+key,
             _CURRENT if key == "removed_current" else _MATRIX)
    if before["mode"] == "free":
        for key in ("r_identity", "r_K_n", "r_K_p", "minimum_psd", "spectral_error_by_ring"):
            _gap(before["check"][key], raw["check"][key], "joint source "+key,
                 _RATE if key in ("r_K_n", "r_K_p") else _MATRIX)
    if index == len(history):
        saved = f["currents"]
        for key in ("current", "direct", "flux"):
            _same(saved[key], raw[key], "BDD joint original "+key, atol=_POWER if key == "flux" else _CURRENT)
        for key in BALANCE:
            _same(saved["balance"][key], raw["balance"][key], "BDD joint original "+key,
                  atol=_CURRENT if key in AMPS else _POWER)
        # В TOML исходного хода записаны столбцы. Файл joint содержит F-матрицу z × k.
        _same(np.asarray(f["charge"]["by_ring"]).T, raw["by_ring"], "BDD joint original charge", atol=_NUMBER)
    return index, u


def _interaction(rows, saved, index):
    _require(identical(saved["index"], index), "BDD joint difference index")
    a, c, b, d = rows[index-1::2]
    values = {"index": index}
    for key in (*_MIX, "field", "used_power", "fresh_power"):
        def get(r):
            return r[key] if key in _MIX else r["balance"][key.removesuffix("_power")]

        # Сначала берём разности по энергии при двух правилах k².
        delta = (get(d)-get(c))-(get(b)-get(a))
        expected = np.asarray(delta)
        if expected.ndim:
            _array(saved[key], expected.shape, "mixed "+key)
        else:
            _numbers(saved, (key,))
        bound = 16*_EPS*max(1., *(float(np.max(abs(get(r)))) for r in (a, b, c, d)))
        _same(saved[key], expected, "BDD joint mixed "+key, atol=bound)
        values[key] = expected.tolist()
    for key in ("profile", "by_ring"):
        label = key+"_L1"
        values[label] = math.fsum(abs(np.asarray(values[key])).flat)
        _same(saved[label], values[label], "BDD joint mixed "+label, atol=1e-12)
    _require(saved.keys() == values.keys(), "BDD joint mixed quantities")
    return values


def _outcome(plan, rows, support):
    n = len(rows)
    limit = plan["max_steps"]
    _require(n <= min(limit, 8), "BDD joint step budget")
    if not plan["fits"]:
        _require(not rows and not support, "BDD joint memory stop")
        return "budget", "memory"
    issue = None
    for i, row in enumerate(rows):
        if not row["consistent"] or row["minimum_psd"] < -1e-10:
            _require(i == n-1, "BDD joint stopped step")
            issue = "measure" if not row["consistent"] else "positivity"
    needs_support = n > 4 or (n == 4 and limit > 4 and issue is None)
    if needs_support:
        _require(support and (not support[-1]["passed"] or len(support) == 2), "BDD joint support missing")
        if not support[-1]["passed"]:
            _require(n == 4, "BDD joint steps after support failure")
            return "budget", support[-1]["line"]
    else:
        _require(not support, "BDD joint unexpected support")
    if issue is not None:
        return "unresolved", issue
    if n < 8:
        _require(n == limit, "BDD joint missing steps")
        return "budget", "steps"
    return "complete", "measured"


def verify_joint(t, source, audit, *, expected_u=None) -> dict:
    """Сверить расшифрованные массивы joint и выбранный вход. Приёмка остаётся отдельной."""
    try:
        plan, radial = _plan(t, source, audit)
        rows, support = audit["rows"], audit["support"]
        _require(isinstance(rows, list) and len(rows) <= 8, "BDD joint rows")
        _support(support, plan)
        step, initial = _input(t, source, expected_u, rows)
        tags = [(q, order, i) for q in (1, 2) for order in (0, plan["order"]) for i in (1, 2)]
        results = []
        grouped = "energy_groups_version" in t["replay"]
        _require(not grouped or identical(t["replay"]["energy_groups_version"], 1), "BDD joint groups version")
        for pos, raw in enumerate(rows):
            u = initial if pos % 2 == 0 else rows[pos-1]["next_U"]
            _require(identical(raw["err"], rows[0]["err"]), "BDD joint affine Hamiltonian")
            results.append(_row(raw, tags[pos], plan, radial, source["passport"], u))
            axis = raw["axis"]
            _require(grouped == ("energy_groups" in axis), "BDD joint energy groups presence")
            if grouped:
                results[-1]["energy_groups"] = verify_groups(
                    axis["energy_groups"], source["passport"], axis["n"], axis["shift"], axis["offsets"].tolist())
        status, reason = _outcome(plan, results, support)
        complete = status == "complete"
        fields = {"status", "reason", "method", "plan", "mu", "support", "rows", "physical_validation"}
        if complete:
            fields.add("interaction")
        _require(audit["status"] == status and audit["reason"] == reason and set(audit) == fields,
                 "BDD joint outcome")
        out = dict(status=status, reason=reason, method=_METHOD, complete=complete,
                   steps=len(results), samples=sum(len(r["samples"]) for r in rows), input_step=step,
                   support=support, limits=t["replay"]["control"],
                   voltage_V=plan["voltage"]*source["passport"]["E0_eV"],
                   required_bytes=plan["required_bytes"], rows=results, physical_validation="pending",
                   scope="paired_phases_at_fixed_scattering_groups",
                   limitations=["fixed_LA_groups", "no_per_energy_collision_or_seam_arrays",
                                "no_joint_G_or_sources", "no_direct_density_profile",
                                "reported_matrix_residuals_spectrum_and_psd", "only_final_support_residuals"])
        if complete:
            interaction = audit["interaction"]
            _require(set(interaction) == {"before", "after"}, "BDD joint difference labels")
            out["interaction"] = {key: _interaction(rows, interaction[key], i)
                                  for i, key in enumerate(("before", "after"), 1)}
        return out
    except (KeyError, IndexError, AttributeError, TypeError, ArithmeticError) as error:
        raise ValueError(f"malformed BDD joint measurement: {error}") from error
