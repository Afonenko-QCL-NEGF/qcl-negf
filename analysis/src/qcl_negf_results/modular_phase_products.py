"""Моменты и балансы фазовых линий на сохранённой мере, без повторного решения."""
import numpy as np

from .equilibrium import _same


def ring_rates(n, p, left, right, wk, w):
    """Два порядка усреднения. Радиальный вес входит ровно один раз."""
    def avg(v):
        return np.einsum("zeka,a->zek", v, w)

    def products(u, v):
        return np.einsum("zek...,zek...,k->ek...", u, v, wk)

    mean = products(avg(n), avg(right))-products(avg(p), avg(left))
    resolved = products(n, right)-products(p, left)
    return mean, resolved


def split_power(mean, resolved, energy, delta, w, scale):
    """Разложить B₀−Bφ по кольцам на ковариацию и момент относительно центра."""
    centre = scale*np.einsum("ek,e->k", mean, energy)
    phase = scale*np.einsum("eka,ea,a->k", resolved, energy[:, None]+delta, w)
    covariance = scale*np.einsum("ek,e->k", mean-resolved@w, energy)
    moment = -scale*np.einsum("eka,a,a->k", resolved, delta, w)
    _same(centre-phase, covariance+moment, "phase power split", atol=1e-9, rtol=1e-9)
    return (centre.sum(), phase.sum()), dict(difference=(centre-phase).tolist(),
                                             covariance=covariance.tolist(), moment=moment.tolist())


def continuity(t, raw, rates, nodes, w):
    """Сложить токи и источники до модуля, отдельно на центрах и фазах."""
    a = t["axes"]
    scale = a["spin"]*a["step"]*a["current_scale"]/(2*np.pi)
    seam = scale*np.einsum("zeka,k->zea", raw[[0, -1]], a["wk"])
    faces = scale*np.einsum("zeka,k->za", raw, a["wk"])
    energy = a["energy_scale_eV"]*(np.asarray(a["en"])-t["voltage"]/2)
    collision = scale*np.stack([x.sum(axis=1) for x, _ in rates])
    phase_collision = scale*np.stack([x.sum(axis=1) for _, x in rates])
    base = _net(t, energy[:, None], (seam@w)[..., None], collision[..., None], (faces@w)[:, None])
    shifted = energy[:, None]+a["step"]*a["energy_scale_eV"]*nodes
    phases = _net(t, shifted, seam, phase_collision, faces)
    return ({key: float(v[0]) for key, v in base.items()},
            {key: float(v@w) for key, v in phases.items()})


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


def transferred_pair(n, p, weights, mode):
    """Проверяемая пара следующего шага. Мощности измеряются до передачи."""
    if mode == "resolved":
        return n, p
    left, right = (np.einsum("zeka,a->zek", x, weights) for x in (n, p))
    if mode == "mean":
        return tuple(np.broadcast_to(x[..., None], n.shape) for x in (left, right))
    if mode != "fixed_width":
        raise ValueError("unknown phase transfer")
    total = left+right
    width = n+p
    if np.any((total[..., None] <= 0) & (width != 0)):
        raise ValueError("unrepresentable phase width")
    # Отдельная доля для каждой линии избегает потери малой компоненты.
    return tuple(width*np.divide(x, total, out=np.zeros_like(total), where=total > 0)[..., None]
                 for x in (left, right))
