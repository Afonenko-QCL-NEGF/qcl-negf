"""Плотные пять периодов. Два конца каждой пары до перестановки энергий."""
import numpy as np
import pytest
from test_equilibrium_bdd_chain import _case, _dense
from test_equilibrium_bdd_direct import _integral

from qcl_negf_results.equilibrium_bdd_chain import _geometry, field_chain
from qcl_negf_results.equilibrium_bdd_direct import _boundary, _scatter, _split
from qcl_negf_results.equilibrium_bdd_vertex import _ring_ends
from qcl_negf_results.equilibrium_bdd_vertex_power import energy_weights
from qcl_negf_results.equilibrium_bdd_vertex_scattering import _routed


def _adj(x):
    return x.conj().swapaxes(-1, -2)


def _poles(case):
    files, b = case["files"], case["t"]["matsubara"]
    q, f = files["bdd_frame"], b["continuation"]
    b["omega"] = [.24, .81, 1.21]
    files.update(matsubara_moment=np.array([.14, -.042, .073]), bdd_lower=case["lower"])
    a = np.array([[-.01j, .002], [.002, .004-.011j]])
    sigma = files["matsubara_used"] = a[:, :, None, None, None]*(1+np.arange(30).reshape(3, 2, 5)/50)
    gm = np.empty((2, 3, 4, 4), complex)
    links = np.tile(np.r_[files["bdd_links"], b["hop"]], 5)[:-1]
    for k, j in np.ndindex(2, 3):
        h = np.diag(files["bdd_diagonal"][:, k]+f["potential"])+q @ sigma[:, :, j, k].sum(-1) @ q.T
        full = np.kron(np.eye(5), h)+np.diag(links, 1)+np.diag(links, -1)
        full[0, 0] += b["left"]
        full[-1, -1] += b["right"]
        z = f["mu"]+1j*b["omega"][j]
        gm[k, j] = np.linalg.inv(z*np.eye(20)-full)[8:12, 8:12]
    files["matsubara_G"] = (q.T @ gm @ q).transpose(2, 3, 1, 0)
    return gm


def _full(case):
    """Физические G, L, P, Y и W без исключения соседей, с интегралами Гаусса."""
    b, files = case["t"]["matsubara"], case["files"]
    f = b["continuation"]
    rule, mu, kt = f["rule"], f["mu"], b["kT"]
    n, pad, h, y = (rule[k] for k in ("length", "pad", "step", "y"))
    m = n+2*pad
    gm = _poles(case)
    g, l, p, a, g0, a0 = np.empty((6, 2, m, 4, 4), complex)
    for k, j in np.ndindex(2, m):
        e = j-pad
        g[k, j], rates = _dense(case, k, e)
        l[k, j], p[k, j] = rates[:2, 8:12, 8:12]
        a[k, j] = _dense(case, k, e, upper=True)[0]
        g0[k, j] = _dense(case, k, e, zero=True)[0]
        a0[k, j] = _dense(case, k, e, upper=True, zero=True)[0]
    z = ((np.arange(m)+rule["first"]-pad+rule["phase"])*h)[:, None, None]
    zy = z+1j*h*y
    fermi = lambda x: 1/(1+np.exp((x-mu)/kt))
    weight = lambda x: fermi(x)/(1+np.exp((rule["cut"]-x)/rule["tau"]))
    u, v = weight(z), weight(zy)
    x = v*(a-a0)
    d = (1-u)*l-u*p-1j*(fermi(z)-u)*(g0-_adj(g0))
    lag = np.subtract.outer(np.arange(m), np.arange(m))
    cutoff = min(np.pi, 2*y*h/rule["tau"])

    def w(axis, height, live, base):
        out = (fermi(axis)-weight(axis))*base+(weight(axis)-.5)*live
        for j, omega in enumerate(b["omega"]):
            t = gm[:, j:j+1]
            out += .5*files["matsubara_moment"][j]*(t/(axis-mu-1j*omega)+_adj(t)/(axis-mu+1j*omega))
        for obj, kernel in ((x, _integral(y-height+1j*lag, cutoff)),
                            (_adj(x), _integral(y+height-1j*lag, cutoff)),
                            (d, 1j*_integral(height-1j*lag, np.pi))):
            out -= np.einsum("ij,kjxy->kixy", kernel, obj)
        return out

    return g, l, p, a, w(z, 0., g, g0), w(zy, y, a, a0), u, v


