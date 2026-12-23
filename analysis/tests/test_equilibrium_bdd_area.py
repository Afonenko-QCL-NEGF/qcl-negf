"""Дисперсия, площадь и рестарт на полной положительной мере."""
import numpy as np
import pytest

from qcl_negf_results.equilibrium_bdd_area import (
    _derivatives, _kernel, _line, _width, area_nodes,
)
from qcl_negf_results.equilibrium_bdd_smooth import hermite_lines


def nodes(order, rule="gauss"):
    if rule == "midpoint":
        return [dict(phase=(2*i+1-2*order)/(4*order), weight=1/(2*order)) for i in range(2*order)]
    x, w = np.polynomial.legendre.leggauss(order)
    phase, weights = np.r_[-(x[::-1]+1), x+1]/4, np.r_[w[::-1], w]/4
    return [dict(phase=float(a), weight=float(b)) for a, b in zip(phase, weights, strict=True)]


def test_energy_area_header():
    for order in (2, 4, 6, 8):
        t = dict(causal=dict(area_order=order, interpolation="hermite5"), previous_sha256="0"*64,
                 nodes=nodes(order))
        rule = area_nodes(t)
        assert abs(sum(v["weight"] for v in rule)-1) < 1e-14
        assert abs(sum(v["weight"]*v["phase"]**2 for v in rule)-1/12) < 1e-14
        for key in ("phase", "weight"):
            t["nodes"][0][key] += 1e-12
            with pytest.raises(ValueError):
                area_nodes(t)
            t["nodes"] = nodes(order)
        t["causal"]["interpolation"] = "linear"
        with pytest.raises(ValueError):
            area_nodes(t)


def test_energy_area_centres():
    rng = np.random.default_rng(815)
    a = rng.standard_normal((15, 5, 6))+1j*rng.standard_normal((15, 5, 6))
    width = a@a.conj().transpose(0, 2, 1)
    target = np.array([0.])
    r, h, scales = hermite_lines(width, .68)
    parts, factors = _derivatives(width[:, None], target)
    np.testing.assert_array_equal(scales, factors.ravel())
    for y, ref in ((0., r), (.68, h)):
        actual = _line(parts, _kernel(15, target, target, y))[:, 0]
        np.testing.assert_allclose(actual, ref, rtol=0, atol=1e-11)


@pytest.mark.parametrize("old,rule,stencil", [(q, "gauss", 5) for q in (0, 2, 4, 6, 8)] +
                         [(2, "gauss", 7), (0, "midpoint", 5), (2, "midpoint", 5),
                          (2, "midpoint", 7), (12, "midpoint", 7), (16, "midpoint", 7)])
def test_energy_area_exact_density(old, rule, stencil):
    # Γ равна сумме сдвигов узлового носителя Эрмита. Проверка
    # обеих линий по прямому интегралу от кусочного полинома.
    n, y = 4, .55
    out = np.array([v["phase"] for v in nodes(old or 6, rule)])
    phase = out if old else np.array([0.])
    q = len(phase)
    width = (1.7+.3*np.sin(np.arange(n*q))).reshape(n, q, 1, 1).astype(complex)
    parts, _ = _derivatives(width, phase, stencil)
    knots = (np.arange(n)[:, None]+phase).ravel()
    z = np.r_[phase[-1]-1, knots, n+phase[0]]
    a, d, f = (np.r_[0., v.ravel(), 0.] for v in parts)
    targets = (np.arange(n)[:, None]+out).ravel()
    expected = _width(parts, out).ravel()
    l = np.diff(z)
    b = np.array([a[:-1], a[:-1]+l*d[:-1]/5, a[:-1]+2*l*d[:-1]/5+l*l*f[:-1]/20,
                  a[1:]-2*l*d[1:]/5+l*l*f[1:]/20, a[1:]-l*d[1:]/5, a[1:]]).T
    u, w = np.polynomial.legendre.leggauss(80)
    u = (u+1)/2
    pts, weights = z[:-1, None]+l[:, None]*u, l[:, None]*w/2
    import math
    area = b @ np.array([math.comb(5, j)*u**j*(1-u)**(5-j) for j in range(6)])
    for height in (0., y):
        line = _line(parts, _kernel(n, phase, out, height)).ravel()
        for i, t in enumerate(targets):
            if height == 0:
                value = ((area-expected[i])*weights/(t-pts)).sum()
                value += expected[i]*np.log((t-z[0])/(z[-1]-t))
            else:
                value = (area*weights/(t+1j*height-pts)).sum()
            assert abs(value/(2*np.pi)-line[i]) < 1e-11


