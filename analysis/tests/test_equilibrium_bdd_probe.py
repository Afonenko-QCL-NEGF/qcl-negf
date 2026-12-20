"""Малый пример двух кинетик. Все исходные массивы на месте, без запуска Solver."""
from fractions import Fraction
import hashlib
import json
import math

import numpy as np
import pytest

from qcl_negf_results.equilibrium_bdd_probe import compare, norm, sources, terms, trial, trial_inputs


def _digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _file_values(root, name, x):
    data = x.astype("<c16", copy=False).tobytes(order="F")
    (root/(name+".bin")).write_bytes(data)
    return dict(shape=list(x.shape), element="ComplexF64", sha256=_digest(data))


def _write(root, d):
    lines = []
    for key in sorted(set(d) - {"site", "inputs", "files"}):
        lines.append(key+" = "+json.dumps(d[key]))
    names = {k: d[k] for k in ("site", "inputs")}
    names.update({"files."+k: v for k, v in d["files"].items()})
    for key, values in names.items():
        lines.append("["+key+"]")
        lines.extend(k+" = "+json.dumps(v) for k, v in values.items())
    data = ("\n".join(lines)+"\n").encode()
    assert len(data) < 2048
    (root/"index.toml").write_bytes(data)
    return _digest(data)


def _closed():
    # Диагональный гамильтониан. Межуровневые вклады в инжекциях компенсируются
    # в сумме, поэтому входной и пробный расчёты используют одну Γ и один G.
    shape = 2, 2, 3, 2
    g, l, p, n, h, x, y = [np.zeros(shape, dtype=complex) for _ in range(7)]
    for j in range(3):
        for k in range(2):
            ix = np.s_[:, :, j, k]
            gr = 1/(.25*(j-1)-np.array([.1+.2*k, -.1])+.25j)
            g[ix] = np.diag(gr)
            n[ix] = np.array([[.15, .02], [.02, .25]])
            h[ix] = .5*np.eye(2)-n[ix]
            for a, rate in ((l, .1*np.eye(2)), (p, .4*np.eye(2)), (x, n[ix]), (y, h[ix])):
                a[ix] = gr[:, None]*rate*gr.conj()[None, :]
    assert np.allclose(l+p, 1j*(g-g.conj().swapaxes(0, 1)))
    assert np.allclose(x+y, l+p)
    return (g, l, p, n, h), (x, y)


def _reference(old, new):
    # Отдельная сумма по индексам с точным сложением двоичных вкладов.
    def squared(a):
        return float(sum(Fraction(float(abs(a[i])**2))*Fraction([.2, .3][i[-1]])
                         for i in np.ndindex(a.shape)))*.25*.125/(2*math.pi)
    return dict(old=squared(old), new=squared(new), delta=squared(old-new))


@pytest.fixture
def sample(tmp_path):
    active, (x, y) = _closed()
    _, l, p, _, _ = active
    wk = [.2, .3]
    site = dict(phase=.5, weight=.125, role="fine", method="sampled", step=0, round=1,
                summary_sha256="1"*64, observation_sha256="2"*64, operator_sha256="3"*64,
                matrices_sha256="4"*64)
    expected = dict(K_n=_reference(l, x), K_p=_reference(p, y))
    d = dict(schema="qcl-bdd-probe/v1", axes="rank,rank,energy,ring", order="Julia", endian="little",
             trial_units="E0^-1", step_units="E0", radial_measure="k_dk_over_2pi",
             site=site.copy(), step_E=.25, wk=wk, inputs=trial_inputs(*active, wk),
             files={k: _file_values(tmp_path, k, v) for k, v in (("trial_L", x), ("trial_P", y))})
    seal = _write(tmp_path, d)
    return (site, active, wk, .25, expected), (tmp_path, seal), d


def test_recorded_kinetics_and_missing_trial(sample):
    args, witness, _ = sample
    actual = trial(*args, evidence=witness)
    assert actual["status"] == "recorded_terms_match" and actual["agreement"] < 1.e-14
    assert all(norm([a], kinetic=True) > 0 for a in actual["terms"].values())
    missing = trial(*args)
    assert missing["status"] == "missing_trial"
    assert all(set(v) == {"old"} for v in missing["terms"].values())


@pytest.mark.parametrize("kind", ["opposite", "truncated", "substituted", "same_norm", "alias"])
def test_changed_trial(sample, kind):
    args, witness, d = sample
    root, _ = witness
    file = root/"trial_L.bin"
    active, (x, y) = _closed()
    if kind == "opposite":
        _file_values(root, "trial_L", y)
    elif kind == "truncated":
        file.write_bytes(file.read_bytes()[:-1])
    elif kind == "substituted":
        _file_values(root, "trial_L", active[1])
    elif kind == "same_norm":
        rotated = x.copy()
        rotated[0, 1] *= -1
        rotated[1, 0] *= -1
        assert _reference(active[1], rotated) == _reference(active[1], x)
        assert _file_values(root, "trial_L", rotated)["sha256"] != d["files"]["trial_L"]["sha256"]
    elif kind == "alias":
        file.unlink()
        file.symlink_to("trial_P.bin")
    with pytest.raises(ValueError):
        trial(*args, evidence=witness)


@pytest.mark.parametrize("name,value", [("phase", .625), ("round", 2), ("step", 1), ("role", "check"),
                                         ("method", "direct"), ("summary_sha256", "9"*64),
                                         ("operator_sha256", "a"*64), ("matrices_sha256", "f"*64)])
def test_wrong_site_even_with_new_digest(sample, name, value):
    args, (root, old), d = sample
    d["site"][name] = value
    updated = _write(root, d)
    for seal in (old, updated):
        with pytest.raises(ValueError):
            trial(*args, evidence=(root, seal))


def test_changed_source_and_unverified_result(sample):
    args, witness, d = sample
    s, active, wk, step, expected = args
    for i in range(len(active)):
        changed = list(active)
        changed[i] = -active[i]
        with pytest.raises(ValueError):
            trial(s, changed, wk, step, expected, evidence=witness)
    altered = dict(expected, K_p=dict(expected["K_p"], delta=0.))
    with pytest.raises(ValueError):
        trial(s, active, wk, step, altered, evidence=witness)


@pytest.mark.parametrize("key,value", [("passed", True), ("order", "C"), ("trial_units", "E0"),
                                        ("wk", [.3, .2]), ("step_E", .125)])
def test_wrong_measure_layout_or_flag(sample, key, value):
    args, (root, _), d = sample
    d[key] = value
    seal = _write(root, d)
    with pytest.raises(ValueError):
        trial(*args, evidence=(root, seal))


def test_width_requires_cross_term_and_small_delta_is_checked():
    a = np.ones((1, 1, 2, 1), dtype=complex)
    b = a*(1+2**-50)
    args = [1.], 1., 1.
    measured = sources(dict(n=a, p=b), dict(n=b, p=a), *args)
    assert measured["n"]["delta"] > 0 and measured["width"]["delta"] == 0
    fake = dict(measured, n=dict(measured["n"], delta=0.))
    with pytest.raises(ValueError):
        compare(measured, fake)
    with pytest.raises(ValueError):
        terms(a, b[:, :, :1], *args)
