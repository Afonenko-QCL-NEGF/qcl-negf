"""Первые два момента на фазе t=2φ для каждой энергетической ячейки."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _EPS, _require
from .equilibrium_bdd_replay import _CURRENT, _MATRIX, _NUMBER, _POWER, _gap
from .modular_cell_contour import _arc
from .modular_cell_mass import _inputs, _norm, _read

_ELEMENTS = 2**15
_MATRICES = {f"{name}{j}" for name in ("low_m", "high_m", "real_L", "real_P") for j in (1, 2)}
_EDGES = {"low_edge", "high_edge"}


def _number(x):
    return type(x) is float and math.isfinite(x) and x >= 0.


def _validate(t, files, low, high, moments, summary, rows, direct):
    _require(type(moments) is dict and moments.keys() == _MATRICES | _EDGES,
             "modular cell moment file set")
    order = t["operator"]["guard_order"]
    _require(type(order) is int and 2 <= order <= 64, "modular cell moment order")
    arrays = {key: moments[key] for key in _MATRICES}
    arrays.update(low=low, high=high, L=files["L"], P=files["P"])
    if rows is not None:
        arrays.update(used_n=files["used_n"], used_p=files["used_p"])
    if direct is not None and rows is not None and len(rows) == 3:
        arrays.update(centre_L=direct["L"], centre_P=direct["P"])
    scale, step = _inputs(t, arrays)
    ne, nk = high.shape[2:]
    for key in _EDGES:
        x = moments[key]
        _require(isinstance(x, np.ndarray) and x.dtype == np.float64 and x.shape == (ne, nk),
                 "modular cell moment edge axes "+key)
    validate_moment_summary(summary, ne, nk)
    return arrays, scale, step, order


def validate_moment_summary(summary, ne, nk):
    """Формат полного отчёта, включая уровни без сохранённых матриц."""
    _require(type(summary) is dict and summary.keys() == {"m1", "m2", "edge", "nested", "shifted"},
             "modular cell moment report")
    for name in ("nested", "shifted"):
        row = summary[name]
        _require(type(row) is dict and row.keys() == {"L1", "L2", "P1", "P2"}
                 and all(map(_number, row.values())), "modular cell moment "+name)
    for name in ("m1", "m2", "edge"):
        row = summary[name]
        vector = {"rings"} if name == "edge" else {"rings", "guard_rings"}
        scalar = {"risk", "low_height", "high_height"} if name == "edge" else {"contour", "kinetic"}
        _require(type(row) is dict and row.keys() == vector | scalar | {"peak"}
                 and all(_number(row[key]) for key in scalar)
                 and all(type(row[key]) is list and len(row[key]) == nk and all(map(_number, row[key]))
                         for key in vector), "modular cell moment fields "+name)
        p = row["peak"]
        _require(type(p) is dict and p.keys() == {"e", "k", "value"} and _number(p["value"])
                 and type(p["e"]) is int and 1 <= p["e"] <= ne and type(p["k"]) is int and 1 <= p["k"] <= nk,
                 "modular cell moment peak "+name)


def _extreme(out, key, values, start, k, *, minimum=False, **fields):
    _require(np.isfinite(values).all(), "modular cell moment nonfinite "+key)
    i = int(values.argmin() if minimum else values.argmax())
    v = float(values[i])
    old = out.get(key)
    if (old is None or (v < old["value"] if minimum else v > old["value"])
            or (v == old["value"] and (k+1, start+i+1) < (old["k"], old["e"]))):
        out[key] = dict(e=start+i+1, k=k+1, value=v, **fields)


def _defects(out, triple, start, k, scale):
    """Необходимые условия для положительной матричной меры на [−1,1].

    Интегрируем квадрат u+t·v и неотрицательный вес 1−t². Первый
    момент сам по себе может иметь любой знак. Плохое разрешение дуги
    сохраняем как численный дефект даже при нарушении положительности.
    """
    count, nz, _ = triple[0].shape
    h = np.empty((count, 2*nz, 2*nz), complex)
    blocks = h[:, :nz, :nz], h[:, :nz, nz:], h[:, nz:, nz:]
    for j, (m, block) in enumerate(zip(triple, blocks, strict=True)):
        adjoint = m.conj().swapaxes(1, 2)
        _extreme(out, "hermitian", _norm(m-adjoint)/scale, start, k, order=j)
        block[:] = .5*(m+adjoint)
    h[:, nz:, :nz] = blocks[1]
    for key, x in (("minimum_hankel", h), ("minimum_support", blocks[0]-blocks[2])):
        _extreme(out, key, np.linalg.eigvalsh(x)[:, 0], start, k, minimum=True)


def _observables(a, voltage, k, start, pairs, n, p):
    """Величины, линейные по обеим кинетикам при фиксированных n,p."""
    weight = a["spin"]*a["wk"][k]
    amps = weight*a["current_scale"]
    links = np.asarray(a["links"])
    stop = start+len(n)
    energy = np.asarray(a["en"][start:stop])-.5*voltage
    rows = []
    for j, (l, b) in enumerate(pairs):
        profile = (weight/a["target_dimless"])*l.diagonal(axis1=1, axis2=2).real.sum(axis=0)
        current = 2*(links*l.diagonal(offset=1, axis1=1, axis2=2).imag)
        gain = np.einsum("eij,eij->e", n.conj(), b)
        loss = np.einsum("eij,eij->e", p.conj(), l)
        collision = amps*(gain-loss).real
        # Σ w t E(φ) C(φ) = E(0) C₁ + ΔE C₂/2. Для t² понадобился бы C₃.
        power = a["energy_scale_eV"]*math.fsum(collision*(energy if j == 0 else .5*a["step"]))
        rows.append(np.r_[profile, amps*current.sum(axis=0), math.fsum(collision), power])
    return np.asarray(rows)


def _compare_rows(rows, values, nz):
    # Полное правило и порядок фаз сверяет verify_cell_history.
    _require(type(rows) is list and rows and all(len(r["profile"]) == nz and len(r["current"]) == nz+1
             and -.5 < r["phase"] < .5 and r["weight"] > 0. for r in rows)
             and abs(math.fsum(r["weight"] for r in rows)-1.) <= 2.e-13, "modular cell moment phase rows")
    data = np.asarray([[*r["profile"], *r["current"][1:-1], r["balance"]["collision_used"],
                        r["balance"]["used"]] for r in rows])
    x = np.asarray([2*r["phase"] for r in rows])
    w = np.asarray([r["weight"] for r in rows])
    expected = np.array([[math.fsum(c*column) for column in data.T] for c in (w*x, w*x*x)])
    return dict(profile=_gap(expected[:, :nz], values[:, :nz], "cell moment profile", _NUMBER),
                charge=_gap(expected[:, :nz].sum(1), values[:, :nz].sum(1), "cell moment charge", _NUMBER),
                current=_gap(expected[:, nz:-2], values[:, nz:-2], "cell moment current", _CURRENT) if nz > 1 else 0.,
                collision_used=_gap(expected[:, -2], values[:, -2], "cell moment collision", _CURRENT),
                used=_gap(expected[0, -1], values[:, -1].sum(), "cell moment used power", _POWER))


def _samples(peaks, ne):
    """Пики масс и краёв, затем расхождения дуг и соседи без повторений."""
    names = ("m0", "m1", "m2", "edge", "low_edge", "guard0", "guard1", "guard2")
    points = []
    for name in names:
        p = peaks[name]
        pair = p["e"]-1, p["k"]-1
        if pair not in points and (not name.startswith("guard") or p["value"] > 0.):
            points.append(pair)
    primary = tuple(points)
    for direction in (1, -1):
        for e, k in primary:
            if len(points) < 8 and 0 <= e+direction < ne and (e+direction, k) not in points:
                points.append((e+direction, k))
    return points


def _centre_m2(errors, x, rows, factor):
    """На трёх опорах t=a,0,b тождественно t²=(a+b)t−ab·1(t≠0)."""
    a, _, b = (2*r["phase"] for r in rows)
    w = rows[1]["weight"]
    for key in ("L", "P"):
        avg, centre = x[key], x["centre_"+key]
        ref = (a+b)*x["real_"+key+"1"]-a*b*factor*(avg-w*centre)
        err = _norm(x["real_"+key+"2"]-ref)
        size = np.maximum(1., factor*(_norm(avg)+w*_norm(centre)))
        worst = float(np.max(err/size))
        _require(worst <= _MATRIX, "modular cell moment centre "+key)
        errors[key] = max(errors.get(key, 0.), worst)


def _compare(summary, result, claims, nz):
    for name in ("m1", "m2", "edge"):
        row, actual = summary[name], result[name]
        for key, measured in actual.items():
            label = "cell moment "+name+" "+key
            if key == "peak":
                # В журнале допустим другой максимум при численной ничьей.
                # Проверяем значение именно в указанных журналом координатах.
                _require(math.isclose(claims[name], measured["value"], rel_tol=64*nz*nz*_EPS),
                         "modular "+label+" position")
                _gap(row[key]["value"], measured["value"], label, _MATRIX)
                _require(math.isclose(row[key]["value"], measured["value"], rel_tol=_MATRIX,
                                      abs_tol=np.finfo(float).tiny), "modular "+label+" value")
            elif key.endswith("_height"):
                # На больших порядках сама высота меньше абсолютного допуска.
                _require(math.isclose(row[key], measured, rel_tol=_MATRIX), "modular "+label)
            else:
                _gap(row[key], measured, label, _MATRIX)


def _measure(t, files, low, high, moments, summary, rows, direct):
    arrays, scale, step, order = _validate(t, files, low, high, moments, summary, rows, direct)
    nz, _, ne, nk = high.shape
    block = max(1, _ELEMENTS//(nz*nz))
    weight = step/(2*math.pi)
    defects = {key: {} for key in ("L", "P", "low", "high")}
    peaks, claims = {}, {}
    # При уровне 2 предыдущее правило состоит только из центра.
    # Оба его момента равны нулю для каждой кинетики.
    nested = ()
    centre = {}
    if rows is not None and len(rows) == 3:
        _require(rows[0]["phase"] < rows[1]["phase"] == 0. < rows[2]["phase"], "modular cell moment centre phase")
        nested = ("L1", "L2", "P1", "P2")
    names = "m1", "m2", "guard1", "guard2", "edge", *nested
    rings = {key: [] for key in names}
    totals = np.zeros((2, 2*nz+1))
    correction = np.zeros_like(totals)
    for k in range(nk):
        sums = {key: [] for key in names}
        for start in range(0, ne, block):
            part = np.s_[:, :, start:min(ne, start+block), k]
            x = {name: _read(arrays, part, name) for name in arrays}
            real = [(x[f"real_L{j}"], x[f"real_P{j}"]) for j in (1, 2)]
            for i, key in enumerate(("L", "P")):
                _defects(defects[key], (x[key]*weight, real[0][i], real[1][i]), start, k, scale)
            for key in ("low", "high"):
                _defects(defects[key], (x[key], x[key+"_m1"], x[key+"_m2"]), start, k, scale)
            if rows is not None:
                v = _observables(t["axes"], t["voltage"], k, start, real, x["used_n"], x["used_p"])
                delta = v-correction
                updated = totals+delta
                correction = (updated-totals)-delta
                totals = updated
                for key in nested:
                    sums[key].append(math.fsum(_norm(x["real_"+key])/scale))
                if nested and direct is not None:
                    _centre_m2(centre, x, rows, weight)
            errors = dict(m0=_norm((x["L"]+x["P"])*weight-x["high"]),
                          guard0=_norm(x["low"]-x["high"]))
            for j, (l, p) in enumerate(real, 1):
                ref = x[f"high_m{j}"]
                errors[f"m{j}"] = _norm(l+p-ref)
                errors[f"guard{j}"] = _norm(x[f"low_m{j}"]-ref)
            for key in _EDGES:
                edge = moments[key][start:start+block, k]
                _require((edge >= 0.).all(), "modular cell moment edge "+key)
                errors["edge" if key == "high_edge" else key] = 2.*edge
            for key, raw in errors.items():
                values = raw/scale
                _extreme(peaks, key, values, start, k)
                if key in sums:
                    sums[key].append(math.fsum(values))
                if key in summary:
                    p = summary[key]["peak"]
                    if k+1 == p["k"] and start < p["e"] <= start+len(values):
                        claims[key] = float(values[p["e"]-start-1])
        for key in names:
            rings[key].append(math.fsum(sums[key]))
    result = dict(defects=defects, peak_m0=peaks["m0"], peak_low_edge=peaks["low_edge"],
                  samples=_samples(peaks, ne), unverified=["nested", "shifted"], coverage_verified=False)
    for j in (1, 2):
        key = f"m{j}"
        kinetic, guard = rings[key], rings[f"guard{j}"]
        result[key] = dict(kinetic=max(kinetic), contour=max(guard), peak=peaks[key],
                           rings=kinetic, guard_rings=guard)
    result["edge"] = dict(risk=max(rings["edge"]), peak=peaks["edge"], rings=rings["edge"],
                          low_height=float(_arc(order, step)[1][0].imag*step),
                          high_height=float(_arc(2*order, step)[1][0].imag*step))
    _compare(summary, result, claims, nz)
    if nested:
        result["nested"] = {key: max(rings[key]) for key in nested}
        for key in nested:
            _gap(summary["nested"][key], result["nested"][key], "cell moment nested "+key, _MATRIX)
        result["unverified"].remove("nested")
        if direct is not None:
            result["centre_m2"] = centre
        else:
            result["unverified"].append("centre_m2")
    if rows is None:
        result["unverified"].append("rows")
    else:
        result["rows"] = _compare_rows(rows, totals, nz)
    return result


def verify_moments(t, files, low, high, moments, summary, *, rows=None, direct=None):
    """Сверить полный шаг. В peak индексы с единицы, в samples с нуля.

    Суммы по кольцам учитывают нормы до суммирования по энергии. Для
    каждой кинетики и обеих дуг приводятся наибольшая неэрмитовость
    относительно нормы проектора и два минимума спектра без нормировки.
    Вспомогательные вещественные правила nested и shifted не сохранены.
    На трёх узлах nested всё же проверяется по нулевой фазе. При
    наличии прямого центра direct проверяется также M₂ каждой кинетики.
    """
    try:
        with np.errstate(divide="raise", over="raise", invalid="raise", under="ignore"):
            return _measure(t, files, low, high, moments, summary, rows, direct)
    except (KeyError, AttributeError, IndexError, TypeError, ArithmeticError, np.linalg.LinAlgError) as exc:
        raise ValueError(f"invalid modular cell moment {exc}") from exc
