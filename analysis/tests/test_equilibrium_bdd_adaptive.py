"""Проверки независимого чтения адаптивного нуля без запуска Solver."""
import hashlib
import math

import numpy as np
import pytest

from qcl_negf_results.equilibrium_bdd_adaptive import _compare_states
from qcl_negf_results.equilibrium_bdd_zero_arrays import matrix, record
from qcl_negf_results.equilibrium_bdd_zero_metrics import _offgrid, _ratio
from qcl_negf_results.equilibrium_bdd_zero_plan import limits


def sample():
    rows, nodes = [], [i/8 for i in range(8)]
    for i, a in enumerate(nodes):
        for side in (-1, 1):
            terms = {k: dict(old=1., new=4., delta=1.) for k in ("n", "p", "width", "K_n", "K_p")}
            rows.append(dict(weight=1/16, phase=a+(1+side/math.sqrt(3))/16, edge="upper" if i == 7 else "none",
                             minimum_psd=1., r_identity=0., transfer=0., matrices="a"*64, terms=terms,
                             r_K_n=1., r_K_p=1.))
    gap = dict(number=0., profile=0., current=0., flux=0., power=0., spectral=[0.], passed=True)
    norms = dict(r_n=.5, r_p=.5, r_width=.5, r_K_n=1., r_K_p=1., r_identity=0.)
    return nodes, dict(rows=rows, residuals=norms, minimum_psd=1., passed=False, gap=gap)


def test_integrate_held_out_terms():
    nodes, data = sample()
    levels = [0.]*8
    out = _offgrid(data, nodes, 1, levels)
    assert levels == [6.]*8 and not out["offgrid"]
    assert out["residuals"]["r_K_n"] == 1 and out["residuals"]["r_n"] == .5
    # Норма по полной мере, не максимум из двух отдельных точек.
    rows = [dict(old=1., new=4., delta=1.), dict(old=9., new=9., delta=0.)]
    assert _ratio(rows, "n") == math.sqrt(1/13)
    assert _ratio(rows, "K_p") == math.sqrt(1/10)


@pytest.mark.parametrize("change", ["weight", "phase", "edge", "count", "matrices", "norm", "width", "residual",
                                    "identity", "decision", "gap", "psd", "nan"])
def test_changed_terms(change):
    nodes, data = sample()
    last = data["rows"][-1]
    if change in ("weight", "phase", "edge", "matrices"):
        last[change] = 0.
    elif change == "count":
        data["rows"].pop()
    elif change == "norm":
        last["terms"]["n"]["delta"] = -1.
    elif change == "width":
        last["terms"]["width"] = dict(delta=256., old=256., new=256.)
    elif change == "residual":
        data["residuals"]["r_K_p"] = .5
    elif change == "identity":
        last["r_identity"] = 1.
    elif change == "decision":
        data["passed"] = True
    elif change == "gap":
        data["gap"]["number"] = 2.e-10
    elif change == "psd":
        last["minimum_psd"] = -1.
    elif change == "nan":
        last["transfer"] = float("nan")
    with pytest.raises(ValueError):
        _offgrid(data, nodes, 1, [0.]*8)


def test_binary_order_and_sha(tmp_path):
    a = np.arange(6, dtype="<c16")
    data = a.tobytes()
    f = tmp_path/"x.bin"
    f.write_bytes(data)
    shape = (2, 3)
    desc = dict(element="ComplexF64", shape=list(shape), sha256=hashlib.sha256(data).hexdigest())
    files = dict(x=desc)
    assert matrix(tmp_path, files, "x", shape).tolist() == [[0, 2, 4], [1, 3, 5]]
    with pytest.raises(ValueError):
        matrix(tmp_path, files, "x", (3, 2))
    for raw in (data[:-1], data[::-1], bytes(len(data)), b"\xff"*len(data)):
        f.write_bytes(raw)
        with pytest.raises(ValueError):
            matrix(tmp_path, files, "x", shape)
    f.write_bytes(data)
    (tmp_path/"y.bin").symlink_to(f.name)
    with pytest.raises(ValueError):
        matrix(tmp_path, dict(y=desc), "y", shape)


def test_new_record_does_not_replace_old(tmp_path):
    f = tmp_path/"summary.toml"
    f.write_text("finished=false")
    _, sha = record(f)
    f.write_text("finished=true")
    with pytest.raises(ValueError):
        record(f, sha)


def test_same_proof_different_state():
    a = dict(proof="a"*64, state_files=dict(x="a"*64), next_nodes=[0.], next_edges=[0., 1.],
             status="budget", reason="rounds")
    assert _compare_states(a, a) == 1
    with pytest.raises(ValueError):
        _compare_states(a, dict(a, state_files=dict(x="b"*64)))


def test_no_implicit_work_limit():
    q = dict(max_rings=4, max_phases=10, max_bytes=2**31, max_rounds=3, max_shifts=20,
             max_rules=8192, max_fits=1500)
    assert limits(q) == q
    for key in q:
        with pytest.raises(ValueError):
            limits({k: v for k, v in q.items() if k != key})
        with pytest.raises(ValueError):
            limits(dict(q, **{key: False}))


def test_common_phase_moves_to_another_index(tmp_path):
    from qcl_negf_results.equilibrium_bdd_zero_arrays import _initial

    shape = (1, 1, 1, 1)
    first, last = [i/8 for i in range(8)], sorted([i/8 for i in range(8)]+[1/16, 9/16])
    meta = dict(nodes=first, edges=[0., 1.], round=1)
    r = np.full(shape, .5, complex)
    n = p = np.ones(shape, complex)
    data = (r-1j).tobytes()
    (tmp_path/"fine_5.bin").write_bytes(data)
    desc = dict(element="ComplexF64", shape=list(shape), sha256=hashlib.sha256(data).hexdigest())
    seed = meta, {"fine_5": desc}
    assert _initial(tmp_path, seed, "fine", last[5], meta["edges"], 0, shape, r, n, p)["support_index"] == 5
    with pytest.raises(ValueError):
        _initial(tmp_path, seed, "fine", last[5], meta["edges"], 0, shape, r+.01, n, p)
    assert _initial(tmp_path, seed, "fine", last[1], meta["edges"], 0, shape, r, n, p) is None
    assert _initial(tmp_path, seed, "fine", last[5], [0., .5, 1.], 0, shape, r, n, p) is None


def test_weights_alone_do_not_guarantee_moments():
    from qcl_negf_results.equilibrium_bdd_zero_measure import _moments

    nodes, w = np.arange(8)/8, np.full(8, .125)
    _moments(nodes, w, 2, [], [])
    w[0] += .001
    w[1] -= .001
    with pytest.raises(ValueError):
        _moments(nodes, w, 2, [], [])
