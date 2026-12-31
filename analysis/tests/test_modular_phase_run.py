"""Direct small controls for phase-resolved inputs and output rings."""
import numpy as np
import pytest

from qcl_negf_results.modular_kernels import Kernel
from qcl_negf_results.modular_phase_mass import _arc, _blocks, _density
from qcl_negf_results.modular_phase_run import _kms, _line_errors, _preparation, _scatter, _sigma


def test_flux_preparation_has_a_separate_budget():
    m = dict(after=1., flux_up=.5, flux_down=.7, flux_peak=.3, flux_offset=.01, flux_skipped=0)
    prep = [dict(step=1, mode="transfer", mu=0., metrics=m, mixing=dict(coeff=[1.], clipped=0)),
            dict(step=2, mode="transfer", mu=0., metrics=dict(after=1.))]
    t = dict(shift=1, mu=0., flux_steps=1, request=dict(steps=2, history=3), preparation=prep,
             iteration=dict(prepare="transfer"), history_policy="retry_peak",
             preparation_scatter="sum_common_la")
    _preparation(t)
    for bad in (dict(shift=0), dict(mu=.1), dict(flux_steps=2), dict(flux_steps=False),
                dict(preparation=[prep[0], dict(prep[1], metrics=m)])):
        with pytest.raises(ValueError):
            _preparation(dict(t, **bad))


@pytest.mark.parametrize("ne", [3, 5, 9])
def test_phase_dispersion(ne):
    x = np.array([-.34, .19])
    b = np.array([-.5, -.1, .5])
    n, p = np.random.default_rng(42).uniform(size=(2, 3, ne, 2, 2))
    actual = _sigma(n, p, x, b)
    direct = -.5j*(n+p)
    for i, t in enumerate(x):
        for j in range(len(x)):
            for e in range(ne):
                for f in range(ne):
                    c = e-f+t
                    direct[:, e, :, i] += (n+p)[:, f, :, j]*np.log(abs((c-b[j])/(c-b[j+1])))/(2*np.pi)
    np.testing.assert_allclose(actual, direct, atol=1e-14, rtol=1e-14)


def test_scatter_direction_groups_and_residual():
    wk = np.array([.25, .75])
    kernel = Kernel([1, 2], [0, 1], [.5, 3.], [.5, 2.], np.ones((1, 1, 2, 3)), None)
    kernel.covariance[..., 1] = 4
    left, right = np.zeros((2, 1, 3, 2, 2))
    left[0, 1, 0, 0] = 1.
    right[0, 1, 1, 1] = 1.
    n, p = _scatter(kernel, left, right, wk)
    np.testing.assert_array_equal(n[0, :, 1, 0], [3, 1, 2])
    np.testing.assert_array_equal(p[0, :, 0, 1], [6, 3, 9])
    assert not n[..., 1].any() and not p[..., 0].any()
    assert _line_errors(n[..., 0], p[..., 0], n[..., 0], p[..., 0], wk) == [0, 0, 0]
    assert _line_errors(*[v[..., 0] for v in (n, p, p, n)], wk) == [1, 1, 0]


def test_thermal_lines_are_evaluated_at_the_nodes():
    energies = np.array([[-.25, .25], [.75, 1.25]])
    f = 1/(1+np.exp(energies))
    n = f[None, :, None, :]
    assert _kms(n, 1-n, energies, 0., 1.) < 1e-15
    assert _kms(n[..., ::-1], 1-n[..., ::-1], energies, 0., 1.) > .1


@pytest.mark.parametrize("shift", [2, -2, 0])
def test_refinement_common_band_and_seam(shift):
    from qcl_negf_results.modular_phase_refinement import _common_rates, _net, _panels

    rng = np.random.default_rng(550)
    m = [0, 1, 3, 5]
    wk = np.array([.15, .55, .30])
    n, p = rng.random((2, 2, 7, 3, 4))
    k = Kernel([1]*3, m, [.5, 1., 2., 4.], [.5, .15, .02, .002],
               rng.random((2, 1, len(m), 1)), None)
    np.testing.assert_allclose(_common_rates(k, n, p, wk), _scatter(k, n, p, wk), atol=1e-14)
    v = .7
    en = np.arange(7)[:, None]+np.array([.2, .5])
    seam = np.zeros((2, 7, 2))
    seam[0, 3], seam[1, 3-shift] = 1., 1.
    faces = seam.sum(axis=1)
    t = dict(axes=dict(energy_scale_eV=v), shift=shift, voltage=shift)
    rows = _net(t, en*v, seam, np.array([seam[1]-seam[0]]*2), faces)
    for key in ("seam_L1", "continuity_L1", "seam_power", "field_plus_used", "energy_continuity"):
        np.testing.assert_allclose(rows[key], 0., atol=1e-14)
    for count in (1, 2, -2, -4):
        x, w = _panels(count)
        assert np.all(abs(x) < .5) and np.all(w > 0) and abs(w.sum()-1.) < 1e-14


