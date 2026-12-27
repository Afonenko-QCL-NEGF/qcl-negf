"""Проверки отдельного наблюдаемого на малой цепи с двумя разными стенками."""
from copy import deepcopy
import json
import sys

import numpy as np
import pytest

from test_equilibrium_bdd_export import _sha, _toml
from test_equilibrium_matsubara import _save
from qcl_negf_results import cli, equilibrium_bdd_observable as obs
from qcl_negf_results.equilibrium_bdd_causal import _METRICS, _SEAL


def _dense(h, frame, ends, radius, dispersion, rates, energy):
    """Исключение контактов заменено обращением всей цепи сразу."""
    count, nz = 2*radius+1, len(h)
    select = slice(radius*nz, (radius+1)*nz)
    sigma = dispersion-.5j*(rates[0]+rates[1])
    block = h+frame @ sigma @ frame.T
    a = energy*np.eye(count*nz)-np.kron(np.eye(count), block)
    for i in range(nz, count*nz, nz):
        a[i-1, i] = a[i, i-1] = -ends[0]
    a[0, 0] -= ends[1]
    a[-1, -1] -= ends[2]
    g = np.linalg.inv(a)[select]
    operator = np.kron(np.eye(count), frame @ rates[0] @ frame.T)
    rho = np.diag(g @ operator @ g.conj().T).real
    center = g[:, select]
    spectral = 1j*(center-center.conj().T)
    return rho, np.diag(spectral).real, frame.T @ spectral @ frame


def test_independent_kinetics_and_finite_interval():
    rule = dict(first=-1, step=.7, length=3)
    nodes = obs._rule(4, "uniform", 4, 2)["nodes"]
    frame = np.array([[.6, 0.], [.8, 0.], [0., 1.]])
    h = np.array([[.9, -.071, 0.], [-.071, 1.2, -.082], [0., -.082, .93]])
    radial = [(.7, h), (.3, h+np.diag([.01, .008, -.04]))]
    ends = -.16, .08, -.04
    scale, kt, mu = 1.37, .25, .65
    size = rule["length"]*len(nodes)
    dispersion = np.tile([[.04, .023j], [-.023j, -.05]], (size, 1, 1))
    n = np.tile([[.12, .04j], [-.04j, .37]], (size, 1, 1))
    p = np.tile([[.8, .03-.012j], [.03+.012j, .35]], (size, 1, 1))
    actual = obs._integrate(rule, nodes, dispersion, n+p, frame, ends, 2, radial, mu, kt, scale, rates=(n, p))
    profile, matrix, direct, residual = actual
    expected, mass, raw = np.zeros(3), np.zeros((2, 2), complex), np.zeros(3)
    for i in range(-1, 2):
        for v in nodes:
            energy = (i+.5+v["phase"])*.7
            for w, local in radial:
                a = w*v["weight"]*.7/(2*np.pi)
                l, y, m = _dense(local, frame, ends, 2, dispersion[0], (n[0], p[0]), energy)
                raw += a*scale*l
                expected += a*scale*y/(1.+np.exp((energy-mu)/kt))
                mass += a*m
    assert residual < 1.e-13 and np.linalg.norm(raw-expected) > .01
    np.testing.assert_allclose(profile, expected, atol=1.e-14, rtol=0.)
    np.testing.assert_allclose(direct, raw, atol=1.e-14, rtol=0.)
    np.testing.assert_allclose(matrix, mass, atol=1.e-14, rtol=0.)


