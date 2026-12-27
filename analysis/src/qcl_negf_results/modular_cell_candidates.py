"""Независимый отбор фаз из полных моментов двух дуг текущего входа."""
from __future__ import annotations

from collections import Counter
from itertools import pairwise
import math

import numpy as np

from .equilibrium import _EPS, _require
from .equilibrium_bdd_checkpoint import identical
from .modular_cell_contour import _arc
from .modular_cell_history import _fejer
from .modular_cell_mass import _inputs, _norm
from .modular_cell_moments import _EDGES, _MATRICES
from .modular_cell_panels import _candidate, candidate_limit, candidate_plan, panel_gap, panel_layout, verify_panels

_GROUP = float(128*_EPS)
_HALF = math.nextafter(.5, 0.)
_SCALARS = ("excluded_mass", "arc_difference", "score_sum", "score_max")
_COUNTS = ("status", "cells", "count", "retained", "dropped", "edge", "ambiguous", "invalid")


def _validate(t, low, high, moments):
    op = t["operator"]
    level, order = op.get("cell_level"), op.get("guard_order")
    _require(op.get("quadrature") == "adaptive" and op.get("cell_rule") == "resonance"
             and op.get("cell_moments") is True and type(level) is int and 5 <= level <= 8
             and type(order) is int and 2 <= order <= 64, "modular cell candidate operator")
    _require(type(moments) is dict and moments.keys() == _EDGES | _MATRICES,
             "modular cell candidate moments")
    arrays = {name: moments[name] for name in _MATRICES}
    arrays.update(low=low, high=high)
    scale, step = _inputs(t, arrays)
    nz, _, ne, nk = high.shape
    plan = t.get("plan", {}).get("cell")
    requested = candidate_limit(t)
    capacity, extra = candidate_plan(nz, ne, nk, cell_candidate_limit=requested)
    _require(type(plan) is dict and plan.get("rule") == "resonance" and plan.get("cell_moments") is True
             and plan.get("check") == "split_gauss_7_16" and identical(plan.get("max_nodes"), (1 << level)-1)
             and identical(plan.get("guard_order"), order) and identical(plan.get("level"), level)
             and identical(plan.get("candidate_capacity"), capacity) and identical(plan.get("candidate_bytes"), extra),
             "modular cell candidate plan")
    for key in _EDGES:
        x = moments[key]
        _require(isinstance(x, np.ndarray) and x.dtype == np.float64 and x.shape == (ne, nk),
                 "modular cell candidate edge axes")
    # Не материализуем целиком массивы из файлов. В том числе проверяем
    # раздельные кинетики, даже когда нужна только матричная часть дуг.
    block = max(1, 2**16//(nz*nz))
    for k in range(nk):
        for i in range(0, ne, block):
            part = np.s_[..., i:i+block, k]
            _require(all(np.isfinite(a[part]).all() for a in arrays.values())
                     and all(np.isfinite(moments[key][part]).all() and (moments[key][part] >= 0.).all()
                             for key in _EDGES), "modular cell candidate finite moments")
    height = float(_arc(2*order, step)[1][0].imag*step)
    return scale, min(.5, max(math.ulp(.5), height/step)), capacity, level, requested


def _rank(c):
    return (-c["score"], c["phase"], c["spread"], c["e"], c["k"], c["kind"])


def _point(out, e, k, kind, t, spread, score):
    if score == 0.:
        return
    _require(math.isfinite(t) and 0. < spread <= .5 and 0. < score < math.inf,
             "modular cell candidate value")
    phase = max(-_HALF, min(_HALF, float(t)/2.))
    out.append(dict(e=e, k=k, kind=kind, phase=phase or 0., spread=float(spread), score=float(score)))


def _direction(out, e, k, mass, mean, second, err, noise, flags):
    """Моменты в одном направлении допускают непрерывный спектр и несколько линий."""
    mu = min(1., max(-1., mean))
    var = min(1.-mu**2, max(0., second-mu**2))
    contrast = max(abs(mu), abs(3*(var+mu**2)-1)/2)
    if abs(contrast-_GROUP) <= noise:
        flags.add("contrast")
    if contrast <= _GROUP:
        return True
    if abs(var-err) <= noise:
        flags.add("variance")
    split = var > err
    score = mass*contrast/(2 if split else 1)
    _point(out, e, k, "line", mu, math.sqrt(max(var, err))/2, score)
    if split:
        # (μ−a)(b−μ)=var. Симметричное решение с ограничением на
        # ближайший конец отрезка, веса из условия первого момента.
        left = right = math.sqrt(var)
        if mu-left < -1.:
            left = 1.+mu
            right = var/left
        elif mu+right > 1.:
            right = 1.-mu
            left = var/right
        _point(out, e, k, "split", mu-left, math.sqrt(err)/2, score*(right/(left+right)))
        _point(out, e, k, "split", mu+right, math.sqrt(err)/2, score*(left/(left+right)))
    return split or abs(mu-mean) > err or abs(second-mu**2-var) > err or err >= 1.


def _modes(out, e, k, high, diff, scale, flags):
    """Тест положительности на полном пространстве до исключения малых направлений."""
    m0, m1, m2 = high
    tol = _GROUP*len(m0)*max(scale, float(max(_norm(high))))
    skew = max(_norm(high-high.conj().transpose(0, 2, 1)))
    if abs(skew-tol) <= tol/16:
        flags.add("hermitian")
    if skew > tol:
        return True, False, 0.
    # Верхние треугольники нужны в том же соглашении, что Hermitian(M).
    for a in (m0-m2, np.block([[m0, m1], [m1, m2]])):
        minimum = np.linalg.eigvalsh(a, UPLO="U")[0]
        if abs(minimum+tol) <= tol/4:
            flags.add("positivity")
        if minimum < -tol:
            return True, False, 0.
    values, q = np.linalg.eigh(m0, UPLO="U")
    if min(abs(values-tol)) <= tol/4:
        flags.add("support")
    keep = values > tol
    excluded = math.fsum(max(0., x) for x in values[~keep])
    if not keep.any():
        return False, False, excluded
    roots = np.sqrt(values[keep])
    w = q[:, keep]/roots
    phase, z = np.linalg.eigh(w.conj().T @ m1 @ w, UPLO="U")
    c = w.conj().T @ m2 @ w
    c = np.triu(c) + np.triu(c, 1).conj().T
    c[np.diag_indices_from(c)] = c.diagonal().real
    ambiguous = False
    first = 0
    while first < len(phase):
        stop = first+1
        while stop < len(phase) and phase[stop]-phase[first] <= _GROUP:
            stop += 1
        # Вклад всего почти вырожденного пространства не зависит от
        # поворота собственных векторов. Отдельные векторы не сравниваем.
        r = z[:, first:stop]
        a = roots[:, None]*r
        gram = a.conj().T @ a
        mass = float(gram.trace().real)
        _require(0. < mass < math.inf, "modular cell candidate positive mass")
        mean = float(gram.diagonal().real @ phase[first:stop])/mass
        second = float(np.vdot(gram, r.conj().T @ c @ r).real)/mass
        # tr(T R†Λ⁻¹R) = ‖Λ⁻¹ᐟ² R R† Λ¹ᐟ²‖². Норма избегает
        # вычитания больших слагаемых при почти вырожденном кластере.
        mapped = (r/roots[:, None]) @ a.conj().T
        amp = float(np.vdot(mapped, mapped).real)/mass
        _require(math.isfinite(mean) and math.isfinite(second) and 0. < amp < math.inf,
                 "modular cell candidate projected moments")
        raw_error = 4*(tol+diff)*amp
        err = max(_GROUP, min(1., raw_error))
        # Это индикатор чувствительности к округлению при нормировке
        # по M₀. Он не меняет ни пороги отбора, ни физические допуски.
        noise = max(8*_EPS, tol*amp/8)
        if noise > 1.e-9:
            flags.add("conditioning")
        if abs(raw_error-1.) <= noise:
            flags.add("arc_error")
        if ((stop-first > 1 and phase[stop-1]-phase[first] >= _GROUP-noise)
                or (stop < len(phase) and phase[stop]-phase[first] <= _GROUP+noise)):
            flags.add("cluster")
        ambiguous |= _direction(out, e, k, mass/scale, mean, second, err, noise, flags)
        first = stop
    return False, bool(ambiguous), excluded


def _status(s):
    return sum(1 << bit for bit, name in enumerate(("invalid", "ambiguous", "edge", "dropped", "arc_difference"))
               if s[name] > (1.e-5 if name == "arc_difference" else 0))


def _replay(low, high, moments, scale, h, capacity, watch):
    """Помимо входов храним O(C + nz²), при отборе сортируем не более 2C меток."""
    nz, _, ne, nk = high.shape
    small = (low, moments["low_m1"], moments["low_m2"])
    large = (high, moments["high_m1"], moments["high_m2"])
    points, unmatched, examples = [], {}, []
    # Обратный порядок индексов позволяет снять все записи текущей ячейки
    # с конца списка. Даже в случае ничьей у отсечки сравниваем с полным
    # набором локальных направлений, пока он ещё находится в памяти.
    pending = sorted(watch, key=lambda item: (item[1]["k"], item[1]["e"]), reverse=True)
    causes = Counter()
    s = dict(cells=ne*nk, count=0, edge=0, invalid=0, ambiguous=0,
             score_sum=0., score_max=0., excluded_mass=0., arc_difference=0.)
    uncertain = 0
    sensitive_mass = cutoff_mass = 0.
    for k in range(nk):
        for e in range(ne):
            a, b = e+1, k+1
            cell, flags = [], set()
            x = np.stack([m[:, :, e, k] for m in large])
            delta = float(max(_norm(x-np.stack([m[:, :, e, k] for m in small]))))
            _require(math.isfinite(delta/scale), "modular cell candidate arc gap")
            try:
                invalid, ambiguous, excluded = _modes(cell, a, b, x, delta, scale, flags)
            except np.linalg.LinAlgError:
                flags.add("eigensolver")
                cell.clear()
                invalid, ambiguous, excluded = True, False, 0.
            s["arc_difference"] = max(s["arc_difference"], delta/scale)
            s["invalid"] += invalid
            s["ambiguous"] += ambiguous
            s["excluded_mass"] += excluded
            risk = 2*float(moments["high_edge"][e, k])/scale
            if math.isclose(risk, 1.e-3/ne, rel_tol=_GROUP):
                flags.add("edge")
            if risk > 1.e-3/ne:
                s["edge"] += 1
                for t in (2*h-1., 1.-2*h):
                    _point(cell, a, b, "edge", t, h, risk/2)
            if flags:
                uncertain += 1
                causes.update(flags)
                # Для положительной меры сумма score ≤ tr(M₀)/‖Π‖
                # плюс краевой отклик. Ограничиваем влияние ячейки
                # сверху через норму Фробениуса, даже около отсечки.
                norms = _norm(x)
                sensitive_mass += float(norms[0])*math.sqrt(nz)/scale+risk
                cutoff_mass += _GROUP*nz*nz*max(scale, float(max(norms)))
                if len(examples) < 4:
                    examples.append(dict(e=a, k=b, causes=sorted(flags)))
            if pending and (pending[-1][1]["e"], pending[-1][1]["k"]) == (a, b):
                # top и chosen могут ссылаться на ту же линию, что и пилот.
                # Внутри одного списка число записей каждого типа ограничено
                # числом восстановленных отметок этого типа до отсечения.
                available = Counter(point["kind"] for point in cell)
                claimed = Counter()
                while pending and (pending[-1][1]["e"], pending[-1][1]["k"]) == (a, b):
                    label, saved = pending.pop()
                    kind = saved["kind"]
                    claimed[label, kind] += 1
                    if claimed[label, kind] > available[kind] or not any(_same(saved, point) for point in cell):
                        sensitive = "edge" in flags if kind == "edge" else bool(flags-{"edge"})
                        if not sensitive:
                            unmatched.setdefault(label, (a, b))
            for c in cell:
                s["score_sum"] += c["score"]
                s["score_max"] = max(s["score_max"], c["score"])
                s["count"] += 1
                points.append(c)
                if len(points) == 2*capacity:
                    points.sort(key=_rank)
                    del points[capacity:]
    _require(not pending, "modular cell candidate address")
    points.sort(key=_rank)
    del points[capacity:]
    s.update(retained=len(points), dropped=s["count"]-len(points), top=points[:8])
    s["status"] = _status(s)
    _require(all(math.isfinite(s[key]) for key in _SCALARS) and all(map(math.isfinite, (sensitive_mass, cutoff_mass))),
             "modular cell candidate aggregate")
    rounding = dict(cells=uncertain, causes=dict(sorted(causes.items())), examples=examples,
                    score_bound=sensitive_mass, cutoff_bound=cutoff_mass)
    return s, points, unmatched, rounding


def _resolution(points, rules, level):
    """Промежутки на сохранённой опоре для всех отметок после отсечки."""
    nodes = [[x for x, _ in rule] for rule in (rules.high, rules.shifted, _fejer(level))]
    unresolved = sensitive = 0
    for c in points:
        p, w = c["phase"], c["spread"]
        g, b, ref = (panel_gap(rule, p) for rule in nodes)
        unresolved += max(g, b) > w or 2*g > ref
        # Попадание на узел меняет выбор из двух соседних интервалов.
        # Проверяем также две ближайшие фазы в пределах округления.
        eps = max(_GROUP, 1.e-10*w)
        near = abs(max(g, b)-w) <= eps or abs(2*g-ref) <= eps
        for x in (p-eps, p+eps):
            if -.5 < x < .5:
                a, d, z = (panel_gap(rule, x) for rule in nodes)
                near |= (max(a, d) > w or 2*a > z) != (max(g, b) > w or 2*g > ref)
        sensitive += near
    return int(unresolved), int(sensitive)


def _same(c, d):
    """Сравнение отметок, без проверки тождественности базисов LAPACK."""
    return (all(c[key] == d[key] for key in ("e", "k", "kind"))
            and math.isclose(c["phase"], d["phase"], abs_tol=1.e-10, rel_tol=0.)
            and math.isclose(c["score"], d["score"], abs_tol=1.e-12, rel_tol=1.e-8)
            and math.isclose(c["spread"], d["spread"], rel_tol=1.e-7))


def _compare_summary(saved, fresh, rounding, nz):
    # Граница расхождения дуг не зависит от собственных векторов.
    _require(math.isclose(saved["arc_difference"], fresh["arc_difference"], rel_tol=4*_GROUP),
             "modular cell candidate arc difference")
    changes = []
    limits = rounding["causes"]
    for name in _COUNTS:
        if saved[name] == fresh[name]:
            continue
        if name == "edge":
            limit = limits.get("edge", 0)
        elif name == "invalid":
            limit = sum(limits.get(k, 0) for k in ("positivity", "hermitian", "eigensolver"))
        elif name == "status":
            limit = 31 if rounding["cells"] or math.isclose(fresh["arc_difference"], 1.e-5,
                                                           rel_tol=4*_GROUP) else 0
        elif name == "ambiguous":
            limit = rounding["cells"]
        else:
            limit = (3*nz+2)*rounding["cells"]
        _require(abs(saved[name]-fresh[name]) <= limit, "modular cell candidate "+name)
        changes.append(name)
    for name in ("excluded_mass", "score_sum", "score_max"):
        # Суммируются положительные числа. Малые исключённые λ
        # сравниваем с абсолютной точностью их вычисления.
        atol = 16*_EPS*nz*fresh["cells"] if name == "excluded_mass" else 1.e-11
        if math.isclose(saved[name], fresh[name], rel_tol=1.e-8, abs_tol=atol):
            continue
        bound = "cutoff_bound" if name == "excluded_mass" else "score_bound"
        _require(abs(saved[name]-fresh[name]) <= rounding[bound]+atol,
                 "modular cell candidate "+name)
        changes.append(name)
    return changes


def _compare_points(saved, fresh, unmatched, changes, rounding, key):
    if key in unmatched:
        e, k = unmatched[key]
        raise ValueError(f"modular cell candidate {key} at e={e}, k={k}")
    if len(saved) == len(fresh) and all(_same(c, d) for c, d in zip(saved, fresh, strict=True)):
        return
    if not rounding["cells"]:
        # При равенстве оценок перестановка может заменить один
        # пространственный профиль другим. Значения сравниваем отдельно.
        a = sorted(c["score"] for c in saved)
        b = sorted(c["score"] for c in fresh)
        _require(len(a) == len(b) and all(math.isclose(x, y, rel_tol=1.e-8, abs_tol=1.e-12)
                                        for x, y in zip(a, b, strict=True)),
                 "modular cell candidate priority "+key)
    changes.append(key)


def _compare(t, low, high, moments, panels, retained):
    scale, h, capacity, level, requested = _validate(t, low, high, moments)
    rules = verify_panels(panels, t["axes"], level, cell_candidate_limit=requested)
    saved = panels["summary"]
    batches = {"top": saved["top"], "chosen": panels["chosen"]}
    if retained is not None:
        _require(type(retained) is list and len(retained) == saved["retained"] <= capacity,
                 "modular cell candidate retained count")
        for c in retained:
            _candidate(c, t["axes"], None)
        _require(identical(saved["top"], retained[:8]) and all(_rank(a) <= _rank(b) for a, b in pairwise(retained)),
                 "modular cell candidate retained priority")
        batches["retained_points"] = retained
    watch = ((key, c) for key, batch in batches.items() for c in batch)
    fresh, points, unmatched, rounding = _replay(low, high, moments, scale, h, capacity, watch)
    changes = _compare_summary(saved, fresh, rounding, high.shape[0])
    _compare_points(saved["top"], fresh["top"], unmatched, changes, rounding, "top")
    if retained is not None:
        _compare_points(retained, points, unmatched, changes, rounding, "retained_points")
    bounds, orders, ids, omitted = panel_layout(points, level)
    chosen = [points[i] for i in ids]
    _compare_points(panels["chosen"], chosen, unmatched, changes, rounding, "chosen")
    if len(bounds) != len(panels["bounds"]) or not np.allclose(bounds, panels["bounds"], atol=1.e-10, rtol=0.):
        changes.append("bounds")
    if orders != panels["orders"]:
        changes.append("orders")
    unresolved, sensitive = _resolution(points, rules, level)
    rounding["gaps"] = sensitive
    if len(omitted) != panels["omitted"]:
        _require(rounding["cells"] or "chosen" in changes, "modular cell candidate omitted")
        changes.append("omitted")
    if unresolved != panels["unresolved"]:
        _require(rounding["cells"] or "chosen" in changes
                 or abs(unresolved-panels["unresolved"]) <= sensitive, "modular cell candidate unresolved")
        changes.append("unresolved")
    reason = "no_candidates" if not points else "planned"
    if unresolved:
        reason = "budget" if omitted else "resolution"
    if reason != panels["reason"]:
        changes.append("panel_reason")
    limit = ["three_moments_only"]
    limit.extend(key for key in ("invalid", "ambiguous", "edge", "dropped") if fresh[key])
    if fresh["excluded_mass"]:
        limit.append("excluded_directions")
    if fresh["arc_difference"] > 1.e-5:
        limit.append("arc_difference")
    if reason != "planned":
        limit.append(reason)
    if omitted:
        limit.append("omitted")
    verified = not changes and not rounding["cells"] and not sensitive
    reported = {key: saved[key] if key in saved else panels["reason" if key == "panel_reason" else key]
                for key in changes if key != "retained_points"}
    if "retained_points" in changes:
        reported["retained_points"] = len(retained)
    result = dict(verification=verified, reason="reproduced" if verified else "rounding_sensitive",
                  coverage_verified=False, limits=limit, differences=changes, reported=reported, rounding=rounding,
                  summary=fresh, chosen=chosen, bounds=bounds, orders=orders, omitted=len(omitted),
                  unresolved=unresolved, panel_reason=reason)
    if "cell_candidate_limit" in t["operator"]:
        result.update(cell_candidate_limit=requested, candidate_capacity=capacity)
    return result


def verify_candidates(t, low, high, moments, panels, *, retained=None):
    """Воспроизвести отбор и проверить реально переданную опору одного полного шага.

    verification относится к воспроизведению выбора, coverage_verified всегда
    ложно. Две линии с одинаковыми профилями могут иметь те же M₀,M₁,M₂, что
    широкое распределение. На грани неразличимы стороны, при Γ→0 моменты
    могут совпасть с атомом. Чувствительность к округлению хранится отдельно
    от неоднозначности спектра. Список differences указывает поля расхождений
    с сохранённым свидетелем. Геометрию проверяем по сохранённой мере, число
    неразрешённых отметок на ней пересчитываем по всему восстановленному списку.
    """
    try:
        with np.errstate(divide="raise", over="raise", invalid="raise", under="ignore"):
            return _compare(t, low, high, moments, panels, retained)
    except (KeyError, AttributeError, IndexError, TypeError, ArithmeticError, np.linalg.LinAlgError) as exc:
        raise ValueError(f"invalid modular cell candidate {exc}") from exc
