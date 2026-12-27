"""Перенос Андерсона на маленьком отображении с известными полными матрицами."""
from copy import deepcopy
import hashlib
import json
import math

import numpy as np
import pytest

from qcl_negf_results import modular_history_window as window
from qcl_negf_results.modular_anderson import verify_anderson


def _write(root, key, a):
    root.mkdir(exist_ok=True, parents=True)
    data = a.tobytes(order="F")
    (root/(key+".bin")).write_bytes(data)
    return dict(shape=list(a.shape), element="ComplexF64" if np.iscomplexobj(a) else "Float64",
                sha256=hashlib.sha256(data).hexdigest())


def _resign(root, key, record, modify):
    path = root/(key+".bin")
    a = np.frombuffer(path.read_bytes(), np.complex128).copy().reshape(record["shape"], order="F")
    modify(a)
    record.update(_write(root, key, a))


def _point(root, method="joint", *, compact=False, thermal=False, free=1, steps=4, depth=3, clipped=False, old=None):
    rng = np.random.default_rng(42)
    z, e, k = 3, 4, 2
    en, wk, kt, blend = np.arange(-2, 2)*.5, [1/64, 1/8], .25, .6
    mode = "thermal" if thermal else "transfer"
    r = dict(save_history=True, prepare=mode, history=depth, steps=steps, free=free, save_free=free > 1,
             blend=blend, shift=0 if thermal else 1, accelerator="diagonal" if compact else "none")
    if method != "fixed":
        r["anderson"] = method
    axes = dict(nz=z, ne=e, nk=k, en=en.tolist(), wk=wk, kT=kt)
    upper = [(i, j) for j in range(z) for i in range(j+1) if i == j or not compact]
    weights = np.array([1. if i == j else math.sqrt(2.) for i, j in upper])
    packed = 3*len(upper)*e*k+z

    def positive():
        out = np.zeros((z, z, e, k), complex)
        for s in range(e):
            for ring in range(k):
                a = rng.standard_normal((z, z))+1j*rng.standard_normal((z, z))
                h = .2*(a@a.conj().T)+np.eye(z)
                out[:, :, s, ring] = np.diag(h.diagonal().real) if compact else (h+h.conj().T)/2
        return out

    def pack(a, mult=1.):
        return np.concatenate([
            mult*np.array([a[i, j, s, ring] for i, j in upper]) for ring in range(k) for s in range(e)])

    def product(a, b):
        return sum(w*np.vdot(a[:, :, :, j], b[:, :, :, j]).real for j, w in enumerate(wk))

    def metric(a, b):
        return math.sqrt(product(b-a, b-a)/max(product(a, a), product(b, b)))

    mu = .1
    n, p, u = positive(), positive(), rng.standard_normal(z)
    scale = [float(np.linalg.norm(x)) for x in (n+p, n, p)]+[1.e-22, .01*math.sqrt(z)]
    if method != "fixed":
        scale = [1.]*5
    rows, residuals, trials, physical, probes = [], [], [], [], []
    for step in range(1, steps+1):
        yn, yp, yu = positive(), positive(), rng.standard_normal(z)
        if clipped and step == 1:
            yn[:, :, 0, 0] = -10.*np.eye(z)
        x, y = (n+p, n, p), (yn+yp, yn, yp)
        d = [b-a for a, b in zip(x, y, strict=True)]
        trial = [a+blend*h for a, h in zip(x, d, strict=True)]
        du = yu-u
        residuals.append(np.concatenate([pack(d[j], weights/scale[j]) for j in range(3)]+[du/scale[4]]))
        trials.append(np.concatenate([pack(v) for v in trial]+[u+blend*du]))
        probes.append([trial[1], trial[2], u+blend*du])
        before = 1.+.01*step
        m = dict(width=metric(x[0], y[0]), wn=metric(n, yn), wp=metric(p, yp), dU=float(max(abs(du))),
                 rP=.1, I=1. if thermal else before, mean=0.)
        if thermal:
            newer = mu+.01*step
            m.update(before=before, dmu=abs(newer-mu))
            mu = newer
        else:
            m["after"] = 1.
        profile = [.01*step, -.01*step, 0.]
        physical.append((*d, du, profile, before-1.))
        mix = {}
        if method == "fixed":
            vectors = np.stack(residuals[-depth:])
            gram = (vectors.conj() @ vectors.T).real
        else:
            blocks = []
            for group, values in enumerate(zip(*physical[-depth:], strict=True)):
                dot = product if group < 3 else np.dot
                blocks.append(np.array([[dot(a, b) for b in values] for a in values]))
            floor = np.zeros(6)
            if method == "joint_floor":
                floor[3:] = np.square([kt*1.e-10, 1.e-10/math.sqrt(z), 1.e-11])
            sizes = np.array([max(b.diagonal()) for b in blocks])
            denominator = np.maximum(sizes, floor)
            gram = sum(b/v for b, v in zip(blocks, denominator, strict=True) if v > 0.)
            mix["joint"] = dict(width=blocks[0][:, -1].tolist(), n=blocks[1][:, -1].tolist(),
                                p=blocks[2][:, -1].tolist(), dU=du.tolist(), profile=profile,
                                number=before-1., limited=(sizes < floor)[3:].tolist(),
                                denominators=denominator.tolist())
        ridge = max(1.e-42, float(min(gram.diagonal()))*1.e-12)
        if method != "fixed":
            mix["joint"]["ridge"] = ridge
        c = np.linalg.solve(gram+ridge*np.eye(len(gram)), np.ones(len(gram)))
        c /= c.sum()
        assert max(abs(c)) < 50.
        n, p, u = (sum(w*a for w, a in zip(c, trial, strict=True))
                   for trial in zip(*probes[-depth:], strict=True))
        count = 0
        loss = 0.
        for a in (n, p):
            for ring in range(k):
                for s in range(e):
                    d, v = np.linalg.eigh(a[:, :, s, ring])
                    if d[0] < 0:
                        count += 1
                        a[:, :, s, ring] = (v*np.maximum(d, 0.)) @ v.conj().T
                        loss += float(np.sum(np.minimum(d, 0.)**2))
        if thermal:
            gamma = n+p
            n = gamma/(1.+np.exp((en-mu)/kt)[:, None])
            p = gamma/(1.+np.exp((mu-en)/kt)[:, None])
        mix.update(peak=float(max(abs(c))), coeff=c.tolist(), clipped=count, amount=math.sqrt(loss))
        rows.append(dict(mode=mode, step=step, mixing=mix, mu=mu, metrics=m))
    first = dict(used_n=n, used_p=p, used_U=u)
    records = {key: _write(root if free == 1 else root/"free_1", key, value) for key, value in first.items()}
    files = {key: _write(root/"history", key, np.stack(values[-depth:], axis=1))
             for key, values in (("residual", residuals), ("trial", trials))}
    inherited = old["history_window"]["completed"] if old else 0
    discarded = old["history_window"]["discarded"]+len(old["checks"]) if old else 0
    header = dict(schema="qcl-modular-history/v1", method=method, compact=compact, packed=packed, completed=steps,
                  inherited=inherited, discarded=discarded, scale=scale if method == "fixed" else [], files=files)
    size = 16*z*z*e*k
    extra = max(0, (2*depth+1)*16*packed-4*depth*size)+3*(8*z*e*k if compact else size)
    extra += 8*(12*depth**2+2*z*depth+24*depth+k+z*z+8*z)+2**17
    disk = 32*packed*min(depth, steps)
    plan = dict(packed=packed, capacity=depth, extra_bytes=extra, disk_bytes=disk)
    t = dict(axes=axes, model=dict(id="M5"), operator=dict(periods=3), shift=r["shift"], mu=mu,
             request=r, base_sha256="b"*64, preparation=rows, checks=[dict(mu=mu) for _ in range(free)],
             plan=dict(history_window=plan, history=depth, required_bytes=size+extra, nz=z, ne=e, nk=k),
             storage=dict(history=depth, required_bytes=size),
             environment=dict(required_memory_bytes=size+extra, required_disk_bytes=disk), history_window=header)
    if old:
        t.update(restart_mode="history", previous_sha256="a"*64)
    if free > 1:
        t["free_files"] = [records]*(free-1)
        first = {key: np.zeros_like(v) for key, v in first.items()}
    else:
        t["mode_files"] = records
    return t, first