def test_fixed_chain_ends_and_spectral_contour():
    z, w = _arc(-4., 4., 32, panels=2)
    links, ends = np.array([.5]), (.25, .1, -.2)
    bare = np.broadcast_to(z[:, None, None], (len(z), 3, 2)).copy()
    _, g = next(_blocks(bare, links, ends, 0, 3))
    h = np.diag([.1, 0., 0., 0., 0., -.2])
    h += np.diag([.5, .25, .5, .25, .5], 1)
    h += np.triu(h, 1).T
    exact = np.linalg.inv(z[:, None, None]*np.eye(6)-h)
    for j in range(3):
        at = slice(2*j, 2*j+2)
        np.testing.assert_allclose(g[:, j], exact[:, at, at], atol=1e-14)
        mass = _density(np.einsum("t,tij->ij", w/(2*np.pi), g[:, j]))
        np.testing.assert_allclose(mass, np.eye(2), atol=1e-13)



@pytest.mark.parametrize("degree", [1, 3, 7, 11])
def test_positive_continuation(degree):
    from qcl_negf_results.modular_phase_continuous import Cauchy, coefficients, degree_of

    n = 21
    y = np.linspace(.1, .2, n)
    f = Cauchy(y[:, None], degree, pad=2)
    for t in (0., -.17, .245, .13+.12j):
        z = np.arange(-2, n+2)+t

        def log(v):
            return np.log(v) if np.iscomplexobj(v) else np.log(np.where(v != 0, np.abs(v), 1.))

        w = z-(n-1)
        slope = (y[-1]-y[0])/(n-1)
        rho = (y[0]*(log(z+.5)-log(z))+(y[0]+slope*z)*(log(z)-log(w))
               -slope*(n-1)+y[-1]*(log(w)-log(w-.5)))/(2*np.pi)
        if not np.iscomplexobj(z):
            rho = rho-.5j*np.interp(z, np.arange(n), y)*((z > -.5) & (w < .5))
        np.testing.assert_allclose(f.evaluate(t)[:, 0], rho, atol=1e-13, rtol=1e-11)
    y = np.zeros((n, 2))
    y[8, 0], y[15, 1] = 1., 2.
    c = coefficients(y, degree)
    assert c.min() == 0.
    np.testing.assert_array_equal(c[:, 0], y[:-1])
    np.testing.assert_array_equal(c[:, -1], y[1:])
    xy = np.array([-.25, .25])
    config = dict(gamma_interpolation="positive_bernstein_v1", gamma_degree=degree)
    assert degree_of(config, xy, np.full(2, .5), 7) == degree
    with pytest.raises(ValueError):
        degree_of(config, xy+.001, np.full(2, .5), 7)
    with pytest.raises(ValueError):
        degree_of(dict(config, gamma_degree=0), xy, np.full(2, .5), 7)


def test_tail_comparison_matrix():
    from qcl_negf_results.modular_phase_tail import _bound

    # Пять периодов с тремя независимыми полюсами при каждой координате.
    # Проверяем наружную норму непосредственно по собственным векторам.
    edges = np.linspace(-3., 3., 61)
    mass = np.zeros((60, 2))
    mass[[0, 29, 59]] = [[.014, .01], [.08, .02], [.03, .04]]
    diag, links = np.array([-.28, .14]), np.array([-.31])
    hop, walls = -.12, [.08, .06]
    for bias in (0., .09):
        h = 2 if not bias else 1
        sites = np.repeat(np.arange(-2, 3), 2)
        d = np.tile(diag, 5)-sites*bias
        d[[0, -1]] += walls
        b = np.tile([links[0], hop], 5)[:-1]
        a = np.diag(d)+np.diag(b, 1)+np.diag(b, -1)
        v = np.hstack([np.diag(np.tile(np.sqrt(x), 5)) for x in mass[[0, 29, 59]]])
        bath = np.diag(np.concatenate([c-sites*bias for c in (-2.999, -.02, 2.999)]))
        en, states = np.linalg.eigh(np.block([[a, v], [v.T, bath]]))
        for sign in (-1, 1):
            bound = _bound(edges, mass, diag, links, (hop, *walls), h, bias, sign)
            assert bound["available"]
            trace = np.linalg.norm(states[4:6, sign*en >= 3.])**2
            assert 0 < trace < bound["trace"]
    assert not _bound(edges, mass, diag+4., links, (hop, *walls), 1, .09, 1)["available"]


