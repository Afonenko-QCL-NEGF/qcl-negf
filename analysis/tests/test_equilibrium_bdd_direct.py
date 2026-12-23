"""Контроль без БПФ, с явной суммой обеих ориентаций каждого перехода."""
import hashlib

import numpy as np
import pytest
from test_equilibrium_contour import _case, _fresh

from qcl_negf_results import equilibrium_bdd_direct as direct
from qcl_negf_results.equilibrium import _E, _HBAR, _read_modes
from qcl_negf_results.equilibrium_bdd_chain import field_chain


def _integral(z, cutoff):
    x, w = np.polynomial.legendre.leggauss(80)
    return (np.exp(-z[..., None]*(x+1)*(cutoff/2)) @ w)*(cutoff/(4*np.pi))


def test_two_banks_and_full_jump():
    rng = np.random.default_rng(954)
    shape = 15, 5, 5
    y = 2.8
    cutoff = 2.65
    x = rng.normal(size=shape)+1j*rng.normal(size=shape)
    d = rng.normal(size=shape)+1j*rng.normal(size=shape)
    d += d.conj().transpose(0, 2, 1)
    lower, upper, jump = direct._dispersion(x, d, y, cutoff)
    assert jump < 1e-13
    diff = np.subtract.outer(np.arange(shape[0]), np.arange(shape[0]))
    for level, actual in ((0., lower), (y, upper)):
        a = _integral(y-level+1j*diff, cutoff)
        b = _integral(y+level-1j*diff, cutoff)
        c = _integral(level-1j*diff, np.pi)
        expected = -(a @ x.reshape(15, -1)+b @ x.conj().transpose(0, 2, 1).reshape(15, -1)
                     +1j*c @ d.reshape(15, -1))
        np.testing.assert_allclose(actual, expected.reshape(shape), atol=1e-13, rtol=2e-13)
    d[0, 1, 0] += 1e-4j
    with pytest.raises(ValueError, match="Cauchy jump"):
        direct._dispersion(x, d, y, cutoff)


def _fixture():
    rng = np.random.default_rng(382)
    nk, nz, r, n, pad = 2, 7, 3, 10, 3
    frame = np.linalg.qr(rng.normal(size=(nz, r)))[0]
    wk = np.array([.01, .07])
    shifts = []
    for h in (0, 3, 0, 1, 2):
        interaction = rng.normal(size=(nk, nk, nz, nz))
        interaction = interaction @ interaction.swapaxes(-1, -2)
        interaction += interaction.swapaxes(0, 1)
        shifts.append((h, np.tanh(.53*h), interaction*wk[None, :, None, None]))
    probes = rng.normal(size=(2, r)), np.array([.2, .8]), np.array([[.2, 1.], [1., .3]])*wk
    alloy = frame, rng.random(size=nz), wk[None]
    shape = nk, n+2*pad, r, r

    def arbitrary():
        return rng.normal(size=shape)+1j*rng.normal(size=shape)

    def positive():
        z = arbitrary()
        return z @ z.conj().swapaxes(-1, -2)

    inputs = dict(r=(arbitrary(), arbitrary(), 0), h=(arbitrary(), arbitrary(), 0),
                  n=(positive(), None, 1), p=(positive(), None, -1))
    return frame, wk, pad, (shifts, probes, alloy), inputs


def _by_pairs(frame, vertices, pad, inputs):
    shifts, probes, alloy = vertices
    result, edge = {}, {}
    for name, (g, odd, rate) in inputs.items():
        nk, m, r, _ = g.shape
        inside = np.zeros((nk, m-2*pad, r, r), complex)
        outside = np.zeros_like(inside)
        for i, j in np.ndindex(inside.shape[:2]):
            e = j+pad
            for k in range(nk):
                for rows, strength, weights in (probes, alloy):
                    for v, s in zip(rows, strength, strict=True):
                        t = np.outer(v, v)
                        inside[i, j] += weights[i % len(weights), k]*s*(t @ g[k, e] @ t)
                for shift, t, kernel in shifts:
                    for side in (-1, 1):
                        l = e+side*shift
                        a = g[k, l]*.5
                        a += side*t*(rate*.5*g[k, l] if rate else odd[k, l])
                        use_edge = rate and not pad <= l < m-pad
                        value = kernel[i, k]*(frame @ a @ frame.T)
                        (outside if use_edge else inside)[i, j] += frame.T @ value @ frame
        if name == "r":
            inside = .5*(inside+inside.conj().swapaxes(-1, -2))
        result[name] = inside
        if rate:
            edge[name] = np.concatenate((outside[:, :pad], outside[:, -pad:]), axis=1)
    return result, edge


