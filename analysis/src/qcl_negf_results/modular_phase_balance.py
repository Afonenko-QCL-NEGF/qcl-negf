"""Проверки в общей мере и отдельно на каждой фазе БДД."""
import math

import numpy as np

from .equilibrium import _require, _same


def phase_residual(v, axes, weights):
    """Норма изменения обеих инжекций и единственного потенциала."""
    wk = np.asarray(axes["wk"])*axes["spin"]*axes["step"]/(2*np.pi)
    w = np.asarray(weights)

    def line(key):
        x, y = v["used_"+key], v["fresh_"+key]
        def square(u):
            return np.einsum("zeka,zeka,k,a->", u, u, wk, w)
        # Ограничить временное хранение разности одним кольцом и фазой.
        delta = math.fsum(w[j]*wk[k]*np.sum(np.square(y[:, :, k, j]-x[:, :, k, j]))
                          for j in range(len(w)) for k in range(len(wk)))
        return math.sqrt(delta), math.sqrt(max(square(x), square(y)))

    dn, sn = line("n")
    dp, sp = line("p")
    floor = math.sqrt(np.finfo(float).eps)*max(sn, sp)
    _require(floor > 0, "empty phase injections")
    n, p = dn/max(sn, floor), dp/max(sp, floor)
    dz = np.diff(axes["faces_nm"])
    b = np.sqrt(dz/dz.sum())
    x, y = b*v["used_U"], b*v["fresh_U"]
    u = float(np.linalg.norm(x-y)/max(axes["kT"], np.linalg.norm(x), np.linalg.norm(y)))
    return dict(n=n, p=p, U=u, residual=math.hypot(n, p, u))


def phase_collision(u, h, L, P, axes, weights, *, coupled, reported=None):
    """Приток минус отток в А/см² до усреднения по фазам."""
    wk = np.asarray(axes["wk"])*axes["spin"]*axes["step"]*axes["current_scale"]/(2*np.pi)
    def rates(x, y):
        return np.einsum("zeka,zeka,k->a", x, y, wk)
    gain, loss = rates(u, P), rates(h, L)
    collision = gain-loss
    scale = np.maximum(abs(gain), abs(loss))
    _require(np.isfinite(scale).all() and np.isfinite(collision).all(), "phase collision overflow")
    if reported is not None:
        _same(collision, reported, "phase channel collision", atol=1e-6+1e-10*scale)
    if coupled:
        _same(weights@collision, 0., "weighted LA collision", atol=1e-6+1e-10*(weights@scale))
    else:
        _same(collision, np.zeros_like(collision), "isolated phase collision", atol=1e-6+1e-10*scale)
    return dict(collision=collision.tolist(), gain=gain.tolist(), loss=loss.tolist(),
                weighted=float(weights@collision), absolute=float(weights@abs(collision)))


def check_phase_audit(t, row, v, nodes, weights, terms):
    rows = row["rows"]
    _require(len(rows) == len(nodes) and all(
        r["phase"] == x and r["weight"] == w for r, x, w in zip(rows, nodes, weights, strict=True)),
        "phase audit measure")
    audit = phase_residual(v, t["axes"], weights)
    if "phase_audit_version" in t:
        version = t["phase_audit_version"]
        _require(type(version) is int and version == 1 and set(row.get("phase_audit", {})) == set(audit)
                 and all(set(r.get("collisions", {})) == set(terms) for r in rows),
                 "incomplete phase audit")
        for key, value in audit.items():
            _same(value, row["phase_audit"][key], "phase metric "+key, atol=1e-12, rtol=2e-10)
    else:
        _require("phase_audit" not in row and all("collisions" not in r for r in rows),
                 "unversioned phase audit")
    return audit


def phase_transport(v, axes, rows, collisions):
    """Проверить гранные токи, лист и источники без компенсации между фазами."""
    wk = np.asarray(axes["wk"])*axes["spin"]*axes["step"]/(2*np.pi)
    profile = np.einsum("zeka,k->az", v["L"], wk)/axes["target_dimless"]
    _same(profile, [r["profile"] for r in rows], "phase resolved profile", atol=1e-11)
    wk *= axes["current_scale"]
    current = np.einsum("zeka,k->az", v["face_current"], wk)
    _same(current, [r["current"] for r in rows], "phase resolved current", atol=1e-7, rtol=1e-10)
    gain = np.einsum("zeka,zeka,k->az", v["used_n"], v["P"], wk)
    loss = np.einsum("zeka,zeka,k->az", v["used_p"], v["L"], wk)
    used = gain-loss
    fresh = np.sum([r["collision"] for r in collisions.values()], axis=0)
    for tag, values, rate in (
        ("used", used.sum(axis=1), (abs(gain)+abs(loss)).sum(axis=1)),
        ("fresh", fresh, np.sum([r["gain"]+np.asarray(r["loss"]) for r in collisions.values()], axis=0)),
    ):
        _same(values, [r["balance"]["collision_"+tag] for r in rows],
              "phase collision "+tag, atol=1e-6+1e-10*rate)
    defect = np.diff(current, axis=1)-used
    return dict(number=profile.sum(axis=1).tolist(), left=current[:, 0].tolist(),
                right=current[:, -1].tolist(), collision_used=used.sum(axis=1).tolist(),
                collision_fresh=fresh.tolist(), continuity=defect.sum(axis=1).tolist(),
                continuity_L1=abs(defect).sum(axis=1).tolist())