def test_fermi_frozen_bath():
    from qcl_negf_results.modular_phase_fermi import (
        _dispersion, _panels, _poles, _project, _truncation,
    )

    rng = np.random.default_rng(42)
    kt, mu = .12, -.07
    order = 64
    p, w = _poles(order)
    z = mu+1j*p*kt
    x = np.linspace(-110., 110., 331)
    f = .5-(x[:, None]/(x[:, None]**2+p**2))@w
    np.testing.assert_allclose(f, 1/(1+np.exp(x)), atol=1e-14)
    assert 0. < _truncation(order, 55.) < 1e-25
    # Сравнение с полным диагональным представлением системы и среды.
    m = np.diag(rng.normal(size=9))
    b = np.diag(rng.normal(size=8)*.16, 1)
    m += b+b.T
    rate = np.array([.1, .2, .07])
    env = np.diag([.01, -.32, .15]*3)
    v = np.diag(np.tile(np.sqrt(rate), 3))
    e, q = np.linalg.eigh(np.block([[m, v], [v, env]]))
    ref = q[3:6]**2@(1/(1+np.exp((e-mu)/kt)))
    s = rate/(z[:, None]-env.diagonal()[:3])
    direct, raw = _project(m, 3, mu, kt, z, kt*w, s)
    np.testing.assert_allclose(direct, ref, rtol=0., atol=1e-14)
    np.testing.assert_allclose(raw, ref, rtol=0., atol=1e-14)
    # Для постоянной ширины проверяем обе меры точным логарифмом.
    edges = np.array([-.5, 0., .5])
    rule = (np.array([-.25, .25]), np.diff(edges), edges)
    for degree in (0, 7):
        panels = _panels(np.broadcast_to(rate, (17, 2, 3)), -.04, .002, rule, degree)
        sigma, err = _dispersion(z, panels)
        exact = rate*np.log1p(.034/(z[:, None]+.006))/(2*np.pi)
        np.testing.assert_allclose(sigma, exact, rtol=1e-11, atol=1e-16)
        assert err.max() < 1e-23


@pytest.mark.parametrize("shift", [0, 3, -3])
def test_phase_response_all_lanes(shift):
    from qcl_negf_results.modular_phase_response import _lanes

    rng = np.random.default_rng(864)
    size, nk, nz, h = 13, 2, 3, 2
    pad = h*abs(shift)
    energy = np.arange(-pad, size+pad)*.02
    diag = rng.normal(size=(nz, nk))
    links, ends = np.array([-.31, -.12]), (-.27, .02, -.04)
    n = .03+rng.random((size, nk, nz))*.01
    p = .05+rng.random((size, nk, nz))*.02
    sigma = .01*rng.normal(size=(len(energy), nk, nz))-.5j*np.pad(
        n+p, ((pad, pad), (0, 0), (0, 0)))
    actual = np.zeros((nz, nz, nk))
    expected = np.zeros_like(actual)
    g, l, r, current = _lanes(energy, sigma, n, p, shift, h, (diag, links, ends), spectral_sum=actual)
    lean = _lanes(energy, sigma, n, p, shift, h, (diag, links, ends), green_only=True)
    np.testing.assert_allclose(lean, g, atol=1e-12)
    for k in range(nk):
        for i in range(size):
            start = i if not shift else i % abs(shift)
            lane = np.arange(start, size, abs(shift) or size)
            if shift < 0:
                lane = lane[::-1]
            ids = lane[0]+shift*np.arange(-h, len(lane)+h)
            a = (int(np.flatnonzero(lane == i)[0])+h)*nz
            block = slice(a, a+nz)
            bonds = np.tile(np.r_[links, ends[0]], len(ids))[:-1]
            d = (energy[ids+pad, None]-diag[:, k]-sigma[ids+pad, k]).ravel()
            d[[0, -1]] -= ends[1:]
            inv = np.linalg.inv(np.diag(d)-np.diag(bonds, 1)-np.diag(bonds, -1))
            expected[:, :, k] -= 2*inv[block, block].imag
            np.testing.assert_allclose(g[i, k], inv.diagonal()[block], atol=1e-12)
            for x, val in ((n, l), (p, r)):
                y = np.zeros(len(ids)*nz)
                active = (0 <= ids) & (ids < size)
                y.reshape(-1, nz)[active] = x[ids[active], k]
                matrix = (inv*y)@inv.conj().T
                np.testing.assert_allclose(val[i, k], matrix.diagonal()[block].real, atol=1e-12)
                if x is n:
                    j = 2*bonds*matrix.diagonal(1).imag
                    np.testing.assert_allclose(current[i, k], j[a-1:a+nz], atol=1e-12)
            np.testing.assert_allclose(l[i, k]+r[i, k], -2*g[i, k].imag, atol=1e-12)
    np.testing.assert_allclose(actual, expected, atol=1e-12, rtol=1e-12)