def _pairs(case, full, channels, *, energy=False):
    """Один член сдвига, одно кольцо-источник и один приёмник за раз."""
    q = case["files"]["bdd_frame"]
    wk, rule = case["measure"][3], case["t"]["matsubara"]["continuation"]["rule"]
    n, pad = rule["length"], rule["pad"]
    g, l, p, y, w, wy, f, fy = full
    h = .5*(g+_adj(g))
    low, high = 1., 1.
    if energy:
        e0 = case["t"]["passport"]["E0_eV"]
        shift = case["t"]["matsubara"]["continuation"]["shift"]
        j = np.arange(-pad, n+pad)+rule["first"]+rule["phase"]-shift/2
        low = (e0*rule["step"]*j)[:, None, None]
        high = low+1j*e0*rule["step"]*rule["y"]
    # В выражении для отдельной пары множитель всегда при первом конце,
    # включая вклад дисперсии от удалённой внешней ширины.
    weighted_l, weighted_p, weighted_h = low*l, low*p, low*h
    weighted_g, weighted_y = low*f*g, high*fy*y
    result = np.zeros((2, len(q)))
    band = slice(pad, pad+n)
    comm = lambda a, b: a @ b-b @ a
    herm = lambda a: .5*(a+_adj(a))
    for k, j, e in np.ndindex(2, 2, n):
        i = e+pad
        c = -1j*_integral(-1j*(np.arange(n)-e), np.pi)[:, None, None]
        cy = -1j*_integral(rule["y"]-1j*(np.arange(n)-e), np.pi)[:, None, None]
        z = (c.real*weighted_l[k, band]).sum(0)
        t = (c*weighted_g[k, band]-cy*weighted_y[k, band]).sum(0)
        for shift, asymmetry, coupling, profile in channels:
            v = q @ q.T @ np.diag(profile) @ q @ q.T
            act = lambda m: v @ m @ v
            for sign in (-1, 1):
                u, tau = i+sign*shift, sign*asymmetry
                a, b = .5*(1+tau), .5*(1-tau)
                x = .5*g[j, u]+tau*w[j, u]
                top = .5*y[j, u]+tau*wy[j, u]
                # Непосредственно на каждой паре. Второй коммутатор
                # действует на физические строки партнёра в кольце j.
                first_l, first_p = weighted_l[k, i], weighted_p[k, i]
                one = 2*(act(herm(x)) @ first_l).imag
                two = 2*(act(first_l) @ herm(x)).imag
                one -= 2*comm(act(x), weighted_g[k, i]).real
                one += 2*comm(act(top), weighted_y[k, i]).real
                two -= 2*comm(act(weighted_g[k, i]), x).real
                two += 2*comm(act(weighted_y[k, i]), top).real
                if pad <= u < n+pad:
                    one += (a*act(l[j, u]) @ first_p-b*act(p[j, u]) @ first_l).real
                    two += (b*act(first_l) @ p[j, u]-a*act(first_p) @ l[j, u]).real
                    one += 2*a*(act(l[j, u]) @ weighted_h[k, i]).imag
                    two += 2*a*(act(weighted_h[k, i]) @ l[j, u]).imag
                else:
                    # Ширина удалённой пары изменяет дисперсию на каждой энергии.
                    gamma = a*l[j, u]+b*p[j, u]
                    one += 2*(comm(act(gamma), t).real-(act(gamma) @ z).imag)
                    two += 2*(comm(act(t), gamma).real-(act(z) @ gamma).imag)
                result += wk[k]*wk[j]*coupling[k, j]*np.stack((one.diagonal(), two.diagonal()))
    return result