def test_five_channels_one_unpaired_partner_and_analytic_correction():
    frame, wk, pad, vertices, inputs = _fixture()
    expected, edge = _by_pairs(frame, vertices, pad, inputs)
    actual, removed, _ = direct._scatter(frame, vertices, pad, inputs)
    for key in expected:
        np.testing.assert_allclose(actual[key], expected[key], rtol=1e-13, atol=1e-13)
    for key in edge:
        np.testing.assert_allclose(removed[key], edge[key], rtol=1e-13, atol=1e-13)
    n = actual["n"].shape[1]
    rule = dict(length=n, pad=pad, step=.012, y=2.8)
    p = dict(E0_eV=.2, spin=2, L0_m=7e-9)
    l, u = inputs["n"][0], inputs["p"][0]
    b = direct._boundary(p, wk, rule, l, u, actual, removed)
    j = np.r_[0:pad, n-pad:n]
    for key in edge:
        full = expected[key].copy()
        full[:, j] += edge[key]
        assert b[key] == pytest.approx(np.linalg.norm(edge[key])/np.linalg.norm(full), rel=5e-14)
    w = wk*.012*.2*_E**2/(np.pi*_HBAR*1e4*(7e-9)**2)
    trace = sum(w[k]*np.trace(edge["n"][k, a] @ u[k, e+pad]-edge["p"][k, a] @ l[k, e+pad]).real
                for k, a in np.ndindex(len(w), len(j)) for e in [j[a]])
    assert b["removed_current"] == pytest.approx(trace, rel=5e-13)
    gamma = edge["n"]+edge["p"]
    for y, key in ((0., "r"), (2.8, "h")):
        lag = np.arange(-pad, n+pad)[:, None]-j
        c = -1j*_integral(y-1j*lag, np.pi)
        if y == 0:
            c = c.real
        delta = np.einsum("mn,knab->kmab", c, gamma)
        if y:
            assert b["dispersion"] == pytest.approx(np.max(abs(delta)), rel=2e-13)
        np.testing.assert_allclose(actual[key], expected[key]-delta[:, pad:-pad],
                                   atol=1e-13, rtol=2e-13)


def test_local_product_direct_kms_and_current_vertex():
    from qcl_negf_results.equilibrium_bdd_kms import _channels
    from qcl_negf_results.equilibrium_bdd_vertex_scattering import _transform

    frame, _, pad, (shifts, (_, _, weights), alloy), inputs = _fixture()
    d = np.zeros((2, len(frame)))
    d[0, 1:3], d[1, 2:4] = [.5, 1.], [1.5, .2]
    operators = [frame.T @ np.diag(row) @ frame for row in d]
    vertices = shifts, (frame, d.T @ d, weights), alloy
    silent = shifts, (frame, np.zeros(len(frame)), weights), alloy
    expected, edge = _by_pairs(frame, silent, pad, inputs)
    result, removed, traces = direct._scatter(frame, vertices, pad, inputs)
    rough = {}
    for key, (g, _, rate) in inputs.items():
        src = g[:, pad:-pad]
        lifted = sum(op @ src @ op for op in operators)
        a = rough[key] = np.einsum("ik,keab->ieab", weights, lifted)
        if key == "r":
            a = .5*(a+a.conj().swapaxes(-1, -2))
        np.testing.assert_allclose(result[key], expected[key]+a, rtol=1e-13, atol=1e-13)
        if rate:
            np.testing.assert_allclose(removed[key], edge[key], rtol=1e-13, atol=1e-13)
            part = _channels(frame, vertices, g, rate, None, 1, len(src[0])-1, pad)
            np.testing.assert_allclose(part["IFR"], a[:, 1:], rtol=1e-13, atol=1e-13)
    n, p = (inputs[k][0][:, pad:-pad] for k in ("n", "p"))
    value = np.trace(rough["n"] @ p-rough["p"] @ n, axis1=-2, axis2=-1).real
    np.testing.assert_allclose(traces["IFR"], value, atol=1e-13)
    # Токовая вершина действует и на неэрмитовы матрицы.
    h = inputs["h"][0][:, pad:-pad]
    v, v0 = (_transform(h, frame, group, pad, ("even",))[0] for group in (vertices, silent))
    np.testing.assert_allclose((v-v0)[:, pad:-pad], rough["h"], rtol=1e-13, atol=1e-13)


