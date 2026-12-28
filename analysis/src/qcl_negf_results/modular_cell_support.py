"""Журнал достижимости спектральной массы и резерв контрольных массивов."""
from __future__ import annotations

from bisect import bisect_right
import math

from .equilibrium import _EPS, _require
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_measurement import _array
from .modular_models import kernel_scratch
from .modular_resolved_la import resolved_cost

EXTREMA = {"high_min", "high_max", "union_min", "union_max"}
_INVALID = ("invalid_low", "invalid_high", "invalid_values")
_COUNTS = {*_INVALID, "gaps", "unreachable"}
_PEAK = {"e", "k", "component", "flag", "value", "uncertainty", "lower"}


def support_mode(t):
    """Явный выбор audit или refine на панелях. У прежних записей нет новых маркеров."""
    req, it, op, plan, storage = (t.get(k, {}) for k in ("request", "iteration", "operator", "plan", "storage"))
    cell = plan.get("cell", {})
    enabled = "cell_support" in req
    _require(not any({"support", "support_bytes", "cell_support"}.intersection(obj) for obj in (t, plan, storage))
             and all(("cell_support" in obj) == enabled and not {"support", "support_bytes"}.intersection(obj)
                     for obj in (req, it, op))
             and ("cell_support" in cell) == ("support_bytes" in cell) == enabled and "support" not in cell,
             "modular cell support markers")
    if enabled:
        _require(cell["cell_support"] in ("audit", "refine") and all(
            obj["cell_support"] == cell["cell_support"] and obj.get("quadrature") == "adaptive"
            and obj.get("cell_rule") == "resonance" and obj.get("cell_moments") is True
            and type(obj.get("cell_level")) is int and 5 <= obj["cell_level"] <= 8 for obj in (req, it, op)),
            "modular cell support controls")
    refine = enabled and cell["cell_support"] == "refine"
    _require(("pilot_nodes" in cell) == ("pilot_bytes" in cell) == refine
             and not any({"pilot_nodes", "pilot_bytes", "refinement", "pilot"}.intersection(obj)
                         for obj in (t, plan, storage, req, it, op)), "modular cell pilot markers")
    return enabled


