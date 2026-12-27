"""Независимые контроли движения потенциала в двухслойной периодической задаче."""
from copy import deepcopy
import math

import numpy as np
import pytest

import test_equilibrium_bdd_export as sample
from qcl_negf_results.equilibrium_bdd_causal import _arrays, _SEAL
from qcl_negf_results.equilibrium_bdd_potential import _transition, _vector, trace_header, verify_trace
from qcl_negf_results.equilibrium_bdd_root import potential_factors, root_log
from qcl_negf_results.equilibrium_matsubara import _poisson


def example(limited=False):
    # Две одинаковые ячейки. В подпространстве (u, -u) две грани дают 4εu.
    layer = dict(thickness="2e-9 m", relative_permittivity=12.)
    p = dict(resolved_physics=dict(physical=dict(layers=[layer])), cells=[2],
             E0_eV=.2, L0_m=1e-9, donor_cells_cm2=[2e10, 1e10], sheet_cm2=3e10)
    scale = 4*12*8.8541878128e-12*.2/(1.602176634e-19*3e10*1e4*1e-9)
    target = 1.e-5
    rate = .9 if limited else .5
    first = 2.e-5
    second = target + rate*(first-target)
    third = second+4*(rate-1)*(second-target) if limited else target
    trace = []
    for j, (u, move) in enumerate(zip((first, second, third), ("initial", "direct", "vector"), strict=True), 1):
        next_u = target+rate*(u-target) if j < 3 else third
        profile = [2/3+scale*next_u, 1/3-scale*next_u]
        _, g = _poisson(p, np.array([u, -u]), profile)
        trace.append(dict(j=j, U=[u, -u], D=[next_u-u, u-next_u], profile=profile, mu=.1+.001*j,
                          rP=g["r_P"], mean=g["mean"], delta_U=abs(next_u-u), move=move,
                          rank=int(j == 3), factor=.4 if j == 3 and limited else 1.))
    return dict(p=p, trace=trace, roots=3, mu=trace[-1]["mu"], used=[third, -third],
                fresh=[third, -third], profile=trace[-1]["profile"].copy())


@pytest.mark.parametrize("limited", [False, True])
def test_analytic_potential(limited):
    verify_trace(**example(limited))


@pytest.mark.parametrize("j,key,value", [
    (0, "j", True), (0, "j", 2), (0, "U", [0.]), (1, "D", [0., 0.]),
    (0, "factor", 1), (0, "rank", False), (1, "move", "scalar"), (2, "move", "direct"),
    (1, "rank", 1), (2, "rank", 0), (2, "rank", 2), (2, "factor", .9),
    (0, "mean", 1e-4), (0, "rP", 1e-4), (1, "mu", float("nan")), (2, "mu", 0.),
    (0, "extra", 1.), (1, "profile", [.4, .4]), (0, "profile", [.75, .25]),
    (2, "delta_U", -1.), (1, "mean", float("inf")), (0, "U", [True, False]),
])
def test_inconsistent_trace(j, key, value):
    inputs = example()
    inputs["trace"][j][key] = value
    with pytest.raises(ValueError, match="BDD potential"):
        verify_trace(**inputs)


@pytest.mark.parametrize("key,value", [
    ("roots", 3.), ("roots", 2), ("roots", 4), ("roots", 21), ("trace", None),
    ("profile", [.4, .6]), ("mu", .02), ("used", [0., 0.]), ("fresh", [.003, -.003]),
])
def test_wrong_endpoint_or_count(key, value):
    with pytest.raises(ValueError, match="BDD potential"):
        verify_trace(**dict(example(), **{key: value}))


def test_stopping_and_transfer():
    inputs = example()
    a, _, c = inputs["trace"]
    inputs["trace"][0] = dict(c, j=1, rank=0, move="initial")
    with pytest.raises(ValueError, match="stopping"):
        verify_trace(**inputs)
    inputs = example()
    inputs["trace"][2] = dict(a, j=3, rank=1, move="vector")
    with pytest.raises(ValueError, match="trace step"):
        verify_trace(**inputs)


def test_directions_and_window():
    v = np.array([.01, -.01])
    zero = np.zeros(2)
    args = ([zero, v], [v, -v], [1., 1.], "direct", False, False, 0)
    step, scalar, vector, start = _transition(*args)
    assert scalar and not vector and step[:3] == ("scalar", 0, .5)
    np.testing.assert_array_equal(step[3], -v/2)
    step, _, vector, start = _transition([zero, v, v/2], [v, -v, v], [1., 1., 1.], "scalar", True, False, 0)
    assert vector and step[0] == "vector"
    step, _, vector, start = _transition([zero, v, v/2], [v, -v, v], [1., 1., 2.], "vector", True, True, 0)
    assert vector and start == 2 and step[0] == "direct"
    assert _vector([zero, v], [v, v], 0)[0] == "direct"
    assert _vector([zero, v], [v, zero], 0)[0] == "direct"
    assert _vector([np.ones(2)]*2, [v, -v], 0)[0] == "direct"
    assert _vector([zero, v, zero], [v, -v, -v], 1)[0] == "direct"
    # После пяти последних разностей самая ранняя не участвует.
    assert _vector([zero]*7, [zero]+[v]*6, 0)[0] == "direct"


