"""Независимое усреднение БДД по одной фазовой квадратуре во всех ячейках."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _EPS, _require
from .modular_cell_contour import _moment_arrays, _moment_error
from .modular_green import (
    _LIMIT,
    _class_response,
    _compare,
    _fft_work,
    _geometry,
    _layout,
    _selection,
)


def _rule(nodes, weights, max_bytes):
    for data in (nodes, weights):
        if isinstance(data, np.ndarray):
            valid = data.ndim == 1 and data.dtype == np.dtype(float)
        else:
            valid = isinstance(data, (tuple, list)) and all(type(x) in (float, np.float64) for x in data)
        _require(valid, "modular cell Green Float64 rule")
    _require(0 < len(nodes) == len(weights), "modular cell Green rule shape")
    _require(type(max_bytes) is int and max_bytes >= 64*len(nodes), "modular cell Green memory budget")
    x, w = np.asarray(nodes), np.asarray(weights)
    _require(np.all((x > -.5) & (x < .5)) and np.all(np.diff(x) > 0), "modular cell Green nodes")
    _require(np.all((w > 0.) & (w <= 1.+64*_EPS)) and abs(math.fsum(w)-1.) <= 64*_EPS,
             "modular cell Green weights")
    return x, w


def _diagonal_sources(files, rings):
    # Свёртка в каждом классе использует всю физическую ось кольца.
    # Считаем ненули обеих инжекций порознь, включая оба треугольника.
    # Срезы и диагональ являются представлениями, без копии матриц.
    for k in rings:
        for name in ("used_n", "used_p"):
            x = files[name][:, :, :, k]
            if np.count_nonzero(x) != np.count_nonzero(x.diagonal(axis1=0, axis2=1)):
                return False
    return True


def _estimate(a, layout, count, max_bytes, search, channels, scan_rings, diagonal):
    points, classes, pad, size, blocks, longest, fixed, column, work = layout
    nz, ne = a["nz"], a["ne"]
    # Обе кинетики, сборка блоков и накопление остаются полными.
    work += 4*len(points)*nz**3 + (blocks+16*len(points))*nz**2
    work = count*work + search
    if channels:
        work += channels*len(points)*(count*(12*nz*nz+8)+24*nz*nz)
    # Один класс в памяти. Помимо общих рабочих массивов нужны
    # накопители с поправками, срезы Σ всех фаз пакета и их поверхности.
    fixed += 64*count + 16*len(points)*(12*nz**2+32*nz+32)
    phase = 16*((longest+32)*nz**2 + 24*len(points)+32*nz)
    if channels:
        # У каждой кинетики собственные M1 и M2 и поправки к ним.
        fixed += 16*len(points)*channels*8*nz*nz
        phase += 16*(nz*nz+6)
    room = max_bytes-fixed-column
    _require(room >= phase, "modular cell Green memory budget")

    # При делении сохраняем консервативную цену проверки n,p в каждой
    # порции, даже если исходные кольца у двух порций общие.
    scan = 4*len({k for k, _, _ in classes})*ne*nz*(nz+1) if scan_rings else 0
    pairs = nz if diagonal else nz*(nz+1)//2
    width = 4*ne*(2*nz if diagonal else nz*nz)
    work += scan + count*len(classes)*(_fft_work(size, pairs)+width)
    phases = min(count, 32, max(1, room//(2*phase)))
    batch = min(64, pairs, (max_bytes-fixed-phases*phase)//column)
    cost = {"phase_batch": phases, "column_batch": batch, "estimated_bytes": fixed+phases*phase+batch*column,
            "estimated_work": work, "blocks_solved": count*blocks, "diagonal_dispersion": diagonal,
            "dispersion_pairs": pairs, "source_scan_work": scan}
    return points, classes, pad, size, cost


def _combine(points, singles, nz, periods):
    """Объединить уже проверенные классы без повторного чтения массивов."""
    classes = {}
    for point in points:
        for key, cuts in singles[point][1].items():
            classes.setdefault(key, {}).update(cuts)
    # Память рабочего класса зависит от наибольшей длины, число блоков
    # дополнительно зависит от расстояния между крайними срезами.
    _, _, pad, size, _, longest, fixed, column, _ = max(
        (singles[p] for p in points), key=lambda layout: layout[5])
    blocks = sum(n+periods-2+max(cuts)-min(cuts)+len(cuts) for (_, _, n), cuts in classes.items())
    return points, classes, pad, size, blocks, longest, fixed, column, blocks*nz**3


def _plans(t, files, samples, count, max_bytes, max_work, moments, grouped):
    a, op = t["axes"], t["operator"]
    _require(t["model"]["id"] in ("E0", "M3", "M4", "M5", "M6", "M7", "M8", "M9", "M10")
             and op["dispersion"] == "causal" and math.isfinite(a["step"]) and a["step"] > 0,
             "modular cell Green causal BDD model")
    search = 4*a["ne"]*a["nk"] + 3*a["ne"] if samples is None else 0
    _require(type(max_work) is int and max_work > search, "modular cell Green selection work budget")
    if grouped:
        _require(samples is not None, "modular cell Green explicit samples")
        points = _selection(t, files, samples)
        singles = {p: _layout(t, files, [p], max_bytes, max_work, "adaptive", defer_fft=True) for p in points}
        layout = _combine(points, singles, a["nz"], op["periods"])
    else:
        layout = _layout(t, files, samples, max_bytes, max_work-search, "adaptive", defer_fft=True)
        points = layout[0]
    channels = len(_moment_arrays(moments, files["L"].shape))//2
    # В плане только по размерам сохраняем полную цену. Ковариация D
    # даёт повод проверить данные, сама по себе она не доказывает нули.
    probe = t["model"].get("covariance") == "D" and all(
        isinstance(files[name], np.ndarray) and files[name].dtype == np.complex128
        for name in ("used_n", "used_p"))

    def price(part, diagonal):
        return _estimate(a, part, count, max_bytes, search, channels, probe, diagonal)

    def work(plan):
        return plan[-1]["estimated_work"]

    # До просмотра инжекций проверяем, что даже при точных нулях
    # обязательный объём работы не превышает лимит отдельного вызова.
    if work(price(layout, probe)) > max_work:
        _require(grouped and all(work(price(s, probe)) <= max_work for s in singles.values()),
                 "modular cell Green work budget")
    diagonal = probe and _diagonal_sources(files, {k for _, k in points})
    whole = price(layout, diagonal)
    if work(whole) <= max_work:
        return whole, [whole]
    _require(grouped, "modular cell Green work budget")

    # Соседними делаем срезы одной и той же цепи. Для ≤8 позиций
    # перебираем границы порций до решения. Сначала минимизируем число
    # вызовов, при равенстве — суммарную стоимость повторных проходов.
    stride = abs(t["shift"]) or a["ne"]
    ordered = sorted(points, key=lambda p: (p[1], p[0] % stride, p[0]))
    best = [(0, 0, [])]
    for stop in range(1, len(points)+1):
        options = []
        for start in range(stop):
            part = _combine(ordered[start:stop], singles, a["nz"], op["periods"])
            plan = price(part, diagonal)
            if work(plan) <= max_work:
                n, total, plans = best[start]
                options.append((n+1, total+work(plan), plans+[plan]))
        _require(options, "modular cell Green work budget")
        best.append(min(options, key=lambda item: item[:2]))
    return whole, best[-1][2]


def _plan(t, files, samples, count, max_bytes, max_work, moments=None):
    return _plans(t, files, samples, count, max_bytes, max_work, moments, False)[0]


def _accumulate(acc, response, links, weights, nodes=None, *, split=False):
    """Суммировать в порядке узлов с поправкой на потерю малых слагаемых."""
    face = np.empty((len(weights), len(links)+2))
    face[:, 0], face[:, -1] = response["left"], response["right"]
    face[:, 1:-1] = 2*(links*response["L"].diagonal(offset=1, axis1=1, axis2=2).imag)

    def add(name, values, coefficients):
        total, correction = acc.get(name, (0., 0.))
        for weight, value in zip(coefficients, values, strict=True):
            delta = weight*value-correction
            updated = total+delta
            correction = (updated-total)-delta
            total = updated
        acc[name] = total, correction

    for name in ("G", "L", "P"):
        add(name, response[name], weights)
    add("face_current", face, weights)
    if nodes is not None:
        phase = 2*nodes
        w1, w2 = weights*phase, weights*phase**2
        for name in ("L", "P") if split else ("m",):
            kinetic = response[name] if split else response["L"]+response["P"]
            add(f"real_{name}1", kinetic, w1)
            add(f"real_{name}2", kinetic, w2)


def _result(t, files, e, k, acc, moments=None):
    face = acc["face_current"][0]
    measured = {name: acc[name][0] for name in ("G", "L", "P")}
    measured.update(left=float(face[0]), right=float(face[-1]))
    row = _compare(files, e, k, measured)
    # Проверяем каждую внутреннюю грань со своим масштабом, включая
    # малые токи на фоне большого тока другой грани.
    actual, saved = face[1:-1], files["face_current"][1:-1, e, k]
    error = float(np.max(np.abs(actual-saved)/np.maximum(1., np.abs(actual))))
    _require(error <= _LIMIT, f"modular Green internal current at e={e}, k={k}")
    row["errors"]["internal"] = error
    a = t["axes"]
    if moments is not None:
        for name in (key for key in moments if key.startswith("real_")):
            value = (a["step"]/(2*np.pi))*acc[name][0]
            row["errors"][name] = _moment_error(moments, name, e, k, value)
    scale = a["spin"]*a["wk"][k]*a["step"]*a["current_scale"]/(2*np.pi)
    row.update(energy_E0=a["en"][e], face_current=face.tolist(), contribution_A_cm2=(scale*face).tolist())
    return row


def verify_cell_green(t, files, nodes, weights, samples=None, *, moments=None, max_bytes=128*2**20, max_work=2**32):
    """Сверить средние G,L,P и токи до восьми срезов (e,k) на заданных узлах.

    Фазы смещают энергию в обращении цепи и в интеграле Коши. В обеих
    кинетиках инжекции остаются постоянными в своей ячейке даже при V=0.
    При наличии moments оба момента на шкале t=2φ включают dE/(2π).
    Старый формат хранит L+P, новый проверяет L и P по отдельности.
    Проверяется применение квадратуры. Полнота её узлов требует отдельного
    контроля. Бюджет памяти не включает отображённые файлы точки.
    При ковариации D проверяем обе инжекции до сокращения числа БПФ.
    source_scan_work учитывается один раз за все фазы и классы кольца.
    """
    x, w = _rule(nodes, weights, max_bytes)
    plan = _plan(t, files, samples, len(x), max_bytes, max_work, moments)
    return _run(t, files, x, w, moments, _geometry(t, files), plan)


def _run(t, files, x, w, moments, geometry, plan):
    points, classes, pad, size, cost = plan
    phases, batch = cost["phase_batch"], cost["column_batch"]
    split = moments is not None and "real_L1" in moments
    checked = {}
    for key, cuts in classes.items():
        k, origin, count = key
        sums = {e: {} for e in cuts.values()}
        for start in range(0, len(x), phases):
            part = slice(start, start+phases)
            results = _class_response(t, files, geometry, key, cuts, pad, size, batch,
                                      phases=x[part], diagonal_sigma=cost["diagonal_dispersion"])
            for e, offset, response in results:
                _accumulate(sums[e], response, geometry[1], w[part],
                            x[part] if moments is not None else None, split=split)
                if start+phases >= len(x):
                    row = _result(t, files, e, k, sums[e], moments)
                    checked[e, k] = dict(row, origin=origin, offset=offset,
                                         periods=count+t["operator"]["periods"]-1)
    return dict(status="checked", index_base=0, limit=_LIMIT, samples=[checked[pair] for pair in points],
                max_error=max(max(row["errors"].values()) for row in checked.values()),
                dispersion="causal", quadrature="adaptive", node_count=len(x), weight_sum=math.fsum(w),
                coverage_verified=False, **cost)


def verify_cell_green_groups(t, files, nodes, weights, samples, *, moments,
                             max_bytes=128*2**20, max_work=2**32):
    """Проверить все заданные срезы порциями с явным лимитом на каждую.

    Сначала проверяется общий план. При избытке работы делятся только
    позиции выборки. Каждый срез проходит все фазы в исходном порядке.
    Полнота списка проверенных позиций не означает полноты спектра.
    """
    _require(type(max_work) is int and 0 < max_work <= 2**32, "modular cell Green group work budget")
    x, w = _rule(nodes, weights, max_bytes)
    whole, plans = _plans(t, files, samples, len(x), max_bytes, max_work, moments, True)
    points = whole[0]
    positions = [[points.index(p) for p in plan[0]] for plan in plans]
    _require(sorted(i for part in positions for i in part) == list(range(len(points))),
             "modular cell Green group coverage")
    geometry = _geometry(t, files)
    rows = [None]*len(points)
    batches = []
    for plan, indices in zip(plans, positions, strict=True):
        result = _run(t, files, x, w, moments, geometry, plan)
        for i, row in zip(indices, result["samples"], strict=True):
            _require((row["e"], row["k"]) == points[i], "modular cell Green group position")
            rows[i] = row
        batches.append({**plan[-1], "positions": indices, "max_error": result["max_error"]})
    return {"status": "checked", "index_base": 0, "limit": _LIMIT, "samples": rows,
            "max_error": max(part["max_error"] for part in batches),
            "dispersion": "causal", "quadrature": "adaptive", "node_count": len(x), "weight_sum": math.fsum(w),
            "coverage_verified": False, "sample_coverage_verified": True,
            "work_limit_per_batch": max_work, "batches": batches,
            "unsplit_estimated_work": whole[-1]["estimated_work"],
            "estimated_work": sum(part["estimated_work"] for part in batches),
            "estimated_bytes": max(part["estimated_bytes"] for part in batches),
            "blocks_solved": sum(part["blocks_solved"] for part in batches)}