def _phase(case, full, channel):
    """Точная разность двух фаз сечения для статического оператора."""
    q = case["files"]["bdd_frame"]
    wk = case["measure"][3]
    _, _, coupling, profile = channel
    v = q @ q.T @ np.diag(profile) @ q @ q.T
    g, l, _, y, _, _, f, fy = full
    m = np.zeros_like(v, complex)
    for k, j in np.ndindex(2, 2):
        a = g[j] @ v @ l[k]+l[j] @ v @ _adj(g[k])
        a += 2j*(fy*(y[j] @ v @ y[k])-f*(g[j] @ v @ g[k]))
        m += wk[k]*wk[j]*coupling[k, j]*a[3:-3].sum(0)
    result = []
    phi = .017
    for i in range(len(q)+1):
        rotation = np.diag(np.exp(-1j*phi*(np.arange(len(q)) >= i)))
        dv = (rotation @ v @ _adj(rotation)-_adj(rotation) @ v @ rotation)/(2*np.sin(phi))
        result.append(np.trace(dv @ m).real)
    return result


@pytest.mark.parametrize("shift, dynamic", [(1, False), (1, True), (-4, True)])
def test_two_ends_against_dense_pairs_and_finite_phase(shift, dynamic):
    case = _case(shift)
    b, files = case["t"]["matsubara"], case["files"]
    q, wk = files["bdd_frame"], case["measure"][3]
    f = b["continuation"]
    f["flux_rule"] = "complex-energy-v1"
    rule = f["rule"]
    full = _full(case)
    channels = [(0, 0., np.array([[.7, .12], [.12, .4]]), [.8, -.2, -.1, .5]),
                (3, .61, np.array([[.6, .8], [.8, .1]])*dynamic, [.4, .3, -.7, .2])]
    shifts = [(d, t, (weight*wk)[:, :, None, None]*np.outer(v, v)) for d, t, weight, v in channels]
    silent = q, np.zeros(len(q)), wk[None]
    vertices = shifts, silent, silent
    green, _ = field_chain(**case)
    inputs = dict(r=(green["G"], q.T @ full[4] @ q, 0), h=(green["Y"], q.T @ full[5] @ q, 0),
                  n=(green["L"], None, 1), p=(green["P"], None, -1))
    direct, removed, _ = _scatter(q, vertices, rule["pad"], inputs)
    _boundary(case["t"]["passport"], wk, rule, green["L"], green["P"], direct, removed)
    fresh = {key: value.transpose(2, 3, 1, 0) for key, value in direct.items()}
    split = _split(rule, f["mu"], b["kT"])
    routed = _routed(q, vertices, rule, split, green)
    geometry = _geometry(b, case["cfg"], case["measure"], files, case["used"])
    ends = np.zeros((2, len(q)))
    for k in range(2):
        a, d, gap, loss, err = _ring_ends(k, b, files, case["used"], fresh, geometry, green, split, routed)
        assert max(gap, loss, err) < 1e-10
        ends += wk[k]*np.stack((a, d))
    expected = _pairs(case, full, channels)
    np.testing.assert_allclose(ends, expected, rtol=2e-11, atol=1e-12)
    energy = energy_weights(f, case["t"]["passport"]["E0_eV"])
    power = energy, _routed(q, vertices, rule, split, green, energy=energy)
    joint = np.zeros((2, 2, len(q)))
    for k in range(2):
        a, d, *_ = _ring_ends(k, b, files, case["used"], fresh, geometry, green, split, routed,
                               power=power)
        joint += wk[k]*np.stack((a, d))
    np.testing.assert_allclose(joint[:, 0], ends, rtol=2e-11, atol=1e-12)
    np.testing.assert_allclose(joint[:, 1], _pairs(case, full, channels, energy=True),
                               rtol=2e-11, atol=1e-12)
    assert abs(joint[:, 1].sum()) < 1e-12
    if dynamic:
        assert abs(joint[0, 1].sum()) > 1e-7
        assert np.linalg.norm(ends[0]-ends[1]) > 1e-6
    else:
        np.testing.assert_allclose(ends[0], ends[1], atol=1e-12)
        correction = np.r_[np.cumsum(ends.mean(0)[::-1])[::-1], 0.]
        np.testing.assert_allclose(correction, _phase(case, full, channels[0]), atol=1e-12)
        assert np.linalg.norm(correction) > 1e-6
    files["matsubara_G"][0, 0, 1, 0] += .002j
    with pytest.raises(ValueError, match="vertex projection"):
        _ring_ends(0, b, files, case["used"], fresh, geometry, green, split, routed)