@pytest.mark.parametrize("q", [4, 8, 48])
def test_spline_pv_across_cell_seams_and_both_endpoints(q):
    n = 2
    count = n*q
    pos = np.arange(count)
    data = np.stack((.4+.03*pos, .012*np.sin(pos), .021*np.cos(pos)))
    parts = tuple(a[:, None, None, None].astype(complex) for a in data)

    def spectrum(x):
        # Компактные кусочно-полиномиальные функции, включая крайние полуветви.
        shift = np.asarray(x)[..., None]-pos
        d = np.minimum(abs(shift), 1.)
        w = 1.-10*d**3+15*d**4-6*d**5
        a = np.sign(shift)*(d-6*d**3+8*d**4-3*d**5)
        b = .5*(d**2-3*d**3+3*d**4-d**5)
        return w @ data[0]+a @ data[1]+b @ data[2]

    # Прямое вычитание полюса из интеграла всей функции с конечной опорой.
    x, w = np.polynomial.legendre.leggauss(32)
    points = (np.arange(-1, count)[:, None]+(x+1.)/2.).ravel()
    weight = np.tile(w/2., count+1)
    for mesh in (obs._rule(q, "uniform", 4, 3), obs._rule(q, "split", 2, q+1)):
        for nodes, real, width in obs._off_grid(parts, n, q, mesh["nodes"]):
            s = q*(np.arange(n)[:, None]+[.5+a["phase"] for a in nodes]).ravel()-.5
            values = spectrum(s)
            regular = (spectrum(points)-values[:, None])/(s[:, None]-points)
            exact = regular @ weight + values*np.log((s+1.)/(count-s))
            np.testing.assert_allclose(real[:, 0, 0], exact/(2*np.pi), rtol=0., atol=3.e-12)
            np.testing.assert_allclose(width[:, 0, 0], values, rtol=0., atol=3.e-14)


@pytest.mark.parametrize("coarse,fine", [((3, 8), (8, 10)), ((2, 8), (4, 7)),
                                         ((4, 8), (4, 5)), ((2, True), (8, 10))])
def test_invalid_rules(coarse, fine):
    with pytest.raises(ValueError):
        obs._rules(4, coarse, fine)


def _publish(folder, data, name="summary.toml"):
    raw = _toml(data)
    (folder/name).write_bytes(raw)
    return _sha(raw)


