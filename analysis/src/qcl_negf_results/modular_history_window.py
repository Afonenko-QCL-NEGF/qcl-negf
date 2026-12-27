"""Перенос окна Андерсона и независимое воспроизведение последней пробы."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _EPS, _require
from .equilibrium_bdd_chain import _fermi
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_measurement import _array
from .modular_anderson import _coefficients, _regularized

_ELEMENTS = 2**16
_KEYS = {"schema", "method", "compact", "packed", "completed", "inherited", "discarded", "scale", "files"}
_GROUPS = ("width", "n", "p")
_USED = ("used_n", "used_p", "used_U")
_TINY = np.finfo(float).tiny


def _float(x):
    return type(x) is float and math.isfinite(x)


def _layout(t):
    a, r, w = t["axes"], t["request"], t["history_window"]
    z, e, k = a["nz"], a["ne"], a["nk"]
    steps, depth, free = r["steps"], r["history"], r.get("free", 1)
    m = len(t["preparation"])
    compact = r.get("accelerator") == "diagonal"
    method = r.get("anderson", "fixed")
    _require(r["save_history"] is True and type(w) is dict and w.keys() == _KEYS
             and w["schema"] == "qcl-modular-history/v1" and w["compact"] is compact
             and w["method"] == method and method in ("joint", "joint_floor", "fixed")
             and ("anderson" not in r or method != "fixed")
             and r["prepare"] in ("thermal", "transfer", "charge", "damped")
             and all(type(i) is int and i > 0 for i in (z, e, k, steps, depth, free))
             and 2 <= depth <= 24 and 1 <= m <= steps and identical(w["completed"], m)
             and (free == 1 or r.get("save_free") is True) and len(t["checks"]) == free
             and all(identical(row["step"], i) and row["mode"] == r["prepare"]
                     and len(row["mixing"]["coeff"]) == min(i, depth)
                     for i, row in enumerate(t["preparation"], 1)), "modular history window controls")
    for i, row in enumerate(t["preparation"]):
        mix = row["mixing"]
        keys = {"coeff", "peak", "amount", "clipped"}
        if method != "fixed":
            keys.add("joint")
        elif mix.get("failure") is True:
            keys.add("failure")
        _require(mix.keys() == keys and type(mix["coeff"]) is list and all(map(_float, mix["coeff"]))
                 and _float(mix["peak"]) and _float(row["mu"]), "modular history window mixing fields")
        # У fixed в вытесненной части журнала нет исходных скалярных
        # произведений. Условия нормировки и отката проверяем и там.
        if method == "fixed":
            c, peak = mix["coeff"], mix["peak"]
            failed = mix.get("failure", False)
            _require(0. < peak and (not failed or peak == 1.)
                     and abs(math.fsum(c)-1.) <= 8*len(c)*_EPS*math.fsum(map(abs, c))
                     and (c == [0.]*(len(c)-1)+[1.] if failed or peak > 50. else peak == max(map(abs, c))),
                     "modular history window fixed coefficients")
            _require(type(mix["clipped"]) is int and 0 <= mix["clipped"] <= 2*e*k
                     and _float(mix["amount"]) and mix["amount"] >= 0. and (mix["clipped"] or mix["amount"] == 0.),
                     "modular history window clipping")
        if r["prepare"] == "thermal" and i:
            _require(row["metrics"]["dmu"] == abs(row["mu"]-t["preparation"][i-1]["mu"]),
                     "modular history window thermal dmu")
        elif r["prepare"] != "thermal":
            _require(identical(row["mu"], t["preparation"][0]["mu"]), "modular history window changed mu")
    inherited, discarded = w["inherited"], w["discarded"]
    resume = t.get("restart_mode") == "history"
    _require(type(inherited) is int and type(discarded) is int and 0 <= inherited < m and discarded >= 0
             and (inherited > 0) == resume == (discarded > 0) and discarded+steps+free <= 1050
             and (not resume or ("start_fraction" not in r and "previous_sha256" in t)),
             "modular history window counters")
    width = z if compact else z*(z+1)//2
    packed = 3*width*e*k+z
    _require(identical(w["packed"], packed), "modular history window packing")
    scale = w["scale"]
    _require(type(scale) is list and all(map(_float, scale)), "modular history window scales")
    if method == "fixed":
        _require(len(scale) == 5 and min(scale[:3]) >= 1.e-22 and scale[3] == 1.e-22
                 and scale[4] == .01*math.sqrt(z), "modular history window fixed scales")
    else:
        _require(not scale, "modular history window joint scales")
    return z, e, k, width, min(depth, m)


def _plan(t, layout):
    z, e, k, _, _ = layout
    p, r, env, w = t["plan"], t["request"], t["environment"], t["history_window"]
    h, packed = r["history"], w["packed"]
    _require(identical(p["history"], h) and identical(t["storage"]["history"], h)
             and all(identical(p[key], t["axes"][key]) for key in ("nz", "ne", "nk")),
             "modular history window plan dimensions")
    matrix = 16*z*z*e*k
    state = 8*z*e*k if w["compact"] else matrix
    extra = max(0, (2*h+1)*16*packed-4*h*matrix)
    extra += 3*state+8*(12*h*h+2*z*h+24*h+k+z*z+8*z)+2**17
    disk = 32*packed*min(h, r["steps"])
    # Обе опоры offgrid уже включены в storage.
    required = t["storage"]["required_bytes"]+extra
    required += sum(p.get(name, {}).get("extra_bytes", 0) for name in ("anderson", "radial", "cell"))
    _require(all(type(v) is int and 0 < v < 2**63 for v in (p["required_bytes"], t["storage"]["required_bytes"],
             env["required_memory_bytes"], env["required_disk_bytes"]))
             and identical(p["history_window"], dict(packed=packed, capacity=h, extra_bytes=extra, disk_bytes=disk))
             and env["required_memory_bytes"] >= p["required_bytes"] >= required
             and env["required_disk_bytes"] >= disk, "modular history window plan")


def _binary(area, key, record, shape, dtype="ComplexF64"):
    path = area/(key+".bin")
    _require(type(record) is dict and record.keys() == {"element", "shape", "sha256"}
             and identical(record["shape"], list(shape)) and record["element"] == dtype
             and path.is_file() and not path.is_symlink(), "modular history window binary "+key)
    return _array(area, key, record, "little")


def _window(root, t, size):
    area = root/"history"
    w = t["history_window"]
    records = w["files"]
    _require(type(records) is dict and records.keys() == {"residual", "trial"}
             and not area.is_symlink() and area.is_dir()
             and {p.name for p in area.iterdir()} == {"residual.bin", "trial.bin"},
             "modular history window directory")
    return tuple(_binary(area, name, records[name], (w["packed"], size)) for name in ("residual", "trial"))


def _first(root, t, files=None):
    a = t["axes"]
    z, e, k = a["nz"], a["ne"], a["nk"]
    free = t["request"].get("free", 1)
    if free > 1:
        _require(len(t["free_files"]) == free-1, "modular history window first step")
        records, area = t["free_files"][0], root/"free_1"
    else:
        if files is not None:
            for name in _USED:
                shape, dtype = ((z,), float) if name == "used_U" else ((z, z, e, k), complex)
                _require(isinstance(files[name], np.ndarray) and files[name].shape == shape
                         and files[name].dtype == np.dtype(dtype), "modular history window first "+name)
            return files
        records, area = t["mode_files"], root
    _require(area.is_dir() and not area.is_symlink(), "modular history window first directory")
    return {key: (_binary(area, key, records[key], (z,), "Float64") if key == "used_U"
                  else _binary(area, key, records[key], (z, z, e, k))) for key in _USED}


def _pieces(layout, residual, trial):
    z, ne, nk, width, m = layout
    # Порядок Julia по столбцам верхнего треугольника, затем E и k.
    if width == z:
        left = right = np.arange(z)
    else:
        right, left = np.tril_indices(z)
    batch = max(1, _ELEMENTS//max(width*m, z*z))

    def blocks(data, ring, first, count):
        result = []
        for g in range(3):
            base = ((g*nk+ring)*ne+first)*width
            result.append(data[base:base+count*width].reshape(count, width, m))
        return result

    for k in range(nk):
        for start in range(0, ne, batch):
            stop = min(ne, start+batch)
            r = blocks(residual, k, start, stop-start)
            v = blocks(trial, k, start, stop-start)
            yield k, slice(start, stop), left, right, r, v


def _check_width(residual, trial, scales):
    # Суммирование до вычитания и после вычитания даёт разные младшие
    # разряды. Общий масштаб учитывает исходную пару даже при малой ΔΓ.
    delta = [v*s for v, s in zip(residual, scales[:3], strict=True)]
    scale = np.full(delta[0].shape, _TINY)
    for value in (*delta, *trial):
        np.maximum(scale, np.abs(value), out=scale)
    for a, n, p in (delta, trial):
        _require((abs(a-n-p) <= (512*_EPS)*scale).all(), "modular history window inconsistent width")
    return delta


def _gram(block):
    # Эквивалент Re(R†R) без комплексной копии на всём окне.
    a = np.ascontiguousarray(block.reshape(-1, block.shape[-1]).T).view(np.float64)
    return a @ a.T


def _error(errors, key, actual, expected):
    _require(np.isfinite(actual).all() and np.isfinite(expected).all(), "modular history window finite "+key)
    diff = float(np.max(abs(actual-expected)))
    size = float(max(np.max(abs(actual)), np.max(abs(expected))))
    old_diff, old_size = errors.get(key, (0., 0.))
    errors[key] = (max(old_diff, diff), max(old_size, size))


def _state_errors(errors, *, strict=True):
    # Масштаб, как в Solver, относится ко всему массиву n, p или U.
    # Порядок обхода и границы порций на решение влиять не должны.
    result = {}
    for key, (diff, size) in errors.items():
        if diff > 128*_EPS+1.e-11*size:
            _require(not strict, "modular history window state "+key)
            result["mismatch"] = True
        result[key] = diff
    return result


def _clip(trial, c, z, left, right, compact, stats):
    packed = trial @ c
    # Разные BLAS могут изменить число собственных значений на границе
    # нуля. Считаем диапазон возможных срабатываний по целым матрицам.
    bound = 64*_EPS*(z+len(c))*np.linalg.norm(abs(trial) @ abs(c), axis=1)
    out = np.zeros((len(packed), z, z), complex)
    out[:, left, right] = packed
    out[:, right, left] = packed.conj()
    diag = np.arange(z)
    out[:, diag, diag] = out[:, diag, diag].real
    if compact:
        eig = packed.real
        out[:, diag, diag] = np.maximum(eig, 0.)
    else:
        eig = np.linalg.eigvalsh(out, UPLO="U")
        negative = eig[:, 0] < 0.
        if negative.any():
            val, vec = np.linalg.eigh(out[negative], UPLO="U")
            out[negative] = (vec*np.maximum(val, 0.)[:, None, :]) @ vec.conj().swapaxes(1, 2)
    smallest = eig.min(axis=1)
    stats["minimum"] += int(np.count_nonzero(smallest < -bound))
    stats["maximum"] += int(np.count_nonzero(smallest < bound))
    stats["count"] += int(np.count_nonzero(smallest < 0.))
    stats["amount"] += float(np.sum(np.minimum(eig, 0.)**2))
    stats["roundoff"] += z*float(bound @ bound)
    return out


def _metrics(rows, norms, u, scales, initial):
    peak = 0.
    for g, label in enumerate(("width", "wn", "wp")):
        x, y, d = norms[g]
        measured = np.sqrt(d/np.maximum(np.maximum(x, y), _TINY))
        saved = np.array([row["metrics"][label] for row in rows])
        diff = float(np.max(abs(measured-saved)))
        _require(diff <= 1.e-10, "modular history window residual "+label)
        peak = max(peak, diff)
        if initial is not None:
            estimate = max(1.e-22, math.sqrt(initial[g, 0]))
            _require(abs(estimate-scales[g]) <= 1.e-10*scales[g]+64*_EPS*math.sqrt(initial[g, 1]),
                     "modular history window initial normalization")
    for j, row in enumerate(rows):
        value = row["metrics"]["dU"]
        _require(math.isclose(float(max(abs(u[:, j]))), value, rel_tol=32*_EPS),
                 "modular history window potential defect")
    return peak


def _joint(t, rows, raw, potential):
    records = [row["mixing"]["joint"] for row in rows]
    d = records[-1]
    _require(np.array_equal(potential.T, np.array([r["dU"] for r in records])),
             "modular history window joint dU")
    gram_error = 0.
    for key, block in zip(_GROUPS, raw, strict=True):
        norm = np.sqrt(block.diagonal())
        for i, record in enumerate(records):
            stored = record[key][-i-1:]
            delta = abs(block[:i+1, i]-stored)
            scale = np.maximum(norm[:i+1]*norm[i], _TINY)
            gram_error = max(gram_error, float(max(delta/scale)))
    _require(gram_error <= 1.e-10, "modular history window kinetic Gram")
    blocks = list(raw)
    for key in ("dU", "profile", "number"):
        x = np.asarray([r[key] for r in records]).reshape(len(rows), -1)
        blocks.append(x @ x.T)
    a = t["axes"]
    floor = [0.]*6
    if t["history_window"]["method"] == "joint_floor":
        floor[3:] = [(1.e-10*a["kT"])**2, (1.e-10/math.sqrt(a["nz"]))**2, (1.e-11)**2]
    gram = np.zeros_like(raw[0])
    for j, (block, lower) in enumerate(zip(blocks, floor, strict=True)):
        maximum = float(block.diagonal().max())
        scale = max(lower, maximum)
        _require(math.isclose(d["denominators"][j], scale, rel_tol=1.e-10)
                 and (j < 3 or d["limited"][j-3] is (lower > maximum)), "modular history window normalization")
        if scale:
            gram += block/scale
    return gram, gram_error


def _direct(a):
    """Расчёт самих весов без обращения к записи коэффициентов."""
    try:
        v = np.linalg.solve(a, np.ones(len(a)))
    except np.linalg.LinAlgError:
        return None
    s = float(v.sum())
    if s == 0. or not math.isfinite(s):
        return None
    with np.errstate(over="ignore", invalid="ignore"):
        v /= s
    if not np.isfinite(v).all():
        return None
    if max(abs(v)) > 50.:
        v.fill(0.)
        v[-1] = 1.
    return v


def _solve(gram, mix, nz):
    record = mix.get("joint", mix)
    failure = record.get("failure", False)
    _require("failure" not in record or failure is True, "modular history window fallback flag")
    a, ridge = _regularized(gram, mix)
    coeff = None if failure else _direct(a)
    if coeff is None and not failure and "joint" not in mix:
        # У fixed в журнал не записан сдвиг второй попытки.
        rescue = max(ridge, float(np.max(abs(gram)))*1.e-12)
        a, ridge = _regularized(gram, dict(mix, ridge=rescue))
        coeff = _direct(a)
    cond, backward, dc, dp, uncertain = _coefficients(a, mix, nz)
    diff = None if coeff is None else float(max(abs(coeff-mix["coeff"])))
    resolved = diff is not None and bool(diff <= 128*_EPS+1.e-10*max(max(abs(coeff)), max(map(abs, mix["coeff"]))))
    result = dict(status="sensitive" if uncertain or not resolved else "checked", ridge=ridge,
                  condition=cond if math.isfinite(cond) else None, backward_error=backward,
                  coefficient_error=dc, peak_error=dp, direct_error=diff, direct_verified=resolved)
    return result, coeff


def _state(t, layout, residual, trial, first, coeff, *, strict):
    z = layout[0]
    errors = {}
    _error(errors, "used_U", first["used_U"], trial[-z:].real @ coeff)
    clip = dict(minimum=0, maximum=0, count=0, amount=0., roundoff=0.)
    a = t["axes"]
    compact = t["history_window"]["compact"]
    for k, sl, left, right, _, v in _pieces(layout, residual, trial):
        n, p = (_clip(part, coeff, z, left, right, compact, clip) for part in v[1:])
        if t["request"]["prepare"] == "thermal":
            y = (np.asarray(a["en"][sl])-t["mu"])/a["kT"]
            gamma = n+p
            n, p = (gamma*_fermi(x)[:, None, None] for x in (y, -y))
        for key, block in (("used_n", n), ("used_p", p)):
            _error(errors, key, first[key][:, :, sl, k].transpose(2, 0, 1), block)
    clip["amount"], clip["roundoff"] = math.sqrt(clip["amount"]), math.sqrt(clip["roundoff"])
    return _state_errors(errors, strict=strict), clip


def _replay(t, layout, residual, trial, first):
    z, _, _, _, m = layout
    a, req, window = t["axes"], t["request"], t["history_window"]
    rows = t["preparation"][-m:]
    last = rows[-1]
    mix = last["mixing"]
    _require(len(mix["coeff"]) == m and all(map(_float, mix["coeff"]))
             and abs(math.fsum(mix["coeff"])-1.) <= 1.e-10 and _float(mix["peak"])
             and identical(last["mu"], t["mu"]) and identical(t["checks"][0]["mu"], t["mu"]),
             "modular history window coefficients or mu")
    c = np.asarray(mix["coeff"])
    _require((mix["peak"] <= 50. and mix["peak"] == max(abs(c))) or
             (mix["peak"] > 50. and mix["coeff"] == [0.]*(m-1)+[1.]), "modular history window peak")
    blend = req.get("blend", .5)
    fixed = window["method"] == "fixed"
    scales = window["scale"] if fixed else [1.]*5
    _require(not residual[-z:].imag.any() and not trial[-z:].imag.any(), "modular history window complex U")
    raw = np.zeros((3, m, m))
    norms = np.zeros((3, 3, m))
    initial = np.zeros((3, 2)) if fixed and m == window["completed"] else None
    for k, _, left, right, r, v in _pieces(layout, residual, trial):
        if window["compact"]:
            _require(not any(x.imag.any() for x in (*r, *v)), "modular history window compact data")
        delta = _check_width(r, v, scales)
        mult = np.where(left == right, 1., math.sqrt(2.))[None, :, None]
        for g in range(3):
            raw[g] += (1. if fixed else a["wk"][k])*_gram(r[g])
            x = v[g]*mult-blend*delta[g]
            if initial is not None:
                # Исходные масштабы fixed не содержат радиальных весов.
                initial[g, 0] += np.sum(abs(x[:, :, 0])**2)
                initial[g, 1] += np.sum(abs(delta[g][:, :, 0])**2)
            for j, value in enumerate((x, x+delta[g], delta[g])):
                norms[g, j] += a["wk"][k]*np.sum(abs(value)**2, axis=(0, 1))
    potential = residual[-z:].real*scales[-1]
    err = _metrics(rows, norms, potential, window["scale"], initial)
    if fixed:
        gram = raw.sum(axis=0)+_gram(residual[-z:])
        gram_error = None
    else:
        gram, gram_error = _joint(t, rows, raw, potential)
    system, direct = _solve(gram, mix, z)
    # Сохранённые веса обязаны дать именно первый used. Независимое
    # решение может отличаться в чувствительном окне, что отмечаем отдельно.
    errors, clip = _state(t, layout, residual, trial, first, c, strict=True)
    _require(type(mix["clipped"]) is int and clip["minimum"] <= mix["clipped"] <= clip["maximum"]
             and _float(mix["amount"]) and mix["amount"] >= 0. and (mix["clipped"] or mix["amount"] == 0.)
             and abs(clip["amount"]-mix["amount"]) <= 128*_EPS+clip["roundoff"]+1.e-10*clip["amount"],
             "modular history window clipping")
    clip.update(count_resolved=clip["minimum"] == clip["maximum"], recorded=mix["clipped"])
    calculated = None
    if direct is not None:
        calculated = errors if np.array_equal(direct, c) else _state(
            t, layout, residual, trial, first, direct, strict=False)[0]
    direct_ok = calculated is not None and not calculated.get("mismatch", False)
    if not direct_ok:
        system["status"] = "sensitive"
    return dict(status=system["status"], method=window["method"], compact=window["compact"], columns=m,
                completed=window["completed"], inherited=window["inherited"], discarded=window["discarded"],
                gram_error=gram_error, residual_error=err, solve=system, clip=clip, errors=errors,
                solved_trial_verified=direct_ok, solved_trial_errors=calculated,
                first_free_verified=True, thermal=req["prepare"] == "thermal",
                initial_scales_verified=initial is not None if fixed else None)


def verify_history_window(root, t, files):
    """Проверить окно подготовки. files относится к последнему свободному шагу."""
    try:
        if "save_history" not in t.get("request", {}):
            area = root/"history"
            _require("history_window" not in t and "history_window" not in t.get("plan", {})
                     and not area.exists() and not area.is_symlink() and t.get("restart_mode") != "history",
                     "unexpected modular history window")
            return None
        layout = _layout(t)
        _plan(t, layout)
        residual, trial = _window(root, t, layout[-1])
        with np.errstate(over="raise", divide="raise", invalid="raise", under="ignore"):
            return _replay(t, layout, residual, trial, _first(root, t, files))
    except (AttributeError, KeyError, TypeError, IndexError, ArithmeticError, np.linalg.LinAlgError) as exc:
        raise ValueError(f"invalid modular history window {exc}") from exc


def _compatible(t, old):
    def settings(request):
        return {key: value for key, value in request.items()
                if key not in ("steps", "free", "save_free", "offset", "start_fraction")}

    r, before = t["request"], old["request"]
    a, b = t["history_window"], old["history_window"]
    count = b["completed"]
    _require(identical(settings(r), settings(before)) and "start_fraction" not in r
             and all(identical(old[key], t[key]) for key in ("base_sha256", "axes", "operator", "model", "shift"))
             and identical(a["scale"], b["scale"]), "modular history window changed settings")
    _require(count == before["steps"] < r["steps"] and a["inherited"] == count
             and a["discarded"] == b["discarded"]+len(old["checks"])
             and identical(t["preparation"][:count], old["preparation"]), "modular history window prefix")
    last = old["preparation"][-1]
    metrics = last["metrics"]
    ready = max(metrics["wn"], metrics["wp"], metrics["width"], metrics["dU"], metrics["rP"],
                abs(metrics["I"]-1.), metrics.get("dmu", 0.)) <= 1.e-11
    _require(not (ready and ("cell" not in last or last["cell"]["reason"] == "consistent")
                  and ("radial" not in last or not last["radial"]["gates"])), "modular history window stopped")
    mu = old["mu"]
    for row in t["preparation"][count:]:
        if r["prepare"] == "thermal":
            _require(row["metrics"]["dmu"] == abs(row["mu"]-mu), "modular history window thermal dmu")
        else:
            _require(identical(row["mu"], mu), "modular history window changed mu")
        mu = row["mu"]
    _require(identical(t["mu"], mu), "modular history window final mu")


def _overlap(previous, current, count):
    # По байтам, включая знак нуля. Сравнение SHA двух файлов целиком
    # не выявляет потерю одного столбца при сдвиге окна.
    for a, b in zip(previous, current, strict=True):
        for j in range(count):
            left, right = a[:, j-count].view(np.uint64), b[:, j].view(np.uint64)
            for start in range(0, len(left), _ELEMENTS):
                part = slice(start, start+_ELEMENTS)
                _require(np.array_equal(left[part], right[part]), "modular history window inherited column")


def _input(layout, table, column, t, first):
    # Для первого нового шага X = проба − blend·(Y−X). Это состояние
    # сразу после старой подготовки, до свободных действий родителя.
    residual, trial = (item[:, column:column+1] for item in table)
    z = layout[0]
    scales = t["history_window"]["scale"] or [1.]*5
    blend = t["request"].get("blend", .5)
    errors = {}
    u = trial[-z:, 0].real-blend*scales[-1]*residual[-z:, 0].real
    _error(errors, "used_U", first["used_U"], u)
    for k, sl, left, right, r, v in _pieces((*layout[:-1], 1), residual, trial):
        mult = np.where(left == right, 1., math.sqrt(2.))
        for g, key in enumerate(("used_n", "used_p"), 1):
            packed = v[g][:, :, 0]-blend*scales[g]*r[g][:, :, 0]/mult
            x = np.zeros((len(packed), z, z), complex)
            x[:, right, left] = packed.conj()
            x[:, left, right] = packed
            _error(errors, key, first[key][:, :, sl, k].transpose(2, 0, 1), x)
    return _state_errors(errors)


def verify_history_link(t, old, *, root=None, prior=None):
    """Сверить неизменный префикс подготовки и фактически унаследованные столбцы.

    При длинном продолжении первая новая проба и старые столбцы уже
    вытеснены. Непосредственный контроль входа в таком случае недоступен.
    """
    if t.get("restart_mode") != "history":
        return None
    try:
        layout, previous = _layout(t), _layout(old)
        _compatible(t, old)
        w = t["history_window"]
        added = w["completed"]-w["inherited"]
        retained = max(0, layout[-1]-added)
        _require((root is None) == (prior is None), "modular history window directories")
        result = dict(inherited=w["inherited"], discarded=w["discarded"], history_prefix_verified=True,
                      unchanged_mu=identical(t["mu"], old["mu"]), retained=retained, columns_checked=0,
                      input_evicted=added > layout[-1], input_verified=False)
        if root is not None and not result["input_evicted"]:
            table = _window(root, t, layout[-1])
            if retained:
                _overlap(_window(prior, old, previous[-1]), table, retained)
                result["columns_checked"] = retained
            result["input_errors"] = _input(layout, table, retained, t, _first(prior, old))
            result["input_verified"] = True
        return result
    except (AttributeError, KeyError, TypeError, IndexError, ArithmeticError) as exc:
        raise ValueError(f"invalid modular history window transfer {exc}") from exc