def test_quadrature_blocks_plan():
    from qcl_negf_results.equilibrium_bdd_storage import _causal_storage
    layout = dict(dimensions=dict(rank=7, cells=7, rings=4), working_nodes=776, pad=8)
    source = dict(passport=dict(acoustic=dict(shifts=5)), causal=dict(area_order=2, interpolation="hermite5"))
    storage = _causal_storage(source, layout, 2, 2)
    assert storage["single_matrix"] == 4867072
    assert storage["smooth_buffers"] == 7999040
    assert storage["lattice_buffers"] == 91382544
    assert storage["retained_inputs"] == 9734144
    assert storage["root_buffers"] == 546304
    assert storage["memory"] == 232669456
    assert storage["disk"] == 116810736


@pytest.mark.parametrize("rule,stencil", [("gauss", 7), ("midpoint", 5), ("midpoint", 7)])
def test_area_variants(rule, stencil):
    for order in (2, 4, 6, 8, 12, 16, 24):
        op = dict(area_order=order, interpolation="hermite5", area_rule=rule, area_stencil=stencil)
        t = dict(causal=op, previous_sha256="0"*64, nodes=nodes(order, rule))
        if rule == "gauss" and order > 8:
            with pytest.raises(ValueError, match="order"):
                area_nodes(t)
            continue
        assert len(area_nodes(t)) == 2*order
        for key in ("area_rule", "area_stencil"):
            value = op.pop(key)
            with pytest.raises(ValueError, match="options"):
                area_nodes(t)
            op[key] = value
        for key, value in (("area_stencil", False), ("area_stencil", 7.0), ("area_rule", "other")):
            with pytest.raises(ValueError, match="options"):
                area_nodes(dict(t, causal=dict(op, **{key: value})))
        with pytest.raises(ValueError, match="quadrature"):
            area_nodes(dict(t, nodes=nodes(order, "midpoint" if rule == "gauss" else "gauss")))
        for key in ("area_rule", "area_stencil"):
            with pytest.raises(ValueError, match="unexpected"):
                area_nodes(dict(causal={key: op[key]}))


def test_seven_samples_on_regular_lattice():
    # До ограничителя центральные разности точны на полиноме степени шесть.
    x = np.arange(-8., 9.)
    a = (2.+1e-6*x**6).reshape(-1, 1, 1, 1)
    (_, d, f), factors = _derivatives(a, np.array([0.]), 7)
    assert np.all(factors[3:-3] == 1.)
    np.testing.assert_allclose(d[3:-3, 0, 0, 0], 6.e-6*x[3:-3]**5, atol=1e-13)
    np.testing.assert_allclose(f[3:-3, 0, 0, 0], 30.e-6*x[3:-3]**4, atol=1e-13)
    for count in (3, 6, 7., False):
        with pytest.raises(ValueError, match="stencil"):
            _derivatives(a, np.array([0.]), count)


def test_area_mix_controls():
    op = dict(area_order=2, interpolation="hermite5", mode="neutral", width_mix=.5)
    t = dict(causal=op, previous_sha256="0"*64, nodes=nodes(2))
    assert len(area_nodes(t)) == 4
    for value in (0., -.2, 1., 1.5, True, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="mixing"):
            area_nodes(dict(t, causal=dict(op, width_mix=value)))
    with pytest.raises(ValueError, match="mixing"):
        area_nodes(dict(t, causal=dict(op, mode="free")))
    del op["area_order"]
    with pytest.raises(ValueError, match="mixing"):
        area_nodes(t)