def _case(root, monkeypatch, *, radial=False):
    """Синтетический паспорт. Из прежнего пути изолированы только его длинные проверки."""
    card = root/"test.toml"
    card.write_bytes(b"synthetic = true\n")
    seed, prev, step, folder = (root/name for name in ("seed", "prev", "free", "obs"))
    for path in (seed, prev, step, folder):
        path.mkdir()
    p = dict(spin=2, sheet_cm2=3.e10, E0_eV=.2, L0_m=1.e-9, donor_cells_cm2=[2.e10, 1.e10], cells=[2],
             resolved_physics=dict(physical=dict(layers=[dict(thickness="2e-9 m", relative_permittivity=12.)])))
    scale = p["sheet_cm2"]*1.e4*p["L0_m"]**2
    measure = np.arange(3.), np.ones(2), .1, np.array([.25, .16])*scale
    monkeypatch.setattr(obs, "_measure", lambda cfg, p: measure)
    monkeypatch.setattr(obs, "_grid", lambda src, m: (0, 0, 0., .15))
    fields = dict(mode_endian=sys.byteorder, mode_files={})
    src = dict(deepcopy(fields), passport=p, configuration=dict(rings=2, rank=2),
               matsubara=dict(continuation={}, periods=3, hop=-.1, left=.04, right=-.03))
    files = dict(bdd_frame=np.array([[.6, -.8], [.8, .6]]), bdd_links=np.array([-.019]),
                 bdd_diagonal=np.array([[.014, .016], [.072, .077]]))
    for k, x in files.items():
        _save(seed, src, k, x)
    seed_sha = _publish(seed, src)
    mu = .025
    prior = dict(deepcopy(fields), fresh_mu=mu, causal_sha256=_publish(prev, dict(roots=0), "causal.toml"))
    rule = dict(first=-1, length=3, step=.3, y=.7, pad=1, phase=.5, tau=.1)
    nodes = [dict(phase=(j+.5)/4.-.5, weight=.25) for j in range(4)]
    op = dict(mode="free", interpolation="hermite5", limiter="continuous", area_stencil=7,
              area_rule="midpoint", area_order=2, verify_transfer=True)
    metrics = {k: 0. for k in _METRICS}
    metrics["roots"] = 0
    t = dict(deepcopy(fields), dimensions=dict(cells=2, rings=2, rank=2),
             transfer=dict(passed=True, correction=False, stride=0),
             restart_sha256=seed_sha, input_sha256=_sha(card.read_bytes()), versions=dict(core="test"),
             used_mu=mu, fresh_mu=mu, causal=op, nodes=nodes, rule=rule, metrics=metrics)
    if radial:
        t["radial"] = dict(order=2)
        t["bdd_applied"] = dict(radial=dict(faces=[0., .04, .09], nodes=np.sqrt([.02, .065]).tolist(),
                                            slope=[.61, .12]))
    used = dict(U=np.array([.007, -.007]))
    energy = -.3+(np.arange(12)+.5)*.3/4
    phase = np.array([0.])
    f = 1./(1.+np.exp((energy-mu)/.15))
    raw = []
    for k in range(2):
        sigma = np.array([[.16, .034j], [-.034j, .3]])
        width = sigma*(1.+.2*np.sin(energy[:, None, None]*6+k))
        parts, _ = obs._derivatives(width[:, None], phase, 7, "continuous")
        plus = np.eye(2)*2.e-11
        n = f[:, None, None]*width+plus
        holes = (1.-f[:, None, None])*width-plus
        real, upper = [obs._line(parts, obs._kernel(12, phase, phase, h))[:, 0] for h in (0., 2.8)]
        raw.append(dict(n=n, p=holes, r=real, h=upper))
    for key in raw[0]:
        used[key] = np.stack([a[key].reshape(3, 4, 2, 2) for a in raw]).transpose(3, 4, 1, 0, 2)
    base = np.zeros((2, 2))
    for k, col in enumerate(raw):
        h = np.diag(files["bdd_diagonal"][:, k]+used["U"])+np.array([[0., -.019], [-.019, 0.]])
        offsets = np.array([-1., 1.])*[.04, .05][k]/np.sqrt(12.) if radial else [0.]
        for s in offsets:
            for i, e in enumerate(energy):
                a = _dense(h+np.diag([.61*s, .12*s]), files["bdd_frame"], (-.1, .04, -.03), 1, col["r"][i],
                           (col["n"][i], col["p"][i]), e)[0]
                base[:, k] += a*(.3/4.)/(2*np.pi)*2*measure[-1][k]/(scale*len(offsets))
    for key, value in used.items():
        _save(step, t, "bdd_used_"+key, value)
        if key in ("n", "p", "U"):
            _save(step, t, "bdd_fresh_"+key, value)
            _save(prev, prior, "bdd_fresh_"+key, value)
    prev_sha = t["previous_sha256"] = _publish(prev, prior)
    for key in ("I", "D", "T", "FA"):
        _save(step, t, "bdd_"+key, base)
    t["causal_sha256"] = _publish(step, {k: t[k] for k in _SEAL if k in t}, "causal.toml")
    step_sha = _publish(step, t)

    def verified(c, s, path, *, restart):
        assert (c, s, path, restart) == (card, seed, step, prev)
        return dict(summary_sha256=step_sha, source_sha256=seed_sha, result=dict(metrics=metrics, unverified=["external_spectral_mass"]))

    monkeypatch.setattr(obs, "verify_causal_step", verified)
    replay = obs.replay_observable(src, t, files, used, base)
    doc = dict(deepcopy(fields), schema=obs._SCHEMA, versions=t["versions"], physical_validation="pending",
               previous_sha256=prev_sha, source_sha256=seed_sha, step_sha256=step_sha,
               causal_sha256=t["causal_sha256"], input_sha256=t["input_sha256"],
               report=dict(replay["report"], workers=1))
    for group, prefix in (("profiles", "profile"), ("potentials", "potential"), ("matrices", "mass")):
        for key, a in replay[group].items():
            _save(folder, doc, "bdd_"+prefix+"_"+key, a)
    _save(folder, doc, "bdd_factors", replay["factors"])
    _publish(folder, doc)
    return (card, seed, step, folder), prev, doc, t, used


