"""Два равновесных контура. Полный профиль и подстановка пяти каналов на всей оси."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _E, _KB, _bdd_basis_options, _gauss_flux, _require, _same, _values
from .equilibrium_matsubara import _central, _minimum, _poisson, _relative
from .equilibrium_matsubara_sources import _acoustic, _alloy, _elastic, _optical, _sites, operator_source


def contour_dimensions(quantum, stride, kt, *, span=None):
    """Ширина в квантах LO может только расширить тепловое окно при прежнем шаге."""
    s = max(1, math.ceil(4*quantum/(stride*kt)))
    pad = stride*s
    h = quantum/pad
    m = max(7, math.ceil((40*kt+144*h)/quantum))
    if span is not None:
        _require(type(span) is int and span >= m and (2*span+3)*pad < 2**63, "BDD contour span")
        m = span
    return dict(stride=s, pad=pad, step=h, span=m, length=(2*m+1)*pad)


def contour_mesh(t, measure):
    """Границы из паспорта, в том числе для остановки до первого контура."""
    p, b = t["passport"], t["matsubara"]
    kt = b["kT"]
    mu = b["history"][-1]["mu"]
    _require(kt > 0 and math.isfinite(mu) and p["voltage_per_period_V"] == 0.,
             "zero-field contour")
    _same(_KB*p["lattice_K"]/(_E*p["E0_eV"]), kt, "contour thermal energy")
    quantum, stride = p["lo_meV"]/(1e3*p["E0_eV"]), p["lo_steps"]
    _require(type(stride) is int and stride > 0 and quantum > 0, "contour LO")
    _same(measure[2], quantum/stride, "contour base step")
    grid = contour_dimensions(quantum, stride, kt, span=p.get("bdd_contour_span"))
    first = (math.floor(mu/quantum)-grid["span"])*grid["pad"]
    return grid["length"], grid["pad"], grid["stride"], first, grid["step"], mu, kt


def _grid(t, measure):
    n, pad, s, first, h, mu, kt = contour_mesh(t, measure)
    settings = ((.5, 5.75, 144), (0., 5.25, 136))
    rules = t["matsubara"]["contour"]["rules"]
    _require(isinstance(rules, list) and len(rules) == 2, "contour rule count")
    for rule, (phase, y, offset) in zip(rules, settings, strict=True):
        for key, value in (("first", first), ("length", n), ("pad", pad)):
            _require(type(rule[key]) is int and rule[key] == value, "contour "+key)
        _same([rule[key] for key in ("step", "phase", "y", "cut", "tau")],
              [h, phase, y, (first+offset)*h, 4*h], "contour grid")
        _require(0 < y*h < math.pi*min(kt, 4*h), "contour pole")
    return n, s, mu, kt


def contour_shapes(t, cfg, measure):
    """Формы для общей проверки SHA-256, осей, типа, длины и порядка байтов."""
    try:
        n, _, _, _ = _grid(t, measure)
        shape = (cfg["rank"], cfg["rank"], n, cfg["rings"])
        return {f"contour_{i}_{name}": shape for i in (1, 2)
                for name in ("used", "fresh", "previous")}
    except (KeyError, IndexError, TypeError, ArithmeticError, AttributeError) as error:
        raise ValueError(f"malformed contour grid: {error}") from error


def _regular(z, mu, omega, moment, matsubara):
    """Сумма пары ±iω. При комплексном z нельзя взять Re от одной ветви."""
    _require(matsubara.shape[-2] == matsubara.shape[-1], "square Matsubara Green matrix")
    return _regular_pair(z, mu, omega, moment, matsubara, matsubara.conj().swapaxes(-2, -1))


def _regular_pair(z, mu, omega, moment, matsubara, adjoint):
    """Два берега, уже умноженные справа на одну и ту же раму, если она задана."""
    _require(matsubara.shape == adjoint.shape, "paired Matsubara projection")
    nk, nw, rows, columns = matsubara.shape
    d = z[:, None]-mu
    weights = moment/(d*d+omega**2)
    # Отражение выполняется до проекции и выбора строк.
    even = (.5*(matsubara+adjoint)).reshape(nk, nw, -1)
    odd = ((matsubara-adjoint)/(2j)).reshape(nk, nw, -1)
    result = (weights*d) @ even - (weights*omega) @ odd
    return result.reshape(nk, len(z), rows, columns)


def _fermi(x):
    return .5-.5*np.tanh(.5*x)


def _vertices(p, cfg, measure, frame, kt, stride, *, source=None):
    """Фиксированные ядра двух линий. Входное кольцо взвешивается один раз."""
    _bdd_basis_options(cfg, p, frame)
    raw = p["resolved_physics"]["physical"]
    edges, _, step, wk = measure
    scale = p["L0_m"]*1e9
    k = np.asarray(p["k_nm_inv"])*scale
    x, widths = (edges[1:]+edges[:-1])/(2*scale), np.diff(edges)/scale
    _require(0 <= p["acoustic"]["shifts"] <= p["lo_steps"], "contour acoustic shifts")
    ii, probes, strength, angular = _elastic(p, raw, x, widths, frame, k, cfg["angles"], source=source)
    shifts, active = [], []

    def store(m, kernel):
        h = m*step/(2*kt)
        shifts.append((m*stride, math.tanh(h), kernel*wk[None, :, None, None]))

    store(0, ii)
    store(p["lo_steps"], _optical(p, cfg, raw, x, k, source=source))
    for m, kernel in enumerate(_acoustic(p, raw, x, widths, k, step, kt)):
        if np.any(kernel):
            active.append(m)
            if m:
                h = m*step/(2*kt)
                kernel *= h/math.tanh(h)
            store(m, kernel)
    _require(active == p["acoustic"]["active"], "contour LA support")
    return shifts, (probes, strength, angular*wk), (frame, _alloy(p, raw, widths), wk[None])


def _thermal(files, mu, kt, omega, z, green):
    """H(z) = R(z) + (f(z)−1/2) G(z). Высота не меняется при сдвиге."""
    z = np.asarray(z, dtype=complex)
    thermal = _regular(z, mu, omega, files["matsubara_moment"],
                       files["matsubara_G"].transpose(3, 2, 0, 1))
    thermal += (_fermi((z-mu)/kt)-.5)[:, None, None]*green
    return thermal


def _fresh(files, vertices, pad, mu, kt, omega, z, green):
    """Сумма каналов на всех энергиях. В физическом базисе храним полосы строк."""
    frame = files["bdd_frame"]
    shifts, rough, alloy = vertices
    nk, ne = green.shape[:2]
    n, nz = ne-2*pad, len(frame)
    _require(n > 0 and max(d for d, _, _ in shifts) == pad, "contour shift outside padding")
    thermal = _thermal(files, mu, kt, omega, z, green)
    center = green[:, pad:-pad]
    result = _sites(center, *rough)
    result += _sites(center, *alloy)
    # Около 32 МиБ на один массив строк вместо ne × nk полных матриц nz × nz.
    block = max(1, 2**25//(green.itemsize*ne*nk*nz))
    for start in range(0, nz, block):
        sl = slice(start, start+block)
        q = frame[sl]
        g = q @ green @ frame.T
        h = q @ thermal @ frame.T
        total = np.zeros_like(g[:, pad:-pad])
        for shift, t, kernel in shifts:
            if shift:
                plus, minus = slice(pad+shift, pad+shift+n), slice(pad-shift, pad-shift+n)
                moved = .5*(g[:, plus]+g[:, minus])+t*(h[:, plus]-h[:, minus])
            else:
                moved = g[:, pad:-pad]
            total += np.einsum("ijxy,jnxy->inxy", kernel[:, :, sl], moved)
        result += q.T @ (total @ frame)
    return result.transpose(2, 3, 1, 0)


def _smooth_upper(z, green):
    """Разрешаем быстрый путь лишь выше одного шага на равномерном контуре."""
    if len(z) < 3:
        return False
    h = (z[-1]-z[0]).real/(len(z)-1)
    tolerance = 64*np.finfo(float).eps*max(abs(z))
    if not 0 < h < min(z.imag) or max(abs(np.diff(z)-h)) > tolerance:
        return False
    # При скачке больше обеих соседних норм оставляем явную сумму.
    # Это выбор алгоритма, к физическому допуску он не относится.
    for ring in green:
        size = np.linalg.norm(ring, axis=(-2, -1))
        change = np.linalg.norm(np.diff(ring, axis=0), axis=(-2, -1))
        if np.any(change > np.maximum(size[:-1], size[1:])):
            return False
    return True


def _probes(frame, vertices, green, thermal, index):
    """Суммируем непосредственно только указанные энергии на всех кольцах."""
    shifts, rough, alloy = vertices
    centre = green[:, index]
    static = _sites(centre, *rough)+_sites(centre, *alloy)
    total = np.zeros((*centre.shape[:2], len(frame), len(frame)), complex)
    for shift, t, kernel in shifts:
        if shift:
            plus, minus = index+shift, index-shift
            moved = .5*(green[:, plus]+green[:, minus])+t*(thermal[:, plus]-thermal[:, minus])
        else:
            moved = centre
        total += np.einsum("ijxy,jnxy->inxy", kernel, frame @ moved @ frame.T)
    return (static+frame.T @ total @ frame).transpose(2, 3, 1, 0)


def _upper_candidate(files, vertices, pad, mu, kt, omega, z, green, fresh, used):
    """Линейная свёртка на всём контуре. Контроль до выдачи невязок."""
    from .equilibrium_bdd_direct import _scatter

    frame = files["bdd_frame"]
    thermal = _thermal(files, mu, kt, omega, z, green)
    new, _, _ = _scatter(frame, vertices, pad, {"h": (green, thermal, 0)}, paired=False)
    trial = new["h"].transpose(2, 3, 1, 0)
    n = trial.shape[2]
    gap, residual = _relative(trial, fresh), _relative(trial, used)
    probes = np.unique([0, n//2, n-1, gap.max(1).argmax(), residual.max(1).argmax()])
    direct = _probes(frame, vertices, green, thermal, pad+probes)
    peak = float(np.max(_relative(direct, trial[:, :, probes, :])))
    # На пробах резервируем 1% допуска чтения 10⁻¹⁰. При разности
    # порядка допуска или в пределах того же допуска от порога 10⁻⁸
    # возвращаемся к прямой сумме всего окна.
    use = (peak <= 1e-12 and float(gap.max()) < 5e-11
           and abs(float(residual.max())-1e-8) > 1e-10)
    audit = dict(method="checked_fft" if use else "direct_fallback", probe_indices=probes.tolist())
    if math.isfinite(peak):
        audit["probe_error"] = peak
    return trial, audit


def _upper(files, vertices, pad, mu, kt, omega, z, green, fresh, used):
    args = files, vertices, pad, mu, kt, omega, z, green
    audit = dict(method="direct")
    if _smooth_upper(z, green):
        trial, audit = _upper_candidate(*args, fresh, used)
        if audit["method"] == "checked_fft":
            return trial, audit
        del trial
    return _fresh(*args), audit


def _dyson(b, files, u, rule, used):
    """По одному кольцу. В обеих наружных полосах Σ = 0, а G вычисляется."""
    q, links = files["bdd_frame"], files["bdd_links"]
    ends = b["hop"], b["left"], b["right"]
    first, pad, n = rule["first"], rule["pad"], rule["length"]
    z = (np.arange(first-pad, first+n+pad)+rule["phase"]+1j*rule["y"])*rule["step"]
    r, _, _, nk = used.shape
    g = np.empty((nk, len(z), r, r), complex)
    diagonal = np.empty((nk, len(z), len(u)), complex)
    backward = 0.
    for k in range(nk):
        h = np.diag(files["bdd_diagonal"][:, k]+u)+np.diag(links, 1)+np.diag(links, -1)
        sigma = np.pad(used[:, :, :, k], ((0, 0), (0, 0), (pad, pad)))
        for start in range(0, len(z), 16):
            sl = slice(start, start+16)
            full, err = _central(z[sl], h, q, sigma[:, :, sl], ends, b["periods"])
            backward = max(backward, err)
            g[k, sl] = q.T @ full @ q
            diagonal[k, sl] = full.diagonal(axis1=1, axis2=2)
    return z, g, diagonal[:, pad:-pad], backward


def _history(rule, rs, rg, low_s, low_g):
    rows = rule["history"]
    _require(isinstance(rows, list) and rows, "contour history")
    count = 0
    for i, row in enumerate(rows, 1):
        _require(type(row["step"]) is int and row["step"] == i, "contour history index")
        keys = ("r_sigma", "r_green", "min_S", "min_G")
        a, b, floor_s, floor_g = _values([row[key] for key in keys], (4,))
        _require(min(a, b) >= 0 and min(floor_s, floor_g) >= -1e-10, "contour history bounds")
        count = count+1 if i > 1 and max(a, b) <= 1e-8 else 0
        _require(type(row["free_count"]) is int and row["free_count"] == count,
                 "contour free history")
    _require(type(rule["free_count"]) is int and rule["free_count"] == count,
             "contour free count")
    _same(a, rs, "contour last source residual", atol=1e-14)
    _same([b, floor_s, floor_g], [rg, low_s, low_g], "contour last Green and minima", atol=1e-10)
    _require(min(low_s, low_g) >= -1e-10, "contour dissipation")
    return count


def _observables(p, b, rule, u, ring):
    nz, nk = ring.shape
    saved = _values(rule["by_ring"], (nz*nk,)).reshape(nz, nk, order="F")
    profile, ref = ring.sum(1), _values(b["profile"], (nz,))
    _require(np.sum(abs(saved-ring)) <= 1e-10, "contour resolved ring populations")
    _same(rule["profile"], saved.sum(1), "contour sum over rings", atol=1e-14)
    _same(rule["number"], math.fsum(rule["profile"]), "contour sum over cells", atol=1e-14)
    _same(rule["profile_L1"], math.fsum(abs(saved.sum(1)-ref)), "contour reference L1", atol=1e-14)
    _require(min(rule["profile_L1"], rule["r_P"], rule.get("delta_U", 0.)) >= 0,
             "contour nonnegative diagnostics")
    number, diff = math.fsum(profile), math.fsum(abs(profile-ref))
    neutral = abs(number-1.) <= 1e-10
    _require(("delta_U" in rule) == neutral, "contour Poisson trial eligibility")
    if neutral:
        _, gauss = _poisson(p, u, profile)
        _same(rule["delta_U"], gauss["delta_U"], "contour Poisson change", atol=1e-12)
    else:
        sheet = profile*(p["sheet_cm2"]*1e4*p["L0_m"]**2)
        gauss = _gauss_flux(p, u*(p["E0_eV"]*1e3), sheet)
    _same(rule["mean_U"], gauss["mean"], "contour weighted gauge", atol=1e-14)
    _same(rule["r_P"], gauss["r_P"], "contour Poisson residual",
          atol=gauss["r_P_roundoff_bound"]+1e-12)
    return dict(number=number, profile=profile.tolist(), profile_L1=diff, gauss=gauss,
                ring_error_L1=float(np.sum(abs(saved-ring))))


def _rule(i, p, b, measure, files, u, mu, kt, rule, shape, vertices):
    used, fresh, prev = (_values(files[f"contour_{i}_{key}"], shape)
                         for key in ("used", "fresh", "previous"))
    _require(all(v.dtype.kind == "c" and v.dtype.itemsize == 16 for v in (used, fresh, prev)),
             "contour complex matrices")
    low_s = min(_minimum(used), _minimum(fresh))
    _require(_minimum(prev) >= -1e-10, "contour previous dissipation")
    z, g, dx, err = _dyson(b, files, u, rule, used)
    pad, n, h = rule["pad"], rule["length"], rule["step"]
    low_g = _minimum(g.transpose(2, 3, 1, 0))
    rs = float(np.max(_relative(fresh, used)))
    rg = float(np.max(_relative(g[:, pad:-pad].transpose(2, 3, 1, 0), prev)))
    if len(rule["history"]) == 1:
        _require(not np.any(used) and not np.any(prev), "contour initial matrices")
        rg = 1.
    count = _history(rule, rs, rg, low_s, low_g)
    x = z[pad:-pad]
    weight = _fermi((x-mu)/kt)*_fermi((rule["cut"]-x)/rule["tau"])
    dose = p["sheet_cm2"]*1e4*p["L0_m"]**2
    ring = -np.einsum("keo,e->ok", dx, weight).imag*(p["spin"]*h/(np.pi*dose)*measure[3])
    data = _observables(p, b, rule, u, ring)
    a = data["gauss"]
    passed = bool(count >= 8 and max(rs, rg) <= 1e-8 and abs(data["number"]-1) <= 1e-10
                  and data["profile_L1"] <= 1e-10 and abs(a["mean"]) <= 1e-10
                  and a["r_P"] <= 1e-9 and a.get("delta_U", math.inf) <= 1e-7)
    _require(rule["passed"] is passed, "contour rule verdict")
    replay, operator = _upper(files, vertices, pad, mu, kt, np.asarray(b["omega"]), z, g, fresh, used)
    gaps = _relative(replay, fresh)
    peak = float(np.max(gaps))
    _require(peak <= 1e-10, "contour fresh scattering")
    worst, ring_index = np.unravel_index(gaps.argmax(), gaps.shape)
    independent = float(np.max(_relative(replay, used)))
    _require(not passed or independent <= 1e-8, "contour independent source residual")
    first = rule["first"]
    if "probe_indices" in operator:
        operator["probe_j"] = [first+j for j in operator.pop("probe_indices")]
    data.update(passed=passed, free_count=count, r_sigma=rs, r_green=rg, min_S=low_s,
                min_G=low_g, inverse=err, checked_j=list(range(first, first+n)),
                phase=rule["phase"], y=rule["y"], length=n, checked_blocks=int(gaps.size),
                fresh_error=peak, fresh_peak_j=first+int(worst), fresh_peak_ring=int(ring_index),
                independent_r_sigma=independent, source_operator=operator)
    return data, ring


def verify_contour(root, t, cfg, measure, files):
    """После общей сверки SHA через _read_modes, БДД, матсубаровских G и моментов."""
    try:
        p, b = t["passport"], t["matsubara"]
        n, stride, mu, kt = _grid(t, measure)
        shape = (cfg["rank"], cfg["rank"], n, cfg["rings"])
        u = _values(t["hartree_meV"], (len(measure[1]),))/(p["E0_eV"]*1e3)
        contour = b["contour"]
        vertices = _vertices(p, cfg, measure, files["bdd_frame"], kt, stride, source=operator_source(t))
        records = [_rule(i, p, b, measure, files, u, mu, kt, rule, shape, vertices)
                   for i, rule in enumerate(contour["rules"], 1)]
        rows, rings = zip(*records, strict=True)
        distance = math.fsum(abs(rings[0]-rings[1]).ravel())
        first, second = (np.asarray(rule["by_ring"]) for rule in contour["rules"])
        _same(contour["profile_L1"], math.fsum(abs(first-second)), "reported contour L1", atol=1e-14)
        _same(contour["profile_L1"], distance, "contour cross-rule L1", atol=1e-11)
        passed = all(row["passed"] for row in rows) and distance <= 1.e-10
        _require(contour["passed"] is passed, "contour joint verdict")
        return dict(rules=list(rows), profile_L1=distance, passed=passed, physical_validation="pending",
                    open_checks=["intermediate_matrices", "window_tail"])
    except (KeyError, IndexError, TypeError, ArithmeticError, AttributeError, np.linalg.LinAlgError) as error:
        raise ValueError(f"malformed contour report: {error}") from error
