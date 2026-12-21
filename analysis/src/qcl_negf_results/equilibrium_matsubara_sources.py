"""Свежие пять Σ на заданной G. Нулевое поле и вещественный базис БДД."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import (
    _CHANNELS,
    _E,
    _EPS,
    _EPS0,
    _HBAR,
    _KB,
    _ifr_vertex,
    _impurity_mode,
    _impurity_model,
    _periodic_screening,
    _require,
    _same,
    _unit,
    _values,
)
from .equilibrium_annular import annular_faces, annular_transfer

_BLOCK_LIMIT = 1e-12
_CHANNEL_LIMIT = 1e-10

# В этих двух архивных сборках порядок II был значением по умолчанию в Solver.
# На карточке angles по-прежнему задаёт общий азимут LO и IFR. Индексируем
# только по проверенной паре SHA исходников, без привязки к полю или сетке.
_ARCHIVE_II = {
    # df0cd838
    "eef9a99163f2ad29a9ba8df3721d638db544b206e3c1ab661cca4bb9bd05d4b5":
        ("17a11cadd6d0684772bfaa627b2fcc72bebb173ea63554f5703bf1be258540eb", 24),
    # f1f501d1
    "0e9584a35aecfa270b1e68a228ce8fbaadf8b7bb78f55f61ac2369e69d5fec22":
        ("424957f3f4860ceb44f2e0c5b9931151b4c3ad36bc191394e4f374fd2e7b3f8a", 32),
}


def operator_source(t):
    """Сохранённые порядки действуют на всех осях от мнимых частот до измерения поля."""
    source = t.get("source_identity")
    if "bdd_quadrature" in t.get("configuration", {}):
        return dict(source, quadrature=t["bdd_applied"]["quadrature"]["applied"])
    return source


def _impurity_order(p, source):
    if source is None:
        return None
    if "quadrature" in source:
        return source["quadrature"]["impurity"] if p.get("impurity_radial", "node") == "node" else None
    known = _ARCHIVE_II.get(source["core"]["source_tree_sha256"])
    if known is None:
        return None
    runner, order = known
    _require(source["runner"]["source_tree_sha256"] == runner, "unverified impurity angle implementation")
    if p.get("impurity_radial", "node") == "node" and p["angular_method"] == "uniform":
        return order
    return None


def _impurity_angles(order):
    # Интеграл dφ/π от 0 до π при φ = πu². Мера по радиусу применяется отдельно.
    nodes, weights = np.polynomial.legendre.leggauss(order)
    u = (nodes+1)/2
    return np.sin(.5*np.pi*u*u), weights*u


def _pairs(k, count, *, midpoints=False):
    """Азимуты всего круга для статических вершин, середины [0,π] для LA."""
    _require(type(count) is int and count > 0, "Matsubara angular order")
    u = np.arange(count)/count
    half = np.pi*(u + .5/count)/2 if midpoints else np.pi*u
    sine = np.sin(half)
    for i, j in zip(*np.triu_indices(len(k)), strict=True):
        a, b = k[i], k[j]
        q = np.hypot(a-b, 2*math.sqrt(a*b)*sine) if a*b else np.array([abs(a-b)])
        yield i, j, q


def _sites(g, probes, strength, weights):
    """Суммируем независимые интерфейсы. Одна высота действует по обе стороны каждой границы."""
    if probes.ndim == 3:
        # B = Qᵀ diag(D) Q. Сначала свёртка по k, затем B X B на каждом интерфейсе.
        incoming = np.einsum("ij,jnpq->inpq", weights, g)
        result = np.zeros_like(incoming)
        for b, value in zip(probes, strength, strict=True):
            result += value*(b @ incoming @ b)
        return result
    local = np.einsum("...si,si->...s", probes @ g, probes)
    total = np.einsum("ij,jns->ins", weights, local)*strength
    return probes.T @ (total[..., None]*probes)


def _alloy(p, raw, widths):
    fraction = np.repeat([row["aluminium_fraction"] for row in raw["layers"]], p["cells"])
    volume = _unit(raw["primitive_cell_volume"], "m^3")/p["L0_m"]**3
    contrast = _unit(raw["alloy_potential"], "eV")/p["E0_eV"]
    _require(volume > 0 and np.all((fraction >= 0) & (fraction <= 1)), "Matsubara alloy")
    return volume*contrast**2*fraction*(1-fraction)/widths


def _interface_products(p, raw, x, widths):
    """В координатах √δ·ψ линейно интерполируем произведение двух огибающих."""
    z, strength, _ = _interface_parameters(p, raw)
    _require(len(z) > 0 and np.all(widths > 0) and np.all(np.diff(x) > 0), "BDD IFR spatial support")
    # На шве берём первую ячейку, как для исходного зонда.
    hats = np.stack([np.interp(z, x, col) for col in np.eye(len(x))], axis=1)
    return np.sqrt(strength)[:, None]*hats/widths


def _interface_parameters(p, raw):
    edges = np.array([_unit(row["conduction_band_edge"], "eV") for row in raw["layers"]])
    jump = edges-np.roll(edges, 1)
    delta = _unit(raw["interface_roughness_height"], "m")/p["L0_m"]
    length = _unit(raw["interface_correlation_length"], "m")/p["L0_m"]
    _require(delta >= 0 and length > 0, "Matsubara IFR length")
    strength = np.pi*(delta*length*jump[jump != 0]/p["E0_eV"])**2
    z = _values(p["interfaces_nm"], strength.shape)/(1e9*p["L0_m"])
    return z, strength, length


def _interfaces(p, raw, x, widths, frame):
    z, strength, length = _interface_parameters(p, raw)
    if "ifr_vertex" in p:
        _require(p["ifr_vertex"] == "local_product", "BDD IFR vertex")
        d = _interface_products(p, raw, x, widths)
        return frame.T @ (d[..., None]*frame), np.ones(len(d)), length
    # interp берёт значение первой ячейки на шве z=0. Внутренние грани
    # интерполируют амплитуду огибающей, а не уже возведённую в квадрат.
    probes = np.stack([np.interp(z, x, col) for col in (frame/np.sqrt(widths[:, None])).T], axis=1)
    return probes, strength, length


def _periodic_covariance(q, transfer, screening, separation, dose, scale):
    """Прямые потенциалы от одного слоя и его соседей в метрах.

    Дальние независимые образы продолжают ряд ковариаций с множителем
    exp(−2QL). Для каждого соседа сохраняем все координаты доноров.
    """
    period, inverse_length = screening
    wave = np.hypot(q, inverse_length)
    weights = np.full(len(q), 1./len(q)) if transfer is None else transfer
    amplitude = (scale/wave)*np.sqrt(weights)
    tail = amplitude/np.sqrt(-np.expm1(-2*period*wave))
    result = np.zeros((len(separation), len(separation)))
    for offset, factor in ((0., amplitude), (-period, tail), (period, tail)):
        vertices = np.exp(-wave[:, None, None]*abs(separation-offset))
        vertices *= np.sqrt(dose)
        vertices *= factor[:, None, None]
        matrix = vertices.swapaxes(0, 1).reshape(len(separation), -1)
        result += matrix @ matrix.T
    _require(np.isfinite(result).all(), "BDD periodic impurity covariance")
    return result


def _elastic(p, raw, x, widths, frame, k, angles, *, source=None):
    angles = (source or {}).get("quadrature", {}).get("ifr", angles)
    probes, strength, length = _interfaces(p, raw, x, widths, frame)
    rough = p["roughness"]
    _require(rough in ("gaussian", "exponential"), "Matsubara IFR model")
    dose = _values(p["donor_cells_cm2"], x.shape)*1e4*p["L0_m"]**2
    sites = np.flatnonzero(dose)
    _require(len(sites) and np.all(dose >= 0), "Matsubara donor support")
    periodic = _periodic_screening(p)
    strength_ii = _E/(2*_EPS0*raw["static_relative_permittivity"]*p["E0_eV"]*p["L0_m"])
    _require(strength_ii > 0, "Matsubara II strength")
    if periodic is None:
        dist = abs(x[:, None] - x[sites])
        screening = p["q_s_nm_inv"]*1e9*p["L0_m"]
        _require(screening > 0, "Matsubara II screening")
    else:
        dist = (x[:, None]-x[sites])*p["L0_m"]
        dose_si = np.asarray(p["donor_cells_cm2"])[sites]*1e4
        _same(math.fsum(widths)*p["L0_m"], periodic[0], "Matsubara impurity period")
        _same(math.fsum(dose_si), p["sheet_cm2"]*1e4, "Matsubara impurity dose")
    weights = np.empty((len(k), len(k)))
    impurity = np.empty((*weights.shape, len(x), len(x)))
    mode = p.get("impurity_radial", "node")
    _require(mode in ("node", "cell_pair"), "impurity radial rule")
    faces = annular_faces(k, p["radial_weights"]) if mode == "cell_pair" else None
    order = _impurity_order(p, source)
    if order is not None:
        sine, angular = _impurity_angles(order)
    for i, j, q in _pairs(k, angles):
        t = (length*q)**2
        form = np.exp(-t/4) if rough == "gaussian" else 2/(1+t)**1.5
        weights[i, j] = weights[j, i] = np.mean(form)
        # Шероховатость остаётся на узлах. Только матрицу II усредняем
        # по площадям двух колец. Вес партнёра применяется позже, один раз.
        transfer = None
        if faces is not None:
            q, transfer = annular_transfer(faces, i, j)
        elif order is not None and k[i]*k[j] != 0:
            q = np.hypot(k[i]-k[j], 2*math.sqrt(k[i]*k[j])*sine)
            transfer = angular
        if periodic is not None:
            impurity[i, j] = impurity[j, i] = _periodic_covariance(
                q/p["L0_m"], transfer, periodic, dist, dose_si, strength_ii)
            continue
        amplitude = np.exp(-q[:, None, None]*dist)*np.sqrt(dose[sites])
        amplitude *= (strength_ii/(q+screening))[:, None, None]
        if transfer is not None:
            amplitude *= np.sqrt(transfer)[:, None, None]
        vertices = amplitude.swapaxes(0, 1).reshape(len(x), -1)
        impurity[i, j] = impurity[j, i] = vertices @ vertices.T/(len(q) if transfer is None else 1)
    return impurity, probes, strength, weights


def _gram(x, z, weights, widths=None):
    """Общая действительная форма фазовых вершин LO и LA, обе стороны qz."""
    phase = x[:, None]*z
    cos, sin = np.cos(phase), np.sin(phase)
    if widths is not None:
        window = np.sinc(widths[:, None]*z/(2*np.pi))
        cos *= window
        sin *= window
    return (cos*weights[:, None]) @ cos.T + (sin*weights[:, None]) @ sin.T


def _optical(p, cfg, raw, x, k, *, source=None):
    orders = (source or {}).get("quadrature", {})
    axis = p["longitudinal_quadrature"]
    _require(p["qz_unit"] == "1/L0", "Matsubara LO qz unit")
    continuum = p["lo_longitudinal"] == "continuum"
    if continuum:
        _require(axis["method"] == "continuum" and not axis["axis"] and not axis["weights"],
                 "Matsubara continuum LO")
        distance = abs(x[:, None]-x)
    else:
        n = orders.get("lo_qz", cfg["qz_nodes"])
        end = cfg["qmax_nm_inv"]*1e9*p["L0_m"]
        _require(p["lo_longitudinal"] == "axis" and type(n) is int and n >= 3 and end > 0,
                 "Matsubara LO axis")
        z = np.linspace(-end, end, n)
        w = np.full(n, 2*end/(n-1))
        w[[0, -1]] *= .5
        _same(axis["axis"], z, "Matsubara LO nodes", atol=32*_EPS*end)
        _same(axis["weights"], w, "Matsubara LO weights")
    screening = p["q_lo_nm_inv"]*1e9*p["L0_m"]
    polar = 1/raw["high_frequency_relative_permittivity"]-1/raw["static_relative_permittivity"]
    _require(polar >= 0 and screening > 0, "Matsubara LO screening")
    scale = (_E*p["lo_meV"]*1e-3*polar*(1+2*p["bose"]) /
             (4*np.pi*_EPS0*p["E0_eV"]**2*p["L0_m"]))
    result = np.empty((len(k), len(k), len(x), len(x)))
    for i, j, q in _pairs(k, orders.get("lo_angle", cfg["angles"])):
        decay = np.hypot(q, screening)
        if continuum:
            a = decay[:, None, None]
            kernel = np.mean(np.pi*np.exp(-a*distance)/a, axis=0)
        else:
            coeff = w*np.mean(1/(decay[:, None]**2+z**2), axis=0)
            kernel = _gram(x, z, coeff[None])[0]
        result[i, j] = result[j, i] = scale*kernel
    return result


def _shell(x, widths, q, m, start, stop, rule, phase_step, scale):
    """Один интервал по энергии даёт два соседних веса 1−t и t."""
    bounds = np.array([start, stop])[:, None]
    lower, upper = np.sqrt(np.maximum(0., (bounds-q)*(bounds+q)))
    panels = []
    for radius, left, end in zip(q, lower, upper, strict=True):
        while left < end:
            right = min(end, left+phase_step, 2*left+radius if radius else end)
            _require(right > left, "Matsubara LA panel")
            panels.append((radius, left, right-left))
            left = right
    if not panels:
        return np.zeros((2, len(x), len(x)))
    radius, left, size = np.array(panels).T[:, :, None]
    nodes, gauss = rule
    z = left + size*nodes
    fraction = np.clip(np.hypot(radius, z)/scale-m, 0., 1.)
    weights = np.stack((1-fraction, fraction))*size*gauss/(np.pi*len(q))
    return _gram(x, z.ravel(), weights.reshape(2, -1), widths)


def _acoustic(p, raw, x, widths, k, step, kT):
    """Ковариации LA по очереди. В памяти только два соседних сдвига."""
    a = p["acoustic"]
    velocity = _unit(raw["sound_velocity"], "m/s")
    density = _unit(raw["mass_density"], "kg/m^3")
    potential = _unit(raw["acoustic_deformation_potential"], "eV")*_E
    _require(min(velocity, density, potential, step, kT) > 0 and a["vertex"] in ("cell", "point"),
             "Matsubara LA material")
    energy, length = p["E0_eV"]*_E, p["L0_m"]
    hv = _HBAR*velocity/(length*energy)
    strength = potential**2*kT/(density*velocity**2*length**3*energy)
    if a["vertex"] == "point":
        widths = None
    span = x[-1]-x[0]+(0. if widths is None else max(widths))
    phase_step = a["phase_limit"]/max(span, _EPS)
    nodes, weights = np.polynomial.legendre.leggauss(a["order"])
    rule = ((nodes+1)*.5, weights*.5)
    angles = list(_pairs(k, a["nangle"], midpoints=True))
    carry = np.zeros((len(k), len(k), len(x), len(x)))
    for m in range(a["shifts"]):
        right = np.zeros_like(carry)
        start, stop = m*step/hv, min((m+1)*step, a["cutoff"])/hv
        for i, j, q in angles:
            lo, hi = _shell(x, widths, q, m, start, stop, rule, phase_step, step/hv)
            carry[i, j] = carry[j, i] = carry[i, j]+lo
            right[i, j] = right[j, i] = hi
        yield strength*carry
        carry = right
    yield strength*carry


def _spatial(g, frame, kernel, wk):
    """Одна мера внутреннего кольца. Спин входит лишь в плотность."""
    result = np.empty_like(g)
    weighted = kernel*wk[None, :, None, None]
    # Ограничиваем размер временного массива по частоте.
    block = max(1, 2**23//(16*len(wk)*len(frame)**2))
    for start in range(0, g.shape[1], block):
        s = slice(start, start+block)
        local = frame @ g[:, s] @ frame.T
        y = np.einsum("ijxy,jnxy->inxy", weighted, local)
        result[:, s] = frame.T @ y @ frame
    return result


def _replay(p, cfg, measure, frame, g, dest, indices, target, kT, *, source=None):
    from .equilibrium_matsubara import interpolation

    raw = p["resolved_physics"]["physical"]
    faces, _, step, wk = measure
    scale = 1e9*p["L0_m"]
    k = _values(p["k_nm_inv"], wk.shape)*scale
    x = (faces[1:]+faces[:-1])/(2*scale)
    widths = np.diff(faces)/scale
    alloy = _sites(dest, frame, _alloy(p, raw, widths), wk[None])
    yield "alloy", np.broadcast_to(alloy, dest.shape)
    ii, probes, strength, angular = _elastic(p, raw, x, widths, frame, k, cfg["angles"], source=source)
    yield "IFR", _sites(dest, probes, strength, angular*wk)
    yield "impurity", _spatial(dest, frame, ii, wk)

    acoustic = p["acoustic"]
    shifts = np.r_[np.arange(1, acoustic["shifts"]+1)*step, p["lo_meV"]*1e-3/p["E0_eV"]]/kT
    domain = 2.**17 if cfg["matsubara_grid"] == "refined" else 2.**16.5
    real, imag = interpolation(indices, target, domain=domain, tolerance=2e-15, count=719, shifts=shifts)
    parts = [np.ascontiguousarray(v.reshape(len(k), len(indices), -1)) for v in (g.real, g.imag)]

    def moved(i):
        return ((real[i] @ parts[0])+1j*(imag[i] @ parts[1])).reshape(dest.shape)

    yield "LO", _spatial(moved(-1), frame, _optical(p, cfg, raw, x, k, source=source), wk)
    result = np.zeros_like(dest)
    active = []
    for m, kernel in enumerate(_acoustic(p, raw, x, widths, k, step, kT)):
        if np.any(kernel):
            active.append(m)
            # Тепловая сумма двух знаков стремится к единице при Ω→0.
            h = m*step/(2*kT)
            if m:
                kernel *= h/math.tanh(h)
            result += _spatial(moved(m-1) if m else dest, frame, kernel, wk)
    _require(active == acoustic["active"], "Matsubara LA support")
    yield "acoustic", result


def _green(data, shape):
    _require(data.dtype.kind == "c" and data.dtype.itemsize == 16, "Matsubara complex G")
    g = _values(data, shape).transpose(3, 2, 0, 1)
    scale = np.maximum(1., np.max(abs(g), axis=(-1, -2)))
    reverse = g.swapaxes(-1, -2)
    _require(np.all(np.max(abs(g-reverse), axis=(-1, -2)) <= 1e-10*scale), "Matsubara G transpose")
    return .5*(g+reverse)


def _residual(name, expected, actual):
    """Два масштаба. hypot сохраняет норму очень слабых каналов."""
    def norm(a):
        return np.hypot.reduce(abs(a).reshape(*a.shape[:2], -1), axis=-1)

    ref, measured, gap = norm(expected), norm(actual), norm(expected-actual)
    scale = np.maximum(1., np.maximum(ref, measured))
    _require(np.isfinite(scale).all() and np.isfinite(gap).all(), "Matsubara fresh "+name)
    peak = float(np.max(gap/scale))
    error, total = (float(np.hypot.reduce(v.ravel())) for v in (gap, ref))
    _require(math.isfinite(total) and (total > 0 or error == 0), "Matsubara fresh zero "+name)
    relative = error/total if total else 0.
    _require(relative <= _CHANNEL_LIMIT and peak <= _BLOCK_LIMIT,
             f"Matsubara fresh {name} (relative {relative:.6g}, block {peak:.6g})")
    return relative, peak


def _sources(data, shape):
    a = _values(data, (*shape, len(_CHANNELS)))
    _require(a.dtype.kind == "c" and a.dtype.itemsize == 16, "Matsubara source shape")
    return a


def _verify(p, cfg, measure, frame, green, fresh, indices, omega, kT, applied,
            control_indices, control_green, control_sink, source):
    from .equilibrium_matsubara import _relative

    rule = _impurity_mode(cfg, p)
    model = _impurity_model(cfg, p)
    _ifr_vertex(cfg, p)
    # Адаптивные панели зависят от матрицы канала. Требуется независимое
    # воспроизведение узлов, одной оценки ошибки в паспорте недостаточно.
    _require("angular_tolerance" not in cfg and p["angular_method"] == "uniform",
             "Matsubara adaptive angles unsupported (unchecked LO, impurity, IFR)")
    _require("longitudinal_tolerance" not in cfg and
             p["lo_longitudinal"] == cfg.get("lo_longitudinal", "axis"),
             "Matsubara adaptive or inconsistent qz unsupported (unchecked LO)")
    indices = _values(indices)
    faces, _, step, wk = measure
    _require(indices.ndim == 1 and indices.dtype.kind == "i" and indices.size > 0 and
             indices[0] == 0 and np.all(np.diff(indices) > 0) and
             cfg["matsubara_grid"] in ("standard", "refined"), "Matsubara frequency indices")
    r, n, nk = cfg["rank"], len(indices), len(wk)
    _require(kT > 0 and p["voltage_per_period_V"] == 0 and p["acoustic"]["model"] == "inelastic"
             and p["acoustic"]["algorithm"] == "direct", "Matsubara scattering model")
    _same(kT, _KB*p["lattice_K"]/(p["E0_eV"]*_E), "Matsubara scattering kT")
    _same(omega, (2.*indices+1)*np.pi*kT, "Matsubara scattering frequencies")
    _same(step, p["lo_meV"]*1e-3/(p["E0_eV"]*p["lo_steps"]), "Matsubara scattering step")
    _same(faces, p["faces_nm"], "Matsubara scattering faces", rtol=0., atol=p["tolerance_nm"])
    _same(wk, p["radial_weights"], "Matsubara scattering radial weights", rtol=32*nk*_EPS)
    _require(nk == cfg["rings"] and np.all(wk > 0) and np.all(np.diff(faces) > 0), "Matsubara measure")
    frame = _values(frame, (len(faces)-1, r))
    _require(frame.dtype.kind == "f" and frame.dtype.itemsize == 8, "Matsubara real frame")
    _require(np.linalg.norm(frame.T @ frame - np.eye(r)) <= 1e-10, "Matsubara scattering frame")
    shape = (r, r, n, nk)
    g = _green(green, shape)
    fresh = _sources(fresh, shape)
    if applied is not None:
        applied = _sources(applied, shape)
    target, dest = indices, g
    extra = None
    if any(v is not None for v in (control_indices, control_green, control_sink)):
        _require(control_green is not None and callable(control_sink), "Matsubara control G and sink")
        controls = _values(control_indices)
        _require(controls.ndim == 1 and controls.dtype.kind == "i" and np.all(controls >= 0)
                 and len(np.unique(controls)) == len(controls) > 0, "Matsubara control indices")
        cshape = (r, r, len(controls), nk)
        cg = _green(control_green, cshape)
        dest, target = np.concatenate((g, cg), axis=1), np.r_[indices, controls]
        extra = np.empty((*cshape, len(_CHANNELS)), dtype=complex, order="F")
    residuals, peaks, fixed = {}, {}, {}
    for name, result in _replay(p, cfg, measure, frame, g, dest, indices, target, kT, source=source):
        channel = _CHANNELS.index(name)
        saved = fresh[..., channel].transpose(3, 2, 0, 1)
        residuals[name], peaks[name] = _residual(name, result[:, :n], saved)
        if applied is not None:
            replayed = result[:, :n].transpose(2, 3, 1, 0)
            fixed[name] = float(np.max(_relative(applied[..., channel], replayed)))
            _require(math.isfinite(fixed[name]), "Matsubara independent fixed point "+name)
        if extra is not None:
            extra[..., channel] = result[:, n:].transpose(2, 3, 1, 0)
    _require(set(_CHANNELS) == residuals.keys(), "Matsubara scattering coverage")
    if extra is not None:
        _require(np.isfinite(extra).all(), "Matsubara control sources")
        control_sink(extra)
    order = _impurity_order(p, source)
    return {"checked_channels": _CHANNELS.copy(), "unchecked_channels": [],
            **({"impurity_angular_order": order} if order is not None else {}),
            **({"impurity_radial": rule} if "impurity_radial" in cfg else {}),
            **model,
            "channel_residuals": residuals, "channel_block_max": peaks,
            "channel_limit": _CHANNEL_LIMIT, "block_limit": _BLOCK_LIMIT,
            **({"fixed_point_residuals": fixed} if applied is not None else {}),
            "control_evaluated": extra is not None}


def verify_matsubara_scattering(p, cfg, measure, frame, green, fresh, *, indices, omega, kT, applied=None,
                                control_indices=None, control_green=None, control_sink=None, source=None):
    """Сверить свежую Σ с действием на G после штатной проверки паспорта и меры.

    Оси входа r × r × nω × nk. У fresh добавлена ось каналов в порядке
    _CHANNELS. При наличии applied тех же размеров отдельно измеряем
    невязку подстановки. Для дополнительных частот нужны сами номера, заново
    вычисленная G и приёмник контрольной Σ. При неполном воспроизведении
    операторов приёмник не вызывается.
    """
    try:
        return _verify(p, cfg, measure, frame, green, fresh, indices, omega, kT, applied,
                       control_indices, control_green, control_sink, source)
    except (KeyError, IndexError, TypeError, AttributeError, ArithmeticError, np.linalg.LinAlgError) as error:
        raise ValueError(f"malformed Matsubara scattering input: {error}") from error