@pytest.mark.parametrize("radial", [False, True])
def test_public_observable_replays_direct_and_both_gauss_rules(tmp_path, monkeypatch, radial):
    args, prev, doc, _, _ = _case(tmp_path, monkeypatch, radial=radial)
    result = obs.verify_observable(*args, restart=prev)
    assert result["diagnostic_only"] and result["physical_validation"] == "pending"
    assert result["checked_arrays"] == 12 and result["unverified"] == ["external_spectral_mass"]
    assert max(result["replay_errors"].values()) < 2.e-13
    report = result["replay"]
    assert report["radial_order"] == (2 if radial else 0)
    assert report["direct_error"] < 2.e-14 < report["thermal_error"]
    assert report["matrix_error"] > obs._MATRIX and abs(report["fine"]["number"]-1.) > .1
    assert report["rows"][0]["kms_p"] > 1.e-12
    assert max(result["injection_L1"]) < 1.e-13
    assert result["report"] == doc["report"]


def test_rejected_origins_metadata_and_files(tmp_path, monkeypatch):
    args, prev, doc, t, used = _case(tmp_path, monkeypatch)
    folder = args[-1]
    for key in ("source_sha256", "previous_sha256", "step_sha256", "causal_sha256", "input_sha256", "versions",
                "schema", "physical_validation"):
        _publish(folder, dict(doc, **{key: "x"}))
        with pytest.raises(ValueError, match="source or version"):
            obs.verify_observable(*args, restart=prev)
    for path, value in [(("workers",), True), (("contacts", "left"), 1.), (("limiter",), "dyadic"),
                        (("radial_order",), 1), (("upper",), .601), (("field",), False),
                        (("rules", "coarse", "nodes", 0, "weight"), .123),
                        (("rules", "node", "nodes", 1, "phase"), -.333),
                        (("rules", "fine", "edges", 1), .01),
                        (("rules", "fine", "panels"), 5000000000),
                        (("rows", 0, "limited"), True), (("rows", 1, "window"), -1.),
                        (("direct", "number"), 1.), (("fine", "rP"), 0.), (("matrix_error",), 0.)]:
        b = deepcopy(doc)
        row = b["report"]
        for key in path[:-1]:
            row = row[key]
        row[path[-1]] = value
        _publish(folder, b)
        with pytest.raises(ValueError):
            obs.verify_observable(*args, restart=prev)
    _publish(folder, doc)
    extra = folder/"bdd_unknown.bin"
    extra.write_bytes(b"")
    with pytest.raises(ValueError, match="file set"):
        obs.verify_observable(*args, restart=prev)
    extra.unlink()
    src = folder/"bdd_potential_coarse.bin"
    src.write_bytes(bytes(src.stat().st_size))
    with pytest.raises(ValueError, match="SHA-256"):
        obs.verify_observable(*args, restart=prev)
    _save(folder, doc, "bdd_potential_coarse", np.zeros(2))
    _publish(folder, doc)
    with pytest.raises(ValueError, match="Poisson"):
        obs.verify_observable(*args, restart=prev)
    for key in ("r", "h", "p", "n"):
        broken = deepcopy(used)
        broken[key][1, 1, 0, 0, 0] += .003
        with pytest.raises(ValueError, match="Cauchy|KMS"):
            obs._frozen(broken, 0, t, t["nodes"], .15)


@pytest.mark.parametrize("name", ["bdd_profile_fine", "bdd_mass_fine", "bdd_mass_node", "bdd_factors"])
def test_resigned_observable_preserving_total(tmp_path, monkeypatch, name):
    args, prev, doc, _, _ = _case(tmp_path, monkeypatch)
    folder = args[-1]
    x = obs._array(folder, name, doc["mode_files"][name], sys.byteorder).copy()
    if name == "bdd_factors":
        x[0, 0] /= 2.
    else:
        x[..., 0] += .001
        x[..., 1] -= .001
    _save(folder, doc, name, x)
    _publish(folder, doc)
    with pytest.raises(ValueError):
        obs.verify_observable(*args, restart=prev)