def test_phase_subinterval_pair():
    from qcl_negf_results.modular_phase_continuous import Cauchy
    from qcl_negf_results.modular_phase_response import _constant_sigma, _pair_at

    rates = np.ones((21, 2))*.041
    for degree in (1, 7):
        c = Cauchy(rates, degree, pad=3)
        for offset in (-.35, 0., .18):
            np.testing.assert_allclose(_constant_sigma(rates, 3, offset),
                                       c.evaluate(offset), atol=1e-14)
            small = np.full_like(rates, 1.e-30)
            n, p, _ = _pair_at(rates, small, c, offset)
            np.testing.assert_allclose(p, small, atol=1.e-44, rtol=2.e-14)
            np.testing.assert_allclose(n+p, rates, atol=1.e-14)
            l = np.arange(21)[:, None] % 2*rates
            n, p, _ = _pair_at(l, rates-l, c, offset)
            assert min(n.min(), p.min()) >= 0
            np.testing.assert_allclose(n+p, rates, atol=1.e-14)


def test_overlap_adjacent_nodes_thermal_weights_and_power():
    from qcl_negf_results.modular_phase_run import OverlapKernel, _overlap_count
    from qcl_negf_results.modular_phase_refinement import _common_rates, _measurements

    ek = .23
    t = dict(axes=dict(step=2*ek, ne=5, energy_scale_eV=1., spin=2., wk=[.3, .7],
                       current_scale=1., target_dimless=1.),
             model=dict(id="S3"), passport=dict(acoustic=dict(cutoff=1.9*ek)), shift=0,
             voltage=0., request=dict(la_sampling="resolved"))
    rule = dict(phase_la="overlap_v1", transfer="resolved", nodes=[-.25, .25],
                weights=[.5, .5], variant_id="S3+LA-overlap-v1",
                phase_la_plan=dict(count=2, step=ek, shifts=2))
    t["operator"] = dict(rule=rule)
    assert _overlap_count(t) == 2
    for bad in (dict(nodes=[-.2, .25]), dict(weights=[.4, .6]), dict(variant_id="S3"),
                dict(phase_la="aligned"), dict(phase_la_plan=dict(count=2, step=ek, shifts=1))):
        with pytest.raises(ValueError):
            _overlap_count(dict(t, operator=dict(rule=dict(rule, **bad))))
    wk = np.array(t["axes"]["wk"])
    em = np.array([.5, 1., 1.4])
    ab = em*np.exp(-ek*np.arange(3))
    k = OverlapKernel([1, 1], [0, 1, 2], em, ab, np.ones((1, 1, 3, 1)), None, 2)
    l, h = np.zeros((2, 1, 5, 2, 2))
    l[0, 0, 0, 1] = h[0, 0, 0, 1] = 1.
    n, p = _scatter(k, l, h, wk)
    assert n[0, 1, 0, 0] == wk[0]*ab[1]
    assert p[0, 1, 0, 0] == wk[0]*em[1]
    assert n[0, 0, 0, 1] == wk[0]
    assert not n[0, -1].any()
    with pytest.raises(ValueError):
        _common_rates(k, l[..., :1], h[..., :1], wk)
    energies = ek*np.arange(10).reshape(5, 2)
    spectrum = np.random.default_rng(216).uniform(size=l.shape)
    l = spectrum/(1+np.exp(energies[None, :, None, :]))
    h = spectrum-l
    n, p = _scatter(k, l, h, wk)
    np.testing.assert_allclose(_common_rates(k, l, h, wk), (n, p), atol=1e-14)
    assert _kms(n, p, energies, 0., 1.) < 1e-14
    y = dict(L=l, P=h, used_n=n, used_p=p, face_current=np.zeros((2, 5, 2, 2)))
    rates = {}
    s = _measurements(t, {"acoustic": k}, y, energies, accumulate=(rates, np.array([.5, .5])))
    assert abs(s["fresh"].mean()) < 1e-15
    avg = {key: val.mean(axis=-1, keepdims=True) for key, val in y.items()}
    center = _measurements(t, {"acoustic": k}, avg, energies.mean(axis=1, keepdims=True), averaged=rates)
    np.testing.assert_allclose(center["used"], center["fresh"], atol=1e-14)

