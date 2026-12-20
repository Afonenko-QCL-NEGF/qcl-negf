"""Приёмка источников. Минимальные файлы проверяют математику конечной меры."""
from fractions import Fraction as Q
import hashlib
import math

import numpy as np
import pytest

from qcl_negf_results.equilibrium_bdd_acceptance import UNAVAILABLE
from qcl_negf_results.equilibrium_bdd_assess import assess_bdd
from qcl_negf_results.equilibrium_bdd_current_grid import _means, grid_verdict
from qcl_negf_results.equilibrium_bdd_integral import (
    _criterion, _dyadic_sum, _scale, direct_diagonal, held_terms, projected,
)
from qcl_negf_results.equilibrium_bdd_sources import _decision
from qcl_negf_results.equilibrium_bdd_zero_arrays import matrix


def _measure(r):
    return dict(sheet_cm2=1., L0_m=.01, step=1., spin=1, rank=r, cells=r, length=1)


def _samples(density=1.):
    return np.array([[[[-1j*math.pi]]]]), np.array([[[[2*math.pi*density]]]], complex)


def _store(folder, name, a):
    data = np.asarray(a, dtype="<c16").tobytes(order="F")
    (folder/(name+".bin")).write_bytes(data)
    return dict(sha256=hashlib.sha256(data).hexdigest(), shape=list(a.shape), element="ComplexF64")


def test_actual_files_positive_functional_incomplete_solution(tmp_path):
    g, l = _samples()
    meta = {k: _store(tmp_path, k, v) for k, v in (("G", g), ("L", l))}
    a, b = [matrix(tmp_path, meta, key, g.shape) for key in ("G", "L")]
    x = projected([(1., a, b)], [1.], _measure(1), np.eye(1), 1., direct=[1.])
    y = direct_diagonal(b[0].real, [1.], _measure(1), 1.)
    assert x["number_N0"] == y["number_N0"]
    assert x["direct_number"]["comparison"] == x["sampled_spectrum"][0]["comparison"] == "within"
    assert x["sampled_spectrum"][0]["hermitian_eigenvalue_lower"] > .99999
    assert _decision([], UNAVAILABLE)["verdict"] == "unknown"
    assert grid_verdict()["error_bound_A_cm2"] is None


def test_wrong_binary_or_role(tmp_path):
    g, l = _samples()
    descriptor = _store(tmp_path, "G", g)
    _store(tmp_path, "L", l)
    with pytest.raises(ValueError):
        matrix(tmp_path, {"L": descriptor}, "L", g.shape)
    (tmp_path/"G.bin").write_bytes(g.tobytes()[:-1])
    with pytest.raises(ValueError):
        matrix(tmp_path, {"G": descriptor}, "G", g.shape)


def test_closed_form_interval_and_exact_cancellation():
    pi = Q("3.14159265358979323846264338327950288419716939937510")
    lo, hi = _scale()
    assert 0 < lo < 1/(2*pi) < hi and hi-lo < Q("1e-36")
    a = np.nextafter(0., 1.)
    assert _dyadic_sum(np.array([1.e250, a, -1.e250])) == Q(1, 2**1074)
    with pytest.raises(ValueError):
        _dyadic_sum(np.array([1., float("inf")]))


def test_nonuniform_period_mean_preserves_sign():
    z = [Q(0), Q(1), Q(4)]
    assert _means(z, [Q(0), Q(4), Q(4)]) == Q(7, 2)
    assert _means(z, [Q(0), Q(-4), Q(-4)]) == -Q(7, 2)
    with pytest.raises(ValueError):
        _means([Q(0), Q(0), Q(1)], [Q(1)]*3)


def test_first_failure_and_load_guard():
    g, l = _samples(.999)
    result = projected([(1., g, l)], [1.], _measure(1), np.eye(1), .999)
    assert result["direct_number"]["comparison"] == "outside"
    assert _decision(["direct_number"], UNAVAILABLE)["verdict"] == "rejected"
    with pytest.raises(ValueError):
        projected([(1., g, l)], [1.], _measure(1), np.eye(1), 1.)
    with pytest.raises(ValueError):
        projected([(1., g, l)], [1.], _measure(1), np.eye(1), .999, direct=[.99])
    with pytest.raises(ValueError):
        projected([(1., g, l)], [1.], _measure(1), np.eye(1)*.99, .999)
    with pytest.raises(ValueError):
        projected([(.5, g, l)], [1.], _measure(1), np.eye(1), .999)


def test_full_spectrum_conjugation_and_imaginary_offdiagonal():
    a = np.array([[1., .03+.04j], [.03-.04j, 1.]])
    g = (-1j*math.pi*a)[:, :, None, None]
    l = (math.pi*np.eye(2, dtype=complex))[:, :, None, None]
    full = [dict(real=a.real.tolist(), imag=a.imag.tolist())]
    x = projected([(1., g, l)], [1.], _measure(2), np.eye(2), 1., direct=[.5, .5], spectral=full)
    err = x["sampled_spectrum"][0]
    assert err["comparison"] == "outside" and abs(err["interval"][0]-.05) < 1.e-14
    full[0]["imag"][1][0] = .04
    with pytest.raises(ValueError):
        projected([(1., g, l)], [1.], _measure(2), np.eye(2), 1., spectral=full)


def test_guard_equality_and_nonzero_uncertainty():
    bound = Q("1e-10")
    assert _criterion(bound, bound, bound)["comparison"] == "within"
    assert _criterion(bound, bound+Q("1e-40"), bound)["comparison"] == "undetermined"
    with pytest.raises(ValueError):
        _criterion(bound, Q(0), bound)


def test_held_out_denominator_and_missing_terms():
    def row(old, new, delta):
        return dict(terms={k: dict(old=old, new=new, delta=delta) for k in ("n", "p", "width", "K_n", "K_p")})
    data = held_terms([row(1., 4., 1.), row(9., 9., 0.)])
    for key, d in (("n", 13), ("K_p", 10)):
        a, b = map(Q, data[key]["interval"])
        assert a*a <= Q(1, d) <= b*b
    with pytest.raises(ValueError):
        held_terms([])
    with pytest.raises(ValueError):
        held_terms([row(1., 4., 1.), row(9., 9., -.5)])


@pytest.mark.parametrize("kind", ["incomplete_pair", "passed", "interval", "sha256", "control", "mixed"])
def test_no_external_acceptance_or_error_bounds(tmp_path, kind):
    manifest = tmp_path/"index.toml"
    content = 'schema="qcl-bdd-zero-audit/v1"\n'
    if kind == "incomplete_pair":
        content = 'schema="qcl-bdd-field-sources/v1"\n'
    if kind in ("passed", "interval"):
        content += 'workers=1\nsummaries=[]\nplan_sha256=""\nversions={}\n'
        content += 'passed=true\n' if kind == "passed" else 'interval=[0.0,0.0]\n'
    manifest.write_text(content)
    sha = hashlib.sha256(manifest.read_bytes()).hexdigest()
    kw = dict(plan=manifest, device=manifest, binding=(manifest, "0"*64 if kind == "sha256" else sha))
    if kind == "control":
        kw["controls"] = [(manifest, tmp_path)]
    if kind == "mixed":
        kw["pair"] = manifest
    with pytest.raises(ValueError):
        assess_bdd(manifest, tmp_path, **kw)


def test_no_source_options_without_binding(tmp_path):
    with pytest.raises(ValueError):
        assess_bdd(tmp_path, tmp_path, plan=tmp_path)
