"""Проверки положительной меры нулевого шага и состава заявки."""
import numpy as np
import pytest

from qcl_negf_results.equilibrium_bdd_causal import _causal_usage, _rule
from qcl_negf_results.equilibrium_bdd_causal_direct import _change, _hat, _line_errors, _root_search
from qcl_negf_results.equilibrium_bdd_storage import _causal_storage


@pytest.mark.parametrize("origin", ["seed", "centres", "area"])
def test_effective_causal_transfer(origin):
    op = dict(interpolation="hermite5", limiter="continuous")
    applied = dict(input=origin, charge="direct", radial_order=0, interpolation="linear", limiter="unused")
    t = dict(causal=op, method_usage=dict(causal=applied))
    if origin != "seed":
        op.update(area_order=12, area_stencil=7)
        t["radial"] = dict(order=2)
        applied.update(radial_order=2, interpolation="hermite5", limiter="continuous",
                       area_stencil=5 if origin == "centres" else 7)
    _causal_usage(t, origin)
    for key in applied:
        with pytest.raises(ValueError, match="method usage"):
            _causal_usage(t | dict(method_usage=dict(causal=applied | {key: "wrong"})), origin)


@pytest.mark.parametrize("mode", ["free", "driven"])
def test_fixed_mu_search(mode):
    t = dict(causal=dict(mode=mode), used_mu=0., fresh_mu=0., metrics=dict(roots=0))
    parent = dict(mu=0.)
    assert _root_search(t, parent) == dict(status="fixed_mu", iterations=0)
    for previous in (None, dict(mu=-0.), dict(mu=1.)):
        with pytest.raises(ValueError, match="free mu"):
            _root_search(t, previous)
    with pytest.raises(ValueError, match="free mu"):
        _root_search(dict(t, fresh_mu=1.), parent)
    for count in (False, 0., 1):
        with pytest.raises(ValueError, match="root count"):
            _root_search(dict(t, metrics=dict(roots=count)), parent)


def test_neutral_search_is_only_reported():
    t = dict(causal=dict(mode="neutral"), metrics=dict(roots=3))
    assert _root_search(t, None) == dict(status="reported", iterations=3)
    for count in (True, 0, 21):
        with pytest.raises(ValueError, match="root count"):
            _root_search(dict(t, metrics=dict(roots=count)), None)


def test_causal_rule_and_storage():
    base = dict(first=-408, length=776, pad=8, phase=.5, step=.04375, y=5.75, cut=-11.55, tau=.175)
    layout = dict(dimensions=dict(rank=7, cells=7, rings=4), working_nodes=776, pad=8)
    source = dict(passport=dict(acoustic=dict(shifts=5)))
    for m, memory, disk in ((1, 85554944, 14602224), (2, 208631296, 29203440), (4, 570401792, 58405872)):
        rule = _rule(base, m)
        for k in ("first", "length", "pad", "y"):
            assert rule[k]*rule["step"] == base[k]*base["step"]
        for k in ("phase", "tau", "cut"):
            assert rule[k] == base[k]
        storage = _causal_storage(source, layout, m, 2)
        assert storage["memory"] == memory and storage["disk"] == disk
        assert storage["tile_rows"] == 256+2*rule["pad"]
        assert storage["single_matrix"] == 16*7**2*4*rule["length"]
    for m in (False, True, 2., 0, 3, 5):
        with pytest.raises(ValueError, match="subdivisions"):
            _rule(base, m)


def test_hat_from_both_sides():
    x = np.arange(-3, 4)
    for y in (0., 1., 5.75):
        c = _hat(x, y)
        assert np.all(c.imag <= 0.) and np.allclose(c, -c[::-1].conj(), atol=1e-14)
    c = _hat(x, 0)
    assert c[3] == -.5j
    assert c[4] == pytest.approx(np.log(2)/np.pi)
    # Независимый интеграл верхней линии по обеим половинам шапки.
    nodes, w = np.polynomial.legendre.leggauss(24)
    t = (1+nodes)/2
    z = x[:, None]+5.75j
    direct = ((1/(z-t)+1/(z+t)) @ (w*(1-t)))/(4*np.pi)
    np.testing.assert_allclose(_hat(x, 5.75), direct, rtol=2e-13, atol=1e-15)