def test_limited_pair_interval_envelope():
    from qcl_negf_results.modular_phase_continuous import Cauchy
    from qcl_negf_results.modular_phase_response import _pair_at

    n = np.linspace(.001, .007, 25)[:, None]
    n[9:12] = .15
    p = .2-n
    c = Cauchy(n+p, 7)
    for offset in (-.43, -.01, 0., .05, .34):
        left, pair, right = [
            _pair_at(n, p, c, offset, limited_filling=f) for f in (0., None, 1.)]
        assert left[2] == pair[2] == right[2] > 0
        assert np.all(left[0] <= pair[0]) and np.all(pair[0] <= right[0])
        assert np.all(left[1] >= pair[1]) and np.all(pair[1] >= right[1])
        for a, b, _ in (left, pair, right):
            np.testing.assert_allclose(a+b, n+p, rtol=2.e-15)
        assert np.count_nonzero(left[0] != right[0]) == (pair[2] if offset else 0)
        if not offset:
            np.testing.assert_allclose(left[0], n, rtol=2.e-15)
    with pytest.raises(ValueError):
        _pair_at(n, p, c, .3, limited_filling=2.)

def test_limited_charge_on_same_real_axis(monkeypatch):
    from qcl_negf_results import modular_phase_response as response
    from qcl_negf_results.modular_phase_refinement import phase_occupation_range

    monkeypatch.setattr(response, "_geometry", lambda t, v: (
        np.zeros((2, 1)), np.array([-.31]), (-.27, .02, -.04)))
    axes = dict(step=.1, en=np.arange(12)*.1-.55, ne=12, nz=2, nk=1,
                wk=[1.], spin=2., target_dimless=1.)
    op = dict(dispersion="causal", tails=0, backend="band", periods=3,
              rule=dict(gamma_degree=7, gamma_interpolation="positive_bernstein_v1"))
    t = dict(axes=axes, operator=op, model=dict(covariance="D"), shift=1, configuration=dict(eta_meV=0.))
    rule = np.array([-.25, .25]), np.array([.5, .5]), None
    n = np.full((2, 12, 1, 2), .001)
    n[:, 4:6] = .15
    values = dict(used_n=n, used_p=.2-n)
    view = phase_occupation_range(t, values, rule)
    assert view["limited"] > 0
    assert 0 < view["lower"] < view["upper"]
    assert view["width"] == pytest.approx(view["upper"]-view["lower"])
    values = dict(used_n=np.ones_like(n)*.05, used_p=np.ones_like(n)*.15)
    flat = phase_occupation_range(t, values, rule)
    assert flat["limited"] == 0 and flat["width"] == 0.
    with pytest.raises(ValueError):
        phase_occupation_range(dict(t, shift=0), values, rule)


def test_phase_card_binds_settings_and_rejects_lookalikes():
    from qcl_negf_results.modular_phase_run import _phase_card

    fixed = dict(nodes=[-.25, .25], weights=[.5, .5], gamma_degree=7, transfer="resolved")
    v = dict(fixed, phase_la="aligned", grouped_free_la=True, flux_steps=0, reduce_la=True,
             regularize=True, real_history=True)
    req = dict(schema="qcl-modular-phase-input/v1", phase_rule=v, check_pairs=True, save_free=True, history=3,
               shift=-1, prepare="transfer", steps=15)
    t = dict(request=req, operator=dict(rule=fixed, grouped_free_la=True), passport=dict(lo_steps=8),
             iteration=dict(prepare="transfer", steps=15, check_pairs=True, blend=.5),
             phase_budget=dict(history=3), history_policy="retry_peak",
             history_storage="real_diagonal", preparation_scatter="sum_common_la")
    _phase_card(t)
    _phase_card(dict(t, request=dict(req, phase_rule=dict(v, charge_method="legacy"))))
    for key, value in (("blend", .75), ("check_pairs", False)):
        with pytest.raises(ValueError, match=key):
            _phase_card(dict(t, iteration=dict(t["iteration"], **{key: value})))
    with pytest.raises(ValueError, match="history"):
        _phase_card(dict(t, phase_budget=dict(history=2)))
    blocked = dict(t, request=dict(req, phase_rule=dict(v, blocked_la=True)),
                   preparation_scatter="blocked_common_la_128")
    _phase_card(blocked)
    reused = dict(t, request=dict(req, phase_rule=dict(v, reuse_pairs=True)),
                  preparation_sigma="identical_pairs")
    _phase_card(reused)
    spaced = dict(t, request=dict(req, phase_rule=dict(v, spaced_history=True)), history_spacing="alternate_old")
    _phase_card(spaced)
    with pytest.raises(ValueError):
        _phase_card(dict(spaced, request=req))
    with pytest.raises(ValueError):
        _phase_card(dict(reused, request=req))
    with pytest.raises(ValueError):
        _phase_card(dict(blocked, request=req))
    for k, x in (("transfer", "mean"), ("grouped_free_la", 1), ("gamma_degree", 3), ("flux_steps", True),
                 ("phase_la", "overlap"), ("regularize", False), ("nodes", [-.24, .24]),
                 ("unknown", False), ("exchange", .01), ("blocked_la", True), ("blocked_la", 0),
                 ("reuse_pairs", True), ("reuse_pairs", 0), ("spaced_history", True), ("spaced_history", 0)):
        with pytest.raises(ValueError):
            _phase_card(dict(t, request=dict(req, phase_rule=dict(v, **{k: x}))))
    for shift in (-1, 0, 9):
        with pytest.raises(ValueError):
            _phase_card(dict(t, request=dict(req, shift=shift, phase_rule=dict(v, flux_steps=2)), flux_steps=2))
    _phase_card(dict(t, request=dict(req, shift=8, phase_rule=dict(v, flux_steps=2)), flux_steps=2))
    with pytest.raises(ValueError):
        _phase_card(dict(t, request=dict(req, schema="qcl-modular-input/v1")))
    with pytest.raises(ValueError):
        _phase_card(dict(t, iteration=dict(prepare="none", steps=0)))
    _phase_card(dict(t, request=dict(schema="qcl-modular-input/v1", steps=15, history=3)))


