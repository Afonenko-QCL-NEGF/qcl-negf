"""Подцентры энергетических ячеек и прямые опоры последнего шага."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _EPS, _require, _same
from .equilibrium_bdd_chain import _fermi
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_replay import _MATRIX, _gap
from .modular_models import DIAGONAL_BDD_IDS
from .modular_resolved_la import check_rebuilt, joint_la, paired_la, resolved_la, resolved_shifts, verify_resolved_plan

_MARKERS = {"offgrid", "offgrid_files", "offgrid_controls", "offgrid_resources"}


def offgrid_factor(t):
    """Число подцентров на ячейку паспорта. Старые точки не меняют меру."""
    request = t.get("request", {})
    resolved_la(t)
    if "offgrid" not in request:
        _require(not _MARKERS.intersection(t) and all("offgrid" not in t.get(key, {})
                 for key in ("plan", "operator", "iteration")), "unexpected modular offgrid data")
        return 1
    s = request["offgrid"]
    _require(type(s) is int and s in range(3, 16, 2), "modular offgrid factor")
    return s


def offgrid_axis(t, en, step):
    """Разбить каждую ячейку исходной безразмерной оси с сохранением граней."""
    s = offgrid_factor(t)
    if s == 1:
        return en, step
    centres = np.asarray(en)
    _require(centres.ndim == 1 and len(centres) > 1 and centres.dtype.kind == "f"
             and np.isfinite(centres).all() and 0. < step < math.inf, "modular offgrid parent axis")
    delta = step/s
    tol = 64*_EPS*max(abs(centres[0]), abs(centres[-1]), step)
    _require(delta > tol and np.all(abs(np.diff(centres)-step) <= tol), "modular offgrid spacing")
    offsets = np.arange(-(s//2), s//2+1)*delta
    return (centres[:, None]+offsets).ravel(), delta


def _control_names(t):
    names = {"centres", "transfer"}
    if resolved_la(t):
        names.add("rebuilt")
    if paired_la(t):
        names.add("retained")
    if joint_la(t):
        names.add("held")
    return names


def _controls(t, s):
    req, op, it = t["request"], t["operator"], t["iteration"]
    adaptive = op["quadrature"] == "adaptive"
    _require(identical(op["offgrid"], s) and "offgrid" not in it
             and op["quadrature"] == req.get("quadrature", "centres") in ("adaptive", "centres")
             and op["dispersion"] == req.get("dispersion", "causal") == "causal"
             and it["prepare"] == req.get("prepare", "none") != "transfer_newton"
             and req.get("check_pairs", True) is True and it["check_pairs"] is True
             and req.get("offset", False) is False and identical(req.get("mass_order", 0), 0)
             and all("radial_rule" not in part for part in (req, it, op))
             and not {"mass", "newton", "offset", "radial_files"}.intersection(t)
             and adaptive == ("cell_files" in t) == ("cell" in t["plan"]) == ("within" in t["offgrid"]),
             "modular offgrid operator or controls")
    if adaptive:
        free = it["free"]
        forbidden = {"phase_power", "phase_start", "group_start", "start_fraction",
                     "anderson", "save_history", "mass_near"}
        _require(s in (3, 5) and t["model"]["id"] in DIAGONAL_BDD_IDS
                 and t["model"]["representation"] == "bdd_coordinates" and t["model"]["covariance"] == "D"
                 and op["backend"] == req.get("backend", "band") == "band"
                 and it["quadrature"] == "adaptive" and req.get("accelerator", "none") in ("none", "diagonal")
                 and identical(req.get("history", 0), 0) and identical(t["plan"]["history"], 0)
                 and all(not forbidden.intersection(part) for part in (req, t, t["plan"]))
                 and type(free) is int and 1 <= free <= 1050 and identical(req.get("free", 1), free)
                 and (free == 1 or req.get("save_free") is True) and type(t["cell_files"]) is list
                 and len(t["cell_files"]) == free and identical(t["cell_files"][-1]["step"], free),
                 "modular offgrid subcell controls")
    names = _control_names(t)
    _require(_MARKERS <= t.keys() and t["offgrid_files"].keys() == t["offgrid_controls"].keys()
             == names, "modular offgrid references")


def _plan(t, s):
    p, a, plan = t["passport"], t["axes"], t["plan"]
    coarse, shift = plan["offgrid"], t["request"]["shift"]
    en0 = np.asarray(p["energy_meV"])/(1.e3*p["E0_eV"])
    ne0, nz, nk = len(en0), a["nz"], a["nk"]
    periods = t["operator"]["periods"]
    _require(type(shift) is int and abs(shift) < ne0 and type(periods) is int
             and periods >= 3 and periods % 2 == 1 and type(nz) is int and nz >= 2
             and type(nk) is int and nk >= 2, "modular offgrid dimensions")
    step0 = coarse["step"]
    _require(type(step0) is float and 0. < step0 < math.inf, "modular offgrid parent step")
    _same(step0, p["width_meV"]/(1.e3*p["E0_eV"]), "modular offgrid passport step")
    en, step = offgrid_axis(t, en0, step0)
    ne = len(en)
    tol = 64*_EPS*max(abs(en[0]), abs(en[-1]))
    _require(identical(a["ne"], ne) and identical(a["step"], step)
             and identical(t["shift"], shift*s) and identical(t["voltage"], shift*s*step)
             and type(a["kT"]) is float and 0. < a["kT"] < math.inf
             and type(t["mu"]) is float and math.isfinite(t["mu"]), "modular offgrid axis or bias")
    _same(a["en"], en, "modular offgrid subcentres", rtol=0., atol=tol)
    _same(np.diff(a["en"]), np.full(ne-1, step), "modular offgrid step", rtol=0., atol=tol)
    centres = a["en"][s//2::s]
    _require((centres[-1]-centres[0])/(ne0-1) == step0, "modular offgrid central spacing")
    # В каждом классе остаётся прежнее число периодов. Число классов
    # умножается на s, в том числе при нуле, где каждый узел самостоятелен.
    classes = abs(shift) or ne0
    short, rest = divmod(ne0, classes)
    lengths = [short, short+1] if rest else [short]
    pad = (periods//2)*abs(shift)
    matrix = 16*nz*nz*ne0*nk
    extra = 12*matrix*(s+1)+128*(ne+ne0)*nk*(nz+4)+2**20
    expected = dict(factor=s, ne=ne0, shift=shift, step=step0, pad=pad, classes=classes,
                    matrix=matrix, extra_bytes=extra)
    fine = dict(ne=ne, nz=nz, nk=nk, shift=shift*s, step=step, pad=pad*s, classes=classes*s,
                matrix=matrix*s, lengths=lengths, periods=periods, voltage=shift*s*step)
    _require(extra <= 2**63-1 and identical(coarse, expected)
             and all(identical(plan[k], v) for k, v in fine.items()), "modular offgrid plan")
    return expected


def _point_disk(t, coarse):
    """Штатные файлы точки, журнал и обе опоры при дроблении ячеек."""
    p, it = t["plan"], t["iteration"]
    z, e, k = p["nz"], p["ne"], p["nk"]

    def record(size, count):
        return 7*size+8*(z+1)*count*k+32*z+2**16

    copies = it["free"] if t["request"].get("save_free", False) else 1
    disk = copies*record(p["matrix"], e)+p["kernel_bytes"]+2**24+2048*(e+z*z)
    if coarse is not None:
        disk += record(p["matrix"], e)+record(coarse["matrix"], coarse["ne"])+2**20
    return disk+(it["steps"]+it["free"])*(2**15+128*z)


def _resources(t, coarse):
    p, env, storage = t["plan"], t["environment"], t["storage"]
    req = t["request"]
    z, e, k = p["nz"], p["ne"], p["nk"]
    matrix, chain, channels = p["matrix"], p["chain_bytes"], len(t["kernel_witness"])
    history = p["history"]
    _require(type(history) is int and 0 <= history <= 24 and identical(storage["history"], history)
             and identical(storage["matrix"], matrix) and all(type(x) is int and 0 < x < 2**63 for x in
             (chain, p["kernel_bytes"], storage["kernel_bytes"], p["required_bytes"], storage["required_bytes"],
              env["required_memory_bytes"], env["required_disk_bytes"])), "modular offgrid resource types")
    # В storage уже учтена память обеих опор. Стоимость классов сверх
    # выходных срезов зависит от представления и числа потоков.
    dispersion = 16*z*z*(e+2*p["pad"])*k
    moments = 8*e*k*(4*z+32)
    arrays = (15+2*channels+4*history)*matrix+dispersion+moments
    fixed = arrays+chain+coarse["extra_bytes"]
    fill = 2*matrix+8*z if "start_fraction" in req else 0
    _require(chain >= e*(48*z*z*k+8*k*(4*z+7)+32)
             and storage["required_bytes"] >= fixed+storage["kernel_bytes"]
             and p["required_bytes"] >= max(storage["required_bytes"], fixed+p["kernel_bytes"])
             and env["required_memory_bytes"] >= p["required_bytes"]+fill, "modular offgrid memory budget")

    disk = _point_disk(t, coarse)
    if t["operator"]["quadrature"] == "adaptive":
        from .modular_cell_support import cell_storage

        # Обе опоры offgrid сохраняются один раз. Центры тонкой сетки,
        # дуги и включённые проверки принадлежат каждому свободному шагу.
        _, per_copy, logs = cell_storage(t)
        disk += t["iteration"]["free"]*per_copy+2*logs
        if not resolved_la(t):
            _require(0 < disk < 2**63 and identical(env["required_disk_bytes"], disk)
                     and type(env["available_disk_bytes"]) is int and env["available_disk_bytes"] >= disk,
                     "modular offgrid subcell disk budget")
    if resolved_la(t):
        verify_resolved_plan(t, coarse, disk)
    if "group_start" in req or "group_start" in p:
        from .modular_group_start import verify_group_plan

        verify_group_plan(t)
    if any("phase_start" in part or "phase_power" in part for part in (req, p, t)):
        from .modular_phase_transfer import verify_phase_plan

        verify_phase_plan(t)
    _require(env["required_disk_bytes"] >= disk+(fill+2**16 if fill else 0), "modular offgrid disk budget")


def _partners(t, s, ne0):
    """Масштабировать исходные сдвиги. Только явный resolved меняет меру LA."""
    model, p, witness = t["model"], t["passport"], t["kernel_witness"]
    shifts = {"acoustic": [0]}
    if model["lo"] != "off":
        _require(type(p["lo_steps"]) is int and 0 < p["lo_steps"] < ne0, "modular offgrid LO")
        shifts["LO"] = [s*p["lo_steps"]]
    if model["la"] == "inelastic_paired":
        m = p["acoustic"]["shifts"]
        _require(type(m) is int and 0 < m < ne0, "modular offgrid LA")
        shifts["acoustic"] = [s*j for j in range(m+1)]
    for channel in ("impurity", "IFR", "alloy"):
        if model[channel.lower()]:
            shifts[channel] = [0]
    _require(witness.keys() == shifts.keys() == t["channels"].keys(), "modular offgrid channels")
    if resolved_la(t):
        inherited = t["inherited_kernels"]
        _require(inherited.keys() == shifts.keys()
                 and all(identical(inherited[k]["shifts"], v) for k, v in shifts.items()),
                 "modular offgrid inherited partners")
        shifts["acoustic"] = list(range(1+resolved_shifts(t)))
    for name, offsets in shifts.items():
        _require(identical(witness[name]["shifts"], offsets), "modular offgrid partners "+name)
    return shifts


def _bits(a, b, label):
    """Сравнение с транслированием по фазам, включая знак нуля."""
    for x, y in ((a.real, b.real), (a.imag, b.imag)) if np.iscomplexobj(a) else ((a, b),):
        _require(np.all(x.view(np.uint64) == y.view(np.uint64)), "modular offgrid "+label)


def _thermal_error(actual, expected, key, errors):
    # Γ формируется одной и той же суммой. После этого в f,b возможна
    # разница последних битов из-за exp, деления и умножения. Проверяем
    # отдельно каждую компоненту, в том числе ничтожные дырочные хвосты.
    for a, b in ((actual.real, expected.real), (actual.imag, expected.imag)):
        unit = np.spacing(np.minimum(np.abs(b), 2.**1023))
        delta = np.abs(a-b)
        limit = 4 if key == "gamma" else 8
        _require(np.all(delta <= limit*unit) and np.all((b != 0.) | (delta == 0.)),
                 "modular offgrid thermal "+key)
        errors[key] = max(errors[key], float(np.max(delta/unit)))


def _green_error(a, b):
    """Симметричная относительная норма Фробениуса для каждого центра."""
    scale = np.maximum.reduce([np.max(abs(x), axis=(0, 1)) for x in (a.real, a.imag, b.real, b.imag)])
    scale[scale == 0.] = 1.
    aa, bb, diff = np.zeros((3, len(scale)))
    for x, y in ((a.real, b.real), (a.imag, b.imag)):
        u, v = x/scale, y/scale
        aa += np.sum(u**2, axis=(0, 1))
        bb += np.sum(v**2, axis=(0, 1))
        diff += np.sum((u-v)**2, axis=(0, 1))
    return np.sqrt(diff/np.maximum(np.maximum(aa, bb), 1.))


def _hilbert(files, i, j, k, spectrum, rows, pad):
    """Дисперсия одной порции координатных пар, включая оба внешних конца."""
    n, p = files["used_n"], files["used_p"]
    raw = n[i, j, :, k]+p[i, j, :, k]
    width = .5*(raw+(n[j, i, :, k]+p[j, i, :, k]).conj())
    active = width.any(axis=1)
    out = np.zeros((len(i), len(rows)), dtype=np.complex128)
    if active.any():
        freq = np.fft.fft(width[active], n=len(spectrum), axis=1)
        freq *= spectrum
        out[active] = np.fft.ifft(freq, axis=1)[:, rows]
        out[i == j] = out[i == j].real
    # В контроле из Σ вычтен скачок по исходным n,p. В самой Σ
    # используется их эрмитова часть. Учитываем эту разницу явно.
    sl = slice(pad, pad+n.shape[2])
    out[:, sl] += .5j*(raw-width)
    return out


def _dispersion(t, files, transfer, *, max_bytes=64*2**20):
    a, pad = t["axes"], t["plan"]["pad"]
    nz, ne, nk = a["nz"], a["ne"], a["nk"]
    weights = np.asarray(a["wk"])
    _require(weights.shape == (nk,) and np.all(np.isfinite(weights) & (weights > 0.)),
             "modular offgrid ring weights")
    # Две крайние разности индексов ±(ne+pad−1) должны быть раздельны.
    size = 1 << (2*(ne+pad)-2).bit_length()
    fixed = 16*(6*size+4*nz*nz)
    column = 16*(6*size+8*ne+4*(ne+2*pad))
    batch = min(64, nz*(nz+1)//2, (max_bytes-fixed)//column)
    _require(batch >= 1, "modular offgrid dispersion budget")
    lag = np.arange(1, ne+pad)
    kernel = np.zeros(size)
    kernel[lag] = np.arctanh(.5/lag)/np.pi
    kernel[-lag] = -kernel[lag]
    spectrum = np.fft.fft(kernel)
    rows = np.arange(-pad, ne+pad)
    ii, jj = np.triu_indices(nz)
    norms = np.zeros(3)
    for k, weight in enumerate(weights):
        for start in range(0, len(ii), batch):
            i, j = ii[start:start+batch], jj[start:start+batch]
            w = weight*np.where(i == j, 1., 2.)
            x = _hilbert(transfer, i, j, k, spectrum, rows, pad)
            y = _hilbert(files, i, j, k, spectrum, rows, pad)
            for idx, z in enumerate((x, y, x-y)):
                norms[idx] += w @ np.sum(z.real**2+z.imag**2, axis=1)
    _require(np.all(np.isfinite(norms)), "modular offgrid dispersion norm")
    value = math.sqrt(norms[2]/max(norms[0], norms[1], np.finfo(float).tiny))
    budget = dict(estimated_bytes=fixed+batch*column, fft=size, batch=batch)
    return value, budget


def _sources(t, files, centres, transfer, coarse, direct):
    a = t["axes"]
    nz, ne, nk, s = a["nz"], coarse["ne"], a["nk"], coarse["factor"]
    inputs = [(files, ne*s), (centres, ne), (transfer, ne*s)]
    if direct is not None:
        inputs.append((direct, ne*s))
    for f, count in inputs:
        _require(f["used_U"].shape == (nz,) and f["used_U"].dtype == np.float64
                 and np.isfinite(f["used_U"]).all() and all(f[name].shape == (nz, nz, count, nk)
                 and f[name].dtype == np.complex128 for name in ("used_n", "used_p", "G")),
                 "modular offgrid source dimensions")
    for ref, _ in inputs[1:]:
        _bits(ref["used_U"], files["used_U"], "potential")
    zero = coarse["shift"] == 0
    if zero:
        x = (np.asarray(a["en"])-t["mu"])/a["kT"]
        f, b = _fermi(x), _fermi(-x)
    errors = dict(n=0., p=0., gamma=0.)
    peak = dict(e=1, k=1, value=0.)
    # Соседние подцентры занимают последовательные позиции в третьей
    # оси. Одно кольцо за раз, без создания повторённой матрицы целиком.
    chunk = max(1, 2**16//(nz*nz*s))
    for k in range(nk):
        for start in range(0, ne, chunk):
            stop = min(start+chunk, ne)
            cells = slice(start, stop)
            sub = slice(start*s, stop*s)
            shape = (nz, nz, stop-start, s)
            for name in ("used_n", "used_p"):
                full = files[name][:, :, sub, k].reshape(shape)
                base = centres[name][:, :, cells, k]
                _require(np.isfinite(full).all(), "modular offgrid nonfinite source")
                _bits(full[..., s//2], base, "centres "+name)
                if direct is not None:
                    _bits(full, direct[name][:, :, sub, k].reshape(shape), "subcell "+name)
                if not zero:
                    _bits(transfer[name][:, :, sub, k].reshape(shape), base[..., None], "transfer "+name)
            if zero:
                gamma = (centres["used_n"][:, :, cells, k]+centres["used_p"][:, :, cells, k])[..., None]
                n = transfer["used_n"][:, :, sub, k].reshape(shape)
                p = transfer["used_p"][:, :, sub, k].reshape(shape)
                _thermal_error(n, gamma*f[sub].reshape(-1, s), "n", errors)
                _thermal_error(p, gamma*b[sub].reshape(-1, s), "p", errors)
                _thermal_error(n+p, gamma, "gamma", errors)
            # При постоянной Γ логарифмы на внутренних гранях взаимно
            # сокращаются. Вблизи полюса G чувствительна к округлению.
            # Пишем расхождение, не вводя нового порога приёмки.
            g = transfer["G"][:, :, start*s+s//2:stop*s:s, k]
            ref = centres["G"][:, :, cells, k]
            _require(np.isfinite(g).all() and np.isfinite(ref).all(), "modular offgrid nonfinite G")
            delta = _green_error(g, ref)
            j = int(np.argmax(delta))
            if delta[j] > peak["value"]:
                peak = dict(e=start+j+1, k=k+1, value=float(delta[j]))
    return dict(transfer="thermal" if zero else "copy", max_error_ulp=errors,
                centre_green_relative=peak, centre_index_base=1)


def verify_offgrid(t, files, *, centres=None, transfer=None, rebuilt=None, retained=None, direct=None, held=None):
    """Проверить последний вход и исходную меру на уже прочитанных комплектах.

    SHA, размер и конечность файлов проверяются общим читателем. Сравнение
    G на совпадающих узлах не заменяет прямое обращение на подцентрах.
    При adaptive direct — результат на центрах тонкой оси до усреднения.
    При совместном разрешении LA retained и held относятся к прежнему
    ядру на центрах и на интегрированных матрицах соответственно.
    """
    try:
        s = offgrid_factor(t)
        _require(resolved_la(t) == (rebuilt is not None), "modular offgrid rebuilt presence")
        _require(paired_la(t) == (retained is not None), "modular offgrid retained presence")
        _require(joint_la(t) == (held is not None), "modular offgrid held presence")
        if s == 1:
            _require(centres is None and transfer is None and direct is None, "unexpected modular offgrid controls")
            return None
        _controls(t, s)
        _require((direct is not None) == ("within" in t["offgrid"]), "modular offgrid subcell centre")
        if direct is not None:
            within = t["offgrid"]["within"]
            _require(all(identical(within[name], 0.) for name in ("used_n", "used_p")),
                     "modular offgrid subcell changed source")
        with np.errstate(over="raise", divide="raise", invalid="raise", under="ignore"):
            coarse = _plan(t, s)
            partners = _partners(t, s, coarse["ne"])
            _resources(t, coarse)
            if rebuilt is not None:
                check_rebuilt(t, transfer, rebuilt)
            if retained is not None:
                check_rebuilt(t, retained, files if direct is None else direct, actual=True)
            if held is not None:
                check_rebuilt(t, held, files, integrated=True)
            replay = _sources(t, files, centres, transfer, coarse, direct)
            saved = t["offgrid"]["dispersion"]
            _require(type(saved) is float and 0. <= saved < math.inf, "modular offgrid dispersion")
            value, budget = _dispersion(t, files, transfer)
            error = _gap(saved, value, "modular offgrid dispersion", _MATRIX)
        return dict(status="checked", factor=s, coarse_ne=coarse["ne"], coarse_shift=coarse["shift"],
                    partners=partners, coverage_verified=False, dispersion=value, dispersion_error=error,
                    dispersion_budget=budget, **replay)
    except (ArithmeticError, KeyError, TypeError, IndexError, AttributeError) as exc:
        raise ValueError(f"invalid modular offgrid data {exc}") from exc
