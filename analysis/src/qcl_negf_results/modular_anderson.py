"""Независимая сверка совместной метрики Андерсона по журналу подготовки."""
from __future__ import annotations

from collections import deque
import math

import numpy as np

from .equilibrium import _E, _EPS, _EPS0, _require
from .equilibrium_bdd_replay import _MATRIX
from .equilibrium_matsubara import _widths

_KINETIC = ("width", "n", "p")
_DEFECTS = ("dU", "profile", "number")
_JOINT = {*_KINETIC, *_DEFECTS, "limited", "denominators", "ridge"}
_MIX = {"joint", "clipped", "amount", "peak", "coeff"}


def _float(x):
    return type(x) is float and math.isfinite(x)


def _vector(x, n):
    return type(x) is list and len(x) == n and all(map(_float, x))


def _record(row, step, size, axes):
    mix, m = row["mixing"], row["metrics"]
    _require(type(mix) is dict and mix.keys() == _MIX and type(row["step"]) is int and row["step"] == step,
             "modular Anderson step or fields")
    d, nz = mix["joint"], axes["nz"]
    _require(type(d) is dict and d.keys()-{"failure"} == _JOINT and
             ("failure" not in d or d["failure"] is True) and all(_vector(d[k], size) for k in _KINETIC)
             and _vector(d["dU"], nz) and _vector(d["profile"], nz) and _float(d["number"])
             and _vector(d["denominators"], 6) and min(d["denominators"]) >= 0.
             and _float(d["ridge"]) and d["ridge"] > 0. and type(d["limited"]) is list
             and len(d["limited"]) == 3 and all(type(v) is bool for v in d["limited"]),
             "modular Anderson joint columns or defects")
    corrected = row["mode"] in ("charge", "transfer")
    thermal = row["mode"] == "thermal"
    _require(("before" in m) == thermal and ("after" in m) == corrected
             and _float(m["I"]) and _float(m["dU"]) and _float(m.get("before", m["I"]))
             and _float(m.get("after", m["I"])) and max(map(abs, d["dU"])) == m["dU"]
             and d["number"] == m.get("before", m["I"])-1., "modular Anderson dU or initial number")
    # При периодической границе полный заряд входного U равен единице.
    # После теплового корня или переноса профиль уже исправлен.
    imbalance = abs(math.fsum(d["profile"])-(m.get("after", m["I"])-1.))
    _require(imbalance <= 1.e-10+64*nz*_EPS*math.fsum(map(abs, d["profile"])),
             "modular Anderson profile charge")
    clipped, amount = mix["clipped"], mix["amount"]
    _require(type(clipped) is int and 0 <= clipped <= 2*axes["ne"]*axes["nk"]
             and _float(amount) and amount >= 0. and (clipped > 0 or amount == 0.),
             "modular Anderson clipping")
    c, peak = mix["coeff"], mix["peak"]
    _require(_vector(c, size) and _float(peak) and peak > 0.
             and abs(math.fsum(c)-1.) <= 8*size*_EPS*math.fsum(map(abs, c)),
             "modular Anderson affine sum")
    if peak > 50.:
        _require(c == [0.]*(size-1)+[1.], "modular Anderson fallback")
    else:
        _require(peak == max(map(abs, c)), "modular Anderson coefficient peak")
    return d


def _poisson_layout(t):
    p = t["passport"]
    widths = _widths(p)
    layers = p["resolved_physics"]["physical"]["layers"]
    epsilon = np.repeat([row["relative_permittivity"] for row in layers], p["cells"])
    coupling = _E/(_EPS0*p["E0_eV"]*p["L0_m"])*t["axes"]["target_dimless"]
    _require(widths.shape == epsilon.shape == (t["axes"]["nz"],) and (widths > 0.).all()
             and (epsilon > 0.).all() and 0. < coupling < math.inf, "modular Anderson Poisson geometry")
    resistance = (widths/epsilon+np.roll(widths/epsilon, -1))*.5
    return widths/math.fsum(widths), resistance, coupling


def _poisson(layout, d, mean):
    # Вычитаем уравнение для входного U из уравнения для его образа.
    # Непериодическая часть объёмного заряда отбрасывается окаймлением.
    # После интегрирования по граням фиксируем среднее dU, равное −mean.
    mass, resistance, coupling = layout
    profile = np.asarray(d["profile"])
    flux = np.cumsum(coupling*(mass*math.fsum(profile)-profile))
    flux -= (resistance @ flux)/math.fsum(resistance)
    potential = np.r_[0., np.cumsum((resistance*flux)[:-1])]
    potential -= mass @ potential + mean
    error = float(np.max(abs(potential-d["dU"])))
    _require(error <= _MATRIX, "modular Anderson Poisson profile or gauge")
    return error