@pytest.mark.parametrize("steps,history", [(0, 0), (15, 2)])
@pytest.mark.parametrize("blend", [None, .75, 1])
def test_phase_execution_matches_card(steps, history, blend):
    from qcl_negf_results.modular_phase_run import _phase_card

    req = dict(schema="qcl-modular-input/v1", steps=steps, history=2)
    if blend is not None:
        req["blend"] = blend
    it = dict(check_pairs=True, blend=.5 if blend is None else float(blend))
    t = dict(request=req, operator={}, phase_budget=dict(history=history), iteration=it)
    _phase_card(t)
    for key, value in (("blend", .25), ("blend", True), ("check_pairs", False), ("check_pairs", 1)):
        with pytest.raises(ValueError, match=key):
            _phase_card(dict(t, iteration=dict(it, **{key: value})))
    for value in (False, history+1, float(history)):
        with pytest.raises(ValueError, match="history"):
            _phase_card(dict(t, phase_budget=dict(history=value)))


def test_phase_decision_checks_report_and_keeps_threshold_disagreements():
    from qcl_negf_results.modular_phase_run import _phase_decision

    m = dict.fromkeys(("rP", "mean", "dU", "wn", "wp", "width", "dyson", "psd_relative", "jump",
                       "spread", "seam_L1", "continuity_L1", "collision_used", "collision_fresh",
                       "continuity_max", "field_plus_used", "field_plus_fresh", "energy_continuity",
                       "seam_power", "window"), 0.)
    m.update(I=1.+2.e-10, rP=1.e-9)
    energy = dict(channel_gap=0., pair_error=0., balance=m)
    row = dict(i=1, metrics=m, rows=[m], energy=energy, window=dict(by_ring=[0.]), failures=["direct_number"])
    measured = dict(direct_number=1.e-10, poisson=np.nextafter(1.e-9, np.inf))
    result = _phase_decision(row, 1, measured)
    assert result["failed"] == ["poisson"]
    assert set(result["disagreements"]) == {"direct_number", "poisson"}
    assert result["disagreements"]["direct_number"]["reported"] == m["I"]-1
    assert result["disagreements"]["poisson"]["limit"] == 1.e-9
    assert result["disagreements"]["poisson"]["difference"] == np.spacing(1.e-9)
    assert "dyson" in result["unchecked"] and "poisson" not in result["unchecked"]
    for wrong in ([], ["poisson"], ["direct_number", "poisson"]):
        with pytest.raises(ValueError, match="phase failures"):
            _phase_decision(dict(row, failures=wrong), 1, measured)


@pytest.mark.parametrize("degree", [1, 3, 7, 11])
def test_segment_blocks_preserve_endpoints_and_limited_pairs(degree):
    from qcl_negf_results.modular_phase_continuous import Cauchy
    from qcl_negf_results.modular_phase_response import _pair_at, _pair_at_blocked

    n, p = np.random.default_rng(375).random((2, 29, 3))
    n[1] = p[1] = 0.
    c = Cauchy(n+p, degree)
    for offset in (-.49, .25):
        for filling in (None, 1., 0.):
            expected = _pair_at(n, p, c, offset, limited_filling=filling)
            for block in (1, 3, 11, 27, 2048):
                out = _pair_at_blocked(n, p, c, offset, limited_filling=filling, block=block)
                assert out[2] == expected[2]
                np.testing.assert_array_equal(out[:2], expected[:2])
    for block in (0, -1, True):
        with pytest.raises(ValueError):
            _pair_at_blocked(n, p, c, .1, block=block)