def test_channel_sums_at_both_voltage_signs():
    frame, wk, pad, vertices, inputs = _fixture()
    actual, _, traces = direct._scatter(frame, vertices, pad, inputs)
    shifts, probes, alloy = vertices
    l, u = inputs["n"][0], inputs["p"][0]
    n = actual["n"].shape[1]
    rule = dict(length=n, pad=pad, step=.012, phase=.5, first=-5)
    p = dict(E0_eV=.2, spin=2, L0_m=7e-9)
    weights = wk*.012*.2*_E**2/(np.pi*_HBAR*1e4*(7e-9)**2)
    channels = ("impurity", "LO", "acoustic", "acoustic", "acoustic")
    for channel, values in traces.items():
        enabled = [s for s, key in zip(shifts, channels, strict=True) if channel == key]
        selected = [(v, a*(channel == key), w) for key, (v, a, w) in
                    (("IFR", probes), ("alloy", alloy))]
        rates, _ = _by_pairs(frame, (enabled, *selected), pad, {k: inputs[k] for k in ("n", "p")})
        number = np.trace(rates["n"] @ u[:, pad:-pad]-rates["p"] @ l[:, pad:-pad],
                          axis1=2, axis2=3).real
        np.testing.assert_allclose(values, number, atol=1e-12)
        assert abs(weights @ values.sum(1)) < 1e-6
    for voltage in (-.036, .036):
        got = direct._channel_moments(p, wk, rule, voltage, l, u, actual, traces)
        energies = ((np.arange(n)-4.5)*.012-voltage/2)*.2
        assert all(abs(result["collision_A_cm2"]) < 1e-6 for result in got.values())
        assert all(abs(got[c]["power_W_cm2"]) < 1e-8 for c in ("IFR", "impurity", "alloy"))
        for key in ("LO", "acoustic"):
            expected = weights @ traces[key] @ energies
            assert abs(expected) > 1e-3
            assert got[key]["power_W_cm2"] == pytest.approx(expected, rel=1e-13)
    traces["IFR"][0, 0] += 1.
    traces["IFR"][0, 1] -= 1.
    with pytest.raises(ValueError, match="BDD channel sum"):
        direct._channel_moments(p, wk, rule, .036, l, u, actual, traces)


def test_positive_kinetic_tails_survive_bright_resonance():
    # БПФ, применённое ко всему энергетическому отрезку, давало
    # отрицательные блоки порядка 10⁻¹⁷ на месте хвоста порядка 10⁻⁸⁰.
    n, pad = 17, 3
    a = np.array([[1., .3j], [-.3j, .7]])
    weight = np.linspace(.4, 1., n+2*pad)*1e-80
    weight[pad+8] = 50.
    g = weight[None, :, None, None]*a
    zero = np.zeros_like(g)
    inputs = dict(r=(zero, zero, 0), h=(zero, zero, 0),
                  n=(g, None, 1), p=(g[:, ::-1], None, -1))
    k = np.ones((1, 1, 2, 2))
    shifts = [(0, 0., 0*k), (pad, .8, 0*k), (1, .4, k)]
    empty = np.eye(2), np.zeros(2), np.ones((1, 1))
    actual, _, _ = direct._scatter(np.eye(2), (shifts, empty, empty), pad, inputs)
    for key in ("n", "p"):
        source, _, rate = inputs[key]
        center = source[:, pad:-pad]
        expected = np.zeros_like(center)
        expected[:, :-1] += .5*(1+rate*.4)*center[:, 1:]
        expected[:, 1:] += .5*(1-rate*.4)*center[:, :-1]
        np.testing.assert_allclose(actual[key], expected, atol=0., rtol=2e-14)
        eigen = np.linalg.eigvalsh(actual[key])
        assert np.min(eigen[:, :, 0]/eigen[:, :, 1]) > .4


def test_reference_limit_and_corrupt_input(tmp_path):
    t, cfg, measure, files = _case(tmp_path)
    b = t["matsubara"]
    b["continuation"] = {"mu": 0., "voltage": 0.}
    rule = b["contour"]["rules"][0]
    n, pad, start = rule["length"], rule["pad"], rule["first"]
    x = (np.arange(start-pad, start+n+pad)+.5)*rule["step"]
    z = x+1j*rule["y"]*rule["step"]
    g = (1/x)[None, :, None, None].astype(complex)
    y = (1/z)[None, :, None, None]
    kwargs = dict(G=g, Y=y, G0=g, Y0=y, L=np.zeros_like(g), P=np.zeros_like(g))
    out = direct.field_fresh(t, cfg, measure, files, **kwargs)
    np.testing.assert_allclose(out["h"].ravel(), _fresh(z[pad:-pad]), rtol=1e-11, atol=1e-12)
    np.testing.assert_allclose(out["r"].ravel(), _fresh(x[pad:-pad]), rtol=1e-11, atol=1e-12)
    assert not np.any(out["n"]) and not np.any(out["p"])
    assert not any(out["boundary"].values()) and out["jump_error"] == 0.
    b["continuation"]["mu"] = .001
    with pytest.raises(ValueError, match="chemical potential"):
        direct.field_fresh(t, cfg, measure, files, **kwargs)
    b["continuation"]["mu"] = 0.
    kwargs["G"] = g[:, 1:]
    with pytest.raises(ValueError, match="array or shape"):
        direct.field_fresh(t, cfg, measure, files, **kwargs)


