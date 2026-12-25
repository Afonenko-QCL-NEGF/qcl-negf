"""Два интеграла fA через полное обращение трёх физических периодов."""
from copy import deepcopy

import numpy as np
import pytest

from qcl_negf_results.equilibrium_bdd_area import _derivatives, _kernel, _line, _width
from qcl_negf_results.equilibrium_bdd_blocks import HermitianBlocks
from qcl_negf_results.equilibrium_bdd_frozen import verify_frozen


def _example(radial=True):
    n, m = 5, 4
    first, step, mu, kt = -2, .11, .073, .062
    rule = dict(first=first, step=step, phase=.5, length=n, pad=2, y=.57)
    measure = np.array([0., 1., 3., 4.]), np.ones(3), step, np.array([.007, .019])
    frame = np.array([[.6, 0.], [0., 1.], [.8, 0.]])
    links = np.array([-.021, -.034])
    files = dict(bdd_frame=frame, bdd_diagonal=np.array([[.13, .22], [.16, .21], [.40, .49]]), bdd_links=links)
    b = dict(kT=kt, periods=3, hop=-.075, left=.031, right=-.014)
    p = dict(spin=2, sheet_cm2=3.1e10, L0_m=7e-9)
    cfg = dict(rank=2, rings=2)
    src = dict(configuration=cfg, passport=p, matsubara=b)
    op = dict(area_order=m, area_refine=True, compare_refinement=True, interpolation="hermite5",
              mode="neutral", area_rule="midpoint", area_stencil=7)
    positions = (np.arange(2*m)+.5)/(2*m)-.5
    nodes = [dict(phase=float(dx), weight=1./(2*m)) for dx in positions]
    t = dict(rule=rule, nodes=nodes, previous_sha256="0"*64, causal=op)
    faces = [0., .1, .3]
    radii = [.22, .45]
    slope = np.array([.15, .12, .09])
    if radial:
        t["radial"] = dict(order=2)
        t["bdd_applied"] = dict(radial=dict(faces=faces, nodes=radii, slope=slope))
    u = np.array([.023, -.012, .001])
    phases = (np.arange(m)+.5)/m-.5
    gamma = np.empty((n, m, 2, 2, 2), dtype=complex)
    for k in range(2):
        width = np.array([[.06, .012+.004j], [.012-.004j, .035]])
        gamma[:, :, k] = width*(1+.1*np.sin(np.arange(n*m)+k)).reshape(n, m, 1, 1)
    epsilon = step*(np.arange(first, first+n)[:, None]+.5+phases)
    f = 1/(1+np.exp((epsilon-mu)/kt))
    inj = gamma*f[..., None, None, None]
    state = dict(mu=mu, U=u, n=inj.transpose(3, 4, 0, 2, 1), p=(gamma-inj).transpose(3, 4, 0, 2, 1))
    # Здесь вход мультифазный, относительная единица шага равна ячейке.
    # Торцы и оба межпериодных стыка включены в полную матрицу явно.
    profile = np.zeros((2, 3))
    for k in range(2):
        parts, _ = _derivatives(gamma[:, :, k], phases, 7)
        fine = _width([a.reshape(n*m, 1, 2, 2)/m**j for j, a in enumerate(parts)], np.array([-.25, .25]))
        for side, target in enumerate((phases, positions)):
            line = _line(parts, _kernel(n, phases, target, 0.))
            w = fine.reshape(line.shape) if side else gamma[:, :, k]
            sigma = frame @ (line-.5j*w) @ frame.T
            energy = step*(np.arange(first, first+n)[:, None]+.5+target)
            population = 1./(1.+np.exp((energy-mu)/kt))
            scale = p["spin"]*measure[3][k]*step/(np.pi*len(target)*p["sheet_cm2"]*1.e4*p["L0_m"]**2)
            if radial:
                left, right = faces[k:k+2]
                points = (left+right)/2+np.array([-1., 1.])*(right-left)/(2*np.sqrt(3))
            else:
                points = [radii[k]**2]
            for t2 in points:
                diag = np.tile(files["bdd_diagonal"][:, k]+u+slope*(t2-radii[k]**2), 3)
                diag[0] += b["left"]
                diag[-1] += b["right"]
                band = np.tile(np.r_[links, b["hop"]], 3)[:-1]
                ham = np.diag(diag)+np.diag(band, 1)+np.diag(band, -1)
                mat = energy[..., None, None]*np.eye(9)-ham-np.kron(np.eye(3), sigma)
                g = np.linalg.inv(mat)[..., 3:6, 3:6]
                spectral = -g.diagonal(axis1=-2, axis2=-1).imag
                profile[side] += scale*(population[..., None]*spectral).sum((0, 1))/len(points)
    t["frozen"] = dict(mu=mu, U=u.tolist(), coarse=profile[0].tolist(), fine=profile[1].tolist(),
                       L1=float(np.sum(abs(profile[0]-profile[1]))))
    return dict(src=src, t=t, measure=measure, files=files, state=state)


@pytest.mark.parametrize("radial", [True, False])
@pytest.mark.parametrize("packed", [True, False])
def test_two_frozen_measures(radial, packed):
    data = _example(radial)
    if packed:
        for key in ("n", "p"):
            a = data["state"][key]
            raw = np.stack((a[0, 0].real, a[1, 1].real, a[0, 1].real, a[0, 1].imag))
            data["state"][key] = HermitianBlocks(raw.reshape(a.shape, order="F"))
    result = verify_frozen(**data)
    assert max(result["profile_errors"].values()) < 2e-12
    assert result["input_kms"] < 1e-14 and result["L1"] > 1e-7


def test_reject_biased_frozen_measure():
    data = _example()
    for key in ("coarse", "fine", "U", "mu", "L1", "same_bias", "pair", "weight", "wall", "axis"):
        bad = deepcopy(data)
        f = bad["t"]["frozen"]
        if key == "pair":
            # Перенос между n,p не меняет суммарной Γ.
            bad["state"]["n"][0, 0, 2, 1, 3] += .001
            bad["state"]["p"][0, 0, 2, 1, 3] -= .001
        elif key == "same_bias":
            # Одинаковая ошибка двух профилей не меняет их разности.
            f["fine"][1] += .01
            f["coarse"][1] += .01
        elif key == "weight":
            bad["measure"][3][1] *= .9
        elif key == "wall":
            bad["src"]["matsubara"]["right"] = 0.
        elif key == "axis":
            bad["t"]["rule"]["first"] -= 1
        elif key in ("mu", "L1"):
            f[key] += .01
        else:
            f[key][1] += .01
        with pytest.raises(ValueError, match="frozen"):
            verify_frozen(**bad)