def test_common_odds_charge_is_only_for_transfer_preparation():
    m = dict(before=.9, I=.9, after=1., odds_offset=.2, odds_iterations=4)
    row = dict(step=1, mode="transfer", mu=0., metrics=m)
    t = dict(shift=-1, mu=0., request=dict(steps=1), preparation=[row],
             iteration=dict(prepare="transfer"), number_transfer="odds")
    _preparation(t)
    for bad in (dict(odds_offset=-.2), dict(odds_offset=400.), dict(I=.8), dict(amount=0.),
                dict(odds_iterations=0), dict(odds_iterations=True)):
        with pytest.raises(ValueError):
            _preparation(dict(t, preparation=[dict(row, metrics=dict(m, **bad))]))
    for bad in (dict(shift=0), dict(number_transfer="linear"), dict(iteration=dict(prepare="thermal"))):
        with pytest.raises(ValueError):
            _preparation(dict(t, **bad))
    del t["number_transfer"]
    with pytest.raises(ValueError):
        _preparation(t)



@pytest.mark.parametrize("mode", ["used", "fresh"])
def test_restart_checks_the_selected_seed_on_disk(tmp_path, mode):
    import hashlib
    from qcl_negf_results.modular_phase_run import _restart_files

    shape = (2, 4, 1, 2)
    root = tmp_path/"step_2"
    root.mkdir()
    files = {}
    for item in ("n", "p", "U"):
        key = mode+"_"+item
        a = np.ones(shape[:1] if item == "U" else shape, dtype="<f8")
        data = a.tobytes(order="F")
        (root/(key+".bin")).write_bytes(data)
        files[key] = dict(element="Float64", shape=list(a.shape), sha256=hashlib.sha256(data).hexdigest())
    parent = dict(checks=[dict(i=1), dict(i=2, files=files)], mu=.2, process="completed", mode_endian="little",
                  physical_validation="pending", diagnostic_only=True, iteration=dict(free=2))
    assert _restart_files(tmp_path, parent, mode, shape) == files
    for bad in (dict(mu=np.nan), dict(iteration=dict(free=1)), dict(process="stopped"), dict(mode_endian="big")):
        with pytest.raises(ValueError):
            _restart_files(tmp_path, dict(parent, **bad), mode, shape)
    with pytest.raises(ValueError):
        _restart_files(tmp_path, parent, "used" if mode == "fresh" else "fresh", shape)
    with pytest.raises(ValueError):
        _restart_files(tmp_path, parent, mode, (2, 4, 2, 1))
    for key in files:
        p = root/(key+".bin")
        saved = p.read_bytes()
        p.write_bytes(saved[:-1]+bytes([saved[-1] ^ 1]))
        with pytest.raises(ValueError, match="SHA-256 "+key):
            _restart_files(tmp_path, parent, mode, shape)
        p.write_bytes(saved)



def test_phase_exchange_uses_both_populations_and_rejects_invented_coefficients():
    from qcl_negf_results.modular_phase_run import _exchange_witness

    n = np.asarray([.25, .75]).reshape(1, 1, 1, 2)
    p = 1.-n
    base = dict(L=n, P=p, used_n=n, used_p=p)
    axes = dict(spin=2., step=np.pi, wk=[1.], target_dimless=1.)
    weights = np.array([.25, .75])
    fraction = .01
    number, holes = .625, .375
    a, b = fraction*holes, fraction*number
    x = n*(1-a)+b*p
    changed = dict(used_n=x, used_p=1-x, L=x, P=1-x)

    def delta(u, v):
        return np.linalg.norm(u-v)/max(np.linalg.norm(u), np.linalg.norm(v))

    data = dict(fraction=fraction, number=number, holes=holes, a=a, b=b,
                delta_n=delta(n, x), delta_p=delta(p, 1-x))
    _exchange_witness(data, base, axes, weights, changed)
    for k in data:
        with pytest.raises(ValueError):
            _exchange_witness(dict(data, **{k: data[k]+.001}), base, axes, weights, changed)
    for bad in (dict(used_n=n, used_p=p), dict(used_p=p), dict(L=x+.001)):
        with pytest.raises(ValueError):
            _exchange_witness(data, base, axes, weights, dict(changed, **bad))



