"""Инерция эрмитовой части радиального пучка в классах связанных энергий."""
from __future__ import annotations

from collections import Counter
import math

import numpy as np

from .equilibrium import _EPS, _require
from .equilibrium_bdd_checkpoint import identical
from .modular_green import _sigma
from .modular_models import representation_modes
from .modular_radial_green import _geometry

_REASONS = {"ok", "ambiguous", "noncausal", "slope", "nonfinite", "rank"}
_FIELDS = {"reason", "low", "high", "count", "zero"}


def _layout(t, files, rings):
    a, op, shift = t["axes"], t["operator"], t["shift"]
    nz, ne, nk = a["nz"], a["ne"], a["nk"]
    periods, limit = op["periods"], op["radial_rank"]
    _require(op["radial_inertia"] is True and op["quadrature"] == "centres"
             and op["dispersion"] in ("causal", "truncated") and op["radial_rule"] in ("rational", "gauss")
             and all(type(n) is int and n >= 2 for n in (nz, ne, nk, periods)) and periods % 2 == 1
             and op["backend"] in ("band", "direct") and type(limit) is int and 1 <= limit <= 4096
             and type(shift) is int and abs(shift) < ne
             and 0. < a["step"] < math.inf and t["voltage"] == shift*a["step"]
             and len(a["en"]) == ne and op["periods"] == t["configuration"]["bdd_periods"],
             "modular inertia dimensions")
    modes = representation_modes(t["model"]["representation"])
    d = abs(shift) or ne
    pad = (periods//2)*abs(shift) if op["dispersion"] == "causal" else 0
    _require(modes <= nz and (modes or identical(op["tails"], 0))
             and identical(t["plan"]["pad"], pad) and identical(t["plan"]["classes"], d)
             and type(rings) is list and len(rings) == nk, "modular inertia classes")
    energy = np.asarray(a["en"])
    _require(energy.shape == (ne,) and np.all(np.isfinite(energy)) and np.all(np.diff(energy) > 0.)
             and np.max(abs(np.diff(energy)-a["step"])) <= 128*_EPS*max(a["step"], max(abs(energy))),
             "modular inertia energy grid")
    faces = np.asarray(t["radial_faces"])
    w = np.asarray(a["wk"])
    _require(faces.shape == (nk+1,) and w.shape == (nk,) and faces[0] == 0.
             and np.isfinite(faces).all() and np.all(np.diff(faces) > 0) and np.all(w > 0.)
             and np.all(abs(np.diff(faces)-4*np.pi*w) <= 128*_EPS*faces[1:]), "modular inertia ring areas")
    _require(all(files[name].shape == (nz, nz, ne, nk) and files[name].dtype == np.complex128
                 for name in ("used_n", "used_p")) and files["used_U"].shape == (nz,)
             and files["used_U"].dtype == np.float64 and np.isfinite(files["used_U"]).all(),
             "modular inertia sources")
    return d, pad, modes, faces


def _empty(files, k, d):
    """Именно нулевые n и p, без порога на малую ширину или её квадрат."""
    nz, _, ne, _ = files["used_n"].shape
    zero = np.ones(d, dtype=bool)
    block = max(1, 2**16//(nz*nz))
    for key in ("used_n", "used_p"):
        for start in range(0, ne, block):
            part = files[key][:, :, start:start+block, k]
            _require(np.isfinite(part).all(), "modular inertia nonfinite sources")
            active = np.flatnonzero(part.any(axis=(0, 1)))
            zero[(start+active) % d] = False
    return zero


def _records(t, files, rings, d, modes):
    """Структуру и ширину проверяем для всех классов, в том числе вне выборки."""
    a, op = t["axes"], t["operator"]
    reasons = Counter()
    empty = crossings = hits = zero_hits = 0
    for k, ring in enumerate(rings):
        rows = ring["inertia"]
        _require(type(rows) is list and len(rows) == d, "modular inertia ring records")
        zero = _empty(files, k, d)
        for r, entry in enumerate(rows):
            rank = (modes or a["nz"])*(op["periods"]+(a["ne"]-1-r)//d)
            limited = bool(modes and rank > op["radial_rank"])
            _require(type(entry) is dict and entry.keys() == _FIELDS and entry["reason"] in _REASONS
                     and (entry["reason"] == "rank") == limited
                     and entry["zero"] is bool(zero[r])
                     and all(type(entry[key]) is int for key in ("low", "high", "count")),
                     "modular inertia record or source width")
            low, high, count = entry["low"], entry["high"], entry["count"]
            reasons[entry["reason"]] += 1
            empty += entry["zero"]
            if entry["reason"] == "ok":
                _require(0 <= high <= low <= rank and count == low-high, "modular inertia count")
                crossings += count
                hits += count > 0
                zero_hits += entry["zero"] and count > 0
            else:
                _require(low == high == count == -1, "modular inertia unresolved counts")
    total = len(rings)*d
    inspection = dict(classes=total, ambiguous=total-reasons["ok"], finite_width=total-empty,
                      hits=hits, poles=crossings, zero_hits=zero_hits)
    return dict(reasons=dict(reasons), crossings=crossings, zero=empty, rank_limited=reasons["rank"],
                broadened=total-empty, unresolved=total-reasons["ok"], inspection=inspection)


def _schedule(t, d, pad, max_bytes, max_work):
    """Один БПФ на пару координат кольца. На класс две грани и проверка Γ."""
    a = t["axes"]
    z, e, k = a["nz"], a["ne"], a["nk"]
    size = 1 << (2*(e+pad)-2).bit_length()
    length = t["operator"]["periods"]+(e-1)//d
    # При нуле всем периодам одной цепи соответствует одна строка Σ.
    span = length if t["shift"] else 1
    fixed = 2**20+16*(10*size+8*e+8*z*z+4*z*k)
    per_class = 16*span*(z*z+12)
    per_block = 16*(32*z*z+24*z+64)
    column = 16*(5*size+4*e)
    capacity = (max_bytes-fixed-column-per_block)//(per_class+16*8*span)
    scan = 2*e*k*z*z
    fft = (1+z*(z+1))*size*(size.bit_length()-1)
    block = length*(5*z**3+24*z*z)
    nr = min(k, (max_work-scan)//(fft+block))
    _require(nr >= 1 and capacity >= 1, "modular inertia work or memory budget")
    nc = min(d, capacity, ((max_work-scan)//nr-fft)//block)
    column += 16*8*nc*span
    base = fixed+nc*per_class
    batch = min(128, nc, (max_bytes-base-column)//per_block)
    columns = min(64, z*(z+1)//2, (max_bytes-base-batch*per_block)//column)
    _require(min(batch, columns) >= 1, "modular inertia batch budget")
    return dict(fft=size, column_batch=columns, class_batch=batch, rings_checked=nr, classes_checked_per_ring=nc,
                estimated_bytes=base+batch*per_block+columns*column, estimated_work=scan+nr*(fft+nc*block))


def _indices(total, n):
    """Равномерная детерминированная выборка с обоими концами при n≥2."""
    return np.arange(n, dtype=np.int64)*(total-1)//max(n-1, 1)


def _counts(geometry, faces, energy, voltage, offsets, sigma):
    """Положительная инерция через дополнения Шура по одному физическому периоду.

    На шве одна связь. Для её вклада в следующий период достаточно
    последнего столбца обратной матрицы текущего блока. Обе грани и
    несколько классов обрабатываются вместе.
    """
    base, slope, links, (hop, wall_l, wall_r) = geometry
    z, n = len(base), len(energy)
    ii = np.arange(z)
    last = np.eye(z)[:, -1:]
    shift = faces[:, None]*slope
    counts = np.zeros((n, 2), dtype=np.int64)
    tail = np.zeros((n, 2))
    ambiguous = np.zeros((n, 2), dtype=bool)
    noncausal = np.zeros(n, dtype=bool)
    hopping = np.diag(links, 1)+np.diag(links, -1)
    for j, offset in enumerate(offsets):
        # Знак ширины проверяем до прибавления физического H. На малых
        # Γ вычитание двух почти равных межузельных связей теряет знак.
        s = sigma[:, j]
        gamma = 1j*(s-s.conj().swapaxes(-1, -2))
        if gamma.any():
            norm = np.linalg.norm(gamma, ord=np.inf, axis=(-2, -1))
            noncausal |= np.linalg.eigvalsh(gamma, UPLO="U")[:, 0] < -128*z*_EPS*norm
        diagonal = base-offset*voltage
        if j == 0:
            diagonal[0] += wall_l
        if j == len(offsets)-1:
            diagonal[-1] += wall_r
        matrix = -s-hopping
        matrix[:, ii, ii] += energy[:, None]-diagonal
        h = .5*matrix+.5*matrix.conj().swapaxes(-1, -2)
        matrices = np.broadcast_to(h[:, None], (n, 2, z, z)).copy()
        matrices[:, :, ii, ii] -= shift
        matrices[:, :, 0, 0] -= tail
        eig = np.linalg.eigvalsh(matrices, UPLO="U")
        scale = np.maximum(1., np.abs(h).max(axis=(1, 2)))[:, None]
        scale = np.maximum(np.maximum(scale, np.abs(tail)), shift.max(axis=1))
        scale = np.maximum(scale, np.abs(eig).max(axis=-1))
        ambiguous |= np.abs(eig).min(axis=-1) <= 256*z*_EPS*scale
        counts += (eig > 0.).sum(axis=-1)
        if j+1 < len(offsets):
            # Не делим на неоднозначный блок. Остальные периоды всё
            # равно проверяются на некаузальную ширину.
            matrices[ambiguous] = np.eye(z)
            tail = hop**2*np.linalg.solve(matrices, last)[..., -1, 0].real
    low, high = counts.T
    return low, high, noncausal, ambiguous.any(axis=1) | (low < high)


def _ring(t, files, k, records, faces, geometry, d, pad, budget):
    a, op = t["axes"], t["operator"]
    e, z, v = a["ne"], a["nz"], t["shift"]
    n, p = (files[name][:, :, :, k] for name in ("used_n", "used_p"))
    indices = _indices(d, budget["classes_checked_per_ring"])
    lengths = 1+(e-1-indices)//d
    jobs = []
    for length in np.unique(lengths):
        group = indices[lengths == length]
        start = group+(length-1)*d if v < 0 else group
        origin = start+(length//2)*v
        offsets = np.arange(length+op["periods"]-1)-length//2-op["periods"]//2
        rows = origin[:, None]+offsets*v if v else origin[:, None]
        jobs.append((group, origin, offsets, rows))
    samples = np.concatenate([rows.ravel() for _, _, _, rows in jobs])
    sigma = _sigma(n, p, samples, pad, budget["fft"], budget["column_batch"])
    cursor = crossings = 0
    energies = np.asarray(a["en"])
    for group, origin, offsets, rows in jobs:
        part = sigma[cursor:cursor+rows.size].reshape(*rows.shape, z, z)
        cursor += rows.size
        batch = budget["class_batch"]
        for first in range(0, len(group), batch):
            sl = slice(first, first+batch)
            blocks = np.broadcast_to(part[sl], (len(group[sl]), len(offsets), z, z))
            result = _counts(geometry, faces, energies[origin[sl]], t["voltage"], offsets, blocks)
            for r, low, high, noncausal, ambiguous in zip(group[sl], *result, strict=True):
                entry = records[r]
                reason = "noncausal" if noncausal else "ambiguous" if ambiguous else "ok"
                _require(reason == entry["reason"], f"modular inertia reason at k={k+1}, r={r+1}")
                if reason == "ok":
                    _require(low == entry["low"] and high == entry["high"],
                             f"modular inertia endpoint at k={k+1}, r={r+1}")
                    if entry["zero"]:
                        crossings += entry["count"]
    return crossings


def verify_inertia(t, files, rings, *, max_bytes=128 << 20, max_work=1 << 32):
    """Сверить изменение инерции на гранях всех или выбранных классов БДД.

    Число пересечений при конечной ширине остаётся диагностикой. Рама
    Ванье не входит в файлы, для неё доступны структура и нулевые пары.
    Бюджет исключает сами файлы и переданный журнал.
    """
    try:
        d, pad, modes, faces = _layout(t, files, rings)
        a = t["axes"]
        z, e, k = a["nz"], a["ne"], a["nk"]
        _require(type(max_bytes) is int and max_bytes >= max(2**20, 32*z*z+32*e)
                 and type(max_work) is int and max_work >= 2*z*z*e*k, "modular inertia budget")
        summary = _records(t, files, rings, d, modes)
        out = dict(classes_per_ring=d, total=k*d, checked=0, checked_zero_crossings=0,
                   coverage_verified=False, unverified=[], **summary)
        if summary["broadened"]:
            out["unverified"].append("broadened_poles")
        if summary["unresolved"]:
            out["unverified"].append("unresolved_inertia")
        if modes:
            out["unverified"].append("wannier_inertia")
            return dict(out, status="structure_only")
        budget = _schedule(t, d, pad, max_bytes, max_work)
        geometry = _geometry(t, files)
        checked = budget["rings_checked"]*budget["classes_checked_per_ring"]
        if checked < k*d:
            out["unverified"].append("remaining_inertia_classes")
        with np.errstate(divide="raise", over="raise", invalid="raise", under="ignore"):
            for index in _indices(k, budget["rings_checked"]):
                i = int(index)
                out["checked_zero_crossings"] += _ring(t, files, i, rings[i]["inertia"], faces[i:i+2],
                                                      geometry, d, pad, budget)
        out.update(status="checked" if checked == k*d else "sampled", checked=checked, **budget)
        return out
    except (KeyError, AttributeError, IndexError, TypeError, ArithmeticError, np.linalg.LinAlgError) as exc:
        raise ValueError(f"invalid modular inertia {exc}") from exc