def _kinetic(window, key):
    # Берём последние j+1 значений каждого столбца. Более старые строки
    # могли присутствовать в его исходном окне и уже выбыть из текущего.
    n = len(window)
    gram = np.empty((n, n))
    for j, entry in enumerate(window):
        gram[:j+1, j] = gram[j, :j+1] = entry[key][-j-1:]
    diag = gram.diagonal()
    _require((diag >= 0.).all() and not gram[diag == 0.].any(), "modular Anderson zero or negative "+key)
    # Удельные корреляции выявляют невозможные скалярные произведения
    # в малом хвосте даже при больших изменениях нормы вдоль окна.
    norm = np.sqrt(np.where(diag > 0., diag, 1.))
    corr = gram/np.outer(norm, norm)
    _require(np.max(abs(corr)) <= 1.+1.e-10 and np.linalg.eigvalsh(corr)[0] >= -n*1.e-10,
             "modular Anderson Gram positivity "+key)
    return gram


def _system(window, axes, floors):
    nz = axes["nz"]
    # Первые три блока содержат скалярные произведения по всем кольцам.
    # Последние три заново строим из физических векторов и скаляра.
    raw = [_kinetic(window, key) for key in _KINETIC]
    for key in _DEFECTS:
        vectors = np.array([d[key] for d in window]).reshape(len(window), -1)
        raw.append(vectors @ vectors.T)
    maxima = [float(b.diagonal().max()) for b in raw]
    limits = [f > s for f, s in zip(floors, maxima[3:], strict=True)]
    denominators = maxima[:3]+[max(f, s) for f, s in zip(floors, maxima[3:], strict=True)]
    last = window[-1]
    relative = 16*(nz+6)*_EPS
    _require(last["limited"] == limits, "modular Anderson floors")
    gram = np.zeros_like(raw[0])
    for j, (block, scale, saved) in enumerate(zip(raw, denominators, last["denominators"], strict=True)):
        _require(math.isclose(scale, saved, rel_tol=0. if j < 3 else relative), "modular Anderson denominator")
        if scale:
            gram += block/scale
    return gram


def _regularized(gram, mix, *, tolerance=1.e-10):
    """Проверить номинальную поправку и редкий повтор при численном отказе.

    Если малый сдвиг потерян на диагонали, повтор использует полный
    масштаб матрицы. На регулярной матрице этот выбор запрещён.
    """
    default = max(1.e-42, float(gram.diagonal().min())*1.e-12)
    eye = np.eye(len(gram))
    matrix = gram+default*eye
    detail = mix.get("joint", mix)
    saved = detail.get("ridge")
    if saved is None or math.isclose(saved, default, rel_tol=tolerance):
        if not detail.get("failure"):
            return matrix, default
    rescue = max(default, float(np.max(abs(gram)))*1.e-12)
    spec = abs(np.linalg.eigvalsh(matrix))
    _require((saved is None or math.isclose(saved, rescue, rel_tol=tolerance))
             and spec.min() <= 128*len(gram)*_EPS*spec.max(), "modular Anderson ridge or rank")
    return gram+rescue*eye, rescue


def _coefficients(a, mix, nz):
    """Минимум cᵀAc при Σc=1. Масштабируем неизвестные диагональю A.

    После преобразования c=u·v поэлементно, ‖u‖=1. В оптимуме Bv
    параллелен u. Проверка этого условия остаётся обязательной даже
    при плохой обусловленности. При возврате к последней пробе исходный
    вектор заменён и из него для сверки остаётся только пик.
    """
    diag = np.sqrt(a.diagonal())
    b = a/np.outer(diag, diag)
    u = 1./diag
    u /= np.linalg.norm(u)
    n = len(u)
    saved = np.asarray(mix["coeff"])
    peak = mix["peak"]
    fallback = peak > 50.
    tolerance = 16*(n+nz)*_EPS
    backward = 0.
    if mix.get("joint", mix).get("failure", False):
        # Если обе системы отказали, нельзя признать шаг результатом
        # минимизации. Подтверждаем только выбор последней прямой пробы.
        eig = abs(np.linalg.eigvalsh(a))
        _require(peak == 1. and np.array_equal(saved, np.eye(n)[-1])
                 and eig.min() <= 128*n*_EPS*eig.max(), "modular Anderson failed rescue")
        return math.inf, 0., None, None, True
    if not fallback:
        vector = saved/u
        image = b @ vector
        perpendicular = image-u*(u @ image)
        backward = float(np.linalg.norm(perpendicular)/(np.linalg.norm(b, np.inf)*np.linalg.norm(vector)))
        _require(backward <= tolerance, "modular Anderson stationary coefficients")
    eig = np.abs(np.linalg.eigvalsh(b))
    smallest = float(eig.min())
    condition = float(eig.max())/smallest if smallest else math.inf
    try:
        v = np.linalg.solve(b, u)
        norm = float(u @ v)
        _require(np.isfinite(v).all() and math.isfinite(norm) and norm != 0., "modular Anderson solve")
        v /= norm
    except np.linalg.LinAlgError:
        # При потере ранга у восстановленной матрицы её обращение не
        # подтверждает прямую ошибку и решение по порогу 50.
        _require(tolerance*condition >= 1., "modular Anderson singular matrix")
        return condition, backward, None, None, True
    expected = u*v
    predicted = float(np.max(np.abs(expected)))
    peak_error = abs(predicted-peak)
    coeff_error = None if fallback else float(np.max(abs(expected-saved)))
    # Отклонения от решения лежат в u⊥. Матрица на этом подпространстве
    # может быть хорошо обусловлена даже при почти вырожденной B.
    # Отражение Хаусхолдера даёт ортонормированный базис u⊥ без SVD.
    bound = 0.
    if n > 1:
        z = u.copy()
        z[-1] += 1.
        basis = np.eye(n)[:, :-1]-np.outer(z, z[:-1])/(1.+u[-1])
        curvature = float(np.min(abs(np.linalg.eigvalsh(basis.T @ b @ basis))))
        resolution = tolerance*float(eig.max())
        bound = (max(1.e-12, resolution*float(np.linalg.norm(v))/(curvature-resolution))
                 if curvature > resolution else math.inf)
    _require(peak_error <= bound and (coeff_error is None or coeff_error <= bound),
             "modular Anderson coefficient or fallback mismatch")
    uncertain = bound > 1.e-6*max(1., predicted) or abs(predicted-50.) <= bound
    return condition, backward, coeff_error, peak_error, uncertain