def test_phase_prediction_tracks_selected_steps():
    rows = []
    data = [1., -.5, .125, -.25, .0625, -.0625]
    for j, ids in enumerate(([1], [1, 2], [1, 2, 3], [1, 3, 4], [3, 4, 5], [3, 5, 6]), 1):
        a = 1.+data[j-1]
        weights = [1./len(ids)]*len(ids)
        prediction = sum(data[i-1] for i in ids)/len(ids)
        rows.append(dict(step=j, mode="transfer", mu=0., metrics=dict(before=a, I=a, after=1.),
                         mixing=dict(coeff=weights, number_prediction=prediction, history_steps=ids)))
    t = dict(shift=-1, mu=0., request=dict(steps=6, history=3), preparation=rows, number_metric="before",
             history_storage="real_diagonal", history_spacing="alternate_old", iteration=dict(prepare="transfer"))
    _preparation(t)
    for change in (dict(history_steps=[4, 5, 6]), dict(history_steps=[3, 5, 6.]), dict(coeff=[.25, .75]),
                   dict(number_prediction=sum(data[-3:])/3)):
        last = dict(rows[-1], mixing=dict(rows[-1]["mixing"], **change))
        with pytest.raises(ValueError):
            _preparation(dict(t, preparation=rows[:-1]+[last]))
    del t["history_spacing"]
    with pytest.raises(ValueError):
        _preparation(t)


def test_phase_charge_history_uses_before_not_corrected_number():
    first = dict(step=1, mode="transfer", mu=0., metrics=dict(before=1.5, I=1.5, after=1.),
                 mixing=dict(coeff=[1.], number_prediction=.5))
    second = dict(step=2, mode="transfer", mu=0., metrics=dict(before=.75, I=.75, after=1.),
                  mixing=dict(coeff=[.25, .75], number_prediction=-.0625))
    t = dict(shift=1, mu=0., request=dict(steps=2, history=2), preparation=[first, second],
             number_metric="before", history_storage="real_diagonal", iteration=dict(prepare="transfer"))
    _preparation(t)
    for change in (dict(number_prediction=0.), dict(coeff=[.75, .25]), dict(coeff=[1.])):
        bad = dict(second, mixing=dict(second["mixing"], **change))
        with pytest.raises(ValueError):
            _preparation(dict(t, preparation=[first, bad]))
    for change in (dict(number_metric="after"), dict(shift=0), dict(history_storage="full")):
        with pytest.raises(ValueError):
            _preparation(dict(t, **change))
    del t["number_metric"]
    with pytest.raises(ValueError):
        _preparation(t)



@pytest.mark.parametrize("shift", [0, -1, 1])
def test_phase_reuse_demands_both_sources_and_preserves_every_ring(monkeypatch, shift):
    from qcl_negf_results import modular_phase_response as response
    from qcl_negf_results.modular_phase_continuous import _pair_origins, continuous_sigma

    monkeypatch.setattr(response, "_geometry", lambda t, v: (
        np.tile(np.arange(4)*.03, (2, 1)), np.array([-.31]), (-.27, .02, -.04)))
    axes = dict(step=.1, en=np.arange(12)*.1-.55, ne=12, nz=2, nk=4, kT=.12,
                wk=[1., 8., 16., 11.], spin=2., target_dimless=1.)
    op = dict(dispersion="causal", tails=0, backend="band", periods=3,
              rule=dict(gamma_degree=7, gamma_interpolation="positive_bernstein_v1"))
    t = dict(axes=axes, operator=op, model=dict(covariance="D"), shift=shift,
             configuration=dict(eta_meV=0.), mu=-.023)
    rule = np.array([-.25, .25]), np.array([.5, .5]), None
    n = np.full((2, 12, 4, 2), .001, order="F")
    n[:, 4:6] = .15
    p = .2-n
    assert _pair_origins(n, p) == (0, 0, 0, 0)
    p[0, 6, 2, 1] = np.nextafter(p[0, 6, 2, 1], 0.)
    assert _pair_origins(n, p) == (0, 0, 2, 0)
    n[0, 0, 1, 1] *= 2.
    assert _pair_origins(n, p) == (0, 1, 2, 0)
    v = dict(used_n=n, used_p=p)
    ref = continuous_sigma(n, p, 7)
    np.testing.assert_array_equal(continuous_sigma(n, p, 7, reuse_pairs=True), ref)
    for offset in (0., -.2, .125):
        kwargs = dict(offset=offset, mass=True, blocked_pair=offset < 0)
        expected = response.phase_response(t, v, rule, **kwargs)
        actual = response.phase_response(t, v, rule, **kwargs, reuse_pairs=True)
        for key in expected:
            np.testing.assert_array_equal(actual[key], expected[key], err_msg=key)
        if shift and offset:
            assert actual["limited"] > 0
        assert np.any(actual["L"][:, :, 0] != actual["L"][:, :, 3])
    with pytest.raises(ValueError):
        response.phase_response(t, v, rule, reuse_pairs=1)
    with pytest.raises(ValueError):
        _pair_origins(n, p[:, :, :-1])
