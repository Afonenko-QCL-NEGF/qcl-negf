"""Перераспределение заполнения двух компонент на первом входе в поле."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _EPS, _require
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_measurement import _array
from .modular_fill_start import _read_start, first_saved_input
from .modular_groups import _support, _validate_support
from .modular_models import DIAGONAL_BDD_IDS, kernel_scratch
from .modular_offgrid import _point_disk, offgrid_factor

_OPTIONS = {"a", "b", "sign", "fraction"}
_OVERLAP = {"start_fraction", "save_history", "radial_rule", "mass_near"}
_VECTORS = {"before", "base", "start", "H"}
_SCALARS = {"I_before", "I_base", "I_start", "amount", "capacity", "t", "group_error", "gamma_error"}
_INFO = _OPTIONS | _VECTORS | _SCALARS | {"extra_bytes", "groups", "labels"}
_TOL = 1.e-10


def _options(t):
    req, op, it, model = t["request"], t["operator"], t["iteration"], t["model"]
    q, ne = req["group_start"], t["axes"]["ne"]
    _require(type(q) is dict and q.keys() == _OPTIONS
             and all(type(q[k]) is int for k in ("a", "b", "sign"))
             and 1 <= q["a"] <= ne and 1 <= q["b"] <= ne and q["a"] != q["b"]
             and q["sign"] in (-1, 0, 1)
             and type(q["fraction"]) in (int, float) and 0. < q["fraction"] <= 1.,
             "modular group_start options")
    _require(model["id"] == req["model"] and model["id"] in DIAGONAL_BDD_IDS
             and model["representation"] == "bdd_coordinates" and model["covariance"] == "D"
             and op["backend"] == req.get("backend", "band") == "band"
             and op["dispersion"] == req.get("dispersion", "causal") == "causal"
             and op["quadrature"] == req.get("quadrature", "centres") == "centres"
             and it.get("accelerator", "none") == req.get("accelerator", "none") in ("none", "diagonal")
             and it["prepare"] == req.get("prepare", "none") in ("none", "charge", "transfer", "damped")
             and it["check_pairs"] is True and req.get("check_pairs", True) is True
             and req.get("offset", False) is False and identical(req.get("mass_order", 0), 0)
             and not _OVERLAP.intersection(req)
             and not {"fill_start", "history_window", "mass", "newton", "offset", "radial_files",
                      "cell_files", "external_used"}.intersection(t),
             "modular group_start operator or stage")
    _require(t.get("restart_mode") == "fresh" and "previous_sha256" in t
             and type(req["shift"]) is int and type(t["shift"]) is int and 0 < abs(t["shift"]) < ne
             and t["shift"] == offgrid_factor(t)*req["shift"] and t["voltage"] == t["shift"]*t["axes"]["step"],
             "modular group_start restart or shift")
    return dict(q, fraction=float(q["fraction"]))


def verify_group_plan(t):
    """Сверить надбавку к плану на фактической сетке, включая обе опоры offgrid."""
    p, env, a, storage = t["plan"], t["environment"], t["axes"], t["storage"]
    req = t["request"]
    _require("group_start" in req and "start_fraction" not in req and "group_start" in p
             and ("offgrid" in req) == ("offgrid" in p)
             and not {"history_window", "mass_near", "cell", "radial"}.intersection(p),
             "modular group_start plan selection")
    z, e, k = (a[x] for x in ("nz", "ne", "nk"))
    matrix = 16*z*z*e*k
    expected = dict(extra_bytes=2*matrix+8*z+8*e*(4*z*k+k+96)+1024,
                    disk_bytes=2*matrix+8*z+2**17+1024*e)
    _require(all(type(x) is int and x > 0 for x in (z, e, k))
             and all(identical(a[x], p[x]) for x in ("nz", "ne", "nk", "step"))
             and identical(p["matrix"], matrix) and identical(storage["matrix"], matrix)
             and identical(p["group_start"], expected)
             and all(type(x) is int and 0 < x < 2**63 for x in (
                 p["required_bytes"], p["kernel_bytes"], storage["required_bytes"],
                 env["required_disk_bytes"], env["required_memory_bytes"])),
             "modular group_start plan")
    anderson = p.get("anderson", {})
    required = p["required_bytes"]
    memory = required+expected["extra_bytes"]
    disk = _point_disk(t, p.get("offgrid"))+2*anderson.get("log_bytes", 0)+expected["disk_bytes"]
    _require(required >= storage["required_bytes"]+anderson.get("extra_bytes", 0)
             and memory == env["required_memory_bytes"] <= env.get("additional_safe_bytes", memory)
             and disk == env["required_disk_bytes"] <= env.get("available_disk_bytes", disk),
             "modular group_start memory or disk budget")
    return expected


def _base_plan(t, kernels):
    """Стоимость штатной полосной БДД до добавления стартовых массивов."""
    plan, storage, cfg = t["plan"], t["storage"], t["configuration"]
    z, e, k = (plan[key] for key in ("nz", "ne", "nk"))
    workers, d = t["environment"]["julia_threads"], abs(t["shift"])
    h, history = t["operator"]["periods"]//2, t["request"].get("history", 0)
    _require(type(workers) is int and workers > 0 and type(history) is int and 0 <= history <= 24
             and identical(plan["history"], history) and identical(storage["history"], history)
             and identical(plan["pad"], d*h) and identical(plan["classes"], d)
             and identical(plan["shift"], t["shift"]) and identical(plan["voltage"], t["voltage"])
             and identical(plan["periods"], 2*h+1) and identical(plan["modes"], 0),
             "modular group_start chain dimensions")
    lengths = sorted({e//d, (e+d-1)//d})
    # При дроблении ячеек добавляются классы, прежние буферы
    # переиспользуются. Число одновременных решателей не увеличивается.
    slots = min(workers, abs(t["request"]["shift"])*k)
    frames = [n+2*h for n in lengths]
    band = [16*(z*(k+12)+(42*n+23)*z*z+(12+6*n)*(z+2)**2) for n in frames]
    output = e*(48*z*z*k+8*k*(4*z+7)+32)
    chain = output+sum(band)+slots*(48*z*z*max(frames)+max(band))
    _require(identical(plan["lengths"], lengths) and identical(plan["chain_bytes"], chain),
             "modular group_start chain budget")
    kernel = sum(v.covariance.nbytes for v in kernels.values())
    scratch = kernel_scratch(z, k, workers, kernels, t["model"])
    _require(plan["kernel_bytes"] == kernel+scratch and type(storage["kernel_bytes"]) is int
             and storage["kernel_bytes"] >= kernel, "modular group_start kernel budget")
    fixed = (15+2*len(kernels)+4*history)*plan["matrix"]+16*z*z*(e+2*d*h)*k+8*e*k*(4*z+32)
    fixed += chain+plan.get("offgrid", {}).get("extra_bytes", 0)
    geometry = 16*z*z*(2*(cfg["periods"]//2)+1)**2*12+64*z*cfg["qz_nodes"]
    required = fixed+plan["kernel_bytes"]+geometry+2**20+plan.get("anderson", {}).get("extra_bytes", 0)
    _require(storage["required_bytes"] == fixed+storage["kernel_bytes"] and plan["required_bytes"] == required,
             "modular group_start base budget")


def _graph(t, kernels, info):
    """Проверить компоненты по ненулевым картам и полевым швам на всех кольцах."""
    a, saved = t["axes"], t["groups"]
    _require(kernels and kernels.keys() == t["kernel_witness"].keys() == t["channels"].keys()
             and all(v.probes is None and v.covariance.shape[:2] == (a["nz"], 1)
                     and np.all(v.covariance >= 0.) for v in kernels.values())
             and len(a["wk"]) == a["nk"] and all(0. < x < math.inf for x in a["wk"]),
             "modular group_start kernel measure")
    _base_plan(t, kernels)
    graph, plan, index, rings, support = _support(t, kernels)
    n = graph["groups"]
    _require(rings is None and graph["plan_matches"] and n == plan["groups"]
             and all(identical(saved[key], value) for key, value in graph.items())
             and identical(saved["sizes"], np.bincount(index).tolist())
             and identical(info["groups"], n) and identical(info["labels"], (index+1).tolist())
             and max(info["a"], info["b"]) <= n,
             "modular group_start components or labels")
    transfers = saved["transfers"]
    _require(type(transfers) is list and len(transfers) == len(support), "modular group_start support")
    for (row, _, _, _), other in zip(support, transfers, strict=True):
        _validate_support(other, row)
        _require(not row["active"] or row["mutual"], "modular group_start one-way transition")
        edges = a["ne"]-row["shift"] if row["active"] and row["shift"] else 0
        _require(identical(other["edges"], edges) and type(other["observed_edges"]) is int
                 and 0 <= other["observed_edges"] <= edges, "modular group_start edges")
    charges, errors = saved["charge"], saved["errors"]
    _require(type(charges) is list and len(charges) == n and all(type(x) is float and math.isfinite(x) for x in charges)
             and type(errors["I"]) is float and math.isfinite(errors["I"])
             and abs(math.fsum(charges)-t["metrics"]["I"]-errors["I"]) <=
             4.*n*_EPS*max(1., math.fsum(map(abs, charges))), "modular group_start final charge")
    for key in ("used_rows", "fresh_rows", "pair_rows"):
        row = errors[key]
        e = row["energy_index"]
        _require(type(e) is int and 1 <= e <= a["ne"] and identical(row["group"], int(index[e-1])+1),
                 "modular group_start collision peak")
    return index


def _ledger(info):
    """Проверить связность чисел в журнале даже у родителя без исходного нуля."""
    n = info["groups"]
    _require(all(type(info[k]) is float and math.isfinite(info[k]) for k in _SCALARS)
             and all(type(info[k]) is list and len(info[k]) == n and
                     all(type(v) is float and 0. <= v < math.inf for v in info[k]) for k in _VECTORS),
             "modular group_start numbers")
    for name in ("before", "base", "start"):
        total = info["I_"+name]
        _require(total >= 0. and abs(math.fsum(info[name])-total) <= _TOL*max(1., total)
                 and (name == "before" or abs(total-1.) <= _TOL), "modular group_start total "+name)
    before, base, start = info["before"], info["base"], info["start"]
    prior, amount, capacity = info["I_before"], info["amount"], info["capacity"]
    if abs(prior-1.) <= 1.e-14:
        _require(amount == capacity == 0. and prior == info["I_base"] and before == base,
                 "modular group_start neutral base")
    elif prior > 1.:
        _require(capacity == 0. and amount == (prior-1.)/prior, "modular group_start excess")
    else:
        _require(capacity > 0. and 1.-prior <= capacity*(1.+1.e-12)
                 and amount == -min(1., (1.-prior)/capacity), "modular group_start deficit")
    a, b = info["a"]-1, info["b"]-1
    sign, h, moved = info["sign"], info["H"], info["t"]
    _require(0. < moved == info["fraction"]*min(h[a], h[b])
             and base[a]+moved > base[a] and base[b]+moved > base[b],
             "modular group_start transfer")
    error = max(abs(start[j]-base[j]-(sign*moved if j == a else -sign*moved if j == b else 0.))
                for j in range(n))
    _require(error == info["group_error"] <= _TOL and 0. <= info["gamma_error"] <= 8*_EPS
             and ((sign == 0 and base == start and info["I_start"] == info["I_base"])
                  or (sign*(start[a]-base[a]) > 0. and sign*(base[b]-start[b]) > 0.)),
             "modular group_start direction or error")


def _diagonal(array, sl, k):
    x = array[:, :, sl, k]
    d = x.diagonal(axis1=0, axis2=1)
    _require(np.count_nonzero(x) == np.count_nonzero(d) and not d.imag.any()
             and np.all(d.real >= 0.), "modular group_start diagonal or sign")
    return d.real


def _width(files, fresh, info):
    """Покомпонентная проверка ширины. Не теряем нулевые и субнормальные хвосты."""
    z, _, ne, nk = files["n"].shape
    chunk, error = max(1, 2**16//(z*z)), 0.
    for k in range(nk):
        for i in range(0, ne, chunk):
            sl = slice(i, i+chunk)
            g = _diagonal(files["n"], sl, k)+_diagonal(files["p"], sl, k)
            _require(np.all(np.isfinite(g)), "modular group_start width")
            if fresh is None:
                continue
            ref = _diagonal(fresh["fresh_n"], sl, k)+_diagonal(fresh["fresh_p"], sl, k)
            delta = abs(g-ref)/np.maximum(ref, np.finfo(float).tiny)
            _require(np.all(delta <= info["gamma_error"]), "modular group_start changed width")
            error = max(error, float(delta.max()))
    if fresh is None:
        return None
    # При наличии и общей поправки, и переноса отчёт содержит максимум
    # ошибок двух состояний. Остальные случаи проверяются по одному файлу.
    _require(error == info["gamma_error"] or (info["amount"] != 0. and info["sign"] != 0),
             "modular group_start width error")
    return error


def _first(root, t, info, records, index, saved):
    initial = (t["preparation"] or t["checks"])[0]
    _require(abs(initial["metrics"]["I"]-info["I_start"]) <= _TOL
             and identical(initial["mu"], t["mu"]), "modular group_start first number or mu")
    first, direct = first_saved_input(t)
    if not direct:
        return None
    for name, metadata in records.items():
        _require(identical(first["used_"+name], metadata), "modular group_start first free "+name)
    a, single = t["axes"], len(t["checks"]) == 1
    _require(identical(first["L"]["shape"], [a["nz"], a["nz"], a["ne"], a["nk"]])
             and first["L"]["element"] == "ComplexF64", "modular group_start first L")
    area = root if single else root/"free_1"
    _require(area.is_dir() and not area.is_symlink(), "modular group_start first directory")
    l = saved["L"] if single and saved is not None else _array(area, "L", first["L"], "little")
    bins = np.zeros(info["groups"])
    for k, weight in enumerate(a["wk"]):
        factor = a["spin"]*weight*a["step"]/(2*math.pi*a["target_dimless"])
        # Сохраняем порядок сложения Solver для переносов в единицы ulp.
        trace = np.zeros(a["ne"])
        for i in range(a["nz"]):
            trace += l[i, i, :, k].real
        np.add.at(bins, index, factor*trace)
    maximum = float(max(abs(bins-info["start"])))
    _require(np.all(np.isfinite(bins)) and np.all(bins >= 0.) and maximum <= _TOL and
             (not single or (len(t["groups"]["charge"]) == len(bins) and
             max(abs(bins-t["groups"]["charge"])) <= _TOL)), "modular group_start first charges")
    i, j, sign = info["a"]-1, info["b"]-1, info["sign"]
    _require(not sign or (sign*(bins[i]-info["base"][i]) > 0. and sign*(info["base"][j]-bins[j]) > 0.),
             "modular group_start first direction")
    return maximum


def verify_group_start(root, t, kernels, *, source=None, saved=None):
    """Проверить старт и первый отклик. Без дедушки происхождение общей базы неизвестно."""
    folder, key = root/"group_start", "group_start"
    _require(all(key not in t.get(k, {}) for k in ("operator", "iteration")), "modular group_start leakage")
    if key not in t.get("request", {}):
        _require(key not in t and key not in t.get("plan", {}) and not folder.exists() and not folder.is_symlink(),
                 "unexpected modular group_start")
        return None
    options = _options(t)
    plan = verify_group_plan(t)
    witness = t.get(key)
    _require(type(witness) is dict and witness.keys() == {"files", "info"}, "modular group_start witness")
    info, records = witness["info"], witness["files"]
    _require(type(info) is dict and info.keys() == _INFO
             and all(identical(info[k], v) for k, v in options.items())
             and identical(info["extra_bytes"], plan["extra_bytes"]), "modular group_start info")
    index = _graph(t, kernels, info)
    _ledger(info)
    files = _read_start(folder, t, records, label=key)
    fresh = None
    if source is not None:
        old, fresh = source
        _require(old["shift"] == 0 and identical(old["mu"], t["mu"])
                 and identical(old["mode_files"]["fresh_U"], records["U"])
                 and identical(old["kernel_witness"], t["kernel_witness"]),
                 "modular group_start source, kernels, U or mu")
    width = _width(files, fresh, info)
    charges = _first(root, t, info, records, index, saved)
    from .modular_group_response import verify_group_response

    response = verify_group_response(t, fresh, files, info)
    return dict(**{k: v for k, v in info.items() if k != "labels"},
                source_verified=source is not None, previous_sha256=t["previous_sha256"], checked_arrays=len(files),
                first_free_verified=charges is not None, first_free_after_preparation=bool(t["preparation"]),
                first_charge_error=charges, final_gamma_error=width, response=response,
                graph_verified=True, convergence_assessed=False)