@pytest.mark.parametrize("method", ["fixed", "joint", "joint_floor"])
@pytest.mark.parametrize("compact", [False, True])
@pytest.mark.parametrize("thermal", [False, True])
def test_trial_uses_first_free_even_after_eviction(tmp_path, method, compact, thermal, monkeypatch):
    t, last = _point(tmp_path, method, compact=compact, thermal=thermal, free=2)
    verify_anderson(t)
    monkeypatch.setattr(window, "_ELEMENTS", 9)
    result = window.verify_history_window(tmp_path, t, last)
    json.dumps(result, allow_nan=False)
    assert result["columns"] == 3 and result["completed"] == 4
    assert result["first_free_verified"] and result["thermal"] is thermal
    assert result["method"] == method and result["compact"] is compact
    assert result["residual_error"] < 1.e-13 and max(result["errors"].values()) < 1.e-13
    assert result["solve"]["coefficient_error"] < 1.e-11
    assert result["solve"]["direct_verified"] and result["solved_trial_verified"]
    if method != "fixed":
        assert result["gram_error"] < 1.e-12


@pytest.mark.parametrize("compact", [False, True])
@pytest.mark.parametrize("thermal", [False, True])
def test_replay_clips_before_thermal_and_uses_unweighted_initial_norm(tmp_path, compact, thermal):
    t, first = _point(tmp_path, "fixed", compact=compact, thermal=thermal, steps=1, clipped=True)
    out = window.verify_history_window(tmp_path, t, first)
    assert out["initial_scales_verified"]
    assert out["clip"]["count"] == 1 and out["clip"]["amount"] > 0.
    t["preparation"][0]["mixing"]["clipped"] = 0
    with pytest.raises(ValueError, match="clipping"):
        window.verify_history_window(tmp_path, t, first)


