"""Связность карточки, паспорта, плана, применённых осей и контрольной точки."""
from copy import deepcopy
import tomllib

import numpy as np
import pytest
import test_equilibrium_bdd_export as sample
from test_equilibrium_bdd_assess import _cli, _program

from qcl_negf_results.equilibrium_bdd_identity import _digest, identities
from qcl_negf_results.equilibrium_bdd_layout import _extended_settings, _layout, _window, verify_layout
from qcl_negf_results.equilibrium_bdd_mesh import refined_faces

exported = sample.exported


def _case(exported, tmp_path):
    root = _program(exported, tmp_path/"source", "1.13.4")
    t = sample._read(root)
    cfg, p = t["configuration"], t["passport"]
    t["dimensions"] = dict(cells=3, energy_nodes=13, rings=2, window_cells=9, window_modes=3, chain_cells=9,
                           rank=3, retained_modes=3, interface_count=0)
    t["identities"] = identities(t)
    given = tomllib.loads((root/"input.toml").read_text())
    measure = sample.eq._measure(cfg, p)
    layout = _layout(cfg, given, p, measure, t["dimensions"])
    t["bdd_layout"] = layout
    moment = np.fromfile(root/"matsubara_moment.bin", dtype=float)
    t["bdd_applied"] = dict(rank=3, periods=3, maximum_mode_loss=p["projection_loss"], order=16, nangle=4,
                            active_la=[0, 1], la_groups=2, moment=moment,
                            window=_window(t, measure, layout["axes"]))
    raw = (root/"bdd_checkpoint.toml").read_bytes()
    raw += sample._toml({k: t[k] for k in ("bdd_layout", "bdd_applied", "identities")})
    (root/"bdd_checkpoint.toml").write_bytes(raw)
    t["matsubara"]["continuation"]["checkpoint_sha256"] = sample._sha(raw)
    (root/"summary.toml").write_bytes(sample._toml(t))
    return root, sample._read(root), given, measure, dict(matsubara_moment=moment)


def test_spatial_axes_and_effective_limits_v2(exported, tmp_path):
    _, t, given, measure, files = _case(exported, tmp_path)
    layout, p = t["bdd_layout"], t["passport"]
    _extended_settings(layout, t["configuration"], given, p)
    with pytest.raises(ValueError, match="spatial_axes"):
        verify_layout(t, given, measure, files)
    z = np.asarray(p["faces_nm"])/(p["L0_m"]*1e9)
    layout.update(centres_L0=((z[1:]+z[:-1])/2).tolist(), widths_L0=np.diff(z).tolist())
    assert verify_layout(t, given, measure, files)["schema"] == "qcl-negf-bdd-layout/v2"
    for key in ("centres_L0", "widths_L0"):
        altered = deepcopy(t)
        altered["bdd_layout"][key][0] += .01
        with pytest.raises(ValueError, match=key):
            verify_layout(altered, given, measure, files)
    for key in ("kmax_nm_inv", "la_cutoff_meV", "donor_center_nm", "field_steps", "poisson_tolerance"):
        altered = deepcopy(t)
        altered["bdd_layout"]["settings"][key]["applied"] = -1
        with pytest.raises(ValueError, match=key):
            verify_layout(altered, given, measure, files)


