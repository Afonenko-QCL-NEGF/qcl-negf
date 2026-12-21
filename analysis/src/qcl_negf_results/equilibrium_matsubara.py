"""Независимая сверка равновесия на мнимой оси в открытой конечной цепи."""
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
    _M0,
    _gauss_flux,
    _impurity_mode,
    _impurity_model,
    _impurity_witness,
    _read_modes,
    _require,
    _same,
    _unit,
    _values,
)

_GRIDS = {
    # Шаги на октаву, октавы, область спектральной линии, отсечение SVD, число проб.
    "standard": (7, 17, 2.**15, 4e-15, 460),
    "refined": (9, 20, 2.**17, 2e-15, 550),
}


def _mesh(factor, octaves):
    grid = np.exp2(np.arange(factor*octaves + 1)/factor)
    return np.union1d(np.arange(7), np.rint(grid-1).astype(int))


def _control_indices(indices):
    extra = np.setdiff1d(_mesh(17, 17), indices)
    selected = np.rint(np.linspace(0, len(extra)-1, 28)).astype(int)
    return np.r_[indices[[0, 2, 6, len(indices)//3, -1]], extra[selected]]


def _fit(basis, tolerance):
    # Перед обращением сохраняем только различимые сингулярные направления.
    left, values, right = np.linalg.svd(basis.T, full_matrices=False)
    keep = values > values[0]*tolerance
    dual = left[:, keep]/values[keep]
    out = right[keep]

    def project(target):
        coeff = target @ dual @ out
        for _ in range(2):
            coeff += (target - coeff @ basis) @ dual @ out
        return coeff

    return project


def interpolation(indices, dest, *, domain, tolerance, count, shifts):
    """Перенос Re и Im на другие номера частот, сдвиги в kT, оси Ω × выход × вход."""
    y = (2.*np.asarray(indices)+1)*math.pi
    w = (2.*np.asarray(dest)+1)*math.pi
    x = np.r_[0., np.geomspace(.01, domain, count)]
    source = y[:, None]/(1j*y[:, None] - x)
    fits = [_fit(part, tolerance) for part in (source.real, source.imag)]
    maps = np.empty((2, len(shifts), len(w), len(y)))
    # Независимая запись тепловой свёртки через отношение прямого и обратного весов.
    line = np.exp(-x)
    z = 1j*w[:, None] - x
    for i, shift in enumerate(shifts):
        decay = math.exp(-shift)
        p = (line + decay)/((1+line)*(1+decay))
        target = w[:, None]*(p/(z+shift) + (1-p)/(z-shift))
        for j, part in enumerate((target.real, target.imag)):
            maps[j, i] = fits[j](part)*(y/w[:, None])
        if shift == 0:
            _, rows, cols = np.intersect1d(dest, indices, return_indices=True)
            maps[:, i, rows] = 0.
            maps[:, i, rows, cols] = 1.
    return maps[0], maps[1]


def _grid_check(check, grid, *, control):
    h, power, domain, tolerance, count = _GRIDS[grid]
    if control:
        domain, tolerance, count = max(domain, 2.**16.5), 2e-15, 719
    _same(check["domain"], domain, "thermal line domain")
    _same(check["svd_tolerance"], tolerance, "thermal SVD tolerance")
    indices = _mesh(h, power)
    dest = _control_indices(indices) if control else indices
    test = np.unique(np.r_[dest, indices[::7], np.arange(12), 24, 146, 1530, 7619, 76211, 355760, 1594521])
    y = math.pi*(2.*indices+1)
    line = y[:, None]/(1j*y[:, None] - np.r_[0., np.geomspace(.01, domain, count)])
    ranks = []
    for part in (line.real, line.imag):
        singular = np.linalg.svd(part, compute_uv=False)
        ranks.append(int(np.count_nonzero(singular > tolerance*singular[0])))
    _require(check["control"] is control and check["sample_count"] == count and
             check["ntest"] >= 999 and check["nfrequencies"] == len(test) and
             check["ranks"] == ranks,
             "thermal transfer axes")
    for key in ("moment_error", "integral_error", "function_error", "row_norm", "moment_norm"):
        _require(float(_values(check[key], ())) >= 0, "thermal transfer " + key)
    _require(check["moment_error"] < 1e-13 and check["integral_error"] < 1e-12,
             "thermal transfer check")


def _moment_check(indices, kt, moment, grid, check):
    # Пробы не совпадают с сеткой подгонки. Используем обе стороны μ.
    _grid_check(check, grid, control=False)
    y = math.pi*(2.*indices+1)
    x = np.r_[0., np.geomspace(.00013, check["domain"], 1031), -np.geomspace(.0037, 61., 83)]
    f = .5 + (-x[:, None]/(x[:, None]**2+y**2)) @ (moment/kt)
    exact = np.exp(-np.logaddexp(x, 0.))
    err = float(np.max(abs(f-exact)))
    _require(err < 1e-13, "Fermi line moment")
    _same(np.linalg.norm(moment/(kt*y), 1), check["moment_norm"], "thermal moment norm")
    return err


def _widths(p):
    if "refinement" in p:
        return np.diff(p["faces_nm"])/(1e9*p["L0_m"])
    layers = p["resolved_physics"]["physical"]["layers"]
    return np.repeat([_unit(row["thickness"], "m")/n/p["L0_m"]
                      for row, n in zip(layers, p["cells"], strict=True)], p["cells"])


def _bdd(p, measure):
    """Сборка через проводимость на грани, включая шов и две внешние ячейки."""
    faces, mass, _, _ = measure
    length, e0 = p["L0_m"], p["E0_eV"]
    w = _widths(p)
    _same(np.r_[0., np.cumsum(w)]*length*1e9, faces, "BDD faces",
          rtol=0., atol=16*_EPS*faces[-1])
    layers = p["resolved_physics"]["physical"]["layers"]
    e = np.repeat([_unit(row["conduction_band_edge"], "eV") for row in layers], p["cells"])
    mp = np.repeat([row["transverse_relative_mass"] for row in layers], p["cells"])
    _require(np.all(mp > 0) and np.all(mass > 0) and np.all(w > 0), "BDD mass and grid")
    kinetic = _HBAR**2/(2*_M0*_E*e0*length**2)
    mw = mass*w
    conductance = 2*kinetic/(mw+np.roll(mw, 1))
    coupling = -conductance/np.sqrt(w*np.roll(w, 1))
    k = np.asarray(p["k_nm_inv"])*length*1e9
    base = (e-p["Eref_eV"])/e0 + (conductance + np.roll(conductance, -1))/w
    diagonal = base[:, None] + kinetic*k**2/mp[:, None]
    left, right = (kinetic/mw[[0, -1]] - conductance[0])/w[[0, -1]]
    return base, diagonal, coupling[1:], np.array([coupling[0], left, right])


def _open_chain(diagonal, links, ends, periods):
    hop, left, right = ends
    e = np.tile(diagonal, periods)
    e[[0, -1]] += [left, right]
    h = np.tile(np.r_[links, hop], periods)[:-1]
    result = np.diag(e)
    i = np.arange(len(h))
    result[i, i+1] = h
    result[i+1, i] = h
    return result


def _interfaces(p):
    w = _widths(p)
    z = np.cumsum(w)-.5*w
    jumps = np.asarray(p["interfaces_nm"])*1e-9/p["L0_m"]
    _require(len(jumps) > 0 and jumps[0] == 0., "interface frame seam")
    probes = np.zeros((len(w), len(jumps)))
    for j, face in enumerate(jumps):
        r = np.searchsorted(z, face)
        if r == 0:
            probes[0, j] = 1.
        else:
            _require(r < len(w), "interface outside the period")
            probes[r-1:r+1, j] = [z[r]-face, face-z[r-1]]
    probes /= np.sqrt(w[:, None])
    return probes/np.linalg.norm(probes, axis=0)


def _frame_check(p, cfg, q, base, links, ends):
    nz, rank = q.shape
    periods, count = cfg["periods"], cfg["interface_count"]
    orth = float(np.linalg.norm(q.T@q-np.eye(rank)))
    _require(orth <= 1e-10, "orthonormal BDD frame")
    # Диагонализация исходного открытого окна. Для старших мод берём весь
    # подпространственный проектор, знаки и ориентацию SVD не фиксируем.
    window = _open_chain(base, links, ends, periods)
    modes = np.linalg.eigh(window)[1][:, :cfg["modes"]*periods]
    restrictions = np.hstack(np.split(modes, periods))
    basis, s, _ = np.linalg.svd(restrictions, full_matrices=False)
    retained = rank-count
    sites = _interfaces(p) if count else np.empty((nz, 0))
    _require(sites.shape[1] == count and retained > 0 and
             (not count or retained <= len(s)), "interface count or retained modes")
    loss_ifr = float(np.linalg.norm(sites-q@(q.T@sites)))
    _require(loss_ifr <= 1e-10, "interface probes in BDD frame")
    # При вырождении допускается поворот в пограничной группе. Всё, что
    # выше неё, должно попасть в Q, а сама Q должна лежать в полном кластере.
    cut = s[retained-1] if retained <= len(s) else 0.
    err = 256*_EPS*len(window)*s[0]
    required = s > cut+err
    allowed = basis[:, s >= cut-err] if cut > err else np.eye(nz)
    stable = basis[:, required]*s[required]/s[0]
    inside = np.linalg.norm(stable-q@(q.T@stable))
    target, strength, _ = np.linalg.svd(np.hstack((allowed, sites)), full_matrices=False)
    target = target[:, strength > 1e-10]
    outside = np.linalg.norm(q-target@(target.T@q))
    # Для малого сингулярного числа ошибка подпространства растёт
    # обратно пропорционально его отрыву. Контролируем потерю в модах.
    _require(inside <= 5e-10 and (outside <= 5e-7 or (cut <= 1e-8*s[0] and outside*cut <= err)),
             "BDD frame subspace")
    # Для паспортной потери каждой моды нужен именно базис PzP.
    widths = np.tile(_widths(p), periods)
    z = np.cumsum(widths)-.5*widths
    localized = modes @ np.linalg.eigh(modes.T@(z[:, None]*modes))[1]
    blocks = localized.reshape(periods, nz, -1)
    loss = float(np.max(np.linalg.norm(blocks-q@(q.T@blocks), axis=(0, 1))))
    _same(loss, p["projection_loss"], "BDD maximum mode loss", atol=1e-10)
    _require(loss <= cfg["projection_limit"]+1e-10, "BDD projection limit")
    return {"orthogonality": orth, "interface_loss": loss_ifr, "maximum_mode_loss": loss,
            "required_loss": float(inside), "outside_subspace": float(outside),
            "allowed_dimension": target.shape[1]}


def _relative(a, b):
    """Относительная норма каждого блока по первым двум осям."""
    anorm, bnorm = (np.linalg.norm(v, axis=(0, 1)) for v in (a, b))
    return np.linalg.norm(a-b, axis=(0, 1))/np.maximum(1., np.maximum(anorm, bnorm))


def _minimum(a):
    # Не храним все спектры одновременно. Последние две оси входа здесь ω и k.
    low = math.inf
    for ring in np.moveaxis(a, 3, 0):
        b = np.moveaxis(ring, 2, 0)
        _require(np.isfinite(b).all() and
                 np.max(_relative(ring, ring.swapaxes(0, 1))) <= 1e-10,
                 "Matsubara matrix symmetry")
        low = min(low, float(np.linalg.eigvalsh(.5j*(b-b.conj().swapaxes(1, 2))).min()))
    return low


def _residuals(a, b):
    return [float(np.max(_relative(a[..., c], b[..., c]))) for c in range(len(_CHANNELS))]


def _free(diagonal, links, ends, periods):
    """Центральная часть полного свободного спектра, без усечения по модам."""
    nz = len(diagonal)
    h = _open_chain(diagonal, links, ends, periods)
    energy, states = np.linalg.eigh(h)
    start = nz*(periods//2)
    centre = states[start:start+nz]
    _require(np.max(abs(centre@centre.T-np.eye(nz))) <= 1e-11, "bare spectral closure")
    return energy, centre**2


def _central(z, h, frame, sigma, ends, periods, *, isolated=False):
    """На каждой частоте обращаем весь период. Оба внешних торца учтены ровно раз."""
    nz = len(h)
    hop, left, right = ends
    a = z[:, None, None]*np.eye(nz)-h-frame@np.moveaxis(sigma, 2, 0)@frame.T
    r = np.linalg.inv(a)
    for i, j, wall in ((0, -1, left), (-1, 0, right)):
        value = wall
        for _ in range(periods//2):
            ratio = value/(1-r[:, i, i]*value)
            value = hop**2*(r[:, j, j] + r[:, j, i]*r[:, i, j]*ratio)
        a[:, i, i] -= value
    full = np.linalg.inv(a)
    err = float(np.max(abs(a@full-np.eye(nz))))
    _require(err <= 1e-10 and np.max(full.diagonal(axis1=1, axis2=2).imag) <= 1e-10,
             "BDD inverse or dissipation")
    return (full, err, r) if isolated else (full, err)


def _invert(chain, potential, mu, omega, sigma, *, thermal=None, measure_grid=None, radial=None):
    if radial is not None:
        from .equilibrium_matsubara_annular import invert_annular

        return invert_annular(chain, potential, mu, omega, sigma, radial, thermal, measure_grid)
    return _invert_points(chain, potential, mu, omega, sigma, thermal=thermal, measure_grid=measure_grid)


def _invert_points(chain, potential, mu, omega, sigma, *, thermal=None, measure_grid=None, moments=None):
    """Проекция Дайсона и при необходимости обе плотности из координатной диагонали."""
    diagonal, links, ends, periods, q = chain
    nz, nk = diagonal.shape
    z = mu+1j*omega
    g = np.empty(sigma.shape[:4], dtype=complex, order="F")
    recorded = np.empty((nk, len(z), nz), complex) if measure_grid == "standard" else None
    if recorded is not None:
        from .equilibrium_inverse import inverse_error

        enclosure = np.empty((2, *recorded.shape))
    raw, corrected, initial = np.zeros((3, nz))
    backward, pop_min, pop_max = 0., math.inf, -math.inf
    for k in range(nk):
        d = diagonal[:, k]+potential
        h = np.diag(d)+np.diag(links, 1)+np.diag(links, -1)
        if thermal is not None:
            weights, kt, moment, bare_mu = thermal
            e, v = _free(d, links, ends, periods)
            e0, v0 = _free(diagonal[:, k], links, ends, periods) if np.any(potential) else (e, v)
            initial += weights[k]*(v0 @ np.exp(-np.logaddexp(0., (e0-bare_mu)/kt)))
            bare = v @ np.exp(-np.logaddexp(0., (e-mu)/kt))
            free = (1./(z[:, None]-e)).real@v.T
            density = .5*np.eye(nz, dtype=complex)
            delta = np.empty_like(free)
        for start in range(0, len(z), 16):
            sl = slice(start, start+16)
            total = np.sum(sigma[:, :, sl, k, :], axis=3)
            if recorded is None:
                full, err = _central(z[sl], h, q, total, ends, periods)
            else:
                full, err, isolated = _central(z[sl], h, q, total, ends, periods, isolated=True)
                if enclosure is not None:
                    source = np.moveaxis(sigma[:, :, sl, k, :], 2, 0)
                    radius = inverse_error(mu, omega[sl], diagonal[:, k], potential, links,
                                           ends, periods, q, source, full, isolated)
                    if radius is None:
                        enclosure = None
                    else:
                        enclosure[:, k, sl] = radius
            backward = max(backward, err)
            g[:, :, sl, k] = np.moveaxis(q.T@full@q, 0, 2)
            if thermal is not None:
                density += np.einsum("w,wij->ij", moment[sl], full)
                diag = full.diagonal(axis1=1, axis2=2)
                if recorded is not None:
                    recorded[k, sl] = diag
                delta[sl] = diag.real-free[sl]
        if thermal is not None:
            density = (density+density.conj().T)/2
            occ = np.linalg.eigvalsh(density)
            pop_min = min(pop_min, float(occ[0]))
            pop_max = max(pop_max, float(occ[-1]))
            f, b = density.diagonal().real, bare+moment@delta
            _require(min(f.min(), b.min()) >= -1e-10 and max(f.max(), b.max()) <= 1+1e-10,
                     "thermal cell populations")
            raw += weights[k]*f
            corrected += weights[k]*b
    audit = {"inverse": backward}
    if thermal is not None:
        audit.update(profile=corrected.tolist(), raw_profile=raw.tolist(),
                     bare_number=float(math.fsum(initial)), min_occupation=pop_min, max_occupation=pop_max)
        if moments is not None:
            moments.append((recorded, enclosure if recorded is not None else None))
        elif measure_grid is not None:
            from .equilibrium_fermi import thermal_measure

            if recorded is None:
                check = {"status": "unavailable", "reason": "unsupported_grid"}
            elif enclosure is None:
                check = {"status": "unavailable", "reason": "inverse_enclosure"}
            else:
                check = thermal_measure(measure_grid, kt, omega, recorded, weights, moment_radius=enclosure)
                check["radius_source"] = "frozen_full_chain_residual"
            if "profile" in check:
                check["profile_L1"] = math.fsum(abs(corrected-check["profile"]))
            audit["fermi_measure"] = check
    return g, audit


def _poisson(p, u, profile):
    """Периодическое решение через последовательные скачки смещения, затем фиксация нуля U."""
    w = _widths(p)
    mat = p["resolved_physics"]["physical"]["layers"]
    eps = np.repeat([row["relative_permittivity"] for row in mat], p["cells"])
    scale = p["L0_m"]**2*1e4
    sheet = np.asarray(profile)*(p["sheet_cm2"]*scale)
    audit = _gauss_flux(p, u*(p["E0_eV"]*1e3), sheet)
    src = (_E/(_EPS0*p["E0_eV"]*p["L0_m"]))*(np.asarray(p["donor_cells_cm2"])*scale-sheet)
    src -= w*(math.fsum(src)/math.fsum(w))
    # В каждом звене сопротивления двух половин соседних ячеек складываются.
    resistance = (w/eps+np.roll(w/eps, -1))/2
    flux = np.cumsum(src)
    flux -= (resistance@flux)/math.fsum(resistance)
    trial = np.r_[0., np.cumsum((resistance*flux)[:-1])]
    trial -= (w@trial)/math.fsum(w)
    audit["delta_U"] = float(np.max(abs(trial-u)))
    return trial-u, audit


def _pair(p, u, profile, raw, row):
    change, a = _poisson(p, u, profile)
    _, b = _poisson(p, u, raw)
    for result in (a, b):
        _require(result["neutrality"] <= 1e-10, "thermal Poisson neutrality")
    bound = max(a["r_P_roundoff_bound"], b["r_P_roundoff_bound"])
    _same(max(a["r_P"], b["r_P"]), row["r_P"], "two-profile Poisson residual", atol=bound)
    _same(max(a["delta_U"], b["delta_U"]), row["delta_U"], "thermal Poisson change", atol=1e-13)
    _same(a["mean"], row["mean_U"], "thermal weighted gauge", atol=1e-14)
    return change


def _options(t, cfg, p):
    _impurity_mode(cfg, p)
    b = t["matsubara"]
    _impurity_witness(b, _impurity_model(cfg, p), "thermal")
    _require(cfg["matsubara_grid"] in _GRIDS and b["grid"] == cfg["matsubara_grid"]
             and type(cfg.get("matsubara_compress", False)) is bool, "Matsubara options")
    for key in ("periods", "bdd_periods", "rank", "modes", "rings", "free_steps",
                "max_dress", "poisson_steps", "interface_count"):
        _require(type(cfg[key]) is int and cfg[key] >= (0 if key == "interface_count" else 1),
                 "Matsubara " + key)
    _require(all(cfg[k] >= 3 and cfg[k] % 2 for k in ("periods", "bdd_periods"))
             and type(b["periods"]) is int and b["periods"] == cfg["bdd_periods"]
             and type(b["interface_count"]) is int and b["interface_count"] == cfg["interface_count"]
             and cfg["modes"]+cfg["interface_count"] <= cfg["rank"] <= sum(p["cells"]),
             "Matsubara dimensions")
    _require(cfg["dump_modes"] is True and cfg["dump_sources"] is True
             and cfg["acoustic_model"] == "inelastic" and cfg.get("la_algorithm", "direct") == "direct"
             and "angular_tolerance" not in cfg and "longitudinal_tolerance" not in cfg
             and all(cfg.get(k, False) is False for k in
                     ("fft", "packed_vertices", "packed_kinetics", "spectral_scatter"))
             and cfg.get("poisson_interval", 0) == 0 and cfg["free_steps"] >= 8,
             "Matsubara route")
    for name in ("eta_meV", "phase"):
        _same(cfg[name], 0., "Matsubara " + name)
    for name in ("tolerance", "poisson_tolerance"):
        _require(float(_values(cfg[name], ())) > 0, "Matsubara " + name)
    _require(b["start"] == "zero" and t["physical_validation"] == "pending"
             and t["channels"] == _CHANNELS
             and t["poisson_enabled"] is True and "field" not in t, "Matsubara point or verdict")
    if "field_steps" in cfg:
        from .equilibrium_bdd_field import field_options

        field_options(t, cfg)
    else:
        _require(t["discrete_stationary"] is False and "continuation" not in b
                 and not any(k.startswith("field") for k in cfg) and "restart_sha256" not in t
                 and "field_storage" not in t.get("environment", {}), "Matsubara route")


def _scalars(row, keys, *, nonnegative=False):
    for k in keys:
        v = float(_values(row[k], ()))
        if nonnegative:
            _require(v >= 0, "negative " + k)


def _channel_check(row):
    _scalars(row, ("r_sigma", "r_green"), nonnegative=True)
    channels = _values(row["channel_residuals"], (len(_CHANNELS),))
    _require(np.min(channels) >= 0 and max(row["r_green"], row["r_sigma"]) <= 2+1e-13,
             "Matsubara residual range")
    _same(max(channels), row["r_sigma"], "maximum channel residual")


def _compression(cfg, p, row, direct):
    mode, groups, used = (row[k] for k in ("mode", "groups", "used_groups"))
    bound = row.get("bound")
    if "bound" in row:
        _scalars(row, ("bound",), nonnegative=True)
    _require(type(groups) is int and groups == p["acoustic"]["shifts"] and
             type(used) is int and 0 < used <= groups, "Matsubara LA group count")
    if mode == "direct":
        _require(used == groups and bound == 0, "direct Matsubara groups")
    else:
        _require(not direct and cfg.get("matsubara_compress", False) and (
            (mode == "compressed" and 2 <= used < groups and bound is not None and bound <= 1e-14)
            or (mode == "fallback" and used == groups and (bound is None or bound > 1e-14))),
            "Matsubara compression or fallback")


def _profiles(row, profile, raw):
    _same(math.fsum(profile), row["number"], "thermal sheet number", rtol=16*len(profile)*_EPS)
    _same(math.fsum(raw), row["raw_number"], "raw thermal sheet number", rtol=16*len(raw)*_EPS)
    _same(math.fsum(abs(profile-raw)), row["profile_L1"], "thermal profile L1",
          rtol=16*len(raw)*_EPS)


def _history(p, cfg, b, u):
    """Проверка автомата шагов, химического сдвига, секущей и неподвижного хвоста."""
    rows = b["history"]
    _require(isinstance(rows, list) and 1 <= len(rows) <= cfg["max_dress"], "Matsubara history")
    _same(rows[0]["mu"], b["bare_mu"], "zero-source initial potential")
    _same(rows[0]["r_green"], 1., "initial Green residual")
    _same(rows[0]["number"], 1., "initial neutrality", atol=1e-11, rtol=0.)
    fixed = ("r_P", "delta_U", "mean_U", "min_S", "min_G")
    move_fields = ("U", "next_U", "profile", "raw_profile")
    count = updates = 0
    current = np.zeros_like(u)
    w = _widths(p)
    inv = np.eye(len(u))
    prior = None
    direct_only = not cfg.get("matsubara_compress", False)
    for i, row in enumerate(rows):
        last = i+1 == len(rows)
        _require(type(row["step"]) is int and row["step"] == i+1, "Matsubara step")
        _channel_check(row)
        _scalars(row, ("mu", "delta_mu", "number", "raw_number"))
        _scalars(row, ("profile_L1",), nonnegative=True)
        number = row["number"]
        _require(number > 0 and abs(number-row["raw_number"]) <= row["profile_L1"]+16*len(u)*_EPS,
                 "Matsubara profile or number")
        error = abs(number-1)
        direct = (direct_only or not i or last or (i+1) % 8 == 0
                  or row["r_green"] <= 1e-8 or error <= 1e-8)
        _compression(cfg, p, row, direct)
        direct_only |= row["mode"] == "fallback"
        ready = (row["r_sigma"] <= min(1e-12, cfg["tolerance"]) and row["r_green"] <= 1e-11
                 and error <= 1e-11 and row["profile_L1"] <= 2e-11)
        delta = 0.
        if ready:
            _scalars(row, fixed[:2], nonnegative=True)
            _scalars(row, fixed[2:])
            _require(min(row["min_S"], row["min_G"]) >= -1e-10, "thermal dissipation")
            passed = (row["r_P"] <= 1e-9 and row["delta_U"] <= min(1e-7, cfg["poisson_tolerance"])
                      and abs(row["mean_U"]) <= 1e-10)
            action = "free" if passed else "poisson"
        else:
            _require(not any(k in row for k in fixed), "premature Poisson diagnostics")
            action = "chemical" if error > 8e-13 else "raw"
            if action == "chemical" and not last:
                delta = -b["kT"]*min(.7, max(-.7, math.log(number)))
        _require(row["action"] == action, "Matsubara step action")
        if action == "poisson":
            _same(row["U"], current, "Matsubara Poisson input")
            profile, raw = (_values(row[k], u.shape) for k in ("profile", "raw_profile"))
            _profiles(row, profile, raw)
            change = _pair(p, current, profile, raw, row)
            trial = current
            if not last:
                _require(updates < cfg["poisson_steps"], "Matsubara Poisson budget")
                if prior is not None:
                    old, previous = prior
                    dy = previous-change
                    if dy@dy > 1e-26:
                        inv += np.outer(current-old-inv@dy, dy)/(dy@dy)
                move = inv@change
                if not np.isfinite(move).all() or np.max(abs(move)) > 2*np.max(abs(change)):
                    move = change
                trial = current+move
                trial -= (w@trial)/math.fsum(w)
                prior = current, change
                updates += 1
            _same(row["next_U"], trial, "Matsubara secant update", atol=2e-11)
            new = _values(row["next_U"], u.shape)
            delta = float(profile@(new-current))
            current = new
        else:
            _require(not any(k in row for k in move_fields), "unexpected Poisson update")
        _same(row["delta_mu"], delta, "Matsubara chemical step", atol=0. if last else 1e-14)
        if not last:
            _same(rows[i+1]["mu"], row["mu"]+row["delta_mu"], "Matsubara chemical chain", atol=1e-14)
        # Первое свободное наблюдение фиксирует U. Считаем полные переходы после него.
        count = count+1 if action == "free" and i and rows[i-1]["action"] == "free" else 0
        _require(type(row["free_count"]) is int and row["free_count"] == count
                 and (last or count < cfg["free_steps"]), "Matsubara free sequence")
    _same(current, u, "Matsubara final potential", atol=1e-14)
    _require(type(b["free_count"]) is int and b["free_count"] == count, "Matsubara free count")
    if count < cfg["free_steps"]:
        _require("control" not in b and (len(rows) == cfg["max_dress"] or
                 (rows[-1]["action"] == "poisson" and updates == cfg["poisson_steps"])),
                 "Matsubara budget stop")
        expected = "budget"
    else:
        _require("control" in b and type(b["control"]["passed"]) is bool, "Matsubara control verdict")
        expected = "converged" if b["control"]["passed"] else "unresolved"
    _require(b["status"] == expected, "Matsubara status")
    return updates


def _min_sources(sources):
    return min(_minimum(sources[..., c]) for c in range(len(_CHANNELS)))


def _dyson_record(b, frame, green, used):
    db, chain = b["dyson_check"], b["chain_check"]
    _scalars(chain, ("frame_error", "eigen_residual", "centre_error"), nonnegative=True)
    _scalars(db, ("min_boundary", "min_system", "solve_residual", "reciprocity"), nonnegative=True)
    _require(chain["frame_error"] <= 1e-12 and chain["eigen_residual"] <= 1e-10
             and chain["centre_error"] <= 1e-11 and min(db["min_boundary"], db["min_system"]) > 64*_EPS
             and db["solve_residual"] <= 1e-11 and db["reciprocity"] <= 1e-10, "BDD solve control")
    _same(np.max(abs(frame.T@frame-np.eye(frame.shape[1]))), chain["frame_error"],
          "BDD orthogonality", atol=16*len(frame)*_EPS)
    low_green = _minimum(green)
    low_total = _minimum(used.sum(axis=-1))
    _same([low_green, low_total], [db["min_G"], db["min_S"]], "Dyson dissipative parts", atol=1e-12)
    _require(min(low_green, low_total) >= -1e-10, "Dyson causal blocks")
    return low_green


def _control(row, chain, u, mu, grid, indices, kt, green, applied, *, radial=None):
    """Пять общих и 28 дополнительных частот. Кинетическую часть присылает проверка ядер."""
    dest = _control_indices(indices)
    _require(all(type(i) is int for i in row["indices"]) and np.array_equal(row["indices"], dest),
             "held-out frequency set")
    _grid_check(row["check"], grid, control=True)
    _channel_check(row)
    _scalars(row, ("r_new", "r_anchor"), nonnegative=True)
    _scalars(row, ("min_S", "min_G"))
    _same(max(row["r_anchor"], row["r_new"]), row["r_sigma"], "control partition")
    passed = (max(row[k] for k in ("r_green", "r_sigma", "r_new", "r_anchor")) <= 1e-8
              and min(row["min_S"], row["min_G"]) >= -1e-10)
    _require(row["passed"] is passed, "thermal extra frequency verdict")
    maps = interpolation(indices, dest, shifts=[0.], count=719, tolerance=2e-15,
                         domain=max(_GRIDS[grid][2], 2.**16.5))

    def moved(a):
        return sum(factor*np.einsum("abik,ji->abjk", part, mat[0], optimize=True)
                   for factor, part, mat in zip((1., 1j), (a.real, a.imag), maps, strict=True))

    trial = np.stack([moved(applied[..., c]) for c in range(len(_CHANNELS))], axis=-1)
    target, audit = _invert(chain, u, mu, math.pi*kt*(2*dest+1), trial, radial=radial)
    gap = float(np.max(_relative(moved(green), target)))
    low = _minimum(target)
    _same(gap, row["r_green"], "thermal extra Green", atol=1e-10)
    _same(low, row["min_G"], "thermal extra Green spectrum", atol=1e-11)
    audit.update(indices=dest.tolist(), r_green=gap, min_G=low, reported_passed=passed,
                 checked_passed=None)

    def verify(source):
        channels = _residuals(source, trial)
        anchor = np.searchsorted(indices, dest[:5])
        common = float(np.max(_relative(source[:, :, :5], applied[:, :, anchor])))
        new = float(np.max(_relative(source[:, :, 5:], trial[:, :, 5:])))
        minimum = min(_min_sources(trial), _min_sources(source))
        _same(channels, row["channel_residuals"], "thermal extra channels", atol=1e-10)
        _same([common, new], [row["r_anchor"], row["r_new"]], "thermal extra partitions", atol=1e-10)
        _same(minimum, row["min_S"], "thermal extra source spectrum", atol=1e-11)
        checked = max(common, new, max(channels), gap) <= 1e-8 and min(minimum, low) >= -1e-10
        _require(checked == passed, "thermal independent control verdict")
        audit.update(r_anchor=common, r_new=new, r_sigma=max(channels), channel_residuals=channels,
                     min_S=minimum, checked_passed=checked)

    return audit, dict(control_indices=dest, control_green=target, control_sink=verify)


def _read(root, t, cfg, p, measure, count):
    b = t["matsubara"]
    nz, nk, r = len(measure[1]), len(measure[3]), cfg["rank"]
    _require(len(p["cells"]) > 0 and sum(p["cells"]) == nz and nk == cfg["rings"],
             "Matsubara mesh dimensions")
    real = dict(bdd_frame=(nz, r), bdd_diagonal=(nz, nk), bdd_links=(nz-1,),
                matsubara_moment=(count,))
    shape = (r, r, count, nk)
    complex_shapes = dict(matsubara_G=shape, matsubara_used=shape+(len(_CHANNELS),),
                          matsubara_fresh=shape+(len(_CHANNELS),))
    if len(b["history"]) > 1:
        complex_shapes["matsubara_previous_G"] = shape
    _require(type(cfg.get("matsubara_contour", False)) is bool, "contour option")
    expected = cfg.get("matsubara_contour", False) and b["status"] == "converged"
    _require(("contour" in b) == expected, "contour request and result")
    if expected:
        from .equilibrium_contour import contour_shapes
        complex_shapes.update(contour_shapes(t, cfg, measure))
    if "field_steps" in cfg:
        from .equilibrium_bdd_field import field_shapes

        field_real, field_complex = field_shapes(t, cfg, measure)
        real.update(field_real)
        complex_shapes.update(field_complex)
        present = {x.name for x in root.iterdir() if x.name.endswith(".bin")
                   and x.name.startswith(("bdd_", "matsubara_", "contour_"))}
        _require(present == {key+".bin" for key in real.keys() | complex_shapes.keys()},
                 "BDD binary file set")
    _require(t["mode_files"].keys() == real.keys() | complex_shapes.keys(), "Matsubara data set")
    files = {}
    for key, shape in (real | complex_shapes).items():
        _require(all(type(i) is int for i in t["mode_files"][key]["shape"]), "Matsubara file axes")
        files[key] = _read_modes(root, t, key, shape, real=key in real)
    return files


def _verify(root, t, cfg, measure, *, requested=None, restart=None, summary_sha256=None, free=None):
    from .equilibrium_matsubara_annular import radial_rule
    from .equilibrium_matsubara_sources import operator_source, verify_matsubara_scattering

    p, b = t["passport"], t["matsubara"]
    _options(t, cfg, p)
    _require(restart is None or ("field_steps" in cfg and b["continuation"]["resume"]),
             "BDD unexpected restart directory")
    grid = b["grid"]
    indices = _mesh(*_GRIDS[grid][:2])
    _require(all(type(i) is int for i in b["indices"]) and np.array_equal(b["indices"], indices),
             "Matsubara index set")
    kt = _KB*p["lattice_K"]/(_E*p["E0_eV"])
    _require(kt > 0 and p["sheet_cm2"] > 0 and p["spin"] > 0, "thermal scales")
    _same(b["kT"], kt, "thermal energy")
    omega = math.pi*kt*(2*indices+1)
    _same(b["omega"], omega, "fermion frequencies")
    nz = len(measure[1])
    u = _values(t["hartree_meV"], (nz,))/(p["E0_eV"]*1e3)
    updates = _history(p, cfg, b, u)
    radial = radial_rule(cfg, p, b, measure[3])
    rows = b["history"]
    row, mu = rows[-1], rows[-1]["mu"]
    _same(t["mu_meV"], mu*p["E0_eV"]*1e3, "Matsubara chemical potential")
    _same(t["mu_absolute_meV"], t["mu_meV"]+1e3*p["Eref_eV"], "Matsubara absolute reference")
    converged = b["status"] == "converged"
    _require(t["construction_converged"] is converged, "Matsubara construction verdict")
    profile, raw = (_values(b[k], (nz,)) for k in ("profile", "raw_profile"))
    _profiles(row, profile, raw)
    if row["action"] in ("poisson", "free"):
        _pair(p, u, profile, raw, row)
    if row["action"] == "poisson":
        _same(row["profile"], profile, "final Poisson profile")
        _same(row["raw_profile"], raw, "final raw Poisson profile")
    files = _read(root, t, cfg, p, measure, len(indices))
    from .equilibrium_bdd_layout import verify_layout
    layout = verify_layout(t, requested if requested is not None else cfg, measure, files)
    field = None
    if "field_steps" in cfg:
        from .equilibrium_bdd_field import field_report

        field = field_report(root, t, cfg, measure, files, restart=restart)
    moment = files["matsubara_moment"]
    line_error = _moment_check(indices, kt, moment, grid, b["check"])
    base, diagonal, links, ends = _bdd(p, measure)
    _same(files["bdd_diagonal"], diagonal, "BDD diagonal", rtol=16*nz*_EPS,
          atol=128*_EPS*np.max(abs(diagonal)))
    _same(files["bdd_links"], links, "BDD links", rtol=16*nz*_EPS)
    _same([b["hop"], b["left"], b["right"]], ends, "BDD seam and end corrections",
          atol=16*nz*_EPS*abs(ends[0]))
    q = _values(files["bdd_frame"])
    frame = _frame_check(p, cfg, q, base, links, ends)
    g, used, fresh = (files["matsubara_"+k] for k in ("G", "used", "fresh"))
    low = _dyson_record(b, q, g, used)
    minimum = min(_min_sources(fresh), _min_sources(used))
    _require(minimum >= -1e-10, "thermal source dissipation")
    if row["action"] in ("poisson", "free"):
        _same([minimum, low], [row["min_S"], row["min_G"]], "thermal minimum eigenvalues", atol=1e-12)
    channels = _residuals(used, fresh)
    if len(rows) == 1:
        _require(not np.any(used), "nonzero initial self energy")
        r_green = 1.
    else:
        previous = files["matsubara_previous_G"]
        _require(_minimum(previous) >= -1e-10, "previous thermal Green")
        r_green = float(np.max(_relative(previous, g)))
    _same(r_green, row["r_green"], "Matsubara Green residual", rtol=64*cfg["rank"]*_EPS)
    _same(channels, row["channel_residuals"], "Matsubara source residuals", rtol=64*cfg["rank"]*_EPS)
    dose = p["sheet_cm2"]*1e4*p["L0_m"]**2
    weights = p["spin"]*measure[3]/dose
    # Сохранённые элементы H уже сверены с паспортом. Их использование далее
    # отделяет округление при сборке от ошибки обращения конечной цепи.
    chain = (files["bdd_diagonal"], files["bdd_links"],
             (b["hop"], b["left"], b["right"]), b["periods"], q)
    independent, result = _invert(chain, u, mu, omega, used, thermal=(weights, kt, moment, b["bare_mu"]),
                                  measure_grid=grid, radial=radial)
    if radial is not None:
        _same(result["min_node_G"], b["dyson_check"]["min_node_G"], "thermal node spectrum", atol=1e-11)
    gap = float(np.max(_relative(g, independent)))
    _require(gap <= 1e-10, "Matsubara Dyson projection")
    _same(result["bare_number"], 1., "bare Fermi bracket", atol=1e-11)
    for name, reference in (("profile", profile), ("raw_profile", raw)):
        diff = math.fsum(abs(result[name]-reference))
        _require(diff <= 1e-10, "Matsubara reconstructed " + name)
        result[name+"_error_L1"] = diff
    _, gauss = _poisson(p, u, result["profile"])
    _, raw_gauss = _poisson(p, u, result["raw_profile"])
    count = b["free_count"]
    extra, kwargs = None, {}
    if "control" in b:
        extra, kwargs = _control(b["control"], chain, u, mu, grid, indices, kt, g, used, radial=radial)
    operator = verify_matsubara_scattering(p, cfg, measure, q, g, fresh, indices=indices,
                                           omega=omega, kT=kt, applied=used, source=operator_source(t), **kwargs)
    # Условие последнего шага проверяем отдельно от прохождения всей истории.
    # Вклад Σ здесь получен полным независимым действием оператора на сохранённую G.
    checked = operator["fixed_point_residuals"]
    number = math.fsum(result["profile"])
    l1 = math.fsum(abs(np.subtract(result["profile"], result["raw_profile"])))
    last_step = (set(checked) == set(_CHANNELS) and max(checked.values()) <= min(cfg["tolerance"], 1e-12)
                 and r_green <= 1e-11 and abs(number-1.) <= 1e-11 and l1 <= 2e-11
                 and all(v["r_P"] <= 1e-9 and v["delta_U"] <= min(1e-7, cfg["poisson_tolerance"])
                         and abs(v["mean"]) <= 1e-10 and v["neutrality"] <= 1e-10
                         for v in (gauss, raw_gauss)))
    open_checks = ["real_axis", "field", "grid_refinement"]
    if layout is not None and "quadrature" in layout:
        open_checks.append("independent_quadrature_error_bounds")
    if len(rows) > 1:
        open_checks.append("intermediate_matrices")
    if operator["unchecked_channels"]:
        open_checks.append("fresh_sources")
    if extra is None or extra["checked_passed"] is None:
        open_checks.append("held_out_frequencies")
    if last_step != (row["action"] == "free"):
        open_checks.append("last_step_disagreement")
    if "contour" in b:
        from .equilibrium_contour import verify_contour
        result["contour"] = verify_contour(root, t, cfg, measure, files)
        if not result["contour"]["passed"]:
            open_checks.append("contour_mismatch")
    result.update(kind="matsubara", status=b["status"], grid=grid, steps=len(rows), free_count=count,
                  updates=updates, mu_meV=t["mu_meV"], number=number, last_step_passed=last_step,
                  raw_number=math.fsum(result["raw_profile"]), profile_L1=l1,
                  r_sigma=max(channels), channel_residuals=channels, r_green=r_green, min_S=minimum,
                  min_G=low, gauss=gauss, raw_gauss=raw_gauss, frame=frame, moment_error=line_error,
                  projection_error=gap, operator=operator, control=extra, open_checks=open_checks,
                  physical_validation="pending", discrete_stationary=False, construction_converged=converged)
    if layout is not None:
        result["bdd_layout"] = layout
    if field is not None:
        from .equilibrium_bdd_field import field_replay

        # Источники и предыдущие G на мнимой и верхних осях уже проверены.
        # Освобождаем их отображения до построения шести полевых функций.
        del used, fresh, independent, kwargs
        if len(rows) > 1:
            del previous
        retained = {"matsubara_G", "matsubara_moment", "contour_1_used"}
        if "vertex" in field:
            retained.add("matsubara_used")
        files = {k: v for k, v in files.items() if k.startswith("bdd_") or k in retained}
        if free is not None:
            from .equilibrium_bdd_free import replay_free

            field["replay"], field["free_chain"] = replay_free(free, t, cfg, measure, files, summary_sha256)
        if field["checkpoint"]:
            from .equilibrium_bdd_replay import replay_prepared

            if field["steps"]:
                try:
                    field["prepared"] = replay_prepared(t, cfg, measure, files)
                except ValueError as error:
                    raise ValueError(f"invalid BDD prepared measurement ({error})") from error
            for key in "rnphU":
                del files["bdd_prepared_"+key]
        field_replay(t, cfg, measure, files, field)
        probe = field.get("zero_replay", {}).pop("fermi_anchor", None)
        if probe is not None and result["fermi_measure"]["status"] == "conditional":
            from .equilibrium_fermi import compare_anchor

            check = result["fermi_measure"]
            audit = compare_anchor(check, probe)
            if "profile" in audit:
                _, audit["gauss"] = _poisson(p, u, audit["profile"])
            check["anchor"] = audit
        from .equilibrium_bdd_record import comparison_ready, make_bdd_record

        if comparison_ready(field) and not t.get("toolchain"):
            open_checks.append("comparison_toolchain")
        elif summary_sha256 is not None and comparison_ready(field):
            result["comparison_record"] = make_bdd_record(t, cfg, measure, files, field,
                                                          summary_sha256=summary_sha256)
        agrees = field.get("last_free_step", {}).get("agrees", True)
        zero = field.get("zero_replay", {}).get("agrees", True)
        result.update(continuation=field, discrete_stationary=field["status"] == "stationary" and agrees and zero,
                      input_sha256=t["input_sha256"], summary_sha256=summary_sha256, free_target=cfg["free_steps"])
        if not zero:
            open_checks.append("field_zero_disagreement")
        if not agrees:
            open_checks.append("field_last_step_disagreement")
        if field.get("restart_origin_checked") is False:
            open_checks.append("restart_source")
        if "replay" in field:
            open_checks.remove("real_axis")
            if len(field.get("free_chain", {}).get("rows", [])) < cfg["free_steps"]:
                open_checks.append("field_intermediate_matrices")
            if result["discrete_stationary"]:
                open_checks.remove("field")
            if field["status"] == "unbalanced":
                open_checks.append("field_currents")
            if field["replay"]["charge"]["direct_difference"] > 1e-10:
                open_checks.append("field_charge_profile")
            if max(field["replay"]["check"]["spectral_error_by_ring"]) > 1e-3:
                open_checks.append("field_spectrum")
        from .equilibrium_bdd_decision import decide_field

        result["physical_decision"] = decide_field(field)
    return result


def verify_matsubara(root, t, cfg, measure, *, requested=None, restart=None, summary_sha256=None, free=None):
    """Проверить выгрузку после проверки общей карточки, паспорта, граней сетки и меры."""
    try:
        return _verify(root, t, cfg, measure, requested=requested, restart=restart,
                       summary_sha256=summary_sha256, free=free)
    except (KeyError, IndexError, TypeError, AttributeError, ArithmeticError, np.linalg.LinAlgError) as error:
        raise ValueError(f"malformed Matsubara record: {error}") from error
