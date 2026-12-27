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


def _plan(t, files, samples, count, max_bytes, max_work, moments=None):
    a, op = t["axes"], t["operator"]
    _require(t["model"]["id"] in ("E0", "M3", "M4", "M5", "M6", "M7", "M8", "M9", "M10")
             and op["dispersion"] == "causal" and math.isfinite(a["step"]) and a["step"] > 0,
             "modular cell Green causal BDD model")
    # При автоматическом отборе один раз ищем максимум двух швов
    # и ближайший к μ узел. Резервируем стоимость до чтения.
    search = 4*a["ne"]*a["nk"] + 3*a["ne"] if samples is None else 0
    _require(type(max_work) is int and max_work > search, "modular cell Green selection work budget")
    layout = _layout(t, files, samples, max_bytes, max_work-search, "adaptive", defer_fft=True)
    _moment_arrays(moments, files["L"].shape)
    points, classes, pad, size, blocks, longest, fixed, column, work = layout
    nz, ne = a["nz"], a["ne"]
    # Обе кинетики, сборка блоков и накопление остаются полными.
    work += 4*len(points)*nz**3 + (blocks+16*len(points))*nz**2
    work = count*work + search
    if moments is not None:
        work += len(points)*(count*(12*nz*nz+8)+24*nz*nz)
    # Один класс в памяти. Помимо общих рабочих массивов нужны
    # накопители с поправками, срезы Σ всех фаз пакета и их поверхности.
    fixed += 64*count + 16*len(points)*(12*nz**2+32*nz+32)
    phase = 16*((longest+32)*nz**2 + 24*len(points)+32*nz)
    if moments is not None:
        fixed += 16*len(points)*8*nz*nz
        phase += 16*(nz*nz+6)
    room = max_bytes-fixed-column
    _require(room >= phase, "modular cell Green memory budget")

    def dispersion(diagonal):
        pairs = nz if diagonal else nz*(nz+1)//2
        # У диагонали два чтения одной пары в эрмитовой полусумме.
        width = 4*ne*(2*nz if diagonal else nz*nz)
        return count*len(classes)*(_fft_work(size, pairs)+width)

    diagonal = False
    scan = 0
    # В плане только по размерам сохраняем полную цену. Ковариация D
    # даёт повод проверить данные, сама по себе она не доказывает нули.
    if t["model"].get("covariance") == "D" and all(
            isinstance(files[name], np.ndarray) and files[name].dtype == np.complex128
            for name in ("used_n", "used_p")):
        rings = {k for k, _, _ in classes}
        # Один проход по n,p и по их диагоналям, включая Re и Im.
        scan = 4*len(rings)*ne*nz*(nz+1)
        _require(work+scan+dispersion(True) <= max_work, "modular cell Green work budget")
        diagonal = _diagonal_sources(files, rings)
    work += scan + dispersion(diagonal)
    _require(work <= max_work, "modular cell Green work budget")
    phases = min(count, 32, max(1, room//(2*phase)))
    pairs = nz if diagonal else nz*(nz+1)//2
    batch = min(64, pairs, (max_bytes-fixed-phases*phase)//column)
    cost = {"phase_batch": phases, "column_batch": batch, "estimated_bytes": fixed+phases*phase+batch*column,
            "estimated_work": work, "blocks_solved": count*blocks, "diagonal_dispersion": diagonal,
            "dispersion_pairs": pairs, "source_scan_work": scan}
    return points, classes, pad, size, cost


def _accumulate(acc, response, links, weights, nodes=None):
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
        kinetic = response["L"]+response["P"]
        phase = 2*nodes
        add("real_m1", kinetic, weights*phase)
        add("real_m2", kinetic, weights*phase**2)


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
        for name in ("real_m1", "real_m2"):
            value = (a["step"]/(2*np.pi))*acc[name][0]
            row["errors"][name] = _moment_error(moments, name, e, k, value)
    scale = a["spin"]*a["wk"][k]*a["step"]*a["current_scale"]/(2*np.pi)
    row.update(energy_E0=a["en"][e], face_current=face.tolist(), contribution_A_cm2=(scale*face).tolist())
    return row


def verify_cell_green(t, files, nodes, weights, samples=None, *, moments=None, max_bytes=128*2**20, max_work=2**32):
    """Сверить средние G,L,P и токи до восьми срезов (e,k) на заданных узлах.

    Фазы смещают энергию в обращении цепи и в интеграле Коши. В обеих
    кинетиках инжекции остаются постоянными в своей ячейке даже при V=0.
    При наличии moments оба момента L+P на шкале t=2φ включают dE/(2π).
    Проверяется применение квадратуры. Полнота её узлов требует отдельного
    контроля. Бюджет памяти не включает отображённые файлы точки.
    При ковариации D проверяем обе инжекции до сокращения числа БПФ.
    source_scan_work учитывается один раз за все фазы и классы кольца.
    """
    x, w = _rule(nodes, weights, max_bytes)
    points, classes, pad, size, cost = _plan(t, files, samples, len(x), max_bytes, max_work, moments)
    geometry = _geometry(t, files)
    phases, batch = cost["phase_batch"], cost["column_batch"]
    checked = {}
    for key, cuts in classes.items():
        k, origin, count = key
        sums = {e: {} for e in cuts.values()}
        for start in range(0, len(x), phases):
            part = slice(start, start+phases)
            results = _class_response(t, files, geometry, key, cuts, pad, size, batch,
                                      phases=x[part], diagonal_sigma=cost["diagonal_dispersion"])
            for e, offset, response in results:
                _accumulate(sums[e], response, geometry[1], w[part], x[part] if moments is not None else None)
                if start+phases >= len(x):
                    row = _result(t, files, e, k, sums[e], moments)
                    checked[e, k] = dict(row, origin=origin, offset=offset,
                                         periods=count+t["operator"]["periods"]-1)
    return dict(status="checked", index_base=0, limit=_LIMIT, samples=[checked[pair] for pair in points],
                max_error=max(max(row["errors"].values()) for row in checked.values()),
                dispersion="causal", quadrature="adaptive", node_count=len(x), weight_sum=math.fsum(w),
                coverage_verified=False, **cost)