@pytest.mark.parametrize("method,compact", [("fixed", False), ("joint", True), ("joint_floor", False)])
@pytest.mark.parametrize("thermal", [False, True])
@pytest.mark.parametrize("added", [1, 3, 4])
def test_link_counts_discarded_checks_and_actual_first_new_input(tmp_path, method, compact, thermal, added):
    p, q = tmp_path/"parent", tmp_path/"child"
    old, _ = _point(p, method, compact=compact, thermal=thermal, free=2, steps=4)
    t, _ = _point(q, method, compact=compact, thermal=thermal, steps=4+added, old=old)
    old["request"]["start_fraction"] = .5
    r = window.verify_history_link(t, old, root=q, prior=p)
    json.dumps(r, allow_nan=False)
    assert r["history_prefix_verified"] and r["unchanged_mu"] is not thermal
    assert r["inherited"] == 4 and r["discarded"] == 2
    assert r["retained"] == r["columns_checked"] == max(0, 3-added)
    assert r["input_verified"] is (added <= 3)
    assert r["input_evicted"] is (added > 3)
    if r["input_verified"]:
        assert max(r["input_errors"].values()) < 1.e-13


@pytest.mark.parametrize("key", ["trial", "residual"])
def test_even_resigned_inherited_columns_must_match_parent(tmp_path, key):
    p, q = tmp_path/"old", tmp_path/"new"
    old, _ = _point(p)
    t, _ = _point(q, old=old, steps=5)
    record = t["history_window"]["files"][key]
    _resign(q/"history", key, record, lambda a: a.__setitem__((0, 0), a[0, 0]+.01))
    with pytest.raises(ValueError, match="inherited column"):
        window.verify_history_link(t, old, root=q, prior=p)


@pytest.mark.parametrize("key", ["residual", "trial"])
def test_first_new_column_reconstructs_used_of_first_discarded_check(tmp_path, key):
    p, q = tmp_path/"old", tmp_path/"new"
    old, _ = _point(p, free=2)
    t, _ = _point(q, old=old, steps=5)
    record = t["history_window"]["files"][key]
    _resign(q/"history", key, record, lambda a: a.__setitem__((-1, 2), a[-1, 2]+.01))
    with pytest.raises(ValueError, match="used_U"):
        window.verify_history_link(t, old, root=q, prior=p)


