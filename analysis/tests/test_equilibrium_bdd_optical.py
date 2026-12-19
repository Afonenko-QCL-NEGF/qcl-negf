"""Независимый спектр с двумя соседними периодами и неразрешимым скачком Σ."""
from copy import deepcopy
import shutil
import tomllib

import numpy as np
import pytest
from test_equilibrium_bdd_export import _files, _read, _resume, _sha, _toml, _verify, exported, trial
from test_equilibrium_bdd_free_zero import _set_rows, published

from qcl_negf_results.equilibrium import _measure
from qcl_negf_results.equilibrium_bdd_free_zero import verify_free_zero
from qcl_negf_results.equilibrium_bdd_optical import (
    check_optical, compare_optical, optical_anchor, optical_rule,
)
from qcl_negf_results.equilibrium_bdd_screen import RULE, evaluate_screen
from qcl_negf_results.equilibrium_bdd_zero import _bridge


def test_split_width_against_full_chain():
    # Изолированные периоды по три ячейки. Прямое обращение всех девяти,
    # включая реальную границу с каждой стороны. Отношения n/Γ различны.
    q = np.array([[1., 0.], [0., .6], [0., .8]])
    d, links = np.array([-.1, .2, .4]), np.array([.14, -.19])
    u = np.array([-.015, .01, .005])
    hop, left, right = -.31, .12, -.08
    r = np.array([[.15, 1.e-23j], [-1.e-23j, -.15]])
    n = 1.e-40*np.array([[.36, .12], [.12, .48]])
    p = 1.e-40*np.array([[.64, .09], [.09, .29]])
    gamma = n+p
    raw = r-.5j*gamma
    basis = np.kron(np.eye(3), q)
    centre = basis[:, 2:4]
    h = np.kron(np.eye(3), np.diag(d+u)+np.diag(links, 1)+np.diag(links, -1))
    h[0, 0] += left
    h[-1, -1] += right
    for i in (3, 6):
        h[i-1, i] = h[i, i-1] = hop
    g = np.linalg.inv(2.0625*np.eye(9)-h-basis@np.kron(np.eye(3), raw)@basis.T)
    v = centre.T@g@basis
    full = lambda x: v@np.kron(np.eye(3), x)@v.conj().T
    direct = full(gamma)
    ret = centre.T@g@centre
    assert np.linalg.norm(direct-ret@gamma@ret.conj().T) > .005*np.linalg.norm(direct)
    grid = dict(first=4, phase=.125, step=.5, pad=1, length=1)
    b = dict(continuation=dict(rule=grid, shift=0), periods=3, hop=hop, left=left, right=right)
    files = dict(bdd_frame=q, bdd_diagonal=d[:, None], bdd_links=links)
    used = {key: a[:, :, None, None] for key, a in dict(r=r, n=n, p=p, h=r).items()}
    used["U"] = u
    green = {key: np.pad(a[None, None], ((0, 0), (1, 1), (0, 0), (0, 0)))
             for key, a in dict(G=ret, L=full(n), P=full(p)).items()}
    result, (a, low) = optical_anchor(b, files, used, green)
    assert not np.any(a[:, [0, -1]]) and low > 0.
    np.testing.assert_allclose(a[0, 1], direct, rtol=2e-13, atol=1e-55)
    assert result["passed"] and result["identity"] < 1e-13
    w = result["width"]
    assert .2 < w["relative"] < .3 and w["rcond"] < 1e-38
    assert w["backward"] < 1e-38 and w["residual"] < 1e-38
    for key in ("L", "P"):
        altered = deepcopy(green)
        altered[key] *= .65
        bad, (again, _) = optical_anchor(b, files, used, altered)
        np.testing.assert_array_equal(a, again)
        assert not bad["passed"] and bad["identity"] > .05
        assert (bad["replay"] > .1) == (key == "P")


@pytest.fixture(scope="module")
def optical_case(published, tmp_path_factory):
    root = tmp_path_factory.mktemp("optical")
    shutil.copytree(published, root, dirs_exist_ok=True)
    t = _read(root)
    cfg, f = t["configuration"], t["matsubara"]["continuation"]
    files = _files(root, t)
    f.update(screen_rule=RULE, optical_rule="optical-zero-v1")
    anchor = {}
    _, b, _ = _bridge(t, cfg, _measure(cfg, t["passport"]), files, anchor=anchor)
    f["bridge"] = dict(b, passed=True, stage="bridge")
    rows = [anchor]+[dict(deepcopy(anchor), step=i, mode="free", r_green=0., r_l=0., r_u=0.) for i in range(1, 6)]
    _set_rows(f["bridge"], rows)
    f["screen"] = evaluate_screen(f)
    seal = root/"bdd_checkpoint.toml"
    seal.write_bytes(_toml(dict(tomllib.loads(seal.read_text()), screen_rule=RULE, optical_rule=f["optical_rule"])))
    f["checkpoint_sha256"] = _sha(seal.read_bytes())
    (root/"summary.toml").write_bytes(_toml(t))
    return root


