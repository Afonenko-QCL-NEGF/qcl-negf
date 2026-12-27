"""Опорный прямой шаг и независимая проверка меры на сохранённых ячейках."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _require
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_measurement import _array
from .equilibrium_bdd_replay import _CURRENT, _MATRIX, _NUMBER, _POWER, _gap
from .modular_cell_consistency import verify_cell_centre
from .modular_cell_mass import count_weak_cells, verify_cell_mass
from .modular_cell_moments import _EDGES, _MATRICES, verify_moments
from .modular_cell_panels import candidate_limit, candidate_plan, pilot_plan
from .modular_cell_support import (
    EXTREMA,
    cell_storage,
    read_extrema,
    support_budget,
    support_failures,
    support_mode,
)
from .modular_observables import _change, metric_header, projector, replay
from .modular_resolved_la import joint_la
from .modular_scatter import scatter


def _fft_size(length):
    """Наименьшее 2^a 3^b 5^c, вмещающее линейную свёртку."""
    best = 1 << (length-1).bit_length()
    f = 1
    while f < best:
        g = f
        while g < best:
            n = (length+g-1)//g
            best = min(best, g << (n-1).bit_length())
            g *= 3
        f *= 5
    return best


def _subcell_plan(t):
    """Опоры и рабочие массивы на старой и на уточнённой осях."""
    plan, req, op = t["plan"], t["request"], t["operator"]
    keys = {"nz", "nk", "ne", "shift", "voltage", "step", "periods", "modes", "matrix", "chain_bytes",
            "classes", "lengths", "kernel_bytes", "history", "pad", "required_bytes", "offgrid", "cell"}
    if joint_la(t):
        keys.update(("la_sampling", "joint_la"))
        if "start_exchange" in req:
            keys.add("exchange_start")
    _require(plan.keys() == keys and t["storage"].keys() == {"matrix", "kernel_bytes", "history", "required_bytes"}
             and identical(plan["modes"], 0) and identical(plan["history"], 0)
             and "offgrid" not in t["iteration"], "modular subcell plan fields")
    coarse, s = plan["offgrid"], req.get("offgrid")
    _require(type(s) is int and s in (3, 5) and identical(op.get("offgrid"), s)
             and type(coarse) is dict and identical(coarse.get("factor"), s)
             and all(type(coarse.get(key)) is int for key in ("ne", "shift", "pad", "classes", "matrix"))
             and coarse["ne"] > abs(coarse["shift"]) and coarse["ne"] >= 2
             and coarse["classes"] == (abs(coarse["shift"]) or coarse["ne"])
             and type(coarse["step"]) is float and 0. < coarse["step"] < math.inf
             and identical(plan["step"], coarse["step"]/s) and identical(t["axes"]["step"], plan["step"])
             and identical(coarse["shift"], req["shift"]) and identical(t["shift"], plan["shift"])
             and coarse["pad"] == abs(req["shift"])*(op["periods"]//2)
             and all(identical(plan[key], coarse[key]*s) for key in ("ne", "shift", "pad", "classes", "matrix")),
             "modular subcell plan axes")
    extra = 12*(plan["matrix"]+coarse["matrix"])+128*(plan["ne"]+coarse["ne"])*plan["nk"]*(plan["nz"]+4)+2**20
    _require(identical(coarse["extra_bytes"], extra), "modular subcell reference budget")
    # Каждая опора принадлежит своему свободному шагу. При единственном
    # шаге free_files может не быть, опора всё равно должна быть записана.
    steps = [*t.get("free_files", []), t["mode_files"]]
    _require(len(steps) == t["iteration"]["free"] == len(t["cell_files"])
             and all(identical(row["mode_files"][key], files[key])
                     for row, files in zip(t["cell_files"], steps, strict=True)
                     for key in ("used_n", "used_p", "used_U")), "modular subcell centre inputs")


def verify_cell_plan(t):
    op, a, plan, env = t["operator"], t["axes"], t["plan"], t["environment"]
    requested = candidate_limit(t)
    level, order = op["cell_level"], op["guard_order"]
    z, e, k, pad = a["nz"], a["ne"], a["nk"], plan["pad"]
    workers = env["julia_threads"]
    resonance = op.get("cell_rule") == "resonance"
    _require(type(level) is int and 2 <= level <= 8 and type(order) is int and 2 <= order <= 64
             and (op.get("cell_rule", "fejer2") in ("fejer2", "edge_cubic") or
                  (resonance and op.get("quadrature") == "adaptive" and level >= 5 and op.get("cell_moments") is True)),
             "modular cell plan selection")
    _require(type(workers) is int and workers > 0 and min(z, e) >= 2 and k > 0, "modular cell workers")
    pairs = z*(z+1)//2
    slots = min(workers, max(e, pairs)*k)
    span = e+2*pad
    fft = _fft_size(2*(e+pad)-1)*(pairs*k+slots+1)
    q = 2*order
    scratch = slots*(4*z*z+32*z+16)+8*q*q+32*q
    contour = 16*(z*z*(e+span)*k+fft+scratch)+1024*(slots+1)
    extra = contour+36*(16*z*z+8*(z+1))*e*k+16*e*k+128*(1 << level)**2+2**20
    cell = dict(level=level, guard_order=order, max_nodes=(1 << level)-1, max_complex=6*order,
                max_real=1+sum((2 << j)-2 for j in range(2, level+1)),
                extra_bytes=extra, rule=op.get("cell_rule", "fejer2"), check="split_gauss_7_16")
    disk = 16*plan["matrix"]
    if "cell_moments" in op:
        _require(op["cell_moments"] is True, "modular cell moment selection")
        moments = 28*16*z*z*e*k+32*e*k+128*k*(1+level)+16*z*z
        extra += moments
        disk += 8*plan["matrix"]+16*e*k+2**14
        cell.update(cell_moments=True, moment_bytes=moments, extra_bytes=extra)
    rows = t["cell_files"]
    count = t["iteration"]["free"]
    subcells = "offgrid" in t["request"]
    _require(subcells == ("offgrid" in op) == ("offgrid" in plan), "modular subcell plan selection")
    audit = support_mode(t)
    if resonance:
        capacity, reserve = candidate_plan(z, e, k, cell_candidate_limit=requested)
        extra += reserve
        cell.update(candidate_capacity=capacity, candidate_bytes=reserve, extra_bytes=extra,
                    max_real=1+5*(1 << (level-1)))
        _require(identical(plan["matrix"], 16*z*z*e*k), "modular cell panel matrix")
    if audit:
        support = 64*(z+1)*e*k+2**20
        extra += support
        cell.update(cell_support=op["cell_support"], support_bytes=support, extra_bytes=extra)
        if op["cell_support"] == "refine":
            nodes, pilot = pilot_plan(z, e, k, level, cell["candidate_capacity"])
            extra += pilot
            cell.update(pilot_nodes=nodes, pilot_bytes=pilot, extra_bytes=extra)
            _require(identical(plan["cell"], cell), "modular cell pilot plan")
    _require(identical(plan["cell"], cell), "modular cell plan or memory")
    logs = 0
    if resonance or subcells:
        _, saved, logs = cell_storage(t)
        if subcells:
            _subcell_plan(t)
            disk = saved
    if audit or subcells or "cell_candidate_limit" in op:
        support_budget(t, extra, logs)
    _require(env["required_memory_bytes"] >= plan["required_bytes"] >= t["storage"]["required_bytes"]+extra+3*logs,
             "modular cell plan or memory")
    expected = list(range(1, count+1)) if t["request"].get("save_free", False) else [count]
    _require(type(rows) is list and identical([row["step"] for row in rows], expected)
             and env["required_disk_bytes"] >= disk*len(rows)+2*logs, "modular cell files or disk")


def _mass_file(root, label, record, axes):
    z = axes["nz"]
    shape = [z, z, axes["ne"], axes["nk"]]
    edge = label in _EDGES
    _require(type(record) is dict and record.keys() == {"shape", "element", "sha256"}
             and identical(record["shape"], shape[2:] if edge else shape)
             and record["element"] == ("Float64" if edge else "ComplexF64"), "modular cell mass axes "+label)
    return _array(root, label, record, "little")


def _distance(t, files, direct):
    """Сначала модуль разности на каждой ячейке, затем интеграл."""
    a = t["axes"]
    z, ne = a["nz"], a["ne"]
    current = np.zeros(z+1)
    kinetic, sources = np.zeros((3, 3)), np.zeros((3, 3))
    charge = 0.
    empty = 0
    block = max(1, 2**16//z**2)

    def pair(data, n, p, sl, ring):
        return dict(n=data[n][:, :, sl, ring], p=data[p][:, :, sl, ring])

    for k, wk in enumerate(a["wk"]):
        weight = a["spin"]*a["step"]*wk/(2*math.pi)
        width = False
        for start in range(0, ne, block):
            sl = slice(start, min(start+block, ne))

            x, y = (pair(data, "L", "P", sl, k) for data in (files, direct))
            _change(kinetic, x, y, wk)
            _change(sources, *(pair(data, "fresh_n", "fresh_p", sl, k) for data in (files, direct)), wk)
            if not width:
                width = np.any(files["used_n"][:, :, sl, k]+files["used_p"][:, :, sl, k])
            diagonal = (x["n"]-y["n"]).real.diagonal(axis1=0, axis2=1)
            charge += weight*abs(diagonal).sum()/a["target_dimless"]
            delta = files["face_current"][:, sl, k]-direct["face_current"][:, sl, k]
            current += weight*a["current_scale"]*abs(delta).sum(axis=1)
        empty += int(not width)

    def norm(row):
        return math.sqrt(row[0]/max(row[1], row[2], np.finfo(float).tiny))

    return dict(profile=float(charge), current=float(current.max()), L=norm(kinetic[0]), P=norm(kinetic[1]),
                wn=norm(sources[0]), wp=norm(sources[1]), width=norm(sources[2])), empty


def _compare_mass(actual, mass, guard):
    for key in ("guard_error", "minimum_psd", "hermitian_error"):
        _gap(guard[key], actual[key], "cell guard "+key, _MATRIX)
    for key in ("mass_error", "green_error"):
        _gap(mass[key], actual[key], "cell integral "+key, _MATRIX)
    peak, measured = mass["peak"], actual["peak"]
    _gap(peak["value"], measured["value"], "cell peak", _MATRIX)
    _require(all(peak[k] == measured[k] for k in ("e", "k")), "modular cell peak position")


def centre_operator(t):
    """Прямые центры на той же сетке, включая все подцентры при дроблении."""
    op = dict(t["operator"], quadrature="centres")
    for key in ("cell_level", "guard_order", "cell_rule", "cell_moments", "cell_support", "cell_candidate_limit"):
        op.pop(key, None)
    return op


def cell_centre(root, t, i, read_arrays):
    """Прочитать подписанную опору центра свободного шага i в его каталоге."""
    area = root/"cell"
    centre = area/"centres"
    saved = t["cell_files"]
    pos = i-1 if "free_files" in t else 0
    _require(type(i) is int and i >= 1 and type(saved) is list and pos < len(saved)
             and identical(saved[pos]["step"], i) and area.is_dir() and not area.is_symlink()
             and centre.is_dir() and not centre.is_symlink(), "modular cell centre directory or step")
    record = saved[pos]
    _require(record["metrics"].keys() == t["metrics"].keys() and record["channels"].keys() == t["channels"].keys(),
             "modular cell file record")
    metric_header(record["metrics"])
    point = dict(t, operator=centre_operator(t),
                 **{k: record[k] for k in ("mode_files", "metrics", "channels", "window")})
    direct = read_arrays(centre, point)
    _require({p.name for p in centre.iterdir()} == {k+".bin" for k in direct}
             and all(identical(record["mode_files"][key], t["mode_files"][key])
                     for key in ("used_n", "used_p", "used_U")), "modular cell changed centre input")
    verify_cell_centre(t, t["checks"][i-1], direct, record)
    return point, direct


def _subcentre_probes(t, result, point, direct, files, info, low, high, moments):
    """По обе стороны исходного центра у μ сверить прямой отклик, средние и дуги.

    Пики из основной выборки сохраняются. Недостающие срезы обрабатываем
    отдельно с теми же ограничениями памяти и работы на один вызов.
    """
    from .modular_cell_contour import verify_cell_contour_groups
    from .modular_cell_green import verify_cell_green_groups
    from .modular_green import verify_green

    a, s = t["axes"], t["operator"]["offgrid"]
    _require(type(s) is int and s in (3, 5) and a["ne"] % s == 0 and t["shift"] % s == 0,
             "modular subcell Green axes")
    centre = min(range(s//2, a["ne"], s), key=lambda e: abs(a["en"][e]-t["mu"]))
    probes = [(centre-1, 0), (centre+1, 0)]
    report = {"index_base": 0, "centre": centre, "positions": probes}
    for key in ("centre_samples", "samples", "contour_samples"):
        done = {(row["e"], row["k"]) for row in result[key]["samples"]}
        missing = [pair for pair in probes if pair not in done]
        if not missing:
            continue
        if key == "centre_samples":
            extra = verify_green(point, direct, samples=missing)
        elif key == "samples":
            extra = verify_cell_green_groups(t, files, info["nodes"], info["weights"], missing, moments=moments)
        else:
            extra = verify_cell_contour_groups(t, files, low, high, samples=missing, moments=moments)
        _require([(r["e"], r["k"]) for r in extra["samples"]] == missing, "modular subcell Green positions")
        report[key] = extra
    return report


def verify_cells(root, t, files, i, read_arrays, *, kernels=None, green=False, parent=False):
    """Проверить привязку к входу, две дуги и прямой выход одного свободного шага."""
    area = root/"cell"
    audit = support_mode(t)
    resonance = t.get("operator", {}).get("cell_rule") == "resonance"
    if t.get("operator", {}).get("quadrature", "centres") != "adaptive":
        _require(not resonance and "cell_files" not in t and not area.exists() and not area.is_symlink(),
                 "modular unexpected cell data")
        return None
    refine = t["operator"].get("cell_support") == "refine"
    expected = {"low.bin", "high.bin", "centres"}
    fields = {"step", "mode_files", "metrics", "channels", "window", "low", "high"}
    if "cell_moments" in t["operator"]:
        _require(t["operator"]["cell_moments"] is True, "modular cell moment selection")
        expected.update(key+".bin" for key in _MATRICES | _EDGES)
        fields.add("moments")
    if audit:
        expected.update(key+".bin" for key in EXTREMA)
        fields.add("support")
    if refine:
        fields.add("pilot")
        expected.update(("pilot_candidates.bin", "pilot_values.bin"))
    _require(area.is_dir() and not area.is_symlink() and {p.name for p in area.iterdir()} == expected,
             "modular cell directory")
    point, direct = cell_centre(root, t, i, read_arrays)
    record = t["cell_files"][i-1 if "free_files" in t else 0]
    _require(record.keys() == fields, "modular cell file record")
    low, high = (_mass_file(area, key, record[key], t["axes"]) for key in ("low", "high"))
    row = t["checks"][i-1]
    info = row["cell"]
    _require(audit == ("support" in info) and refine == ("refinement" in info),
             "modular cell support witness")
    moments = None
    _require(resonance == ("panels" in info) and (not resonance or "moments" in record),
             "modular cell panel witness")
    if "moments" in record:
        saved = record["moments"]
        _require(type(saved) is dict and saved.keys() == _MATRICES | _EDGES, "modular cell moment manifest")
        moments = {name: _mass_file(area, name, meta, t["axes"]) for name, meta in saved.items()}
        checked = verify_moments(t, files, low, high, moments, info["history"][-1]["moments"],
                                 rows=info["rows"], direct=direct)
    retained = None
    if refine:
        from .modular_cell_refinement import verify_pilot

        pilot, retained = verify_pilot(t, area, record["pilot"], low, high, moments, direct, info)
    if resonance:
        from .modular_cell_candidates import verify_candidates

        candidates = verify_candidates(t, low, high, moments, info["panels"], retained=retained)
    if audit:
        from .modular_cell_envelope import verify_cell_envelope

        arrays = read_extrema(area, record["support"], t["axes"])
        support = verify_cell_envelope(t, files, low, high, moments, direct, arrays, info)
        _require(type(support["verification"]) is bool and support["coverage_verified"] is False,
                 "modular cell support verification")
        failed = support_failures(info["support"])
        if parent:
            parent_check = {"step": i, "verification": support["verification"], "support_failures": failed,
                            "coverage_verified": False}
            if refine:
                parent_check["pilot_verified"] = pilot["verification"] and candidates["verification"]
            return parent_check
    if parent:
        return None
    _require(kernels is not None, "modular cell kernel witness")
    direct_result = replay(point, direct)
    sc = scatter(point, direct, kernels)
    actual = verify_cell_mass(t, files, low, high)
    reference = verify_cell_mass(point, direct, low, high)
    guard = info["guard"]
    _compare_mass(actual, info["history"][-1]["mass"], guard)
    _compare_mass(reference, info["centre_mass"], guard)
    _gap(guard["scale"], np.linalg.norm(projector(t)), "cell baseline", _MATRIX)
    error, empty = _distance(t, files, direct)
    _require(guard["empty_rings"] == empty and guard["weak"] == count_weak_cells(t, files, high),
             "modular cell width")
    keys = ("used", "fresh", "field_plus_used", "field_plus_fresh", "energy_continuity", "seam_power")
    energy = info["energy"]
    error["power"] = max(abs(energy["balance"][key]-direct_result["metrics"][key]) for key in keys)
    error["channel"] = max(abs(power-sc["channels"][key]["power"]) for key, power in energy["powers"].items())
    for key, value in error.items():
        limit = dict(current=_CURRENT, power=_POWER, channel=_POWER, profile=_NUMBER).get(key, _MATRIX)
        _gap(info["direct"][key], value, "cell versus centres "+key, limit)
    result = dict(status="checked", step=i, level=info["level"], reason=info["reason"], gates=info["gates"],
                  coverage_verified=False, checked_arrays=14, mass=actual, direct_mass=reference,
                  difference=error, centre_I=direct_result["metrics"]["I"], centre_J=direct_result["mean_current_A_cm2"],
                  centre_failures=direct_result["diagnostic_failures"]+sc["pair_failures"],
                  centre_fresh_relative=sc["fresh_relative"], weak=guard["weak"], empty_rings=empty)
    if "offgrid" in t["operator"]:
        result["centre_power_W_cm2"] = direct_result["metrics"]["fresh"]
        if joint_la(t):
            acoustic = sc["channels"]["acoustic"]
            result["centre_la_power_W_cm2"] = acoustic["power"]
            result["centre_la_pair_power_W_cm2"] = acoustic["pairs"]["power"]
    if moments is not None:
        result.update(moments=checked, checked_arrays=14+len(moments))
    if resonance:
        result["candidates"] = candidates
    if audit:
        result.update(support=support, support_failures=failed, checked_arrays=result["checked_arrays"]+len(arrays))
    if refine:
        result.update(refinement=pilot, checked_arrays=result["checked_arrays"]+2)
    if green:
        from .modular_cell_contour import verify_cell_contour_groups
        from .modular_cell_green import verify_cell_green, verify_cell_green_groups
        from .modular_green import verify_green

        result["centre_samples"] = verify_green(point, direct)
        if moments is None:
            result["samples"] = verify_cell_green(t, files, info["nodes"], info["weights"])
            result["contour_samples"] = verify_cell_contour_groups(t, files, low, high)
        else:
            samples = checked["samples"]
            result["samples"] = verify_cell_green_groups(t, files, info["nodes"], info["weights"], samples,
                                                          moments=moments)
            result["contour_samples"] = verify_cell_contour_groups(t, files, low, high,
                                                                  samples=samples, moments=moments)
        if "offgrid" in t["operator"]:
            result["subcentre_samples"] = _subcentre_probes(t, result, point, direct, files, info, low, high, moments)
    return result
