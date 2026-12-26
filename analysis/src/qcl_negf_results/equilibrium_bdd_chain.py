"""Независимое обращение физической цепи БДД в постоянном поле."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _E, _EPS, _HBAR, _require, _same, _values
from .equilibrium_bdd_cells import cell_mass_bounds, cell_mass_report
from .equilibrium_bdd_precision import refine_unshifted
from .equilibrium_matsubara import _relative


def _complex_flux(field):
    """В первых выгрузках на обеих линиях использовали вещественный вес."""
    if "flux_rule" not in field:
        return False
    _require(field["flux_rule"] == "complex-energy-v1", "BDD flux_rule")
    return True


def _adj(a):
    return a.swapaxes(-1, -2).conj()


def _fermi(x):
    # Не вычитаем заполнение дырок из единицы на хвостах.
    positive = x.real >= 0
    e = np.exp(np.where(positive, -x, x))
    return np.where(positive, e, 1.)/(1.+e)


def _blocks(z, h, q, sigma):
    """Физические матрицы z−H−QΣQᵀ, включая области с нулевой Σ."""
    nz = len(h)
    pad = (len(z)-len(sigma))//2
    batch = max(1, 2**22//(16*nz**2))
    for start in range(0, len(z), batch):
        stop = min(start+batch, len(z))
        sl = slice(start, stop)
        a = z[sl, None, None]*np.eye(nz)-h
        i, j = max(start, pad), min(stop, pad+len(sigma))
        if i < j:
            a[i-start:j-start] -= q @ sigma[i-pad:j-pad] @ q.T
        yield sl, a


def _backward(a, x, rhs):
    norm = lambda b: np.linalg.norm(b, axis=(-2, -1))
    ratio = norm(a @ x-rhs)/(norm(a)*norm(x)+norm(rhs))
    peak = float(np.max(ratio))
    _require(peak <= 64*_EPS*a.shape[-1], "BDD field inverse")
    return peak


def _contact_injection(a, rate):
    """Пересчитываем плохо обусловленные квадратичные формы по исходным числам."""
    from decimal import Decimal, localcontext

    value = np.einsum("ei,eij,ej->e", a, rate, a.conj()).real.copy()
    # Для положительной матрицы tr(A) ||v||² ограничивает сумму модулей.
    natural = (np.abs(rate.diagonal(axis1=1, axis2=2).real).sum(1)
               * np.einsum("ei,ei->e", a, a.conj()).real)
    weak = np.flatnonzero(abs(value) < 64*np.sqrt(_EPS)*natural)
    if not len(weak):
        return value

    def decimal(u):
        if isinstance(u, np.longdouble):
            # Приведение к float зануляет малую разность почти ортогональных строк.
            numerator, denominator = u.as_integer_ratio()
            return Decimal(numerator)/Decimal(denominator)
        return Decimal(float(u))

    with localcontext() as ctx:
        ctx.prec = 2*np.finfo(np.longdouble).precision+32 if value.dtype == np.longdouble else 48
        for e in weak:
            x = [decimal(u) for u in a[e].real]
            y = [decimal(u) for u in a[e].imag]
            s = Decimal(0)
            for i, row in enumerate(rate[e]):
                for j, b in enumerate(row):
                    s += (x[i]*x[j]+y[i]*y[j])*decimal(b.real)
                    s += (x[i]*y[j]-y[i]*x[j])*decimal(b.imag)
            value[e] = np.longdouble(str(s)) if value.dtype == np.longdouble else float(s)
    return value


def _shared_contacts(rows, ends, radius, shift, pad, rates, contact, feeds):
    """На одном слое одновременно устраняем блоки разных классов в физических координатах."""
    ne, width = len(contact), abs(shift)
    _require(0 < width <= ne and len(rows) == ne+2*radius*width, "BDD shared contact grid")
    extra = radius*width
    for side in range(2):
        other = 1-side
        # Для обратного знака теперь к левому контакту подходим сверху.
        ascending = (side == 0) == (shift > 0)
        wall = np.full(width, ends[side+1], dtype=complex)
        feed = np.zeros((len(rates), width))
        for layer in range(-extra, ne, width):
            distance = np.arange(layer, min(ne, layer+width))
            indices = distance if ascending else ne-1-distance
            if layer >= 0:
                contact[indices, side] = wall[:len(indices)]
                feeds[:, indices, side] = feed[:, :len(indices)]
            # Нет следующего центра у последнего блока каждого класса.
            count = min(width, ne-layer-width)
            if count <= 0:
                break
            block = indices[:count]
            y = rows[extra+block]
            w = wall[:count]
            link = y[:, other] + (y[:, other, side]*w/(1.-w*y[:, side, side]))[:, None]*y[:, side]
            w[:] = ends[0]**2*link[:, other]
            if rates:
                value = feed[:, :count]
                value *= abs(link[:, side])**2
                inside = (block >= pad) & (block < ne-pad)
                if np.any(inside):
                    slot = block[inside]-pad
                    for channel, rate in enumerate(rates):
                        value[channel, inside] += _contact_injection(link[inside, 2:], rate[slot])
                value *= ends[0]**2


def _contacts(z, h, q, sigma, ends, radius, shift, step, rates, *, shared=False):
    """Две строки изолированного периода, затем исключение соседей от стен к центру."""
    ne, nz, r = len(z), *q.shape
    pad, extra = (ne-len(sigma))//2, radius*abs(shift)
    energy = z[0]+step*np.arange(-extra, ne+extra)
    energy[extra:extra+ne] = z
    pick = np.eye(nz)[:, [0, -1]]
    rows = np.empty((len(energy), 2, 2+r), complex)
    err = 0.
    for sl, a in _blocks(energy, h, q, sigma):
        # Решаем для строк, без сопряжения. В поле G несимметрична.
        transposed = a.swapaxes(1, 2)
        y = np.linalg.solve(transposed, pick)
        err = max(err, _backward(transposed, y, pick))
        rows[sl] = y.swapaxes(1, 2) @ np.column_stack((pick, q))
    contact = np.empty((ne, 2), complex)
    feeds = np.zeros((len(rates), ne, 2))
    if shared and shift:
        _shared_contacts(rows, ends, radius, shift, pad, rates, contact, feeds)
        return contact, feeds, err
    for i, direction in enumerate((-1, 1)):
        j, wall = 1-i, ends[i+1]
        previous = feeds[:, :, i]
        for distance in range(radius, 0, -1):
            delta = direction*distance*shift
            y = rows[extra+delta:extra+delta+ne]
            factor = y[:, j, i]*wall/(1.-wall*y[:, i, i])
            toward = y[:, j] + factor[:, None]*y[:, i]
            wall = ends[0]**2*toward[:, j]
            if rates:
                previous *= abs(toward[:, i])**2
                lo = max(0, pad-delta)
                hi = min(ne, pad-delta+len(sigma))
                if lo < hi:
                    a = toward[lo:hi, 2:]
                    block = slice(lo+delta-pad, hi+delta-pad)
                    for index, rate in enumerate(rates):
                        previous[index, lo:hi] += _contact_injection(a, rate[block])
                previous *= ends[0]**2
        contact[:, i] = wall
    return contact, feeds, err


def _central(z, h, q, sigma, ends, radius, shift, step, rates=(), *, shared=False, dispersion=None):
    contact, feeds, err = _contacts(z, h, q, sigma, ends, radius, shift, step, rates, shared=shared)
    for sl, a in _blocks(z, h, q, sigma):
        a[:, 0, 0] -= contact[sl, 0]
        a[:, -1, -1] -= contact[sl, 1]
        g = np.linalg.inv(a)
        err = max(err, _backward(a, g, np.eye(len(h))))
        if not shift and dispersion is not None:
            first = sl.start-(len(z)-len(sigma))//2
            err = max(err, refine_unshifted(a, g, z[sl], h, q, dispersion, ends, radius, rates,
                                             feeds[:, sl], first, _contact_injection))
        yield sl, g, feeds[:, sl], err


def _commutator(q, sigma, g, v):
    """Диагональ [QΣQᵀ,G] по ячейкам. Здесь нет сопряжения."""
    sq = q @ sigma
    left = np.einsum("eij,eij->ei", sq, g.swapaxes(1, 2) @ q)
    right = np.einsum("eij,ij->ei", v @ sigma, q)
    return sq, left-right


def _project(z, h, q, sigma, ends, radius, shift, step, out, *, upper=False, source=None, shared=False):
    """Проекция и отдельно физические диагональ и кососимметричная часть."""
    pad = (len(z)-len(sigma))//2
    if source is not None:
        # Источник энергии определён на центрах Γ. На верхней линии
        # Σ может покрывать и все сдвинутые контакты за пределами z.
        n = source.shape[1]
        start = (len(z)-n)//2
        _require(upper and 0 < n <= min(len(sigma), len(z))
                 and len(z) == n+2*start and len(sigma) == len(z)-2*pad, "BDD upper source axes")
    diag = np.empty((len(z), len(h)), complex) if upper else None
    anti = np.zeros((len(z), len(h)-1), complex) if upper else None
    for sl, g, _, err in _central(z, h, q, sigma, ends, radius, shift, step, shared=shared):
        v = g @ q
        out[sl] = q.T @ v
        if not upper:
            continue
        diag[sl] = g.diagonal(axis1=1, axis2=2)
        i, j = max(sl.start, pad), min(sl.stop, pad+len(sigma))
        if i < j:
            # G−Gᵀ = G Q (Σ−Σᵀ) Qᵀ Gᵀ, без вычитания двух больших потоков.
            s = sigma[i-pad:j-pad]
            b = v[i-sl.start:j-sl.start]
            anti[i:j] = np.einsum("eij,eij->ei", b[:, :-1] @ (s-s.swapaxes(1, 2)), b[:, 1:])
            if source is not None:
                lo, hi = max(i, start), min(j, start+n)
                if lo < hi:
                    section = slice(lo-sl.start, hi-sl.start)
                    _, source[2, lo-start:hi-start] = _commutator(
                        q, sigma[lo-pad:hi-pad], g[section], v[section])
    return diag, anti, err


def _occupied(v, surface, rate, feed):
    result = v @ rate @ _adj(v) + (surface*feed[:, None, :]) @ _adj(surface)
    return .5*(result+_adj(result))


def _kinetics(z, h, q, ends, radius, shift, step, used, fresh, out, *, moments=None, spectral=None,
              repeated=None, shared=False):
    """Повторяем обе кинетики с новой инжекцией при том же Gᴿ и том же U."""
    rates = tuple(x[name] for x in (used, fresh) for name in ("n", "p"))
    sigma = used["r"]-.5j*(rates[0]+rates[1])
    pad = (len(z)-len(sigma))//2
    diag = np.empty((2, len(z), len(h)))
    flow = np.empty((2, len(z), len(h)-1))
    seam = np.empty((len(z), 2))
    residual = np.zeros((2, 2))
    for sl, g, feeds, err in _central(z, h, q, sigma, ends, radius, shift, step, rates,
                                     shared=shared, dispersion=used["r"]):
        if spectral is not None:
            spectral[sl] = -2*g.diagonal(axis1=1, axis2=2).imag
        v, surface = g @ q, g[:, :, [0, -1]]
        out["G"][sl] = q.T @ v
        trial = q.T @ surface
        index = np.arange(sl.start, sl.stop)-pad
        inside = (index >= 0) & (index < len(sigma))
        source = np.zeros_like(out["G"][sl])
        for i, key in enumerate(("L", "P")):
            source[inside] = rates[i][index[inside]]
            a = _occupied(v, surface, source, feeds[i])
            if i == 0 and moments is not None and np.any(inside):
                # Измеряем локальный источник независимо от разности потоков.
                # По вещественной оси это 2 Im diag(Σᴿ L + Σⁿ G†).
                ix = index[inside]
                sq, moments[1, ix] = _commutator(q, sigma[ix], g[inside], v[inside])
                retarded = np.einsum("eij,eij->ei", sq, (a[inside] @ q).conj())
                lesser = np.einsum("eij,eij->ei", q @ rates[i][ix], v[inside].conj())
                moments[0, ix] = (retarded+lesser).imag
            out[key][sl] = q.T @ a @ q
            diag[i, sl] = a.diagonal(axis1=1, axis2=2).real
            flow[i, sl] = a.diagonal(1, 1, 2).imag
            source[inside] = rates[i+2][index[inside]]
            b = _occupied(out["G"][sl], trial, source, feeds[i+2])
            if repeated is not None:
                repeated[i, sl] = b
            old = out[key][sl][inside]
            residual[i] += np.linalg.norm(old-b[inside])**2, np.linalg.norm(old)**2
        # Нетто-поступление слева и выход справа через контактные скорости.
        n, p = diag[:, sl][:, :, [0, -1]]
        seam[sl] = (feeds[0]*p-feeds[1]*n)*[1., -1.]
    return diag, flow, seam, residual, err


def _live_pair(t, k, z, y, h, q, ends, radius, shift, step, a, c, g, source=None, spectral=None,
               *, shared=False):
    """Решаем физическую цепь на каждом узле до сложения по площади."""
    causal = "causal" in t
    shared = shared or t.get("causal", {}).get("drive_boundary") in ("shared", "shared_paired")
    if causal:
        expected = t["causal"].get("drive_shift", 0) if t["causal"].get("mode") == "driven" else 0
        _require(shift == expected and spectral is not None, "BDD causal radial response")
        order = t.get("radial", {}).get("order")
    else:
        order = t["matsubara"]["continuation"].get("radial_order") if shift else None
    if order is None:
        upper, anti, high = _project(y, h, q, a["h"], ends, radius, shift, step, g["Y"],
                                     upper=True, source=None if causal else source, shared=shared)
        diag, flow, seam, diff, low = _kinetics(z, h, q, ends, radius, shift, step, a, c, g,
                                               moments=source, spectral=spectral, shared=shared)
        return upper, anti, diag, flow, seam, diff, max(high, low)
    _require(type(order) is int and 1 <= order <= 128 and (causal or spectral is None), "BDD integrated field")
    radial = t["bdd_applied"]["radial"]
    left, right = radial["faces"][k:k+2]
    node = radial["nodes"][k]
    slope = _values(radial["slope"], (len(h),))
    _require(0 <= left < right and np.all(slope > 0), "BDD radial cell")
    points, weights = np.polynomial.legendre.leggauss(order)
    _require(np.all(weights > 0) and abs(weights.sum()-2.) < 1e-13, "BDD radial weights")
    tmp = {key: np.empty_like(g[key]) for key in ("Y", "G", "L", "P")}
    moments = None if source is None else np.empty_like(source)
    if source is not None:
        source.fill(0.)
    density = None if spectral is None else np.empty_like(spectral)
    if spectral is not None:
        spectral.fill(0.)
    for key in tmp:
        g[key].fill(0.)
    repeat = np.empty((2, *g["G"].shape), complex)
    trial = np.zeros_like(repeat)
    values = None
    err = 0.
    for point, weight in zip(points, weights/2, strict=True):
        t2 = (left+right+(right-left)*point)/2
        live = h+np.diag(slope*(t2-node**2))
        upper, anti, high = _project(y, live, q, a["h"], ends, radius, shift, step, tmp["Y"],
                                     upper=True, source=None if causal else moments, shared=shared)
        diag, flow, seam, _, low = _kinetics(z, live, q, ends, radius, shift, step, a, c, tmp,
                                            moments=moments, repeated=repeat, spectral=density, shared=shared)
        err = max(err, high, low)
        for key in tmp:
            g[key] += weight*tmp[key]
        trial += weight*repeat
        if source is not None:
            source += weight*moments
        if spectral is not None:
            spectral += weight*density
        sample = upper, anti, diag, flow, seam
        if values is None:
            values = [np.zeros_like(x) for x in sample]
        for total, x in zip(values, sample, strict=True):
            total += weight*x
    # В r_K сравниваем две интегральные матрицы одной ячейки.
    pad = (len(z)-len(a["n"]))//2
    diff = np.empty((2, 2))
    for i, key in enumerate(("L", "P")):
        old = g[key][pad:-pad]
        diff[i] = np.linalg.norm(old-trial[i, pad:-pad])**2, np.linalg.norm(old)**2
    return *values, diff, err


def _minimum(a):
    d = np.linalg.eigvalsh(a)
    scale = np.maximum(abs(d).max(axis=-1), np.finfo(float).tiny)
    return float(np.min(d[:, 0]/scale))


def _check(g, used, fresh, step, rings=None):
    l, p, a = g["L"], g["P"], g["G"]
    jump = 1j*(a-_adj(a))
    error = _relative(np.moveaxis(jump, 0, 2), np.moveaxis(l+p, 0, 2))
    total = step/(2*np.pi)*jump.sum(0)
    spectrum = np.linalg.norm(total-np.eye(len(total)))/math.sqrt(len(total))
    sources = (used["n"], used["p"], fresh["n"], fresh["p"])
    minima = [_minimum(x) for x in (*sources, l, p, l+p)]
    if rings is not None:
        # По узлам проверяем PSD через L+P и отдельно невязку скачка.
        # Нормировка вычитания G−G† на самом пустом хвосте теряет точность.
        rings.append(dict(real=total.real.tolist(), imag=total.imag.tolist(),
                          minimum_psd=minima))
    return float(error.max()), spectrum, minima


def _collision(g, used, fresh):
    def trace(a, b):
        return np.einsum("eij,eji->e", a, b).real
    return np.column_stack([trace(x["n"], g["P"])-trace(x["p"], g["L"]) for x in (used, fresh)])


def _moments(current, direct, collision, energy, shift, voltage, *, cross=None):
    """Одновременно на одной энергии и со сдвигом ровно на падение за период."""
    seam = current[:, [0, -1]]
    integrated = current.sum(0)
    flux = energy @ current
    if cross is not None:
        flux[1:-1] += cross
    used, fresh = energy @ collision
    field = voltage*integrated[0]
    offset = max(0, -shift), max(0, shift)
    gap = np.pad(seam[:, 1], offset[::-1])-np.pad(seam[:, 0], offset)
    defect = seam[:, 1]-seam[:, 0]-collision[:, 0]
    balance = dict(spread=np.ptp(integrated), seam_L1=abs(gap).sum(), continuity_L1=abs(defect).sum(),
                   collision_used=collision[:, 0].sum(), collision_fresh=collision[:, 1].sum(),
                   energy_continuity=flux[-1]-flux[0]-used, seam_power=field+flux[-1]-flux[0],
                   field=field, used=used, fresh=fresh, field_plus_used=field+used,
                   field_plus_fresh=field+fresh)
    return dict(current=integrated.tolist(), direct=direct.tolist(), flux=flux.tolist(),
                seam=seam.T.tolist(), collision=collision.T.tolist(), balance=balance)


def _flux_audit(flux, complex_energy, cross, direct, source):
    """Сверяем комплексный вес и разность потоков на каждой ячейке."""
    legacy = np.array(flux)
    if complex_energy:
        legacy[1:-1] -= cross
    corrected = legacy.copy()
    corrected[1:-1] += cross
    # У одноуровневой контрольной цепи есть только две внешние грани.
    correction = np.r_[0., cross, 0.]
    peak = int(np.argmax(abs(correction)))
    return dict(complex_energy=complex_energy, correction_W_cm2=correction.tolist(),
                peak_W_cm2=float(abs(correction[peak])), peak_face=peak,
                complex_weight_error_W_cm2=float(np.max(abs(corrected[1:-1]-direct), initial=0.)),
                local_error_W_cm2=float(max(abs(np.diff(corrected)-source))),
                legacy_local_error_W_cm2=float(max(abs(np.diff(legacy)-source))))


def _ring(state, k, shape):
    def matrix(key):
        a = state[key]
        _require(a.shape == shape, "BDD field source axes")
        b = _values(a[:, :, :, k]).transpose(2, 0, 1)
        if key != "h":
            gap = np.linalg.norm(b-_adj(b), axis=(-2, -1))
            _require(np.all(gap <= 1e-11*np.maximum(1., np.linalg.norm(b, axis=(-2, -1)))),
                     "BDD field Hermitian source")
        return b
    return {key: matrix(key) for key in ("r", "n", "p", "h")}


def _geometry(b, cfg, measure, files, used):
    """Общие физические гамильтонианы для проекций и смешанных строк."""
    field = b["continuation"]
    rule, shift = field["rule"], field["shift"]
    n, step, pad = rule["length"], rule["step"], rule["pad"]
    nk, r, nz = cfg["rings"], cfg["rank"], len(measure[1])
    _require(type(shift) is int and abs(shift) < n and step > 0 and pad > 0, "BDD field shift")
    _require(type(b["periods"]) is int and b["periods"] >= 3 and b["periods"] % 2, "BDD periods")
    voltage, radius = shift*step, b["periods"]//2
    _same(field["voltage"], voltage, "BDD field voltage")
    q = _values(files["bdd_frame"], (nz, r))
    links = _values(files["bdd_links"], (nz-1,))
    base = _values(files["bdd_diagonal"], (nz, nk))
    ends = b["hop"], b["left"], b["right"]
    faces = measure[0]
    x = (faces[1:]+faces[:-1])/(2*faces[-1])
    u0 = _values(field["potential"], (nz,))
    u = _values(used["U"], (nz,))+voltage*(.5-x)
    first = rule["first"]
    z = ((np.arange(first-pad, first+n+pad)+rule["phase"])*step).astype(complex)
    y = z+1j*(rule["y"]*step)
    link = np.diag(links, 1)+np.diag(links, -1)
    zero = [np.diag(v+u0)+link for v in base.T]
    live = [np.diag(v+u)+link for v in base.T]
    return q, ends, radius, z, y, zero, live


def field_chain(t, cfg, measure, files, *, lower, used, fresh, references=True, zero_probe=None,
                rings=None, cell_upper=None, shared=False):
    """После сверки паспорта и БДД. Входные оси Julia, на выходе кольцо, энергия, рама.

    G, L, P, Y и их тепловые опоры G0, Y0 включают обе дополнительные полосы.
    Для проверки входа без рассеяния references=False пропускает G0 и Y0.
    Наблюдаемые относятся только к основному окну. Плотности в долях листа,
    ток в А/см², мощность в Вт/см². Матрицы отчёта перечисляются по столбцам.
    """
    p, b = t["passport"], t["matsubara"]
    field = b["continuation"]
    complex_energy = _complex_flux(field)
    rule, shift = field["rule"], field["shift"]
    n, step, pad = rule["length"], rule["step"], rule["pad"]
    nk, r, nz = cfg["rings"], cfg["rank"], len(measure[1])
    shape = (r, r, n, nk)
    _require(lower.shape == files["contour_1_used"].shape == shape, "BDD field thermal matrices")
    q, ends, radius, z, y, zero, live = _geometry(b, cfg, measure, files, used)
    if cell_upper is not None:
        depth = (cell_upper.shape[2]-n)//2
        _require(shift and references and depth in (0, pad, pad+abs(shift)*radius)
                 and cell_upper.shape == (r, r, n+2*depth, nk), "BDD upper extension")
    wk, links = measure[3], files["bdd_links"]
    voltage, centre = shift*step, slice(pad, -pad)
    mu, kt = field["mu"], b["kT"]
    cut, tau = rule["cut"], rule["tau"]
    _require(0 < y[0].imag < np.pi*min(kt, tau), "BDD field Fermi pole")
    real = z[centre].real
    energy = p["E0_eV"]*(real-.5*voltage)
    upper_energy = p["E0_eV"]*(y[centre]-.5*voltage)
    f = _fermi((real-mu)/kt)
    window = f*_fermi((cut-real)/tau)
    complement = _fermi((mu-real)/kt)+f*_fermi((real-cut)/tau)
    thermal = _fermi((y[centre]-mu)/kt)*_fermi((cut-y[centre])/tau)
    scale = _E**2*p["E0_eV"]/(_HBAR*p["L0_m"]**2*1e4)
    dose = p["sheet_cm2"]*1e4*p["L0_m"]**2
    keys = ("G", "L", "P", "Y", "G0", "Y0") if references else ("G", "L", "P", "Y")
    greens = {key: np.empty((nk, len(z), r, r), complex) for key in keys}
    charge = np.zeros((3, nk, nz))
    # FA — скачок самой Gᴿ. Подстановка L+P сделала бы проверку замыкания тождеством.
    if zero_probe is not None:
        _require(not shift and references and np.array_equal(used["U"], field["potential"]),
                 "BDD thermal probe state")
        rest = np.empty((nk, nz))
        cell_bounds = []
        kms = closure = sigma_gap = 0.
        fb = _fermi((mu-real)/kt)
    capture = not shift and references and ("zero_rule" in field or zero_probe is not None)
    spectral = np.empty((len(z), nz)) if capture else None
    if spectral is not None:
        fa = np.empty((nk, nz))
    current = np.zeros((n, nz+1))
    direct, collision = np.zeros(nz+1), np.zeros((n, 2))
    cross, weighted = np.zeros((2, nz-1))
    local = np.zeros(nz)
    # Для подготовленного состояния и нулевого моста экспорт не содержит
    # внутреннего потока. Источник нужен только на последнем полевом шаге.
    source = np.empty((3, n, nz), complex) if references and shift else None
    residual, spectra, minimum = np.zeros((2, 2)), np.empty(nk), np.full(7, np.inf)
    err = ident = 0.
    for k in range(nk):
        a, c = (_ring(state, k, shape) for state in (used, fresh))
        g = {key: val[k] for key, val in greens.items()}
        if references:
            for key, axis, s in (("G0", z, lower), ("Y0", y, files["contour_1_used"])):
                reference = _values(s[:, :, :, k]).transpose(2, 0, 1)
                _, _, gap = _project(axis, zero[k], q, reference, ends, radius, 0, step, g[key])
                err = max(err, gap)
        live_state = a if cell_upper is None else dict(a, h=cell_upper[..., k].transpose(2, 0, 1))
        upper, anti, diag, flow, seam, diff, gap = _live_pair(
            t, k, z, y, live[k], q, ends, radius, shift, step, live_state, c, g, source, spectral,
            shared=shared)
        err = max(err, gap)
        resolved = {key: val[centre] for key, val in g.items()}
        gap, spectra[k], mins = _check(resolved, a, c, step, rings)
        ident = max(ident, gap)
        minimum = np.minimum(minimum, mins)
        residual += wk[k]*diff
        weight = p["spin"]*wk[k]*step/(2*np.pi)
        l, v = diag[:, centre]
        charge[0, k] = -2*(thermal @ upper[centre]).imag
        charge[1, k] = complement @ l-window @ v
        charge[2, k] = l.sum(0)
        charge[:, k] *= weight/dose
        if spectral is not None:
            fa[k] = weight/dose*(window @ spectral[centre])
        if zero_probe is not None:
            # Вычитаем полную fA из L. Γ восстановлена обеими инжекциями.
            spec = spectral[centre]
            if rule["y"] >= 1 and n >= 3:
                cell_bounds.append(cell_mass_bounds(step/(2*np.pi)*spec, step*upper[centre],
                                                    rule["y"], rule["first"], p["spin"]*wk[k]/dose))
            diff = l-f[:, None]*spec
            rest[k] = weight/dose*diff.sum(0)
            norm = np.maximum(1., abs(spec))
            kms = max(kms, float(np.max(abs(diff)/norm)),
                      float(np.max(abs(v-fb[:, None]*spec)/norm)))
            closure = max(closure, float(np.max(abs(l+v-spec)/norm)))
            old = lower[:, :, :, k].transpose(2, 0, 1)
            change = a["r"]-.5j*(a["n"]+a["p"])-old
            sigma_gap = max(sigma_gap, float(np.max(abs(change)/np.maximum(1., abs(old)))))
        l, v = flow[:, centre]
        current[:, [0, -1]] += weight*scale*seam[centre]
        prefactor = 2*weight*scale*links
        low = complement[:, None]*l-window[:, None]*v
        current[:, 1:-1] += prefactor*(low+(thermal[:, None]*anti[centre]).real)
        # Re[(E+iη)Y] = E Re(Y) − η Im(Y). Сдвиг −V/2 относится
        # к обеим линиям. На швах остаётся только вещественная энергия.
        cross -= prefactor*y[0].imag*p["E0_eV"]*(thermal @ anti[centre]).imag
        if source is not None:
            weighted += prefactor*(energy @ low+((upper_energy*thermal) @ anti[centre]).real)
            real_source = source[0].real-window[:, None]*source[1].real
            local += 2*weight*scale*(energy @ real_source+((upper_energy*thermal) @ source[2]).real)
        direct[1:-1] += 2*weight*scale*links*l.sum(0)
        collision += weight*scale*_collision(resolved, a, c)
    direct[[0, -1]] = current[:, [0, -1]].sum(0)
    by_ring = charge[0]+charge[1]
    density = dict(profile=by_ring.sum(0).tolist(), by_ring=by_ring.tolist(), number=by_ring.sum(),
                   thermal=charge[0].sum(), correction=charge[1].sum(), direct_number=charge[2].sum(),
                   direct_difference=abs(by_ring-charge[2]).sum())
    currents = _moments(current, direct, collision, energy, shift, p["E0_eV"]*voltage,
                        cross=cross if complex_energy else None)
    rn, rp = np.sqrt(residual[:, 0]/np.maximum(residual[:, 1], np.finfo(float).tiny))
    check = dict(r_K_n=rn, r_K_p=rp, r_identity=ident, minimum_psd=minimum.tolist(),
                 spectral_error_by_ring=spectra.tolist())
    report = dict(charge=density, currents=currents, check=check, inverse=err)
    if cell_upper is not None:
        report["direct_profile"] = charge[2].sum(0)
    if zero_probe is not None:
        zero_probe.update(kms=kms, identity=closure, retarded=sigma_gap,
                          residual=rest.tolist(), direct=charge[2].tolist(), contour=by_ring.tolist())
        if cell_bounds:
            zero_probe["spectral_cell_mass"] = cell_mass_report(cell_bounds, rule)
    if spectral is not None and "zero_rule" in field:
        report["zero_measure"] = {k: v.ravel().tolist() for k, v in
                                  zip(("T", "D", "I", "FA"), (*charge, fa), strict=True)}
    if source is not None:
        report["flux_audit"] = _flux_audit(currents["flux"], complex_energy, cross, weighted, local)
    return greens, report