def test_area_mix_reads_input_and_output():
    from qcl_negf_results.equilibrium_bdd_area import area_lines

    t = dict(causal=dict(area_order=2, interpolation="hermite5", mode="neutral", width_mix=.25,
                         area_rule="midpoint", area_stencil=5),
             rule=dict(length=6, y=.57), previous_sha256="0"*64, nodes=nodes(2, "midpoint"))
    shape = (1, 1, 6, 1, 4)
    incoming = dict(n=np.full(shape, .1+0j), p=np.full(shape, .3+0j))
    fresh = dict(n=np.full(shape, .2+0j), p=np.full(shape, .6+0j), previous=incoming)
    r, h, _ = hermite_lines(np.full((24, 1, 1), .5+0j), 4*.57)
    used = dict(n=np.full(shape, .25+0j), p=np.full(shape, .25+0j),
                r=r.reshape(shape), h=h.reshape(shape))
    report = area_lines(t, fresh, used)
    assert max(report["causal_lines"][0].values()) < 1e-11
    incoming["p"][0, 0, 3, 0, 2] += .001
    with pytest.raises(ValueError, match="Cauchy"):
        area_lines(t, fresh, used)


def test_energy_area_doubled_midpoints():
    from qcl_negf_results.equilibrium_bdd_area import area_lines

    op = dict(area_order=4, interpolation="hermite5", mode="neutral", area_refine=True,
              area_rule="midpoint", area_stencil=7)
    t = dict(causal=op, previous_sha256="0"*64, nodes=nodes(4, "midpoint"), rule=dict(length=7, y=.57))
    for k, v in (("area_refine", 1), ("mode", "free"), ("width_mix", .5), ("area_rule", "gauss"),
                 ("area_order", 6)):
        with pytest.raises(ValueError, match="refinement"):
            area_nodes(dict(t, causal=dict(op, **{k: v})))
    # Независимая запись по четырём исходным позициям, без перехода
    # к единицам узла внутри ячейки. Каждую половину проверьте отдельно.
    source = np.array([a["phase"] for a in nodes(2, "midpoint")])
    target = np.array([a["phase"] for a in area_nodes(t)])
    w = (1+.1*np.sin(np.arange(28))).reshape(7, 4, 1, 1).astype(complex)
    parts, _ = _derivatives(w, source, 7)
    earlier = dict(n=.2*w.reshape(1, 1, 7, 1, 4), p=.8*w.reshape(1, 1, 7, 1, 4))
    shape = (1, 1, 7, 1, 8)
    fine = _width([a.reshape(28, 1, 1, 1)/4**i for i, a in enumerate(parts)], np.array([-.25, .25]))
    used = dict(n=.3*fine.reshape(shape), p=.7*fine.reshape(shape))
    for name, height in (("r", 0.), ("h", .57)):
        used[name] = _line(parts, _kernel(7, source, target, height)).reshape(shape)
    result = area_lines(t, earlier, used)
    assert max(result["causal_lines"][0].values()) < 1e-11
    used["n"][0, 0, 3, 0, 4] += .001
    with pytest.raises(ValueError, match="Cauchy"):
        area_lines(t, earlier, used)


def test_uniform_cauchy_blocks_match_full_rule():
    n, q = 6, 4
    x = (np.arange(q)+.5)/q-.5
    width = np.linspace(.2, 1., n*q).reshape(n, q, 1, 1)
    original, _ = _derivatives(width, x, 7, "continuous")
    single, _ = _derivatives(width.reshape(-1, 1, 1, 1), np.array([0.]), 7, "continuous")
    for height in (0., 1.25):
        direct = _line(original, _kernel(n, x, x, height))
        actual = _line(single, _kernel(n*q, np.array([0.]), np.array([0.]), q*height))
        np.testing.assert_allclose(actual.reshape(direct.shape), direct, rtol=1e-10, atol=1e-12)