def test_binary_chain_and_fresh_on_refined_field(tmp_path):
    t, cfg, measure, files = _case(tmp_path)
    b = t["matsubara"]
    rule = b["contour"]["rules"][0]
    n, pad = rule["length"], rule["pad"]
    z = (np.arange(n)+rule["first"]+rule["phase"])*rule["step"]
    ratio = round(measure[2]/rule["step"])
    cfg["field_stride"] = -2
    shift = ratio*cfg["field_stride"]
    b["continuation"] = dict(mu=0., potential=[0.], rule=rule, shift=shift,
                             voltage=shift*rule["step"])

    def binary(name, value, real=False):
        a = np.asarray(value, dtype="<f8" if real else "<c16")
        data = a.tobytes(order="F")
        (tmp_path/(name+".bin")).write_bytes(data)
        t["mode_files"][name] = dict(element="Float64" if real else "ComplexF64",
                                      shape=list(a.shape), sha256=hashlib.sha256(data).hexdigest())
        return _read_modes(tmp_path, t, name, a.shape, real=real)

    # На одном уровне оба контакта разомкнуты. Γ задана независимо от f.
    a = .5-.38*np.tanh(20*z)
    gamma = .054
    used = {key: binary("bdd_used_"+key, value[None, None, :, None]) for key, value in
            dict(n=gamma*a, p=gamma*(1.-a), r=np.zeros(n), h=np.full(n, -.5j*gamma)).items()}
    used["U"] = binary("bdd_used_U", [.013], real=True)
    lower = binary("bdd_lower", np.zeros_like(used["h"]))
    inputs = dict(t=t, cfg=cfg, measure=measure, files=files, lower=lower, used=used)
    green, _ = field_chain(**inputs, fresh=used)
    x = 1/(z-.013+.5j*gamma)
    np.testing.assert_allclose(green["G"][0, pad:-pad, 0, 0], x, rtol=2e-14)
    out = direct.field_fresh(t, cfg, measure, files, **green)
    fresh = {key: binary("bdd_fresh_"+key, out[key].transpose(2, 3, 1, 0)) for key in "rnph"}
    _, check = field_chain(**inputs, fresh=fresh)
    assert min(check["check"]["minimum_psd"]) >= -1e-10
    assert check["flux_audit"]["correction_W_cm2"] == [0., 0.]
    assert check["flux_audit"]["complex_weight_error_W_cm2"] == 0.
    for key in ("n", "p"):
        prior = abs(x)**2*used[key].ravel()
        change = abs(x)**2*(fresh[key].ravel()-used[key].ravel())
        expected = np.linalg.norm(change)/np.linalg.norm(prior)
        assert check["check"]["r_K_"+key] == pytest.approx(expected, rel=3e-13)
    for name, field in (("collision_fresh", "collision_A_cm2"), ("fresh", "power_W_cm2")):
        total = sum(v[field] for v in out["channels"].values())
        assert check["currents"]["balance"][name] == pytest.approx(total, abs=1e-7, rel=1e-12)


def test_initial_thermal_width_has_a_low_energy_tail(tmp_path):
    t, cfg, measure, files = _case(tmp_path)
    b = t["matsubara"]
    rule = b["contour"]["rules"][0]
    b["continuation"] = dict(mu=0., potential=[0.], rule=rule, shift=0, voltage=0.)
    x = (rule["first"]+np.arange(rule["length"])+rule["phase"])*rule["step"]
    z = x+1j*rule["y"]*rule["step"]
    f = 1/(1+np.exp(x/b["kT"]))
    fb = 1/(1+np.exp(-x/b["kT"]))
    seed = .005
    lower = np.full((1, 1, len(x), 1), -1j*seed)
    used = dict(r=np.zeros_like(lower), n=2*seed*f[None, None, :, None],
                p=2*seed*fb[None, None, :, None], h=files["contour_1_used"], U=np.zeros(1))
    green, row = field_chain(t, cfg, measure, files, lower=lower, used=used, fresh=used)
    # В дисперсии B A₀ вычитается, в плотности начальная ширина оставляет B A.
    left = f/(1+np.exp((x-rule["cut"])/rule["tau"]))
    tail = rule["step"]/(2*np.pi)*np.sum(2*seed*left/(x**2+seed**2))
    assert tail > 1e-5
    assert row["charge"]["correction"] == pytest.approx(tail, abs=1e-13)
    assert row["charge"]["number"] == pytest.approx(.5+tail, abs=1e-11)
    out = direct.field_fresh(t, cfg, measure, files, **green)
    np.testing.assert_allclose(out["h"].ravel(), _fresh(z), atol=1e-12, rtol=1e-11)