def test_multidimensional_rank():
    ds = [np.array([.01, .01, .02]), np.array([.02, .01, .02]), np.array([.02, .02, .02])]
    us = [np.zeros(3), np.array([.01, .01, .02]), np.array([.03, .02, .04])]
    move, rank, factor, delta = _vector(us, ds, 0)
    assert move == "vector" and rank == 2 and factor == 1.
    np.testing.assert_allclose(delta, ds[-1]-2*(us[2]-us[0]+ds[2]-ds[0]), atol=1e-14)
    ds[-1][1] = math.nextafter(.01, 1.)
    assert _vector(us, ds, 0)[1] == 1


def test_trace_header():
    t = dict(causal=dict(mode="neutral", area_order=2), nodes=[1], potential_trace=example()["trace"])
    trace_header(t, plan=False)
    for wrong in (dict(t, potential_factors=[1., .5]), dict(t, causal=dict(mode="free", area_order=2)),
                  dict(t, causal=dict(mode="neutral")), dict(t, causal=dict(t["causal"], contour_charge=True))):
        with pytest.raises(ValueError, match="trace outside"):
            trace_header(wrong, plan=False)
    with pytest.raises(ValueError, match="trace outside"):
        trace_header(t, plan=True)


def root():
    d = example()
    last = d["trace"][-1]
    met = dict(wn=1.e-12, wp=1.e-12, width=1.e-12, rP=last["rP"], psd=.1,
               I=1., L1=0., kms=0., jump=0., roots=3)
    row = dict(met, mu_in=.1, mu=d["mu"], direction="initial", j=1, c=[1.], status="sources",
               profile=d["profile"], U=d["used"], raw_U=d["fresh"], reset=False, halvings=0, area=0.,
               potential_trace=deepcopy(d["trace"]))
    return dict(metrics=met, dimensions=dict(cells=2), passport=d["p"], used_mu=d["mu"],
                preparation=dict(initial_mu=.1, initial_U=[0., 0.], log=[row]), potential_trace=d["trace"])


def test_root_and_stalled():
    t = root()
    root_log(t, 3)
    first = t["preparation"]["log"][0]
    t["metrics"]["width"] = first["width"] = .01
    first["status"] = "continue"
    stalled = dict(deepcopy(first), j=2, mu_in=first["mu"], status="stalled", direction="stalled", halvings=4)
    t["preparation"]["log"].append(stalled)
    root_log(t, 3)
    stalled["potential_trace"][0]["mu"] = .2
    with pytest.raises(ValueError, match="restored root"):
        root_log(t, 3)
    t = root()
    t["potential_trace"][0]["mu"] = .2
    with pytest.raises(ValueError, match="root result"):
        root_log(t, 3)
    del t["potential_trace"]
    with pytest.raises(ValueError, match="root result"):
        root_log(t, 3)
    with pytest.raises(ValueError, match="conflicting"):
        potential_factors(dict(first, potential_factors=[1., .5]))


def test_sealed_trace_with_real_files(tmp_path):
    d = example()
    metrics = dict(root()["metrics"], mean=0., dU=0., H=1., window=.1)
    t = dict(causal=dict(mode="neutral", area_order=2, area_rule="midpoint", area_stencil=7,
                         interpolation="hermite5"), previous_sha256="b"*64, passport=d["p"],
             dimensions=dict(cells=2, rank=1, rings=1), rule=dict(length=1),
             mode_endian="little", mode_files={}, metrics=metrics, used_mu=d["mu"], fresh_mu=d["mu"],
             nodes=[dict(phase=(i+.5)/4-.5, weight=.25) for i in range(4)], potential_trace=d["trace"])

    def store(name, array):
        key = "bdd_"+name
        x = np.asarray(array)
        raw = x.tobytes(order="F")
        (tmp_path/(key+".bin")).write_bytes(raw)
        t["mode_files"][key] = dict(shape=list(x.shape), sha256=sample._sha(raw),
                                    element="ComplexF64" if np.iscomplexobj(x) else "Float64")

    for label, fields in (("used", "rnph"), ("fresh", "np")):
        for field in fields:
            store(label+"_"+field, np.zeros((1, 1, 1, 1, 4), dtype="<c16"))
        store(label+"_U", np.array(d[label], dtype="<f8"))
    for name in ("I", "FA", "T", "D"):
        store(name, np.asarray(d["profile"], dtype="<f8")[:, None])
    seal = sample._toml({k: t[k] for k in _SEAL if k in t})
    (tmp_path/"causal.toml").write_bytes(seal)
    t["causal_sha256"] = sample._sha(seal)
    _arrays(tmp_path, t)
    del t["potential_trace"]
    with pytest.raises(ValueError, match="causal seal"):
        _arrays(tmp_path, t)