def test_missing_width_at_edge_and_changed_pair():
    width = np.array([1., 3.])[:, None, None].astype(complex)
    d = (np.arange(4)[:, None]+.5)/2-(np.arange(2)+.5)
    gamma = np.array([.75, 1.5, 2.5, 2.25])[:, None, None]
    state = dict(n=.25*gamma, p=.75*gamma, r=(_hat(d, 0).real @ width[:, 0])[:, :, None],
                 h=(_hat(d, 5.75) @ width[:, 0])[:, :, None])
    assert max(_line_errors(width, state, 2, 5.75).values()) == 0.
    state["p"][-1] = 0.
    with pytest.raises(ValueError, match="width"):
        _line_errors(width, state, 2, 5.75)
    a = dict(n=np.array([[[[1., 0.]]]]), p=np.array([[[[0., 1.]]]]))
    b = dict(n=a["p"], p=a["n"])
    changes = _change(a, b, np.array([.2, .8]))
    assert changes["width"] == 0. and changes["wn"] == changes["wp"] == pytest.approx(np.sqrt(1.25))


def test_smooth_storage_in_both_regimes():
    for cells, rank, rings, workers in ((7, 7, 4, 2), (72, 23, 23, 8)):
        layout = dict(dimensions=dict(rank=rank, cells=cells, rings=rings), working_nodes=776, pad=8)
        source = dict(passport=dict(acoustic=dict(shifts=5)))
        for m in (1, 2, 4):
            q = _causal_storage(source, layout, m, workers)
            smooth = dict(source, causal=dict(interpolation="hermite5"))
            h = _causal_storage(smooth, layout, m, workers)
            assert h["seed_kernels"] == 32*m*776**2
            assert (h["smooth_buffers"] > h["seed_kernels"]) == (rank == 23)
            assert h["memory"] == q["memory"]-q["kernels"]+max(h["seed_kernels"], h["smooth_buffers"])
            assert h["disk"] == q["disk"]
            op = dict(smooth["causal"], thermal_scattering="real")
            real = _causal_storage(dict(source, causal=op), layout, m, workers)
            assert real["disk"] == h["disk"]
            rows = h["tile_rows"]*cells*(cells+1)//2
            buffers = 8*rings*(rows+2*rank**2*784*m)+48*776*m*7+512*workers*(rings+1)
            assert real["real_buffers"] == buffers
            assert real["memory"] == h["memory"]-32*rings*rows+buffers


def test_smooth_pv_and_positive_control_points():
    from qcl_negf_results.equilibrium_bdd_smooth import _positive_slopes, hermite_lines, smooth_line_errors

    a = np.array([1., 1., 0., 4., .1, 2., 1.])[:, None, None]*np.array([[2., 1j], [-1j, 1.]])
    for y in (0., -1., np.nan, np.inf, True):
        with pytest.raises(ValueError, match="axes"):
            hermite_lines(a, y)
    r, h, factors = hermite_lines(a, 5.75)
    d, f, values = _positive_slopes(a)
    np.testing.assert_array_equal(values, factors)
    assert factors[2] == 0. and factors.max() == 1. and np.any((factors > 0) & (factors < 1))

    # Прямой интеграл шести контрольных матриц Безье по каждому отрезку.
    u, weights = np.polynomial.legendre.leggauss(24)
    u = (1+u)/2
    bezier = np.array([c*u**j*(1-u)**(5-j) for j, c in enumerate((1, 5, 10, 10, 5, 1))]).T
    v, b, q = (np.pad(x, ((1, 1), (0, 0), (0, 0))) for x in (a, d, f))
    control = np.array([v[:-1], (v+b/5)[:-1], (v+2*b/5+q/20)[:-1],
                        (v-2*b/5+q/20)[1:], (v-b/5)[1:], v[1:]])
    assert np.linalg.eigvalsh(control).min() >= 0.
    width = np.einsum("ui,ijrs->jurs", bezier, control)
    dx = np.arange(len(a))[:, None, None]-np.arange(-1, len(a))[:, None]-u
    for target, y in ((r, 0.), (h, 5.75)):
        direct = np.einsum("iju,jurs->irs", weights/(dx+1j*y), width)/(4*np.pi)
        np.testing.assert_allclose(target, direct, atol=1e-13)
    state = dict(n=.25*a, p=.75*a, r=r, h=h)
    errors, counts = smooth_line_errors(a, state, 5.75)
    assert max(errors.values()) == 0. and sum(counts.values()) == len(a)
    h[2, 0, 1] += .001
    with pytest.raises(ValueError, match="Hermite"):
        smooth_line_errors(a, state, 5.75)