def test_parent_prefix_settings_and_cumulative_budget(tmp_path):
    old, _ = _point(tmp_path/"old", "fixed", free=2)
    t, _ = _point(tmp_path/"new", "fixed", old=old, steps=5)
    t["request"]["offset"] = True
    new, _ = _point(tmp_path/"again", "fixed", old=t, steps=6)
    report = window.verify_history_link(new, t)
    assert report["discarded"] == 3 and not report["input_verified"]
    assert window.verify_history_link(old, t) is None
    for update in (dict(shift=2), dict(seed_factor=2.), dict(base="altered"), dict(blend=.4),
                   dict(prepare="charge"), dict(start_fraction=.5), dict(history=4), dict(save_history=False)):
        bad = deepcopy(t)
        bad["request"].update(update)
        with pytest.raises(ValueError, match="window"):
            window.verify_history_link(bad, old)
    for update in (dict(inherited=3), dict(discarded=1), dict(discarded=1045), dict(scale=[1.]*5)):
        bad = deepcopy(t)
        bad["history_window"].update(update)
        with pytest.raises(ValueError, match="window"):
            window.verify_history_link(bad, old)
    bad = deepcopy(t)
    bad["preparation"][0]["metrics"]["rP"] += .001
    with pytest.raises(ValueError, match="prefix"):
        window.verify_history_link(bad, old)
    bad = deepcopy(t)
    bad["preparation"][-1]["mu"] += .01
    with pytest.raises(ValueError, match="changed mu"):
        window.verify_history_link(bad, old)


def test_preparation_stop_and_quadrature_blocks(tmp_path):
    old, _ = _point(tmp_path/"parent", thermal=True)
    t, _ = _point(tmp_path/"child", thermal=True, old=old, steps=6)
    for i, item in enumerate(old["preparation"]):
        item["mu"] = old["mu"]
        item["metrics"]["dmu"] = 0.
        t["preparation"][i] = deepcopy(item)
    row = old["preparation"][-1]
    row["metrics"].update(wn=0., wp=0., width=0., dU=0., rP=0., I=1., dmu=0.)
    t["preparation"][3] = deepcopy(row)
    with pytest.raises(ValueError, match="stopped"):
        window.verify_history_link(t, old)
    for field in (dict(cell=dict(reason="level_limit")), dict(radial=dict(gates=["inertia"]))):
        row.pop("cell", None)
        row.update(field)
        t["preparation"][3] = deepcopy(row)
        assert window.verify_history_link(t, old)["history_prefix_verified"]
    t["preparation"][4]["metrics"]["dmu"] += .01
    with pytest.raises(ValueError, match="thermal dmu"):
        window.verify_history_link(t, old)


@pytest.mark.parametrize("what", ["trial", "residual"])
def test_window_identity_rejects_wrong_checksum_resigned_edit_and_wrong_order(tmp_path, what):
    t, files = _point(tmp_path)
    directory = tmp_path/"history"
    record = t["history_window"]["files"][what]
    original = deepcopy(record)
    record["sha256"] = "0"*64
    with pytest.raises(ValueError, match="SHA-256"):
        window.verify_history_window(tmp_path, t, files)
    record.update(original, shape=list(reversed(original["shape"])))
    with pytest.raises(ValueError, match="binary"):
        window.verify_history_window(tmp_path, t, files)
    record.update(original)
    _resign(directory, what, record, lambda a: a.__setitem__((0, 1), a[0, 1]+.5))
    with pytest.raises(ValueError, match="width"):
        window.verify_history_window(tmp_path, t, files)


@pytest.mark.parametrize("label,change", [
    ("controls", lambda t: t["history_window"].update(compact=True)),
    ("controls", lambda t: t["history_window"].update(completed=True)),
    ("controls", lambda t: t["request"].update(prepare="transfer_newton")),
    ("controls", lambda t: t["request"].update(save_history=False)),
    ("packing", lambda t: t["history_window"].update(packed=123)),
    ("joint scales", lambda t: t["history_window"].update(scale=[1.])),
    ("plan", lambda t: t["plan"]["history_window"].update(capacity=4)),
    ("plan", lambda t: t["storage"].update(history=4)),
    ("mixing fields", lambda t: t["preparation"][0]["mixing"].update(failure=True)),
    ("plan", lambda t: t["plan"]["history_window"].update(extra_bytes=0)),
    ("plan", lambda t: t["environment"].update(required_disk_bytes=32)),
    ("plan", lambda t: t["environment"].update(required_memory_bytes=32)),
    ("coefficients or mu", lambda t: t.update(mu=.2)),
    ("residual", lambda t: t["preparation"][-2]["metrics"].update(width=.3)),
    ("normalization", lambda t: t["preparation"][-1]["mixing"]["joint"]["denominators"].__setitem__(1, 0.)),
    ("kinetic Gram", lambda t: t["preparation"][-2]["mixing"]["joint"]["p"].__setitem__(-1, 0.)),
    ("joint dU", lambda t: t["preparation"][-1]["mixing"]["joint"]["dU"].__setitem__(0, .1)),
    ("ridge or rank", lambda t: t["preparation"][-1]["mixing"]["joint"].update(ridge=1.)),
])
def test_rejects_metadata_and_prefix_gram_substitution(tmp_path, label, change):
    t, first = _point(tmp_path)
    change(t)
    with pytest.raises(ValueError, match=label):
        window.verify_history_window(tmp_path, t, first)