def test_plan_and_restart(exported, tmp_path, monkeypatch, capsys):
    root, t, given, measure, files = _case(exported, tmp_path)
    card = root/"input.toml"
    check = tmp_path/"check.toml"
    plan = deepcopy(t)
    plan["process"] = "checked"
    for key in ("bdd_applied", "matsubara", "mode_files"):
        del plan[key]
    del plan["passport"]["projection_loss"]
    for key in ("emission", "absorption", "active"):
        del plan["passport"]["acoustic"][key]
    check.write_bytes(sample._toml(plan))
    report = _cli(monkeypatch, capsys, "verify-bdd-plan", card, check)["bdd_layout"]
    assert report["planned"] and report["dimensions"]["energy_nodes"] == 13
    assert report["working_nodes"] == t["matsubara"]["continuation"]["rule"]["length"]
    replay = tmp_path/"replay"
    sample._resume(root, replay)
    verified = _cli(monkeypatch, capsys, "verify-equilibrium", card, replay, "--restart", root)
    assert verified["continuation"]["restart_origin_checked"]
    assert verified["bdd_layout"]["identities"] == report["identities"]
    assert not verified["bdd_layout"]["planned"] and verified["bdd_layout"]["mass_guard"] > report["pad"]
    for key in ("bdd_applied", "bdd_layout", "identities"):
        bad = t.copy()
        del bad[key]
        with pytest.raises(ValueError, match="BDD layout fields"):
            verify_layout(bad, given, measure, files)
    for path in ("identities.algorithm", "identities.model", "identities.implementation", "identities.input",
                 "bdd_layout.schema", "bdd_layout.axes.k_prime.weights.0", "bdd_layout.axes.energy.grid_weights.3",
                 "bdd_layout.settings.la_order.source", "bdd_layout.settings.working_nodes.applied",
                 "bdd_layout.axes.la.gauss.nodes.1", "bdd_layout.axes.imaginary.control_indices.1",
                 "bdd_layout.channels.LO.longitudinal", "bdd_layout.interfaces_nm.1",
                 "bdd_applied.window.lines.1.left.0", "bdd_applied.window.mass.edges.1",
                 "bdd_applied.window.working.height", "bdd_applied.moment.2"):
        bad = deepcopy(t)
        obj = bad
        fields = [int(x) if x.isdigit() else x for x in path.split(".")]
        for k in fields[:-1]:
            obj = obj[k]
        obj[fields[-1]] = "bad" if isinstance(obj[fields[-1]], str) else -11.
        with pytest.raises(ValueError, match=fields[0]):
            verify_layout(bad, given, measure, files)
    # Правка настройки в исходной сводке с новой ссылкой SHA в рестарте.
    t["bdd_layout"]["settings"]["rank"]["source"] = "default"
    raw = sample._toml(t)
    (root/"summary.toml").write_bytes(raw)
    amended = sample._read(replay)
    amended["restart_sha256"] = sample._sha(raw)
    (replay/"summary.toml").write_bytes(sample._toml(amended))
    with pytest.raises(ValueError, match="restart bdd_layout"):
        sample._verify(replay, restart=root)


def test_nested_geometry():
    cfg = dict(cells=[2, 2, 2], donor_center_nm=3., bdd_refinement=dict(
        interface_levels=1, donor_levels=1, max_cells=6))
    p = dict(faces_nm=[0., 1., 2., 3., 4., 5., 6.], refinement=dict(
        base_cells=[1, 1, 1], base_nz=3, uniform_levels=0, interface_levels=1, donor_levels=1,
        donor_center_nm=3., parent=[1, 1, 2, 2, 3, 3]))
    edges = np.array([0., 2., 4., 6.])
    # Шов делит крайние ячейки, лист — среднюю. Попадание двух целей в
    # одну и ту же ячейку не должно добавлять ещё одно деление.
    jumps = np.array([0., 2.])
    assert np.array_equal(refined_faces(cfg, p, edges, jumps, 1.e-14), p["faces_nm"])
    p["refinement"]["parent"][1] = 2
    with pytest.raises(ValueError, match="refinement recipe"):
        refined_faces(cfg, p, edges, jumps, 1.e-14)


def test_julia_implementation_digest():
    # Образец TOML.print(sorted=true), включающий порядок секций, массив и числа с экспонентой.
    raw = b'x = [1.0e-8, 1.0, 1.0e6]\n\n[a.b]\nlabel = "nm"\n\n    [[a.b.c]]\n    n = 1\n    [[a.b.c]]\n    n = 2\n'
    assert _digest(tomllib.loads(raw.decode())) == sample._sha(raw)


