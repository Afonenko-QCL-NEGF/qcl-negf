"""Сдвинутые квадратуры при фиксированных n, p, U и одной дисперсии."""
from __future__ import annotations

import numpy as np

from .equilibrium_matsubara import _poisson
from .modular_phase_response import phase_response
from .modular_phase_run import OverlapKernel, _common_rates
from .modular_phase_tail import phase_tail_bound


def _net(t, energy, seam, collision, faces):
    """Здесь однофазные данные. На второй оси энергии перечислены фазы."""
    shift = t["shift"]
    v = t["voltage"]*t["axes"]["energy_scale_eV"]
    a, b = seam[0], seam[1]
    left = np.pad(a, ((max(-shift, 0), max(shift, 0)), (0, 0)))
    right = np.pad(b, ((max(shift, 0), max(-shift, 0)), (0, 0)))
    defect = b-a-collision[0]
    flux = np.einsum("ea,ea->a", b-a, energy)
    power = np.einsum("sea,ea->sa", collision, energy)
    field = v*faces[0]
    return dict(spread=np.ptp(faces, axis=0), seam_L1=abs(right-left).sum(axis=0),
                continuity_L1=abs(defect).sum(axis=0), collision_used=collision[0].sum(axis=0),
                collision_fresh=collision[1].sum(axis=0), energy_continuity=flux-power[0],
                seam_power=field+flux, field=field, used=power[0], fresh=power[1],
                field_plus_used=field+power[0], field_plus_fresh=field+power[1])


def _measurements(t, terms, y, energies, *, capture=False, accumulate=None, averaged=None):
    a = t["axes"]
    step = a["step"]
    wk = np.asarray(a["wk"])
    l, p = y["L"], y["P"]
    w = a["spin"]*step/(2*np.pi)
    scale = w*a["current_scale"]
    energy = a["energy_scale_eV"]*(energies-t["voltage"]/2)
    raw = y["face_current"]
    faces = scale*np.einsum("zeka,k->za", raw, wk)
    seam = scale*np.einsum("zeka,k->zea", raw[[0, -1]], wk)
    profile = (w/a["target_dimless"])*np.einsum("zeka,k->azk", l, wk)

    def collision(u, h):
        return scale*(np.einsum("zeka,zeka,k->ea", u, p, wk)-np.einsum("zeka,zeka,k->ea", h, l, wk))

    n, r = np.zeros_like(l), np.zeros_like(p)
    channels = {}
    for key, kernel in terms.items():
        if isinstance(kernel, OverlapKernel) and averaged is not None:
            u, h = averaged[key]
        else:
            u, h = _common_rates(kernel, l, p, wk)
        if isinstance(kernel, OverlapKernel) and accumulate is not None:
            # При межфазном переносе K⟨L⟩ не определено на центрах.
            target, weights = accumulate
            if key not in target:
                target[key] = (np.zeros_like(u[..., :1]), np.zeros_like(h[..., :1]))
            for dst, src in zip(target[key], (u, h), strict=True):
                dst[..., 0] += np.einsum("zeka,a->zek", src, weights)
        n += u
        r += h
        channels[key] = np.einsum("ea,ea->a", energy, collision(u, h))
    rate = np.array([collision(y["used_n"], y["used_p"]), collision(n, r)])
    balance = _net(t, energy, seam, rate, faces)
    result = dict(profile=profile, faces=faces.T, **balance, **{"channel_"+k: v for k, v in channels.items()})
    if capture:
        y["fresh_n"], y["fresh_p"] = n, r
    return result


def _average(measurements, weights):
    return {k: np.tensordot(weights, v, axes=(0, 0)) for k, v in measurements.items()}


