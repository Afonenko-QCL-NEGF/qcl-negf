"""Выборочное независимое обращение БДД на двух верхних дугах энергетической ячейки."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _EPS, _require
from .modular_cell_mass import _norm
from .modular_green import _LIMIT, _geometry, _selection


def _moment_arrays(moments, shape):
    """Моменты дуг и одна общая либо две раздельные вещественные меры."""
    if moments is None:
        return ()
    arcs = {"low_m1", "low_m2", "high_m1", "high_m2", "low_edge", "high_edge"}
    common = ("real_m1", "real_m2")
    split = ("real_L1", "real_L2", "real_P1", "real_P2")
    _require(isinstance(moments, dict) and moments.keys() in (arcs.union(common), arcs.union(split)),
             "modular cell moment file set")
    for key, x in moments.items():
        dtype, dims = (float, shape[2:]) if key.endswith("_edge") else (complex, shape)
        _require(isinstance(x, np.ndarray) and x.dtype == np.dtype(dtype) and x.shape == dims,
                 "modular cell moment axes or type "+key)
    return common if "real_m1" in moments else split


def _moment_error(moments, key, e, k, measured):
    saved = moments[key][..., e, k]
    edge = key.endswith("_edge")
    _require(np.isfinite(saved).all() and (not edge or saved >= 0.),
             f"modular cell moment {key} at e={e}, k={k}")
    norm = abs if edge else _frobenius
    size = norm(measured)
    error = float(norm(saved-measured)/max(1., size))
    _require(math.isfinite(size) and error <= _LIMIT, f"modular cell moment {key} at e={e}, k={k}")
    return error


def _validate(t, files, low, high, max_bytes, max_work):
    a, op, shift = t["axes"], t["operator"], t["shift"]
    nz, ne, nk, step = a["nz"], a["ne"], a["nk"], a["step"]
    order, periods = op.get("guard_order"), op["periods"]
    _require(op["quadrature"] == "adaptive" and op["dispersion"] == "causal" and op["tails"] == 0
             and op["backend"] in ("band", "direct") and t["model"]["representation"] == "bdd_coordinates"
             and type(order) is int and 2 <= order <= 64 and type(periods) is int
             and periods == t["configuration"]["bdd_periods"] and periods >= 3 and periods % 2 == 1,
             "modular cell contour operator")
    _require(type(max_bytes) is int and type(max_work) is int and max_work > 0
             and max_bytes >= 64*(nz*nz+ne), "modular cell contour budget")
    _require(min(nz, ne) >= 2 and nk >= 1 and type(shift) is int and abs(shift) < ne
             and 0 < step < math.inf and math.isfinite(t["voltage"]) and t["voltage"] == shift*step,
             "modular cell contour axes")
    en = np.asarray(a["en"])
    _require(en.shape == (ne,) and np.isfinite(en).all() and (np.diff(en) > 0).all()
             and max(abs(np.diff(en)-step)) <= 128*_EPS*max(max(abs(en)), step), "modular cell contour grid")
    pad = (periods//2)*abs(shift)
    if "plan" in t:
        plan = t["plan"]
        _require(plan["pad"] == pad and ("cell" not in plan or plan["cell"]["guard_order"] == order),
                 "modular cell contour plan")
    for array in (low, high, files["used_n"], files["used_p"], files["L"], files["P"]):
        _require(isinstance(array, np.ndarray) and array.dtype == np.dtype(complex)
                 and array.shape == (nz, nz, ne, nk), "modular cell contour matrix")
    return order, periods//2, pad


def _peak(files, high, weight, block):
    """Максимум именно этого шага. При равенстве сохраняем первую пару в порядке k,e."""
    _, _, ne, nk = high.shape
    best = -1.
    for k in range(nk):
        for start in range(0, ne, block):
            part = np.s_[:, :, start:min(ne, start+block), k]
            gap = (files["L"][part]+files["P"][part])*weight-high[part]
            errors = _norm(gap.transpose(2, 0, 1))
            _require(np.isfinite(errors).all(), "modular cell contour peak")
            i = int(errors.argmax())
            if errors[i] > best:
                e0, k0, best = start+i, k, errors[i]
    return [(e0, k0), (e0+1 if e0+1 < ne else e0-1, k0)]


def _classes(points, ne, shift, h):
    groups = {}
    stride = abs(shift) or ne
    for e, k in points:
        lane = e % stride
        count = 1+(ne-1-lane)//stride
        position = (e-lane)//stride
        if shift < 0:
            position = count-1-position
        origin = e+(count//2-position)*shift
        groups.setdefault((k, origin, count+2*h), {})[position+h] = e
    return groups


def _width(files, k, sl):
    width = files["used_n"][:, :, sl, k]+files["used_p"][:, :, sl, k]
    _require(np.isfinite(width).all(), "modular cell contour width")
    return .5*(width+width.conj().swapaxes(0, 1))


def _diagonal(files, k, ne, block):
    # Не выводим диагональность из названия модели. На входе может быть
    # иная пара. Сокращаем только при точном нуле всех внедиагональных Γ.
    for start in range(0, ne, block):
        x = _width(files, k, slice(start, min(ne, start+block)))
        if np.count_nonzero(x) != np.count_nonzero(x.diagonal(axis1=0, axis2=1)):
            return False
    return True


def _plans(t, files, low, high, samples, max_bytes, max_work, moments=None, *, grouped=True):
    order, h, pad = _validate(t, files, low, high, max_bytes, max_work)
    _moment_arrays(moments, high.shape)
    nz, _, ne, nk = high.shape
    block = min(ne, max(1, 2**16//(nz*nz)), max_bytes//(128*nz*nz))
    _require(block >= 1, "modular cell contour memory budget")
    search = 0
    if samples is None:
        search = 6*nz*nz*ne*nk
        _require(search <= max_work, "modular cell contour peak work budget")
        samples = _peak(files, high, t["axes"]["step"]/(2*np.pi), block)
    points = _selection(t, files, samples)
    rings = {k for _, k in points}
    scan = 4*ne*nz*nz
    per_cut = 0 if moments is None else 6*order*(16*nz*nz+12)+64*nz*nz+4*nz
    # До чтения Γ проверяем обязательную работу для одного среза
    # либо всей выборки, если делить её запрещено.
    initial = scan+per_cut if grouped else scan*len(rings)+per_cut*len(points)
    _require(search+initial+9*order**3 <= max_work, "modular cell contour work budget")
    diagonal = {k: _diagonal(files, k, ne, block) for k in rings}

    def price(part, peak):
        # Поиск пика один раз. Проверку диагональности кольца консервативно
        # закладываем в каждую порцию, где оно встречается.
        work = peak+scan*len({k for _, k in part})+per_cut*len(part)+9*order**3
        groups = _classes(part, ne, t["shift"], h)
        return _estimate(part, groups, diagonal, high.shape, block, pad, order, max_bytes, work, moments)

    whole = price(points, search)
    if whole[-1]["estimated_work"] <= max_work:
        return whole, [whole]
    _require(grouped, "modular cell contour work budget")
    # Энергии одной цепи следуют подряд. Для ≤8 позиций перебираем
    # границы порций до первого обращения, минимизируя сначала число
    # порций, затем работу с учётом повторных БПФ и проходов по торцам.
    stride = abs(t["shift"]) or ne
    ordered = sorted(points, key=lambda p: (p[1], p[0] % stride, p[0]))
    best = [(0, 0, [])]
    for stop in range(1, len(points)+1):
        choices = []
        for start in range(stop):
            part = price(ordered[start:stop], search if not start else 0)
            work = part[-1]["estimated_work"]
            if work <= max_work:
                count, total, plans = best[start]
                choices.append((count+1, total+work, plans+[part]))
        _require(choices, "modular cell contour work budget")
        best.append(min(choices, key=lambda item: item[:2]))
    return whole, best[-1][2]


def _estimate(points, groups, diagonal, shape, block, pad, order, max_bytes, work, moments):
    nz, _, ne, nk = shape
    size = 1 << (2*(ne+pad)-2).bit_length()
    nodes = 6*order
    fixed = 16*(20*order**2+4*nz*nk+16*len(points)*nz*nz+16*size)
    if moments is not None:
        # Обе дуги, дополнительные суммы, их антиэрмитовы части и веса.
        fixed += 16*(16*len(points)*nz*nz+12*nodes+4*len(points))
    peak_bytes = 128*block*nz*nz
    plans = {}
    for key, cuts in groups.items():
        k, _, length = key
        columns = nz if diagonal[k] else nz*nz
        # Один образ Γ и один класс. На пакете фаз храним значения Σ
        # только на строках класса. Обратная БПФ идёт частями по координатам.
        base = fixed+16*(columns*(size+4*ne)+length*(nz+8))
        phase = 16*(2*columns*length+32*nz*nz+5*size+8*length)
        column = 16*(3*size+2*length)
        batch = min(64, 4*order, (max_bytes-base)//(phase+column))
        _require(batch >= 1, "modular cell contour memory budget")
        group = min(columns, ((max_bytes-base)//batch-phase)//column)
        peak_bytes = max(peak_bytes, base+batch*(phase+group*column))
        fft_work = size*(size.bit_length()-1)
        blocks = length-1+max(cuts)-min(cuts)
        work += columns*fft_work+nodes*((columns+1)*fft_work+(columns+12)*size
                                       +blocks*(4*nz if diagonal[k] else nz**3)+len(cuts)*nz**3)
        plans[key] = diagonal[k], batch, group
    return points, groups, plans, order, size, pad, dict(estimated_bytes=peak_bytes, estimated_work=work)


def _plan(t, files, low, high, samples, max_bytes, max_work, moments=None):
    return _plans(t, files, low, high, samples, max_bytes, max_work, moments, grouped=False)[0]


def _arc(order, step):
    """Углы двух полудуг от ближайшего края. Вес уже содержит dE/(2π)."""
    x, w = np.polynomial.legendre.leggauss(order)
    t = np.repeat((x+1.)/2., 2)
    theta = (.5*np.pi)*t**3
    side = np.tile([0, 1], order)
    sign = 1-2*side
    offset = sign*np.sin(theta/2.)**2 + .5j*np.sin(theta)
    weights = (3./16.)*step*np.repeat(w, 2)*t*t*(np.sin(theta)+1j*sign*np.cos(theta))
    _require(np.all(offset.imag*step > 0.) and np.all(abs(weights) > 0.), "modular cell contour arc")
    return side, offset, weights


def _kernel(side, offset, radius, size):
    """Интеграл Коши для каждого лага. Аргумент отношения из atan2 лежит в (−π,0)."""
    lags = np.arange(-radius, radius+1)
    kernel = np.zeros((len(offset), size), complex)
    far = abs(lags) > 1
    for row, edge, z in zip(kernel, side, offset, strict=True):
        # Не округлять смещение у правого края в точную единицу.
        a = (lags+edge)+z.real
        b = (lags+edge-1)+z.real
        y = z.imag
        real = np.empty_like(a)
        real[far] = .5*np.log1p((a[far]+b[far])/(b[far]**2+y*y))
        real[~far] = np.log(np.hypot(a[~far], y)/np.hypot(b[~far], y))
        row[lags] = (real+1j*np.arctan2(-y, a*b+y*y))/(2*np.pi)
    return np.fft.fft(kernel, axis=1)


def _sigma(spectrum, kernel, rows, group):
    # Оба треугольника умножаются на одно комплексное ядро. Сама Σ
    # внутри верхней полуплоскости не обязана быть эрмитовой.
    out = np.empty((len(kernel), len(rows), len(spectrum)), complex)
    for first in range(0, len(spectrum), group):
        sl = slice(first, first+group)
        values = np.fft.ifft(kernel[:, None]*spectrum[None, sl], axis=-1)
        out[:, :, sl] = values[:, :, rows].transpose(0, 2, 1)
    _require(np.isfinite(out).all(), "modular cell contour dispersion")
    return out


def _inverse(energy, bare, sigma, links, hop, cuts, diagonal):
    """Два прохода по полуцепям. Фазы проходят обращение одновременно."""
    length, nz = bare.shape
    idx = np.arange(nz)
    off = -np.diag(links, 1)-np.diag(links, -1)
    if diagonal:
        np.subtract(energy[:, None, None]-bare, sigma, out=sigma)
    else:
        sigma = sigma.reshape(len(energy), length, nz, nz)

    def block(j):
        if diagonal:
            m = np.broadcast_to(off, (len(energy), nz, nz)).astype(complex)
            m[:, idx, idx] = sigma[:, j]
        else:
            m = off-sigma[:, j]
            m[:, idx, idx] += energy[:, None]-bare[j]
        return m

    def boundary(left):
        inner, outer = (0, -1) if left else (-1, 0)
        last = max(cuts) if left else min(cuts)
        order = range(last+1) if left else range(length-1, last-1, -1)
        sites = idx if left else idx[::-1]
        bonds = np.r_[hop, links if left else links[::-1]]**2
        unit = np.eye(nz)[outer]
        result, g = {}, np.zeros(len(energy), complex)
        for j in order:
            if j in cuts:
                result[j] = g
            if j == last:
                break
            if diagonal:
                for i, v in zip(sites, bonds, strict=True):
                    g = 1./(sigma[:, j, i]-v*g)
            else:
                m = block(j)
                m[:, inner, inner] -= hop**2*g
                g = np.linalg.solve(m, unit)[:, outer]
        return result

    left, right = boundary(True), boundary(False)
    for j, e in cuts.items():
        matrix = block(j)
        matrix[:, 0, 0] -= hop**2*left[j]
        matrix[:, -1, -1] -= hop**2*right[j]
        yield e, np.linalg.solve(matrix, np.eye(nz))


def _integrals(t, files, geometry, key, cuts, plan, rules, size, pad, *, moments):
    k, origin, length = key
    diagonal, batch, group = plan
    a, nz = t["axes"], t["axes"]["nz"]
    d, links, (hop, wall_l, wall_r) = geometry
    offsets = np.arange(length)-length//2
    rows = origin+offsets*t["shift"]
    bare = d[:, k]-offsets[:, None]*t["voltage"]
    bare[0, 0] += wall_l
    bare[-1, -1] += wall_r
    if diagonal:
        # Отсутствие всех внедиагональных элементов уже проверено частями.
        n, p = (files[name][:, :, :, k].diagonal(axis1=0, axis2=1).real for name in ("used_n", "used_p"))
        width = (n+p).T
    else:
        width = _width(files, k, slice(None)).reshape(nz*nz, a["ne"])
    spectrum = np.fft.fft(width, n=size, axis=1)
    del width
    for label, (side, z, weights) in rules.items():
        sums = [{e: np.zeros((nz, nz), complex) for e in cuts.values()} for _ in range(3 if moments else 1)]
        if moments:
            edge = dict.fromkeys(cuts.values(), 0.)
            # На дуге t комплексное. Умножаем вес до построения i(B−B†).
            phase = (2*side-1)+2*z
            coefficients = (weights, weights*phase, weights*phase**2)
        else:
            coefficients = (weights,)
        for first in range(0, len(weights), batch):
            part = slice(first, first+batch)
            kernel = _kernel(side[part], z[part], a["ne"]+pad-1, size)
            sigma = _sigma(spectrum, kernel, rows, group)
            energy = a["en"][origin]+((side[part]-.5)+z[part])*a["step"]
            for e, g in _inverse(energy, bare, sigma, links, hop, cuts, diagonal):
                for total, coeff in zip(sums, coefficients, strict=True):
                    total[e] += np.einsum("i,ijk->jk", coeff[part], g)
                if moments and first < 2:
                    # Первые два узла — ближайшие к левому и правому краям.
                    # Даже при batch=1 учитываем каждый ровно один раз, без w.
                    for j in range(min(2-first, len(g))):
                        eta = a["step"]*z[first+j].imag
                        edge[e] -= float(eta*g[j].trace().imag)
            del sigma, kernel
        for j, total in enumerate(sums):
            name = label if not j else f"{label}_m{j}"
            yield name, {e: 1j*(m-m.conj().T) for e, m in total.items()}
        if moments:
            yield label+"_edge", edge


def _frobenius(x):
    _require(np.isfinite(x).all(), "modular cell contour nonfinite matrix")
    return float(_norm(x[None])[0])


def verify_cell_contour(t, files, low, high, samples=None, *, moments=None, max_bytes=128*2**20, max_work=2**32):
    """Сверить два записанных порядка по входной паре и U на выбранных (e,k) БДД.

    Индексы с нуля. По умолчанию выбираются наибольшая местная ошибка
    массы двух кинетик и соседняя ячейка. При наличии moments проверяются
    первые два момента на общей шкале t=2φ и сумма двух краевых откликов.
    Моменты L и P на вещественной оси проверяет verify_cell_green.
    В память не входят отображённые файлы. Согласие на этих дугах не
    устанавливает полноту покрытия.
    """
    plan = _plan(t, files, low, high, samples, max_bytes, max_work, moments)
    return _run(t, files, low, high, moments, _geometry(t, files), plan)


def _run(t, files, low, high, moments, geometry, plan):
    points, groups, plans, order, size, pad, cost = plan
    scale = math.sqrt(t["axes"]["nz"])
    weight = t["axes"]["step"]/(2*np.pi)
    checked = {}
    with np.errstate(divide="raise", invalid="raise", over="raise"):
        rules = {name: _arc(degree, t["axes"]["step"]) for name, degree in (("low", order), ("high", 2*order))}
        for key, cuts in groups.items():
            k, origin, length = key
            masses = dict(_integrals(t, files, geometry, key, cuts, plans[key], rules, size, pad,
                                     moments=moments is not None))
            for j, e in cuts.items():
                errors = {}
                for name, saved in (("low", low), ("high", high)):
                    x = masses[name][e]
                    errors[name] = _frobenius(saved[:, :, e, k]-x)/max(1., _frobenius(x))
                    _require(errors[name] <= _LIMIT, f"modular cell contour {name} at e={e}, k={k}")
                if moments is not None:
                    for name, result in masses.items():
                        if name not in ("low", "high"):
                            errors[name] = _moment_error(moments, name, e, k, result[e])
                ref = masses["high"][e]
                kinetic = weight*(files["L"][:, :, e, k]+files["P"][:, :, e, k])
                checked[e, k] = dict(e=e, k=k, origin=origin, periods=length, offset=j-length//2, errors=errors,
                                     diagonal=plans[key][0], phase_batch=plans[key][1],
                                     mass_error=_frobenius(kinetic-ref)/scale,
                                     guard_error=_frobenius(masses["low"][e]-ref)/scale,
                                     trace=float(ref.trace().real))
    return dict(status="checked", index_base=0, orders=dict(low=order, high=2*order), limit=_LIMIT,
                samples=[checked[p] for p in points], coverage_verified=False,
                max_error=max(max(row["errors"].values()) for row in checked.values()), **cost)


def verify_cell_contour_groups(t, files, low, high, samples=None, *, moments=None,
                               max_bytes=128*2**20, max_work=2**32):
    """Проверить все срезы порциями с отдельным лимитом на каждую.

    Каждая позиция целиком проходит оба порядка дуг и заданные моменты.
    Оценка суммарной работы включает повторные проходы отдельных порций,
    объём памяти соответствует пику. Проверка полноты выборки относится
    только к списку срезов и не доказывает полноту покрытия спектра.
    """
    _require(type(max_work) is int and 0 < max_work <= 2**32, "modular cell contour group work budget")
    whole, plans = _plans(t, files, low, high, samples, max_bytes, max_work, moments)
    points, order = whole[0], whole[3]
    positions = [[points.index(p) for p in plan[0]] for plan in plans]
    _require(sorted(i for part in positions for i in part) == list(range(len(points))),
             "modular cell contour group coverage")
    expected = {"low", "high"}
    if moments is not None:
        expected.update(("low_m1", "low_m2", "high_m1", "high_m2", "low_edge", "high_edge"))
    geometry = _geometry(t, files)
    rows = [None]*len(points)
    batches = []
    for plan, indices in zip(plans, positions, strict=True):
        result = _run(t, files, low, high, moments, geometry, plan)
        for i, row in zip(indices, result["samples"], strict=True):
            _require((row["e"], row["k"]) == points[i], "modular cell contour group position")
            _require(row["errors"].keys() == expected, "modular cell contour incomplete orders or moments")
            rows[i] = row
        batches.append({**plan[-1], "positions": indices, "max_error": result["max_error"]})
    return {"status": "checked", "index_base": 0, "limit": _LIMIT, "samples": rows,
            "orders": {"low": order, "high": 2*order}, "max_error": max(part["max_error"] for part in batches),
            "coverage_verified": False, "sample_coverage_verified": True,
            "work_limit_per_batch": max_work, "byte_limit_per_batch": max_bytes, "batches": batches,
            "unsplit_estimated_work": whole[-1]["estimated_work"],
            "estimated_work": sum(part["estimated_work"] for part in batches),
            "estimated_bytes": max(part["estimated_bytes"] for part in batches)}