def test_optical_public_and_repeated(optical_case, trial):
    result = _verify(optical_case)["continuation"]
    assert result["free_zero"]["status"] == "charge_disagreement" and result["free_zero"]["anchor_agrees"]
    assert result["bridge"]["optical"]["passed"] and result["zero_replay"]["bridge"]["optical"]["passed"]
    assert result["zero_replay"]["optical_relative_agrees"] == {"jump": True, "width": True}
    assert result["screen"]["verdict"] == "rejected"
    _resume(optical_case, trial)
    t = _read(trial)
    f = t["matsubara"]["continuation"]
    f["history"].append(dict(f["history"][-1], step=6, free_count=5))
    f["free_count"] = 5
    f["screen"] = evaluate_screen(f)
    (trial/"summary.toml").write_bytes(_toml(t))
    result = _verify(trial, restart=optical_case)["continuation"]
    assert result["repeated_zero_agrees"] and result["repeated_optical_relative_disagreements"] == []
    f["bridge"]["free_zero"]["history"][-1]["optical"]["identity"] = 1e-9
    (trial/"summary.toml").write_bytes(_toml(t))
    with pytest.raises(ValueError, match="optical identity"):
        _verify(trial, restart=optical_case)


def test_optical_causes_and_forgeries(optical_case):
    t = _read(optical_case)
    f = t["matsubara"]["continuation"]
    b = f["bridge"]
    v = b["free_zero"]
    rows = [v["initial"], *v["history"]]
    o = rows[3]["optical"]
    o.update(replay=5e-10, reciprocity=2e-10, identity=1.1e-8, passed=False)
    o["width"].update(backward=3e-8, relative=5e-8, residual=2e-8, rcond=.5)
    _set_rows(b, rows)
    z = verify_free_zero(t, t["configuration"])
    assert z["status"] == "zero_drift" and z["free_count"] == 2
    assert z["first_numerical_failure"] == dict(step=3, reason="optical_replay")
    assert rows[3]["causes"]["numerical"] == [
        "optical_replay", "optical_reciprocity", "optical_identity", "optical_jump", "optical_backward"]
    for change in (
        lambda q: q.update(passed=True), lambda q: q.update(reciprocity=True),
        lambda q: q.update(replay=float("nan")), lambda q: q["width"].update(rcond=-1e-20),
        lambda q: q["jump"].pop("relative"), lambda q: q["width"].update(residual=.5),
        lambda q: q["width"].update(rcond=1.), lambda q: q["width"].update(relative=5.),
    ):
        bad = deepcopy(o)
        change(bad)
        with pytest.raises(ValueError, match="optical"):
            check_optical(bad)
    rows[3].pop("optical")
    with pytest.raises(ValueError, match="zero row"):
        verify_free_zero(t, t["configuration"])


def test_relative_jump_comparison(optical_case):
    a = _read(optical_case)["matsubara"]["continuation"]["bridge"]["optical"]
    b = deepcopy(a)
    for o in (a, b):
        o["jump"].update(relative=1., backward=1e-16, residual=1e-16, rcond=1e-40)
    b["jump"]["relative"] = .9
    check_optical(a)
    check_optical(b)
    assert compare_optical(a, b) == dict(jump=False, width=True)
    b["jump"]["residual"] = 1e-8
    with pytest.raises(ValueError, match="jump residual"):
        compare_optical(a, b)
    b = deepcopy(a)
    for o in (a, b):
        o["jump"].update(relative=2e-9, rcond=.1, backward=3e-10)
    b["jump"]["relative"] = 5e-10
    with pytest.raises(ValueError, match="jump relative"):
        compare_optical(a, b)


def test_optical_rule_anchor_and_seal(optical_case, trial):
    assert not optical_rule({"bridge": {}})
    marker = dict(optical_rule="optical-zero-v1", zero_rule="free-zero-v1")
    assert optical_rule(marker)
    for bad in (dict(marker, optical_rule=False), dict(marker, bridge={}), dict(bridge={"optical": {}})):
        with pytest.raises(ValueError, match="optical"):
            optical_rule(bad)
    shutil.copytree(optical_case, trial, dirs_exist_ok=True)
    t = _read(trial)
    f = t["matsubara"]["continuation"]
    b = f["bridge"]
    b["optical"]["identity"] = 9e-9
    with pytest.raises(ValueError, match="anchor optical"):
        verify_free_zero(t, t["configuration"])
    b["free_zero"]["initial"]["optical"] = deepcopy(b["optical"])
    (trial/"summary.toml").write_bytes(_toml(t))
    with pytest.raises(ValueError, match="optical identity"):
        _verify(trial)
    seal = trial/"bdd_checkpoint.toml"
    content = tomllib.loads(seal.read_text())
    del content["optical_rule"]
    seal.write_bytes(_toml(content))
    f["checkpoint_sha256"] = _sha(seal.read_bytes())
    (trial/"summary.toml").write_bytes(_toml(t))
    with pytest.raises(ValueError, match="checkpoint contents"):
        _verify(trial)


def test_unresolved_raw_difference_is_reported(optical_case):
    from qcl_negf_results.equilibrium_bdd_free_zero import repeated_zero

    t = _read(optical_case)
    original = t["matsubara"]["continuation"]
    target = deepcopy(original)
    for f, residual in ((original, 1.), (target, .8)):
        opt = f["bridge"]["free_zero"]["history"][3]["optical"]
        opt["width"].update(relative=residual, backward=1e-16, residual=1e-16, rcond=1e-40)
    out = repeated_zero(t, target, t["configuration"])
    assert out["repeated_zero_agrees"]
    change, = out["repeated_optical_relative_disagreements"]
    assert change["step"] == 4 and change["kind"] == "width"
    assert change["primary"]["relative"] == 1 and change["restart"]["relative"] == .8
