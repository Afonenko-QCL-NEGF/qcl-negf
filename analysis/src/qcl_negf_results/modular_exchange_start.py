"""Обмен заполнением при неизменной ширине на первом свободном шаге БДД."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _EPS, _require, _same
from .equilibrium_bdd_checkpoint import _digest, identical
from .equilibrium_bdd_measurement import _array
from .equilibrium_bdd_replay import _MATRIX, _NUMBER, _gap
from .modular_models import INELASTIC_BDD_IDS

_INPUT = ("used_n", "used_p")
_OUTPUT = ("L", "P")
_COPIES = (*_INPUT, *_OUTPUT)
_NUMBERS = {"fraction", "number", "holes", "a", "b", "delta_n", "delta_p", "mu", "sheet_error"}
_FIELDS = _NUMBERS | {"version", "files", "U", "source_sha256", "nodes", "weights", "same_rule"}
_LABEL = "modular exchange_start "


def exchange_cost(t):
    """Разовая стоимость сверх плана Solver, независимо от числа свободных шагов."""
    req, p = t.get("request", {}), t.get("plan", {})
    on = "start_exchange" in req
    _require(on == ("exchange_start" in t) == ("exchange_start" in p)
             and "exchange_start" not in req and "start_exchange" not in t and "start_exchange" not in p
             and all(not {"exchange_start", "start_exchange"}.intersection(t.get(k, {}))
                     for k in ("iteration", "operator", "storage")), _LABEL+"markers")
    if not on:
        return 0, 0
    a = t["axes"]
    nz, ne, nk = (a[k] for k in ("nz", "ne", "nk"))
    _require(type(req["start_exchange"]) is float and 0. < req["start_exchange"] < 1.
             and "joint_la" in p and "la_sampling" in p and "cell" in p
             and all(type(n) is int and n > 0 for n in (nz, ne, nk)), _LABEL+"option")
    matrix = 16*nz*nz*ne*nk
    ram, disk = 4*matrix+2**20+512*nz+32*ne, 4*matrix+2**16
    _require(max(ram, disk) < 2**63 and identical(p["matrix"], matrix)
             and identical(p["exchange_start"], dict(version=1, extra_bytes=ram, disk_bytes=disk)),
             _LABEL+"plan")
    return ram, disk


def _controls(t, *, origin):
    req, op, it = (t[k] for k in ("request", "operator", "iteration"))
    free = req.get("free", 1)
    _require(t["model"]["id"] == req["model"] in INELASTIC_BDD_IDS
             and t["model"]["representation"] == "bdd_coordinates" and t["model"]["covariance"] == "D"
             and type(t["shift"]) is int and t["shift"] != 0
             and type(req["shift"]) is int and type(req.get("offgrid")) is int and req["offgrid"] in (3, 5)
             and identical(req["offgrid"], op["offgrid"]) and identical(t["shift"], req["shift"]*op["offgrid"])
             and op["backend"] == req.get("backend", "band") == "band"
             and op["dispersion"] == req.get("dispersion", "causal") == "causal"
             and op["quadrature"] == req["quadrature"] == "adaptive"
             and op["la_sampling"] == req["la_sampling"] == "resolved"
             and it.get("accelerator", "none") == req.get("accelerator", "none") in ("none", "diagonal")
             and it["check_pairs"] is True and req.get("check_pairs", True) is True
             and identical(req.get("history", 0), 0) and req.get("save_free") is True
             and it["prepare"] == req.get("prepare", "none") == "none"
             and identical(req.get("steps", 0), 0) and identical(it["steps"], 0) and t["preparation"] == []
             and type(free) is int and 1 <= free <= (1 if origin else 1050) and identical(it["free"], free)
             and len(t["checks"]) == len(t["cell_files"]) == len(t["free_files"])+1 == free
             and (("start_exchange" not in req) if origin else
                  (t.get("restart_mode") == "used"
                   and not {"seed_factor", "start_fraction", "group_start", "phase_start"} & req.keys())),
             _LABEL+"field, source or free steps")


def _measure(t, record):
    nodes, weights = record["nodes"], record["weights"]
    op = t["operator"]
    limit = op["cell_level"]
    _require(type(nodes) is list and type(weights) is list and len(nodes) == len(weights)
             and type(limit) is int and 2 <= limit <= 8 and 3 <= len(nodes) <= 2**limit-1
             and all(type(x) is float and -.5 < x < .5 for x in nodes)
             and all(x < y for x, y in zip(nodes[:-1], nodes[1:], strict=True))
             and all(type(w) is float and 0. < w <= 1. for w in weights)
             and abs(math.fsum(weights)-1.) < 2.e-13, _LABEL+"measure")
    if op.get("cell_rule") == "resonance":
        # По одному отсутствующему концу на каждую открытую панель.
        panels = 2**limit-len(nodes)
        _require(limit >= 5 and 3 <= panels <= 2**limit//4 and panels % 2, _LABEL+"resonance count")
    else:
        from .modular_cell_history import _cell_rule

        _require((len(nodes)+1) & len(nodes) == 0, _LABEL+"base count")
        rule = _cell_rule(len(nodes).bit_length(), op.get("cell_rule", "fejer2"))
        _require(all(abs(x-u) <= 8*_EPS and abs(w-v) <= 8*_EPS
                     for x, w, (u, v) in zip(nodes, weights, rule, strict=True)), _LABEL+"base measure")


def _source(t, w, old):
    _controls(old, origin=True)
    for key in ("shift", "axes", "operator", "model", "kernel_witness", "inherited_kernels", "la_pairs"):
        _require(identical(old[key], t[key]), _LABEL+"source "+key)
    _require(old["iteration"].get("accelerator", "none") == t["iteration"].get("accelerator", "none")
             and identical(old["mu"], w["mu"]) and identical(old["mode_files"]["used_U"], w["U"])
             and all(identical(old["mode_files"][name], w["files"][name]) for name in _COPIES)
             and all(identical(old["checks"][0]["cell"][k], w[k]) for k in ("nodes", "weights")),
             _LABEL+"source signature")


def _entry(t, key, entry):
    a = t["axes"]
    z = a["nz"]
    shape = [z] if key == "used_U" else [z, z, a["ne"], a["nk"]]
    element = "Float64" if key == "used_U" else "ComplexF64"
    _require(isinstance(entry, dict) and entry.keys() == {"shape", "element", "sha256"}
             and identical(entry["shape"], shape) and entry["element"] == element, _LABEL+"record "+key)
    _digest(entry["sha256"])


def _read(folder, t, records, keys):
    _require(folder.is_dir() and not folder.is_symlink(), _LABEL+"directory")
    result = {}
    for key in keys:
        entry = records[key]
        _entry(t, key, entry)
        _require(not (folder/(key+".bin")).is_symlink() and (folder/(key+".bin")).is_file(), _LABEL+"file "+key)
        result[key] = _array(folder, key, entry, "little")
    return result


def _blocks(t):
    a = t["axes"]
    chunk = max(1, 2**16//a["nz"]**2)
    for k in range(a["nk"]):
        for start in range(0, a["ne"], chunk):
            yield (slice(None), slice(None), slice(start, start+chunk), k)


def _diagonal(matrix):
    d = matrix.diagonal(axis1=0, axis2=1)
    _require(not np.any(d.imag) and np.all(d.real >= 0.) and np.count_nonzero(d) == np.count_nonzero(matrix),
             _LABEL+"nonnegative diagonal injection")
    return d.real


def _redistribute(n, p, a, b):
    """Меньшую ветвь считаем напрямую, большую восстанавливаем из Γ."""
    gamma = n+p
    left, right = (1.-a)*n+b*p, (1.-b)*p+a*n
    smaller = left <= right
    x = np.where(smaller, left, gamma-right)
    y = np.where(smaller, gamma-left, right)
    correct = (x+y) != gamma
    x = np.where(correct & smaller, gamma-y, x)
    y = np.where(correct & ~smaller, gamma-x, y)
    return np.where(gamma == 0., n, x), np.where(gamma == 0., p, y)


def _inputs(t, w, before, after):
    maxima = [0., 0.]
    for sl in _blocks(t):
        n, p, x, y = (_diagonal(f[key][sl]) for f in (before, after) for key in _INPUT)
        _require(np.array_equal(n+p, x+y), _LABEL+"width")
        expected = _redistribute(n, p, w["a"], w["b"])
        for i, (key, actual, wanted) in enumerate(zip(_INPUT, (x, y), expected, strict=True)):
            # Вне диагоналей и в мнимых частях сохраняются в том числе знаки нулей.
            origin = before[key][sl]
            compare = origin.copy()
            ix = np.arange(origin.shape[0])
            compare.real[ix, ix, :] = wanted.T
            _require(np.array_equal(after[key][sl].real.view("<u8"), compare.real.view("<u8"))
                     and np.array_equal(after[key][sl].imag.view("<u8"), compare.imag.view("<u8")),
                     _LABEL+"first "+key)
            maxima[i] = max(maxima[i], float(actual.max()), float((n, p)[i].max()))

    changes = {}
    for key, name, maximum in zip(_INPUT, ("delta_n", "delta_p"), maxima, strict=True):
        _require(maximum > 0., _LABEL+"empty "+key)
        totals = np.zeros(3)
        for sl in _blocks(t):
            x, y = (f[key][sl].diagonal(axis1=0, axis2=1).real for f in (before, after))
            for i, value in enumerate((x, y, x-y)):
                v = (value/maximum).ravel(order="C")
                totals[i] = np.add.accumulate(np.r_[totals[i], v*v])[-1]
        delta = math.sqrt(float(totals[2]/max(totals[0], totals[1])))
        _require(min(delta, w[name]) > 128*_EPS, _LABEL+"indistinguishable "+key)
        _require(identical(w[name], delta), _LABEL+name)
        changes[name] = delta
    return changes


def _profile(axes, profile, matrix, k):
    weight = axes["spin"]*axes["wk"][k]*axes["step"]/(2*math.pi*axes["target_dimless"])
    diagonal = matrix.diagonal(axis1=0, axis2=1).real
    # Новый блок начинается с достигнутых по каждому слою сумм.
    # Сначала по энергии, затем по кольцам, масштаб до суммирования.
    profile[:] = np.add.accumulate(np.vstack((profile, weight*diagonal)), axis=0)[-1]


def _norms(x):
    """Масштабировать срезы по отдельности, в том числе в хвостах."""
    scale = np.max(np.abs(x), axis=(0, 1))
    _require(np.isfinite(scale).all(), _LABEL+"finite scaled norm")
    divisor = np.where(scale > 0., scale, 1.)
    return scale*np.sqrt(np.sum((np.abs(x)/divisor)**2, axis=(0, 1)))


def _response(t, w, before, after):
    """Сравнение на одной паре файлов. При смене меры невязка лишь описательная."""
    a, b = w["a"], w["b"]
    profiles = np.zeros((4, t["axes"]["nz"]))
    norms = np.zeros((2, 3))
    maximum = np.zeros(2)
    for sl in _blocks(t):
        l0, p0, l1, p1 = (f[key][sl] for f in (before, after) for key in _OUTPUT)
        for i, block in enumerate((l0, p0, l1, p1)):
            scale = np.abs(block).max(axis=(0, 1))
            defect = np.abs(block-block.swapaxes(0, 1).conj()).max(axis=(0, 1))
            _require(np.all(defect <= _MATRIX*scale), _LABEL+"Hermitian response")
            _profile(t["axes"], profiles[i], block, sl[-1])
        for i, (actual, expected) in enumerate(((l1, (1.-a)*l0+b*p0), (p1, a*l0+(1.-b)*p0))):
            x, y, d = (_norms(block) for block in (actual, expected, actual-expected))
            maximum[i] = max(maximum[i], float(np.max(d/np.maximum(1., np.maximum(x, y)))))
            for j, v in enumerate((x, y, d)):
                norms[i, j] = math.hypot(norms[i, j], *v)
    relative = [float(d/max(x, y)) if max(x, y) else 0. for x, y, d in norms]
    _require(np.isfinite(profiles).all() and np.isfinite(norms).all(), _LABEL+"finite response")
    profile = float(np.abs(profiles[2]-((1.-a)*profiles[0]+b*profiles[1])).sum())
    return profiles, dict(relative_L=relative[0], relative_P=relative[1],
                          max_block_L=float(maximum[0]), max_block_P=float(maximum[1]),
                          profile_error=profile)


def _linearity(errors, *, changed=False):
    if changed:
        return ["measure_changed"]
    failures = [key for key in _OUTPUT if max(errors["relative_"+key], errors["max_block_"+key]) > _MATRIX]
    if abs(errors["number_error"]) > _NUMBER:
        failures.append("number")
    if errors["profile_error"] > _NUMBER:
        failures.append("profile")
    return failures


def _sheet(w, row, profiles, old):
    """Вычислить обе доли по сохранённым выходам до обмена."""
    number, holes, after = (math.fsum(profile) for profile in profiles[:3])
    total = number+holes
    _require(0. < number and 0. < holes and math.isfinite(total), _LABEL+"positive charge")
    a, b = w["fraction"]*(holes/total), w["fraction"]*(number/total)
    for key, value in (("number", number), ("holes", holes), ("a", a), ("b", b)):
        _same(w[key], value, _LABEL+key)
    _gap(w["number"], number, _LABEL+"source number", _NUMBER)
    _gap(row["profile"], profiles[2], _LABEL+"first profile", _NUMBER, summed=True)
    _gap(row["metrics"]["I"], after, _LABEL+"first number", _NUMBER)
    if old is not None:
        _require(identical(old["checks"][0]["metrics"]["I"], w["number"]), _LABEL+"source I")
        _gap(old["checks"][0]["profile"], profiles[0], _LABEL+"source profile", _NUMBER, summed=True)
    error = after-number
    _gap(w["sheet_error"], error, _LABEL+"measured sheet", _NUMBER)
    return dict(number=number, holes=holes, a=a, b=b, number_error=error)


def _centres(area, t, w, prior, old):
    def direct(folder, point):
        record = point["cell_files"][0]
        first = point["free_files"][0] if point["free_files"] else point["mode_files"]
        _require(identical(record["step"], 1) and all(identical(first[key], record["mode_files"][key])
                 for key in (*_INPUT, "used_U")), _LABEL+"centre input")
        return _read(folder/"cell"/"centres", point, record["mode_files"], _OUTPUT)

    profiles, errors = _response(t, w, direct(prior, old), direct(area, t))
    n, h, actual = (math.fsum(profile) for profile in profiles[:3])
    for point, number in ((old, n), (t, actual)):
        _gap(point["cell_files"][0]["metrics"]["I"], number, _LABEL+"centre number", _NUMBER)
    # a,b сохраняют число на интегральной мере F. В центрах ожидается
    # другой лист, и его изменение само по себе отказа не даёт.
    errors.update(number_error=actual-((1.-w["a"])*n+w["b"]*h), sheet_change=actual-n)
    failed = _linearity(errors)
    return dict(**errors, comparison_verified=not failed, diagnostic_failures=failed)


def _record(t, w, first):
    _require(isinstance(w, dict) and w.keys() == _FIELDS and identical(w["version"], 1)
             and all(type(w[key]) is float and math.isfinite(w[key]) for key in _NUMBERS)
             and type(w["same_rule"]) is bool and isinstance(w["files"], dict) and w["files"].keys() == set(_COPIES)
             and identical(w["fraction"], t["request"]["start_exchange"])
             and identical(w["source_sha256"], t.get("previous_sha256"))
             and identical(w["mu"], t["mu"]) and identical(w["U"], first["used_U"]), _LABEL+"record")
    _digest(w["source_sha256"])
    total = w["number"]+w["holes"]
    _require(min(w["number"], w["holes"], w["a"], w["b"]) > 0. and math.isfinite(total)
             and identical(w["a"], w["fraction"]*(w["holes"]/total))
             and identical(w["b"], w["fraction"]*(w["number"]/total)), _LABEL+"coefficients")
    _measure(t, w)
    row = t["checks"][0]
    _measure(t, row["cell"])
    same = all(identical(w[k], row["cell"][k]) for k in ("nodes", "weights"))
    _require(w["same_rule"] is same and identical(w["sheet_error"], row["metrics"]["I"]-w["number"]),
             _LABEL+"first measure or sheet")


def verify_exchange_start(root, t, *, source=None, saved=None):
    """Воспроизвести C из описи F. При рестарте из C каталог дедушки не нужен."""
    folder = root/"exchange_start"
    ram, _ = exchange_cost(t)
    _require(not folder.is_symlink() and folder.exists() == bool(ram), _LABEL+"presence")
    if not ram:
        return None
    _controls(t, origin=False)
    w, row = t["exchange_start"], t["checks"][0]
    area = root/"free_1" if t["free_files"] else root
    first = t["free_files"][0] if t["free_files"] else t["mode_files"]
    _record(t, w, first)
    old = None
    if source is not None:
        prior, old = source
        _source(t, w, old)
    _require(folder.is_dir() and {p.name for p in folder.iterdir()} == {k+".bin" for k in _COPIES},
             _LABEL+"file set")
    before = _read(folder, t, w["files"], _COPIES)
    if saved is not None and not t["free_files"]:
        # _arrays уже проверил SHA файлов последнего (он же первый) шага.
        for key in (*_COPIES, "used_U"):
            _entry(t, key, first[key])
        after = saved
    else:
        after = _read(area, t, first, (*_COPIES, "used_U"))
    with np.errstate(under="ignore", invalid="raise", over="raise", divide="raise"):
        changes = _inputs(t, w, before, after)
        profiles, errors = _response(t, w, before, after)
        errors.update(_sheet(w, row, profiles, old))
        centres = _centres(area, t, w, prior, old) if old is not None else None
    changed = not w["same_rule"]
    failed = _linearity(errors, changed=changed)
    ok = not failed
    if centres is not None:
        failed.extend("centre_"+key for key in centres["diagnostic_failures"])
    return dict(**changes, **errors, centres=centres, fraction=w["fraction"], sheet_error=w["sheet_error"],
                source_sha256=w["source_sha256"], source_verified=old is not None, first_free_verified=True,
                same_rule=w["same_rule"], measure_changed=changed, comparison_verified=ok,
                diagnostic_failures=failed, coverage_verified=False)