def test_incompatible_frozen_state(tmp_path, monkeypatch):
    args, prev, _, t, used = _case(tmp_path, monkeypatch)
    src, _ = obs._document(args[1], "summary.toml")
    for patch in ({"transfer": {"correction": True}}, {"transfer": {"stride": 1}}, {"metrics": {"roots": 1}},
                  {"causal": dict(t["causal"], mode="driven")},
                  {"causal": dict(t["causal"], area_refine=True)}):
        with pytest.raises(ValueError, match="midpoint"):
            obs._physical_axes(src, dict(t, **patch), .15)
    changed = deepcopy(used)
    # Сумма n+p и обе линии остаются прежними.
    changed["n"][0, 0, 1, 1, 2] += .003
    changed["p"][0, 0, 1, 1, 2] -= .003
    with pytest.raises(ValueError, match="KMS"):
        obs._frozen(changed, 1, t, t["nodes"], .15)
    args[0].write_bytes(b"synthetic = false\n")
    with pytest.raises(ValueError, match="source or version"):
        obs.verify_observable(*args, restart=prev)


@pytest.mark.parametrize("where", ["seed/bdd_frame.bin", "prev/causal.toml", "free/bdd_used_h.bin",
                                   "obs/bdd_mass_fine.bin"])
def test_inputs_must_survive_entire_replay(tmp_path, monkeypatch, where):
    args, prev, _, _, _ = _case(tmp_path, monkeypatch)
    replay = obs.replay_observable

    def changed(*a, **kwargs):
        result = replay(*a, **kwargs)
        name = tmp_path/where
        name.write_bytes(name.read_bytes()+b"\0")
        return result

    monkeypatch.setattr(obs, "replay_observable", changed)
    with pytest.raises(ValueError, match="changed file"):
        obs.verify_observable(*args, restart=prev)


def test_cli_signed_observable(tmp_path, monkeypatch, capsys):
    args, prev, _, _, _ = _case(tmp_path, monkeypatch, radial=True)
    base = ["qcl-negf-results", "verify-bdd-observable", *map(str, args)]
    monkeypatch.setattr(sys, "argv", [*base, "--restart", str(prev)])
    cli.main()
    value = json.loads(capsys.readouterr().out)
    assert value["kind"] == "bdd_thermal_observable" and value["physical_validation"] == "pending"
    assert value["report"]["radial_order"] == 2 and value["checked_arrays"] == 12
    monkeypatch.setattr(sys, "argv", base)
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 2 and "--restart" in capsys.readouterr().err
    monkeypatch.setattr(sys, "argv", [*base, "--restart", str(prev)])
    output = args[-1]/"bdd_mass_fine.bin"
    output.write_bytes(bytes(output.stat().st_size))
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 2 and "SHA-256" in capsys.readouterr().err


def test_public_contract_requires_exact_parent_and_quadrature(tmp_path, monkeypatch):
    args, prev, doc, t, _ = _case(tmp_path, monkeypatch)
    prior, _ = obs._document(prev, "summary.toml")
    src, _ = obs._document(args[1], "summary.toml")
    hashes = {k: doc[k] for k in ("input_sha256", "source_sha256", "step_sha256", "previous_sha256")}
    for path in (("transfer", "passed"), ("transfer", "correction"), ("transfer", "stride"),
                 ("causal", "verify_transfer")):
        broken = deepcopy(t)
        del broken[path[0]][path[1]]
        with pytest.raises(ValueError, match="free transfer"):
            obs._binding(doc, broken, prior, hashes)
    for key in ("n", "p", "U"):
        broken = deepcopy(prior)
        broken["mode_files"]["bdd_fresh_"+key]["sha256"] = "0"*64
        with pytest.raises(ValueError, match="changed transfer"):
            obs._binding(doc, t, broken, hashes)
    altered = dict(doc["report"], rules=obs._rules(4, (2, 2), (4, 5)))
    with pytest.raises(ValueError, match="unexpected quadrature"):
        obs._layout(src, t, altered)