@pytest.mark.parametrize("name", ["n", "p", "U"])
def test_first_used_not_trial_and_not_just_width(tmp_path, name):
    t, first = _point(tmp_path, "joint_floor", thermal=True)
    t["mu"] += .1
    t["checks"][0]["mu"] = t["preparation"][-1]["mu"] = t["mu"]
    t["preparation"][-1]["metrics"]["dmu"] = abs(t["mu"]-t["preparation"][-2]["mu"])
    with pytest.raises(ValueError, match="used_n"):
        window.verify_history_window(tmp_path, t, first)
    t, first = _point(tmp_path, "fixed")
    first["used_"+name].flat[0] += .01
    with pytest.raises(ValueError, match="used_"+name):
        window.verify_history_window(tmp_path, t, first)


def test_old_format_and_unexpected_history_folder_or_symlink(tmp_path):
    assert window.verify_history_window(tmp_path, {}, {}) is None
    (tmp_path/"history").symlink_to(tmp_path/"missing")
    with pytest.raises(ValueError, match="unexpected"):
        window.verify_history_window(tmp_path, {}, {})
    (tmp_path/"history").unlink()
    t, first = _point(tmp_path)
    (tmp_path/"history"/"extra").write_text("extra")
    with pytest.raises(ValueError, match="directory"):
        window.verify_history_window(tmp_path, t, first)


@pytest.mark.parametrize("joint", [False, True])
def test_singular_duplicate_column_and_zero_residual_require_second_regularization(joint):
    gram = np.array([[1., 1., 0.], [1., 1., 0.], [0., 0., 0.]])
    ridge = 1.e-12
    c = np.linalg.solve(gram+ridge*np.eye(3), np.ones(3))
    c /= c.sum()
    mix = dict(coeff=c.tolist(), peak=float(max(abs(c))))
    if joint:
        mix["joint"] = dict(ridge=ridge)
    report, independent = window._solve(gram, mix, 3)
    assert report["ridge"] == ridge and report["direct_verified"]
    assert np.allclose(independent, c, rtol=1.e-12, atol=0.)
    bad = dict(coeff=[0., 0., 1.], peak=1., failure=True)
    with pytest.raises(ValueError, match="ridge or rank"):
        window._solve(np.eye(3), bad, 3)


@pytest.mark.parametrize("patch", [
    dict(coeff=[.25, .6], peak=.6),
    dict(coeff=[.25, .75], peak=.76),
    dict(coeff=[.25, .75], peak=51.),
    dict(coeff=[1., 0.], peak=1., failure=True),
])
def test_fixed_coefficients_are_checked_even_after_eviction(tmp_path, patch):
    t, first = _point(tmp_path, "fixed", steps=5)
    mix = t["preparation"][1]["mixing"]
    mix.update(coeff=[0., 1.], peak=51.)
    assert window.verify_history_window(tmp_path, t, first)["first_free_verified"]
    mix.update(patch)
    with pytest.raises(ValueError, match="fixed coefficients"):
        window.verify_history_window(tmp_path, t, first)


def test_state_scale_is_independent_of_batches_but_separate_for_each_matrix():
    actual, expected = np.array([3.e-12, 1.]), np.array([0., 1.])
    all_at_once, separate = {}, {}
    window._error(all_at_once, "used_n", actual, expected)
    for i in range(2):
        window._error(separate, "used_n", actual[i:i+1], expected[i:i+1])
    assert window._state_errors(all_at_once) == window._state_errors(separate) == {"used_n": 3.e-12}
    window._error(separate, "used_p", actual[:1], expected[:1])
    assert window._state_errors(separate, strict=False)["mismatch"]
    with pytest.raises(ValueError, match="used_p"):
        window._state_errors(separate)