def test_adaptive_plan_and_history(exported, tmp_path):
    from qcl_negf_results.equilibrium_bdd_layout import _expect
    from qcl_negf_results.equilibrium_bdd_quadrature import _history, _rules, verify_quadrature

    _, t, _, _, _ = _case(exported, tmp_path)
    cfg, layout = t["configuration"], t["bdd_layout"]
    cfg["bdd_quadrature"] = dict(controls=dict(ifr=dict(initial=4, maximum=8)))
    t["passport"]["acoustic"]["workers"] = 1
    options = dict(rank=3, max_bytes=2**63-1, vertex="point", nangle=4, order=16, phase_limit=8.,
                   workers=1, roughness="gaussian", lo_longitudinal="continuum", impurity_radial="node",
                   grid="standard", atol=1e-12, rtol=1e-6, max_depth=2, impurity_order=24, **cfg["bdd_quadrature"])
    rules = _rules(options, cfg)
    layout.update(centres_L0=[.5, 1.5, 2.5], widths_L0=[1., 1., 1.])
    axes = layout["axes"]
    arrays = dict(energy=axes["energy"]["nodes"], radial=axes["k"]["nodes"], weights=axes["k"]["weights"],
                  positions=layout["centres_L0"], widths=layout["widths_L0"])
    hashes = {k: sample._sha(np.asarray(v, dtype="<f8").tobytes()) for k, v in arrays.items()}
    plan = layout["quadrature"] = dict(options=options, controls=rules, axes=dict(qmax=0., **hashes),
        rank=3, nz=3, nk=2, ne=13, step=axes["la"]["step"], stride=3, cutoff_meV=cfg["la_cutoff_meV"],
        groups=2, max_bytes=2**63-1, bytes=dict(static=10, acoustic=20, imaginary=30, required_bytes=60),
        required_bytes=60, fits=True)
    assert verify_quadrature(t, planned=True, expect=_expect)["unchecked_source_digests"] == []
    layout["widths_L0"][0] += 1.e-14
    with pytest.raises(ValueError, match="digest widths"):
        verify_quadrature(t, planned=True, expect=_expect)
    with pytest.raises(ValueError, match="continuum"):
        _rules(dict(options, controls={"lo_qz": {}}), cfg)
    first = dict(absolute=.1, relative=.1, ratio=3., weighted_sum=.3, incoming=1, outgoing=2, group=0, passed=False)
    final = dict(first, ratio=.2, passed=True)
    row = dict(orders=dict(ifr=4), depths=dict(ifr=0), checks=dict(ifr=first))
    last = dict(orders=dict(ifr=8), depths=dict(ifr=1), checks=dict(ifr=final))
    q = dict(static=[row, last])
    assert _history(q, plan, rules, "static", ["ifr"]) == ({"ifr": 8}, {"ifr": 1}, {"ifr": final})
    last["orders"]["ifr"] = 6
    with pytest.raises(ValueError, match="static row 1"):
        _history(q, plan, rules, "static", ["ifr"])
    q["static"].pop()
    with pytest.raises(ValueError, match="quadrature stop"):
        _history(q, plan, rules, "static", ["ifr"])
    first["passed"] = True
    with pytest.raises(ValueError, match="quadrature error"):
        _history(q, plan, rules, "static", ["ifr"])


def test_diagnostic_seal_is_measurement_only(exported, tmp_path):
    from qcl_negf_results.equilibrium_bdd_checkpoint import checkpoint

    root, t, _, _, _ = _case(exported, tmp_path)
    f = t["matsubara"]["continuation"]
    f.update(checkpoint=False, status="budget")
    del f["checkpoint_sha256"]
    path = root/"bdd_checkpoint.toml"
    seal = tomllib.loads(path.read_text())
    path.unlink()
    files = {k: v for k, v in t["mode_files"].items() if not k.startswith("bdd_prepared_")}
    seal["files"] = {k: v for k, v in files.items() if not k.startswith("bdd_fresh_")}
    for scope in ("measurement_only", "restart"):
        raw = sample._toml(dict(seal, scope=scope))
        (root/"bdd_diagnostic.toml").write_bytes(raw)
        f["diagnostic_sha256"] = sample._sha(raw)
        args = root, t, t["configuration"], files, None
        if scope == "measurement_only":
            assert checkpoint(*args)["scope"] == scope
        else:
            with pytest.raises(ValueError, match="diagnostic contents"):
                checkpoint(*args)
    f["checkpoint"] = True
    with pytest.raises(ValueError, match="diagnostic scope"):
        checkpoint(*args)