def _space_bytes(op, z, k, modes, periods):
    """Рама и рабочие массивы на классе с учётом обоих физических торцов."""
    phases, tails = op["phases"], op["tails"]
    _require(type(phases) is int and phases >= 3 and type(tails) is int
             and 0 <= tails <= min((phases-1)//2, op["periods"]//2)
             and 0 <= modes <= z and op["backend"] in ("band", "direct"),
             "modular cell support space")
    width = modes or z
    rank = width*periods
    n = z*periods
    geometry = z*(k+12)
    bloch = 3*z*width*phases+20*z*z if modes else 0
    outputs = (12+6*periods)*(z+2)**2
    if op["backend"] == "direct":
        temp = bloch+4*n*rank+8*rank**2 if modes else 0
        solve = 3*n*rank+14*rank**2+outputs
        return 16*(n*rank+geometry+max(temp, solve))
    span = min(periods, 2*tails+1) if modes else 1
    b = span*width
    packed = (3*rank-2*b)*b
    solve = 14*packed+40*b*b+10*b*z+outputs
    frame = geometry+z*width*(2*tails+1)
    required = 16*(frame+max(solve, bloch))
    if modes:
        # Дополнительная пара положительных источников в раме Ванье.
        cols = 2*b+2*span*z
        saved = 4*rank*b+2*periods*z*z+2*(periods+1)
        work = 32*b*b+(24*b+8*(z+1))*cols+8*(z+1)**2+128*b
        required += 16*(saved+work)+512*periods
    return required


def _base_cost(t):
    """Проверить связанные с шагом поля размеры классов и фактические оси ядер."""
    p, op = t["plan"], t["operator"]
    z, e, k = (p[key] for key in ("nz", "ne", "nk"))
    workers, d = t["environment"]["julia_threads"], abs(t["shift"]) or e
    lengths = sorted({e//d, (e+d-1)//d})
    frames = [n+op["periods"]-1 for n in lengths]
    spaces = [_space_bytes(op, z, k, p["modes"], n) for n in frames]
    output = e*(48*z*z*k+8*k*(4*z+7)+32)
    # При делении каждой ячейки выходная ось растёт в s раз. Рабочие
    # буферы и рамы остаются от исходной линии, как и число её потоков.
    classes = p["offgrid"]["classes"] if "offgrid" in p else d
    chain = output+sum(spaces)+min(workers, classes*k)*(48*z*z*max(frames)+max(spaces))
    _require(identical(p["classes"], d) and identical(p["lengths"], lengths)
             and identical(p["chain_bytes"], chain), "modular cell support chain budget")
    # На штатном входе применяется локальная IFR. Оси файлов и состав
    # каналов сверяются отдельно в read_kernels на каждом прочитанном входе.
    # В совместном режиме план и storage относятся к исходным ядрам.
    # Новые оболочки оплачиваются отдельно через la_sampling.
    kernels = t["kernel_witness"]
    if "joint_la" in p:
        kernels = t["inherited_kernels"]
        expected = {"acoustic": 1}
        if t["model"]["lo"] != "off":
            expected["LO"] = 3 if t["model"]["groups"] == "two_lo_one_elsewhere" else 1
        for channel in ("impurity", "alloy", "IFR"):
            if t["model"][channel.lower()]:
                expected[channel] = k*(k+1)//2 if (
                    channel == "impurity" and t["model"]["groups"] == "impurity_rings") else 1
        shells = t["passport"]["acoustic"]["shifts"]+1
        _require(kernels.keys() == t["kernel_witness"].keys() == expected.keys()
                 and all(identical(kernels[name]["covariance"]["shape"],
                                   [z, 1, shells if name == "acoustic" else 1, pairs])
                         for name, pairs in expected.items()), "modular cell inherited kernel plan")
    raw = 0
    for spec in kernels.values():
        shape = spec["covariance"]["shape"]
        _require("probes" not in spec and type(shape) is list and len(shape) == 4
                 and all(type(x) is int and x > 0 for x in shape), "modular cell support covariance")
        raw += 8*math.prod(shape)
    # У проверки по одним размерам нет карточки. В полном отчёте
    # модель задаёт дополнительный резерв для квадратуры примеси.
    scratch = kernel_scratch(z, k, workers, kernels, t.get("model"))
    _require(identical(p["kernel_bytes"], raw+scratch) and t["storage"]["kernel_bytes"] >= raw,
             "modular cell support kernel budget")


def pilot_disk(t):
    cell, a = t["plan"]["cell"], t["axes"]
    return 8*(a["nz"]+1)*a["ne"]*a["nk"]*cell["pilot_nodes"]+48*cell["candidate_capacity"]+2**14


def cell_storage(t):
    """Рабочая память ячеек, файлы одной копии, один журнал всех шагов в байтах.

    Все объёмы относятся к оси фактического оператора. На диске две
    копии журнала, в памяти три, независимо от числа записанных матриц.
    """
    cell, it = t["plan"]["cell"], t["iteration"]
    z, e, k = (t["axes"][key] for key in ("nz", "ne", "nk"))
    matrix = 16*z*z*e*k
    steps = it["steps"]+it["free"]
    level = cell["level"]
    saved = 9*matrix+8*(z+1)*e*k+32*z+2**16
    logs = steps*(level+1)*2**14+it["free"]*cell["max_nodes"]*(2**14+256*z)
    if "moment_bytes" in cell:
        saved += 8*matrix+16*e*k+2**14
        logs += steps*level*(4096+256*k)
    if cell["rule"] == "resonance":
        logs += steps*32768
    if "cell_support" in cell:
        saved += 32*(z+1)*e*k+2**14
        logs += steps*2**14
    if "pilot_nodes" in cell:
        saved += pilot_disk(t)
        logs += steps*(2**14+512*cell["pilot_nodes"])
    return cell["extra_bytes"], saved, logs


def support_budget(t, extra, logs):
    """Сверить стоимость отдельного контроля, журнала и всего сохранённого шага."""
    p, storage, cfg, env = (t[k] for k in ("plan", "storage", "configuration", "environment"))
    req, it = t["request"], t["iteration"]
    z, e, k = (t["axes"][key] for key in ("nz", "ne", "nk"))
    copies = it["free"] if req.get("save_free", False) else 1
    matrix = 16*z*z*e*k
    chain, depth = p["chain_bytes"], p["history"]
    _require(all(type(x) is int and 0 < x < 2**63 for x in
                 (chain, p["kernel_bytes"], storage["kernel_bytes"], cfg["periods"], cfg["qz_nodes"]))
             and type(depth) is int and 0 <= depth <= 24 and identical(storage["history"], depth)
             and identical(p["matrix"], matrix) and identical(storage["matrix"], matrix)
             and all(identical(p[key], t["axes"][key]) for key in ("nz", "ne", "nk")),
             "modular cell support storage")
    _base_cost(t)
    # Под фактические ядра зарезервирован объём их представления в Julia.
    # План строится раньше и содержит отдельную оценку и запас на геометрию.
    arrays = (15+2*len(t["kernel_witness"])+4*depth)*matrix
    arrays += 16*z*z*(e+2*p["pad"])*k + 8*e*k*(4*z+32)
    references = p.get("offgrid", {}).get("extra_bytes", 0)
    actual = arrays+chain+storage["kernel_bytes"]+references
    geometry = 16*z*z*(2*(cfg["periods"]//2)+1)**2*12+64*z*cfg["qz_nodes"]
    base = arrays+chain+p["kernel_bytes"]+geometry+2**20+references
    window, mixing = p.get("history_window", {}), p.get("anderson", {})
    more = window.get("extra_bytes", 0)+mixing.get("extra_bytes", 0)
    planned = base+more+extra+3*logs
    fill = 2*matrix+8*z if "start_fraction" in req else 0
    memory = planned+fill
    if "joint_la" in p:
        # Исполняется один контроль на последнем шаге даже при save_free.
        # Резерв совместного контроля входит только в лимит среды.
        memory += resolved_cost(t, p["offgrid"])[0]
    _require(actual <= base and identical(storage["required_bytes"], actual)
             and identical(p["required_bytes"], planned) and 0 < memory < 2**63
             and identical(env["required_memory_bytes"], memory)
             and type(env["additional_safe_bytes"]) is int and env["additional_safe_bytes"] >= memory,
             "modular cell support memory or disk budget")
    if "offgrid" not in p:
        # В совместном режиме полный диск с двумя опорами пересчитывает
        # modular_offgrid, пользуясь тем же объёмом на один свободный шаг.
        from .modular_offgrid import _point_disk

        disk = _point_disk(t, None)+copies*cell_storage(t)[1]+2*logs
        disk += window.get("disk_bytes", 0)+2*mixing.get("log_bytes", 0)
        if fill:
            disk += fill+2**16
        _require(0 < disk < 2**63 and identical(env["required_disk_bytes"], disk)
                 and type(env["available_disk_bytes"]) is int and env["available_disk_bytes"] >= disk,
                 "modular cell support memory or disk budget")


def read_extrema(area, records, axes):
    """Проверить все четыре подписи до доступа к невзвешенным экстремумам."""
    shape = [axes["nz"]+1, axes["ne"], axes["nk"]]
    _require(type(records) is dict and records.keys() == EXTREMA, "modular cell support file set")
    arrays = {}
    for key, record in records.items():
        path = area/(key+".bin")
        _require(type(record) is dict and record.keys() == {"shape", "element", "sha256"}
                 and identical(record["shape"], shape) and record["element"] == "Float64"
                 and path.is_file() and not path.is_symlink(), "modular cell support file "+key)
        arrays[key] = _array(area, key, record, "little")
    return arrays


def _interval(info, rules, combined, left, right):
    """В журнале нужен один из смежных интервалов, включая оба краевых."""
    bounds = (info["refinement"]["decision"] if "refinement" in info else info["panels"])["bounds"]

    def tolerance(x):
        if x == 0. or abs(x) == .5:
            return 0.
        j = bisect_right(bounds, x)
        return 16*_EPS*(bounds[j]-bounds[j-1])+2*math.ulp(x)

    if "nodes" in info:
        nodes = [(x, 0.) for x in info["nodes"]]
    else:
        nodes = [(x, tolerance(x)) for x, _ in rules.high]
    if combined:
        nodes += [(x, tolerance(x)) for x, _ in rules.shifted]
        nodes.append((0., 0.))
    nodes.extend(((-.5, 0.), (.5, 0.)))
    nodes = sorted(set(nodes))
    return any(abs(left-a) <= ta and abs(right-b) <= tb
               for (a, ta), (b, tb) in zip(nodes[:-1], nodes[1:], strict=True))


def _peak(summary, key, count, axes, info, rules, combined):
    peak = summary[key]
    gap = key == "gap"
    fields = {"left", "right"} if gap else {"side", "minimum", "maximum"}
    real = {"value", "uncertainty", "lower"} | (fields-{"side"})
    _require(type(peak) is dict and peak.keys() == _PEAK | fields
             and all(type(peak[k]) is float and math.isfinite(peak[k]) for k in real)
             and all(type(peak[k]) is int and 1 <= peak[k] <= axes["n"+k] for k in ("e", "k"))
             and type(peak["component"]) is int and 0 <= peak["component"] <= axes["nz"],
             "modular cell support "+key+" peak")
    location = peak["e"], peak["k"], peak["component"]
    value, uncertainty, lower, flag = (peak[k] for k in ("value", "uncertainty", "lower", "flag"))
    invalid = any(summary[k] for k in _INVALID)
    _require(flag is (count > 0) and uncertainty >= (512 if gap else 128)*_EPS
             and (flag or location == (1, 1, 1)) and (not flag or value > uncertainty)
             and (flag or invalid or value <= uncertainty), "modular cell support "+key+" flag")
    if gap:
        a, b = peak["left"], peak["right"]
        _require(-.5 <= a < b <= .5 and _interval(info, rules, combined, a, b),
                 "modular cell support gap endpoints")
        scale = (b-a)*(b-a)
    else:
        lo, hi = peak["minimum"], peak["maximum"]
        tol = 128*_EPS*max(1., abs(lo))
        _require(lo <= hi and (lo >= -tol or (not flag and summary["invalid_values"] > 0))
                 and peak["side"] in (("above", "below") if flag else ("none",))
                 and value >= -.5*(hi-lo)-8*_EPS*max(1., abs(lo), abs(hi)),
                 "modular cell support mass interval or side")
        scale = 1.
    _require(lower == ((value-uncertainty)/scale if flag else 0.), "modular cell support "+key+" lower")
    return location


def support_failures(support):
    rows = (support["high"], support["combined"])
    checks = (("support_invalid", _INVALID), ("support_gap", ("gaps",)), ("support_mass", ("unreachable",)))
    return [label for label, keys in checks if any(row[key] for row in rows for key in keys)]


def verify_support_history(info, axes, rules):
    """Проверить обе сводки даже на шагах, для которых не сохраняли матрицы."""
    support = info["support"]
    _require(type(support) is dict and support.keys() == {"high", "combined"},
             "modular cell support summary")
    count = (axes["nz"]+1)*axes["ne"]*axes["nk"]
    locations = {}
    for name, nodes in (("high", len(rules.high)), ("combined", rules.distinct)):
        row = support[name]
        _require(type(row) is dict and row.keys() == _COUNTS | {"components", "nodes", "gap", "mass", "coverage_verified"}
                 and row["coverage_verified"] is False and identical(row["nodes"], nodes)
                 and identical(row["components"], count)
                 and all(type(row[k]) is int and 0 <= row[k] <= count for k in _COUNTS)
                 and max(row["gaps"], row["unreachable"])+max(row[k] for k in _INVALID) <= count,
                 "modular cell support counts or coverage")
        for key, signal in (("gap", "gaps"), ("mass", "unreachable")):
            locations[name, key] = _peak(row, key, row[signal], axes, info, rules, name == "combined")
    high, union = support["high"], support["combined"]
    _require(all(high[k] == union[k] for k in ("invalid_low", "invalid_high"))
             and high["invalid_values"] <= union["invalid_values"], "modular cell support common contours")
    if locations["high", "mass"] == locations["combined", "mass"]:
        # M₀ одной и той же тройки на обеих опорах неизменна. Расширение
        # диапазона не увеличивает знаковый выход и не меняет сторону
        # двух положительных сигналов. Сравниваем до вычитания uncertainty.
        a, b = high["mass"], union["mass"]
        _require(b["minimum"] <= a["minimum"] and b["maximum"] >= a["maximum"]
                 and b["value"] <= a["value"] and (not (a["flag"] and b["flag"]) or a["side"] == b["side"]),
                 "modular cell support nested mass")
        if a["minimum"] == b["minimum"] and a["maximum"] == b["maximum"]:
            _require(a["value"] == b["value"], "modular cell support common mass")
    if locations["high", "gap"] == locations["combined", "gap"]:
        a, b = high["gap"], union["gap"]
        _require(b["left"] >= a["left"] and b["right"] <= a["right"], "modular cell support nested gap")
        if a["left"] == b["left"] and a["right"] == b["right"]:
            _require(a["value"] == b["value"] and a["uncertainty"] == b["uncertainty"],
                     "modular cell support common gap")
    return support_failures(support)