def _quadrature(t, v, rule, terms, offsets, coeffs, *, blocked_pair=False, reuse_pairs=False):
    a = t["axes"]
    if len(offsets) != len(coeffs) or not np.isclose(sum(coeffs), 1.) or min(coeffs) <= 0:
        raise ValueError("invalid refinement weights")
    total, fields, spectrum = {}, {}, np.zeros_like(v["mass"].real)
    limit = 0
    identities, means_by_channel = {}, {}
    for offset, weight in zip(offsets, coeffs, strict=True):
        x = phase_response(t, v, rule, offset, mass=True, blocked_pair=blocked_pair, reuse_pairs=reuse_pairs)
        s = _measurements(t, terms, x, x["energy"], capture=(offset == 0),
                          accumulate=(means_by_channel, weight*rule[1]))
        data = _average(s, rule[1])
        if offset == 0:
            for k in ("sigma", "used_n", "used_p", "L", "P", "fresh_n", "fresh_p", "face_current", "mass"):
                gap = np.linalg.norm(x[k]-v[k])
                scale = np.linalg.norm(v[k])
                identities[k] = dict(absolute=float(gap), relative=float(gap/max(scale, 1.e-30)))
                if k == "face_current":
                    coeff = a["spin"]*a["step"]*a["current_scale"]/(2*np.pi)
                    diff = coeff*np.einsum("zeka,k,a->z", abs(x[k]-v[k]), a["wk"], rule[1])
                    identities[k]["physical_L1"] = float(max(diff))
                    if diff.max() > 1.e-7:
                        raise ValueError(f"shifted grid fails direct current {max(diff)}")
                    continue
                if gap > 2.e-8*max(scale, 1.e-6):
                    raise ValueError(f"shifted grid fails direct check {k} {gap} {scale}")
        for key in ("L", "P", "face_current", "used_n", "used_p"):
            z = np.einsum("zeka,a->zek", x[key], rule[1])
            if key not in fields:
                fields[key] = np.zeros_like(z)
            fields[key] += weight*z
        limit = max(limit, x["limited"])
        for key, val in data.items():
            total[key] = total.get(key, 0.)+weight*val
        spectrum += weight*x["mass"]
        del x
    means = {k: y[..., None] for k, y in fields.items()}
    center = _average(_measurements(t, terms, means, np.asarray(a["en"])[:, None],
                                    averaged=means_by_channel), np.ones(1))
    profile, faces = total["profile"], total["faces"]
    if np.max(abs(profile-center["profile"])) > 1.e-11 or np.max(abs(faces-center["faces"])) > 1.e-7:
        raise ValueError("refined physical measure")
    du, gauss = _poisson(t["passport"], v["used_U"], profile.sum(axis=1))
    widths = np.diff(a["faces_nm"])
    mean = .5*widths@(faces[:-1]+faces[1:])/widths.sum()

    def scalars(report):
        return {k: float(r) for k, r in report.items() if k not in ("profile", "faces")}

    return dict(profile=profile, faces=faces, mean=float(mean), number=float(profile.sum()),
                rP=float(gauss["r_P"]), dU=float(abs(du).max()), mass=spectrum, mean_products=scalars(center),
                phase_products=scalars(total), limited=limit, identities=identities,
                offsets=list(map(float, offsets)), weights=list(map(float, coeffs)))


def _compare(u, v):
    return dict(number=abs(u["number"]-v["number"]), profile_L1=float(abs(u["profile"]-v["profile"]).sum()),
                faces_max=float(abs(u["faces"]-v["faces"]).max()), mean=abs(u["mean"]-v["mean"]),
                mass=_mass(u["mass"]-v["mass"]), **{
                    label: {k: abs(val-v[label][k]) for k, val in u[label].items()}
                    for label in ("mean_products", "phase_products")})


def _mass(matrix):
    return (np.linalg.norm(matrix, axis=(0, 1))/np.sqrt(len(matrix))).tolist()


def _panels(j):
    if j > 0:
        return (np.arange(j)+.5)/j-.5, np.full(j, 1./j)
    # Гаусс раздельно на половинах, по разные стороны исходного узла.
    x, w = np.polynomial.legendre.leggauss(-j)
    return np.r_[x-1, x+1]/4, np.tile(w/4, 2)