def _count(steps):
    return dict(count=len(steps), first_step=steps[0] if steps else None)


def _replay(t):
    request, rows = t.get("request", {}), t.get("preparation", [])
    _require(type(request) is dict and type(rows) is list, "modular Anderson history")
    if "anderson" not in request:
        _require(all("joint" not in row["mixing"] for row in rows), "modular unexpected Anderson witness")
        return {}
    mode, depth = request["anderson"], request.get("history", 0)
    _require(mode in ("joint", "joint_floor") and type(depth) is int and 2 <= depth <= 24,
             "modular Anderson option or depth")
    _require("preparation" in t, "modular Anderson missing history")
    a = t["axes"]
    _require(all(type(a[key]) is int and a[key] > 0 for key in ("nz", "ne", "nk"))
             and _float(a["kT"]) and a["kT"] > 0., "modular Anderson axes")
    scales = (1.e-10*a["kT"], 1.e-10/math.sqrt(a["nz"]), 1.e-11)
    floors = [v*v if mode == "joint_floor" else 0. for v in scales]
    window = deque(maxlen=depth)
    limited = {key: [] for key in _DEFECTS}
    fallback, uncertain, rescued = [], [], []
    layout = _poisson_layout(t) if rows and "passport" in t else None
    condition = backward = coeff = peak = poisson = 0.
    missing = clipped = checked = 0
    for step, row in enumerate(rows, 1):
        d = _record(row, step, min(step, depth), a)
        if layout is not None:
            poisson = max(poisson, _poisson(layout, d, row["metrics"]["mean"]))
        window.append(d)
        gram = _system(window, a, floors)
        mix = row["mixing"]
        matrix, ridge = _regularized(gram, mix, tolerance=16*(a["nz"]+6)*_EPS)
        if ridge != max(1.e-42, float(gram.diagonal().min())*1.e-12):
            rescued.append(step)
        cond, error, dc, dp, sensitive = _coefficients(matrix, mix, a["nz"])
        condition, backward = max(condition, cond), max(backward, error)
        coeff, peak = max(coeff, dc or 0.), max(peak, dp or 0.)
        missing += dp is None
        checked += dc is not None
        clipped += mix["clipped"]
        for key, flag in zip(_DEFECTS, d["limited"], strict=True):
            if flag:
                limited[key].append(step)
        if mix["peak"] > 50. or d.get("failure"):
            fallback.append(step)
        if sensitive:
            uncertain.append(step)
    unverified = ["kinetic_products", "mixed_matrices", "clipping"]
    if layout is None:
        unverified.append("poisson_profile")
    if fallback:
        unverified.append("coefficients_before_fallback")
    if uncertain:
        unverified.append("sensitive_coefficients")
    return dict(status="sensitive" if uncertain else "checked", mode=mode, steps=len(rows), depth=depth,
                limited={key: _count(steps) for key, steps in limited.items()}, fallback=_count(fallback),
                uncertain=_count(uncertain), rescued=_count(rescued), unresolved=missing, coefficient_steps=checked,
                clipped=clipped, unverified=unverified,
                max_condition=condition if math.isfinite(condition) else None, max_poisson_error=poisson,
                max_backward_error=backward, max_coeff_error=coeff, max_peak_error=peak)


def verify_anderson(t):
    """Сверить каждый шаг подготовки после проверки плана и порядка шагов.

    max_condition относится к матрице с единичной диагональю. Сами
    невязки кинетик, матрицы смешанных проб и их проекции на конус
    положительности в журнале не записаны. Шаги нумеруются с единицы.
    """
    try:
        with np.errstate(over="raise", divide="raise", invalid="raise", under="ignore"):
            return _replay(t)
    except (AttributeError, KeyError, TypeError, IndexError, ArithmeticError, np.linalg.LinAlgError) as exc:
        raise ValueError(f"invalid modular Anderson {exc}") from exc