def refine_phases(t, v, rule, terms, counts=(1, 2, 4, -2), *, blocked_pair=False, reuse_pairs=False):
    """Сравнение на фиксированном операторе, без изменения сдвигов LA и LO.

    Положительное число задаёт составные середины внутри каждого фазового
    интервала, отрицательное — порядок Гаусса на каждой его половине.
    Возвращает сами измерения и изменения относительно соседнего правила
    и сохранённой меры. Обоснование принятия требует ещё оценки ошибок.
    """
    if not counts or counts[0] != 1 or 0 in counts:
        raise ValueError("first compare to the direct response")
    result = dict(tails=phase_tail_bound(t, v, rule), trials=[])
    if type(blocked_pair) is not bool:
        raise ValueError("invalid pair blocking flag")
    if type(reuse_pairs) is not bool:
        raise ValueError("invalid ring pair reuse flag")
    if reuse_pairs:
        result["pair_reuse"] = "bitwise"
    if blocked_pair and t["shift"] and t["operator"]["rule"].get("gamma_degree", 0):
        result["pair_block"] = 2048
    first = last = None
    for j in counts:
        part = _quadrature(t, v, rule, terms, *_panels(j), blocked_pair=blocked_pair, reuse_pairs=reuse_pairs)
        row = dict(part, order=int(j))
        row["mass"] = _mass(part["mass"]-np.eye(t["axes"]["nz"])[:, :, None])
        for k in ("faces", "profile"):
            row[k] = part[k].tolist()
        if first is None:
            first = part
        else:
            row.update(previous=_compare(part, last), direct=_compare(part, first))
        result["trials"].append(row)
        last = part
    return result

def phase_occupation_range(t, values, rule, *, order=2, blocked_pair=False, reuse_pairs=False):
    """Диапазон листа при неопределённых коэффициентах пары внутри сегмента.

    У Γ и U один и тот же источник. Меняется только заполнение внутренних
    коэффициентов там, где ограничители полиномов n, p и Γ разошлись.
    При фиксированной Gᴿ отклик Lᵢᵢ есть сумма |Gᴿᵢⱼ|² nⱼ с положительными
    весами. Оба края диапазона достигаются одновременно во всех точках
    профиля. Оценка относится к выбранному порядку Гаусса по половинам,
    без новых итераций и без оценки остатка самой квадратуры.
    """
    if not t["shift"] or type(order) is not int or order < 1:
        raise ValueError("expected field and a positive Gauss order")
    a = t["axes"]
    w = rule[1]
    if min(w) <= 0 or min(a["wk"]) <= 0 or min(a["spin"], a["step"], a["target_dimless"]) <= 0:
        raise ValueError("invalid phase measure")
    scale = a["spin"]*a["step"]/(2*np.pi*a["target_dimless"])
    profiles = np.zeros((2, a["nz"], a["nk"]))
    limited = None
    for offset, weight in zip(*_panels(-order), strict=True):
        for i in range(2):
            x = phase_response(t, values, rule, offset, limited_filling=float(i), blocked_pair=blocked_pair, reuse_pairs=reuse_pairs)
            if limited is None:
                limited = x["limited"]
            if x["limited"] != limited:
                raise ValueError("changed set of limited pairs")
            profiles[i] += scale*weight*np.einsum("zeka,k,a->zk", x["L"], a["wk"], w)
            del x
    lo, hi = profiles
    if not np.isfinite(profiles).all() or np.any(lo < 0) or np.any(hi < lo):
        raise ValueError("invalid charge ordering")
    return dict(order=order, limited=limited, lower=float(lo.sum()), upper=float(hi.sum()),
                width=float((hi-lo).sum()), profiles=profiles.tolist(), diagnostic_only=True)
