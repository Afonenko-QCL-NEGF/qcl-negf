"""Синтетический экспорт трёх изолированных уровней с упругой Σ=κG.

Известная причинная ветвь квадратного уравнения на обеих линиях.
Параметры выбраны только для теста, промежуточные записи моделируют
переходы между режимами. Поле не относится к физическим сериям.
"""
import hashlib
import json
import math
import shutil
import sys
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pytest
from test_equilibrium_bdd_replay import _fixture
from test_equilibrium_matsubara import _check_data, _model, _save

from qcl_negf_results import cli
from qcl_negf_results import equilibrium as eq
from qcl_negf_results import equilibrium_matsubara as m
from qcl_negf_results.equilibrium_bdd_chain import field_chain
from qcl_negf_results.equilibrium_bdd_checkpoint import checkpoint
from qcl_negf_results.equilibrium_bdd_direct import field_fresh
from qcl_negf_results.equilibrium_bdd_field import field_options
from qcl_negf_results.equilibrium_bdd_replay import _matrices
from qcl_negf_results.equilibrium_bdd_zero import _bridge, _lower_only, replay_zero
from qcl_negf_results.equilibrium_contour import contour_mesh
from qcl_negf_results.equilibrium_matsubara_sources import _replay


def _toml(d):
    def item(v):
        if isinstance(v, dict):
            return "{"+", ".join(f"{key}={item(x)}" for key, x in v.items())+"}"
        if isinstance(v, (list, tuple, np.ndarray)):
            return "["+", ".join(map(item, v))+"]"
        if isinstance(v, np.generic):
            v = v.item()
        return json.dumps(v, allow_nan=False)
    return "".join(f"{key}={item(v)}\n" for key, v in d.items()).encode()


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _card(root, cfg, p, kt, gauss, impurity_radial):
    # Толщина ячейки равна L0, суммарный вес колец равен 0,01.
    cfg.update(schema="qcl-negf-equilibrium/v1", study="study.toml", fft=False, mix=.5, poisson_mix=1.,
               cells=[1, 1, 1], rings=2, seed_meV=.1, qz_nodes=3, qmax_nm_inv=1.,
               kmax_nm_inv=math.sqrt(.01*math.pi), roughness="gaussian",
               donor_center_nm=13/3, lo_steps=3, energy_lo_min=-2, energy_lo_max=2,
               la_nangle=4, la_vertex="point", la_cutoff_meV=p["lo_meV"]/3,
               max_dress=16, matsubara_contour=True, field_steps=10, field_stride=1)
    if gauss is not None:
        edges, orders, nodes, weights = gauss
        cfg.update(rings=sum(orders), gauss_edges=edges, gauss_orders=orders, angles=64, la_nangle=32)
    if impurity_radial is not None:
        p["impurity_radial"] = cfg["impurity_radial"] = impurity_radial
    data = _toml(cfg)
    (root/"input.toml").write_bytes(data)
    cfg.update(field_kinetics="direct", field_audit_period=1)
    (root/"study.toml").write_bytes(b"")
    phys = p["resolved_physics"]
    raw = phys["physical"]
    temperature = str(p["lattice_K"])+" K"
    raw.update(ionization_fraction=1., spin_degeneracy=2, lattice_temperature=temperature,
               lo_temperature=temperature, lo_phonon_energy=str(p["lo_meV"]*1e-3)+" eV",
               reference_energy="0 eV", donor_sheet_density=str(p["sheet_cm2"]*1e4)+" m^-2",
               voltage_per_period="0 V", impurity_screening_wavenumber="1e20 nm^-1",
               lo_screening_wavenumber="0.5 nm^-1", interfaces=["0 m", "2e-9 m", "4e-9 m"],
               high_frequency_relative_permittivity=12., acoustic_deformation_potential="1e-15 eV",
               interface_roughness_height="0 m", alloy_potential="5 eV")
    raw["layers"] = [dict(raw["layers"][0], thickness="2e-9 m", longitudinal_relative_mass=1e20,
                          transverse_relative_mass=1e20, doped=(i > 0)) for i in range(3)]
    p.update(cells=cfg["cells"], interfaces_nm=[0., 2., 4.], required_faces_nm=p["faces_nm"],
             donor_cells_cm2=[0., p["sheet_cm2"]/3, 2*p["sheet_cm2"]/3],
             q_s_nm_inv=1e20, k_nm_inv=[0., cfg["kmax_nm_inv"]], radial_weights=[.0025, .0075],
             study_sha256=_sha(b""), device_sha256="1"*64, author_inputs=[dict(sha256="1"*64)],
             error_nm=0., tolerance_nm=96*np.finfo(float).eps, lo_K=p["lattice_K"], causal_anchor="zero",
             screening_model="fixed", donor_center_nm=13/3, donor_centroid_nm=13/3, radial_method="annular",
             energy_meV=p["lo_meV"]*np.arange(-6, 7)/3, width_meV=p["lo_meV"]/3)
    if gauss is not None:
        p.update(radial_method="gauss_k_squared", k_nm_inv=(cfg["kmax_nm_inv"]*np.sqrt(nodes)).tolist(),
                 radial_weights=(.01*weights).tolist())
    u, _ = m._poisson(p, np.zeros(3), np.full(3, 1/3))
    for value, layer in zip(u, raw["layers"], strict=True):
        layer["conduction_band_edge"] = f"{-value*p['E0_eV']} eV"
    phys.update(scales=dict(energy=".2 eV", length="2e-9 m"),
                physical_models=dict(screening_temperature_K=p["lattice_K"],
                                     screening="fixed", lo_population="thermal"),
                scattering=dict(acoustic_phonon=True, alloy_disorder=True, interface_roughness=True,
                                ionized_impurity=True, lo_phonon=True))
    ac = p["acoustic"]
    x = ac["cutoff"]/kt
    em = -.5*x/math.expm1(-x)
    ac.update(temperature_K=p["lattice_K"], elastic=False, step=ac["cutoff"], nangle=cfg["la_nangle"],
              cutoff_meV=p["width_meV"], kT=kt, emission=[.5, em], absorption=[.5, em*math.exp(-x)])
    return data, u


def _model_bdd(root, *, gauss=None, impurity_radial=None, contour_span=None):
    t, cfg, _, files, _ = _model(root)
    b, p = t["matsubara"], t["passport"]
    if contour_span is not None:
        p["bdd_contour_span"] = cfg["bdd_contour_span"] = contour_span
    kt = b["kT"]
    data, u = _card(root, cfg, p, kt, gauss, impurity_radial)
    measure = eq._measure(cfg, p)
    b["history"][0]["mu"] = 0.
    n, pad, stride, first, h, _, _ = contour_mesh(t, measure)
    # В пределе большой массы, сильного экранирования и нулевой полярности
    # все кольца рассеиваются на одном локальном сплавном потенциале.
    kappa = .01*4e-29/(2e-9)**3*(5./.2)**2*.25*.75

    def g(z):
        edge = 2*math.sqrt(kappa)
        return 2/(z+np.sqrt(z-edge+0j)*np.sqrt(z+edge+0j))

    eye = np.eye(3)[:, :, None, None]*np.ones(cfg["rings"])

    def blocks(v):
        return eye*v[:, None]

    _, d, links, ends = m._bdd(p, measure)
    ix = np.array(b["indices"])
    control = m._control_indices(ix)
    green = blocks(g(1j*np.asarray(b["omega"])))
    cg = blocks(g(1j*(2*control+1)*math.pi*kt))
    a = green.transpose(3, 2, 0, 1)
    # Крошечное LA сохраняем и проверяем отдельно от доминирующих упругих членов.
    source = dict(_replay(p, cfg, measure, np.eye(3), a, a, ix, ix, kt))
    stack = np.stack([source[name].transpose(2, 3, 1, 0) for name in eq._CHANNELS], axis=-1)
    np.testing.assert_allclose(stack.sum(-1), kappa*green, atol=1e-14)
    files.update(bdd_diagonal=d, bdd_links=links, matsubara_previous_G=green,
                 matsubara_G=green, matsubara_used=stack, matsubara_fresh=stack)
    low = m._minimum(green)
    b["dyson_check"].update(min_G=low, min_S=m._minimum(stack.sum(-1)))
    start = dict(b["history"][0], mu=0.)
    free = dict(start, r_sigma=0., channel_residuals=[0.]*5, r_green=0., min_S=0., min_G=low,
                r_P=0., delta_U=0., mean_U=0., action="free")
    _, initial = m._poisson(p, np.zeros(3), b["profile"])
    move = dict(free, step=2, action="poisson", r_P=initial["r_P"], U=[0.]*3, next_U=u,
                profile=b["profile"], raw_profile=b["profile"], delta_U=max(abs(u)))
    b.update(hop=ends[0], left=ends[1], right=ends[2], bare_mu=0., status="converged", free_count=8,
             history=[start, move]+[dict(free, step=i+3, free_count=i) for i in range(9)],
             control=dict(indices=control.tolist(), check=_check_data(ix, kt, True)[0], r_green=0.,
                          r_sigma=0., r_new=0., r_anchor=0., channel_residuals=[0.]*5, min_S=0.,
                          min_G=m._minimum(cg), passed=True))
    rules = []
    by_ring = np.repeat(np.asarray(p["radial_weights"])/.03, 3).tolist()
    for i, (phi, y, offset) in enumerate(((.5, 5.75, 144), (0., 5.25, 136)), 1):
        z = (np.arange(first-pad, first+n+pad)+phi+1j*y)*h
        q = blocks(g(z[pad:-pad]))
        s = kappa*q
        for key in ("used", "fresh", "previous"):
            files[f"contour_{i}_{key}"] = q if key == "previous" else s
        row = dict(min_S=m._minimum(s), min_G=-max((1/z).imag), r_sigma=0., r_green=0.)
        rows = [dict(row, step=j+1, free_count=j) for j in range(9)]
        rules.append(dict(first=first, length=n, pad=pad, step=h, phase=phi, y=y, cut=(first+offset)*h,
                          tau=4*h, by_ring=by_ring, profile=[1/3]*3, profile_L1=0., number=1.,
                          mean_U=0., delta_U=0., r_P=0., history=rows, free_count=8, passed=True))
    b["contour"] = dict(rules=rules, profile_L1=0., passed=True)
    rule = {key: rules[0][key] for key in ("first", "length", "pad", "step", "phase", "y", "cut", "tau")}
    x = (np.arange(first, first+n)+.5)*h
    files["bdd_lower"] = blocks(kappa*g(x))
    lower = [dict(step=i, r_sigma=0., r_green=float(i == 1), minimum_S=0., minimum_G=0., fraction=1.,
                  mode="prepare" if i <= 2 else "free", free_count=max(0, i-2)) for i in range(1, 11)]
    bridge = dict(stage="bridge", kms=0., residual=0., number=1., profile_L1=0., minimum_psd=0.,
                  maximum_current=0., r_P=0., mean=0., delta_U=0., passed=True)
    b["continuation"] = dict(mu=0., potential=u, rule=rule, shift=stride, voltage=stride*h,
                             voltage_mV=stride*h*200, stride=1, physical_validation="pending",
                             axes="rank,rank,energy,ring", closure="paired_cauchy",
                             measure="g_s radial step/(2pi), densities per donor sheet, A/cm2, W/cm2",
                             lower=dict(history=lower, free_count=8, passed=True), bridge=bridge,
                             status="stationary", resume=False, checkpoint=True, free_count=8)
    uid = {"core": "25d1ffa8-5cfa-41e3-b02e-8fca5bf51027", "runner": "5a147728-d76f-4a23-a474-c91379216907"}
    identity = {k: dict(version="0.2.0", uuid=v, source_tree_sha256="2"*64) for k, v in uid.items()}
    t.update(process="completed", construction_converged=True, configuration=cfg,
             source_identity=identity, input_sha256=_sha(data), mu_meV=0., mu_absolute_meV=0.,
             hartree_meV=u*200., discrete_stationary=True, discrete_residual_limit=1e-8,
             energy_origin="energy_meV and mu_meV relative to Eref_eV, history in E0_eV",
             axis_convention="rank,rank,frequency,ring,channel",
             measure="g_s times radial k dk/(2π), Matsubara moment, dimensionless E/E0 and k L0",
             execution_options=dict(spectral_scatter=False, packed_vertices=False,
                                    packed_kinetics=False, poisson_interval=0))
    return t, cfg, measure, files, g, kappa


def _state(t, cfg, measure, files, g, kappa):
    b = t["matsubara"]
    field = b["continuation"]
    rule, kt, u0 = field["rule"], b["kT"], field["potential"]
    n, h = rule["length"], rule["step"]
    x = (rule["first"]+np.arange(n)+rule["phase"])*h
    y = x+1j*rule["y"]*h
    fy = 1/(1+np.exp((rule["cut"]-y)/rule["tau"]))/(1+np.exp(y/kt))
    u = u0.copy()
    for _ in range(32):
        delta = u-u0+field["voltage"]*np.array([1/3, 0., -1/3])
        profile = -2*(g(y-delta[:, None])@fy).imag*h/(3*math.pi)
        du, _ = m._poisson(t["passport"], u, profile)
        if max(abs(du)) < 1e-16:
            break
        u += du
    assert max(abs(du)) < 1e-16

    def sigma(z):
        eye = np.eye(3)[:, :, None, None]*np.ones(cfg["rings"])
        return eye*(kappa*g(z-delta[:, None]))[:, None, :, None]

    width = -2*sigma(x).imag
    used = dict(U=u, h=sigma(y), r=sigma(x).real.astype(complex),
                n=(width/(1+np.exp(x/kt))[:, None]).astype(complex),
                p=(width/(1+np.exp(-x/kt))[:, None]).astype(complex))
    green, _ = field_chain(t, cfg, measure, files, lower=files["bdd_lower"], used=used, fresh=used)
    actual = field_fresh(t, cfg, measure, files, **green)
    fresh = {key: actual[key].transpose(2, 3, 1, 0) for key in "rnph"}
    fresh["U"] = u
    for name in "rnph":
        np.testing.assert_allclose(used[name], fresh[name], rtol=0., atol=1e-14)
    _, report = field_chain(t, cfg, measure, files, lower=files["bdd_lower"], used=used, fresh=fresh)
    _, _, residuals, _ = _matrices(used, fresh, actual, measure[3], field, kt)
    charge, currents = report["charge"], report["currents"]
    _, a = m._poisson(t["passport"], u, charge["profile"])
    gauss = dict(r_P=a["r_P"], mean=a["mean"], delta_U=a["delta_U"], linear=a["r_P"],
                 neutrality=a["neutrality"])
    number = {name: charge[name] for name in ("number", "direct_number", "direct_difference")}
    row = dict(**residuals, r_green=0., r_l=0., r_u=0., jump_error=actual["jump_error"],
               boundary=actual["boundary"], current=currents["current"][0], **currents["balance"],
               **gauss, **number, before=charge["number"]-1, amount=0., mode="prepare", free_count=0)
    prediction = dict(refresh=False, joint=False, spectral=0., coeff=[1.], peak=1., clipped=0, amount=0.)
    history = [row | dict(step=1, r_green=1., r_l=1., r_u=1., prediction=prediction), dict(row, step=2)]
    history.extend(row | dict(mode="free", step=i+2, free_count=i, check=report["check"]) for i in range(1, 9))
    field.update(history=history, charge=charge, currents=currents, gauss=gauss)
    for name, state in (("prepared", used), ("used", used), ("fresh", fresh)):
        files.update({f"bdd_{name}_{key}": np.asfortranarray(value) for key, value in state.items()})


def _publish(root, t, files):
    f = t["matsubara"]["continuation"]
    for name, value in files.items():
        _save(root, t, name, value)
    f["checkpoint_sha256"] = _seal(root, t)
    # При установленном размере этой цепи известна точная заявка на место.
    env = t["environment"] = dict(source_dump_bytes=0, matsubara_storage={"memory": 1},
                                  julia_threads=1, required_memory_bytes=2**30, required_disk_bytes=2**28)
    n, nk = f["rule"]["length"], t["configuration"]["rings"]
    history = 8192*10+1024*16+128*(3*nk+n)
    factor = 16*nk*(3*(9*nk-1)+1)*n
    memory = factor+16*(n+12+4)*25+16*nk*(n+12)*(24+72*9+24)+2*history+256*2**20
    disk = 13*16*nk*9*n+24*3+2*history
    env["field_storage"] = dict(memory=memory, disk=disk)
    (root/"summary.toml").write_bytes(_toml(t))


def _seal(root, t):
    b = t["matsubara"]
    f = b["continuation"]
    seal = {k: f[k] for k in ("mu", "potential", "rule", "shift", "stride", "closure", "lower")}
    seal["files"] = {name: v for name, v in t["mode_files"].items() if not name.startswith(("bdd_used_", "bdd_fresh_"))}
    seal["thermal"] = {k: v for k, v in b.items() if k != "continuation"}
    seal.update(input=t["input_sha256"], source=t["source_identity"])
    raw = _toml(seal)
    (root/"bdd_checkpoint.toml").write_bytes(raw)
    return _sha(raw)


def _resume(root, target):
    shutil.copytree(root, target, dirs_exist_ok=True)
    data = (root/"summary.toml").read_bytes()
    t = tomllib.loads(data.decode())
    t["restart_sha256"] = _sha(data)
    f = t["matsubara"]["continuation"]
    old = f["history"]
    first = old[1] | dict(mode="replay", step=1, r_green=1., r_l=1., r_u=1.)
    f.update(resume=True, history=[first]+[dict(r, step=r["step"]-1) for r in old[2:]])
    (target/"summary.toml").write_bytes(_toml(t))


@pytest.fixture(scope="module")
def exported(tmp_path_factory):
    root = tmp_path_factory.mktemp("analytic")
    args = _model_bdd(root)
    t, _, _, files, *_ = args
    _state(*args)
    _publish(root, t, files)
    return root


def _read(root):
    return tomllib.loads((root/"summary.toml").read_text())


def _verify(root, **kwargs):
    return eq.verify_equilibrium(root/"input.toml", root, **kwargs)


@pytest.fixture
def trial(tmp_path):
    with TemporaryDirectory(dir=tmp_path) as folder:
        yield Path(folder)


def test_cli_and_eight_repeated_free_steps(exported, trial, monkeypatch, capsys):
    for root in (exported, trial):
        argv = ["results", "verify-equilibrium", str(root/"input.toml"), str(root)]
        if root == trial:
            _resume(exported, root)
            argv.extend(("--restart", str(exported)))
        monkeypatch.setattr(sys, "argv", argv)
        cli.main()
        result = json.loads(capsys.readouterr().out)
        f = result["continuation"]
        assert result["status"] == "converged" and f["status"] == "stationary"
        assert result["physical_validation"] == f["physical_validation"] == "pending"
        assert result["discrete_stationary"] and f["numerical_tail_passed"]
        assert f["free_count"] == f["numerical_free_count"] == 8
        assert f["last_free_step"]["agrees"] and f["first_imbalance"] is None
        assert f["zero_replay"]["lower"]["r_sigma"] < 1e-12
        assert f["zero_replay"]["bridge"]["residual"] < 1e-12
        assert f["prepared"]["mode"] == ("replay" if f["resume"] else "prepare")
        assert f["prepared"]["step"] == (1 if f["resume"] else 2)
        assert f["replay"]["r_sigma"] < 1e-12 and f["replay"]["checked_blocks"] == 1764
        assert f["replay"]["check"]["r_K_n"] < 1e-12
        assert f["replay"]["charge"]["direct_difference"] > 1e-5
        assert f["screen"]["verdict"] == "rejected" and "profile_L1" in f["screen"]["failed"]
        assert "comparison_record" not in result and "comparison_toolchain" in result["open_checks"]
        assert "field_charge_profile" in result["open_checks"]
        assert "restart_source" not in result["open_checks"]
        if root == trial:
            assert f["restart_origin_checked"] and f["replay_row_compared"] and f["repeated_free_steps"] == 8
    without_original = _verify(trial)
    assert not without_original["continuation"]["restart_origin_checked"]
    assert "restart_source" in without_original["open_checks"]


def test_compare_real_exports_and_refuse_changed_record(exported, trial, monkeypatch, capsys):
    a, b = trial/"cold", trial/"warm"
    shutil.copytree(exported, a)
    original = _read(a)
    original["toolchain"] = dict(julia_version="1.13.5", julia_threads=1)
    (a/"summary.toml").write_bytes(_toml(original))
    _resume(a, b)
    first, second = trial/"cold.json", trial/"warm.json"
    first.write_text(json.dumps(_verify(a), allow_nan=False))
    restored = _verify(b, restart=a)
    second.write_text(json.dumps(restored, allow_nan=False))
    monkeypatch.setattr(sys, "argv", ["results", "compare-bdd", str(first), str(second)])
    cli.main()
    value = json.loads(capsys.readouterr().out)
    assert value["kind"] == "restart" and value["diagnostic_only"] and value["comparable"]
    assert value["differences"]["profile"]["common_cells_L1_N0"] == 0.
    restored["comparison_record"]["observation"]["current"]["current"][0] += .2
    second.write_text(json.dumps(restored, allow_nan=False))
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 2 and "changed record" in capsys.readouterr().err


@pytest.mark.parametrize("mode,gauss", [("node", False), ("cell_pair", False), ("cell_pair", True)])
def test_impurity_rule_public_restart_and_relabelled_matrices(trial, mode, gauss):
    source, target = trial/"source", trial/"target"
    source.mkdir()
    panels = None
    if gauss:
        nodes = .5*(1+np.array([-1., 1.])/math.sqrt(3))
        panels = ([0., 1.], [2], nodes, np.array([.5, .5]))
    args = _model_bdd(source, gauss=panels, impurity_radial=mode)
    t, _, _, files, *_ = args
    _state(*args)
    _publish(source, t, files)
    _resume(source, target)
    for data in (_verify(source), _verify(target, restart=source)):
        assert data["operator"]["impurity_radial"] == mode
        assert data["operator"]["channel_residuals"]["impurity"] < 1e-12
        field = data["continuation"]
        assert field["replay"]["checked_blocks"] == 2*882 and field["numerical_free_count"] == 8
        assert field["physical_validation"] == "pending"
    assert field["restart_origin_checked"] and field["repeated_free_steps"] == 8

    # Паспорт исходного состояния изменён, SHA-256 исходной сводки
    # в повторе обновлён. Совпадения хеша не хватает для проверки смысла.
    other = "node" if mode == "cell_pair" else "cell_pair"
    t["passport"]["impurity_radial"] = other
    raw = _toml(t)
    (source/"summary.toml").write_bytes(raw)
    repeat = _read(target)
    repeat["restart_sha256"] = _sha(raw)
    (target/"summary.toml").write_bytes(_toml(repeat))
    with pytest.raises(ValueError, match="impurity radial rule"):
        _verify(target, restart=source)

    # Вход, паспорт и контрольная точка теперь согласованы между собой,
    # но матрицы Σ на старой мере должны дать отказ по слабому каналу II.
    card = source/"input.toml"
    options = tomllib.loads(card.read_text())
    options["impurity_radial"] = t["configuration"]["impurity_radial"] = other
    card.write_bytes(_toml(options))
    t["input_sha256"] = _sha(card.read_bytes())
    t["matsubara"]["continuation"]["checkpoint_sha256"] = _seal(source, t)
    (source/"summary.toml").write_bytes(_toml(t))
    with pytest.raises(ValueError, match="Matsubara fresh impurity"):
        _verify(source)


def test_public_complex_energy_and_same_rule_across_restart(exported, trial):
    # Для трёх разобщённых уровней обе формулы дают нулевой поток.
    # Даже здесь нельзя менять смысл поля при повторе той же выгрузки.
    source, target = trial/"source", trial/"target"
    shutil.copytree(exported, source)
    t = _read(source)
    f = t["matsubara"]["continuation"]
    bdd, flux = (f["currents"][k] for k in ("current", "flux"))
    f["flux_rule"] = "complex-energy-v1"
    width = f["rule"]["length"]+2*f["rule"]["pad"]
    poles = len(t["matsubara"]["indices"])
    size = 16*(7*width**2+4*width*poles+9*(8*width+poles))
    with pytest.raises(ValueError, match="field storage"):
        _files(source, t)
    t["environment"]["field_storage"]["memory"] += size
    f["vertex"] = dict(first_end=[0.]*3, second_end=[0.]*3, cells=[0.]*3,
                       correction=[0.]*4, bdd=bdd, current=bdd, spread=max(bdd)-min(bdd),
                       projection_error=1e-15)
    f["vertex_power"] = dict(first_end=[0.]*3, second_end=[0.]*3, cells=[0.]*3, bath=[0.]*3,
                             correction=[0.]*4, bdd=flux, flux=flux, continuity_L1=0.,
                             work_bdd=0., work_correction=0., work_total=0., hartree_bdd=0.,
                             hartree_correction=0., hartree_total=0., projection_error=1e-15)
    (source/"summary.toml").write_bytes(_toml(t))
    _resume(source, target)
    field = _verify(target, restart=source)["continuation"]
    assert field["flux_rule"] == "complex-energy-v1"
    assert field["replay"]["flux_audit"]["complex_energy"]
    assert field["vertex_power"]["independent_replay"]
    assert max(field["vertex_power"]["errors_W_cm2"].values()) < 1e-9
    assert max(field["repeated_power_errors_W_cm2"].values()) == 0.
    t = _read(target)
    del t["matsubara"]["continuation"]["vertex_power"]
    (target/"summary.toml").write_bytes(_toml(t))
    with pytest.raises(ValueError, match="restart power availability"):
        _verify(target, restart=source)
    del t["matsubara"]["continuation"]["flux_rule"]
    t["environment"]["field_storage"]["memory"] -= size
    (target/"summary.toml").write_bytes(_toml(t))
    with pytest.raises(ValueError, match="restart flux_rule"):
        _verify(target, restart=source)
    # Подмена второго конца с нулевым следом. При согласованном
    # пересчёте граней и среды сохраняется даже невязка непрерывности.
    t = _read(source)
    v = t["matsubara"]["continuation"]["vertex_power"]
    v["second_end"] = [.002, -.002, 0.]
    v["cells"] = [.001, -.001, 0.]
    v["bath"] = [-.001, .001, 0.]
    v["correction"] = [0., -.001, 0., 0.]
    v["flux"] = (np.array(v["bdd"])+v["correction"]).tolist()
    assert abs(np.diff(v["flux"])-v["bath"]).sum() < 1e-14
    (source/"summary.toml").write_bytes(_toml(t))
    with pytest.raises(ValueError, match="vertex power second_end"):
        _verify(source)


@pytest.mark.parametrize("kind", ["unbalanced", "drift", "budget", "zero_budget", "blocked_zero", "inconsistent_zero"])
def test_other_reported_statuses(exported, trial, kind):
    shutil.copytree(exported, trial, dirs_exist_ok=True)
    t = _read(trial)
    b = t["matsubara"]
    f = b["continuation"]
    if kind == "inconsistent_zero":
        # Добавка ширины мала в норме Σ нижней линии, но уже заметна
        # относительно каждой из двух кинетик и в интеграле профиля.
        cfg = t["configuration"]
        measure = eq._measure(cfg, t["passport"])
        files = _files(trial, t)
        files["bdd_lower"] = files["bdd_lower"]-2e-9j*np.eye(3)[:, :, None, None]
        lower, bridge, _ = _bridge(t, cfg, measure, files)
        assert lower["r_sigma"] < 1e-8 < bridge["residual"]
        f["lower"]["history"][-1].update(lower)
        _save(trial, t, "bdd_lower", files["bdd_lower"])
        del files
    t["discrete_stationary"] = False
    f["status"] = kind
    f["free_count"] = 0
    if kind == "unbalanced":
        # Отказ тока на первом свободном шаге. Последних семи для stationary мало.
        f["history"][2]["spread"] = .051
        for i, row in enumerate(f["history"][2:]):
            row["free_count"] = i
        f["free_count"] = 7
    elif kind == "drift":
        f["history"][-1].update(r_green=1.1e-8, free_count=0)
    elif kind == "budget":
        path = trial/"input.toml"
        data = _toml(tomllib.loads(path.read_text()) | {"field_steps": 6})
        path.write_bytes(data)
        t["configuration"]["field_steps"] = 6
        t["input_sha256"] = _sha(data)
        f.update(history=f["history"][:6], free_count=4)
        for key in ("memory", "disk"):
            t["environment"]["field_storage"][key] -= 2*8192*4
        f["checkpoint_sha256"] = _seal(trial, t)
    else:
        f["checkpoint"] = False
        for key in ("bridge", "gauss", "charge", "currents", "checkpoint_sha256"):
            del f[key]
        for name in list(t["mode_files"]):
            if name.startswith(("bdd_used_", "bdd_fresh_", "bdd_prepared_")):
                del t["mode_files"][name]
                (trial/(name+".bin")).unlink()
        (trial/"bdd_checkpoint.toml").unlink()
        if kind == "inconsistent_zero":
            f["history"] = []
            f["bridge"] = dict(bridge, stage="bridge", passed=False)
        elif kind == "zero_budget":
            f["history"] = []
            rows = [dict(f["lower"]["history"][0], step=i, r_sigma=.1, r_green=.1 if i > 1 else 1.)
                    for i in range(1, 17)]
            rows[-1]["r_sigma"] = 0.
            f["lower"].update(history=rows, passed=False, free_count=0)
        else:
            for key in ("rule", "history", "lower", "mu", "potential", "shift", "voltage", "voltage_mV"):
                del f[key]
            del t["mode_files"]["bdd_lower"]
            (trial/"bdd_lower.bin").unlink()
            b["contour"]["passed"] = False
            line = b["contour"]["rules"][0]
            line["history"].pop()
            line.update(free_count=7, passed=False)
    (trial/"summary.toml").write_bytes(_toml(t))
    result = _verify(trial)
    field = result["continuation"]
    assert result["status"] == "converged" and field["status"] == kind
    assert not result["discrete_stationary"] and result["physical_validation"] == "pending"
    assert field["numerical_tail_passed"] is (kind == "unbalanced")
    assert ("field_currents" in result["open_checks"]) == (kind == "unbalanced")
    if kind == "unbalanced":
        assert field["free_count"] == 7 and field["numerical_free_count"] == 8
        assert field["first_imbalance"] == {"step": 3, "current_A_cm2": {"spread": .051}, "power_W_cm2": {}}
    elif kind == "budget":
        assert field["free_count"] == field["numerical_free_count"] == 4
    elif kind == "inconsistent_zero":
        assert field["zero_replay"]["agrees"] and not field["zero_replay"]["bridge"]["passed"]
        assert "replay" not in field
    else:
        assert field["free_count"] == field["numerical_free_count"] == 0


def test_zero_bridge_channel_audit(trial):
    from qcl_negf_results.equilibrium_bdd_history import check_bridge

    t, cfg, measure, files = _fixture(trial, 1)
    b = t["matsubara"]
    b["contour"]["rules"][0]["by_ring"] = [.5]*4
    gate = b["continuation"]
    gate["bridge"] = dict(passed=True, zero_audit={})
    row, bridge, _ = _bridge(t, cfg, measure, files)
    bridge = json.loads(json.dumps(bridge))
    z = bridge["zero_audit"]
    assert len(z["channel_kms"]) == 5
    assert max(z["channel_kms"]) < 1e-10
    assert max(z["channel_identity"]) < 1e-8
    assert z["split_error"] < 1e-10
    gate["bridge"] = dict(bridge, stage="bridge", passed=False)
    gate["lower"] = dict(history=[row], passed=False)
    check_bridge(gate["bridge"])
    replay_zero(t, cfg, measure, files)
    z["channel_fA"][1] += 5e-9
    with pytest.raises(ValueError, match="zero audit replay channel_fA"):
        replay_zero(t, cfg, measure, files)
    z["channel_kms"][3] += 1e-6
    z["passed"] = True
    with pytest.raises(ValueError, match="zero audit verdict"):
        check_bridge(gate["bridge"])
    z["channel_kms"].pop()
    with pytest.raises(ValueError, match="zero audit channel_kms"):
        check_bridge(gate["bridge"])


def test_independent_lower_and_two_kinetics(trial):
    t, cfg, measure, files = _fixture(trial, 1)
    b = t["matsubara"]
    b["contour"]["rules"][0]["by_ring"] = [.5]*4
    a, bridge, _ = _bridge(t, cfg, measure, files)
    lower = _lower_only(t, cfg, measure, files)
    assert a == pytest.approx(lower, abs=1e-12)
    assert bridge["kms"] < 1e-12 and bridge["residual"] > 1.
    bridge["passed"] = False
    b["continuation"].update(lower={"history": [lower], "passed": False}, bridge=bridge)
    replay_zero(t, cfg, measure, files)
    bridge["number"] += 1e-6
    with pytest.raises(ValueError, match="zero bridge"):
        replay_zero(t, cfg, measure, files)


def test_optional_vertex_is_diagnostic(exported, trial):
    shutil.copytree(exported, trial, dirs_exist_ok=True)
    t = _read(trial)
    f = t["matsubara"]["continuation"]
    bdd = f["currents"]["current"]
    f["vertex"] = dict(first_end=[0.]*3, second_end=[0.]*3, cells=[0.]*3,
                       correction=[0.]*4, bdd=bdd, current=bdd, spread=max(bdd)-min(bdd),
                       projection_error=1e-15)
    (trial/"summary.toml").write_bytes(_toml(t))
    result = _verify(trial)
    assert result["discrete_stationary"] and result["physical_validation"] == "pending"
    v = result["continuation"]["vertex"]
    assert v["independent_replay"] and v["verification"] == "direct_mixed_rows"
    assert max(v["errors_A_cm2"].values()) < 1e-8
    assert "field_vertex_operator" not in result["open_checks"]
    # Две противоположные подмены сохраняют полные следы, полусумму,
    # все четыре тока и размах. Их различает независимый расчёт концов.
    f["vertex"]["first_end"] = [.01, 0., -.01]
    f["vertex"]["second_end"] = [-.01, 0., .01]
    (trial/"summary.toml").write_bytes(_toml(t))
    with pytest.raises(ValueError, match="vertex first_end"):
        _verify(trial)
    f["status"] = "drift"
    t["discrete_stationary"] = False
    with pytest.raises(ValueError, match="premature vertex"):
        _files(trial, t)


def test_repeat_both_ends_even_when_spread_is_unchanged(exported, trial):
    primary, replay = trial/"primary", trial/"replay"
    shutil.copytree(exported, primary)
    original = _read(primary)
    f = original["matsubara"]["continuation"]
    bdd = f["currents"]["current"]
    f["vertex"] = dict(first_end=[0.]*3, second_end=[0.]*3, cells=[0.]*3,
                       correction=[0.]*4, bdd=bdd, current=bdd, spread=max(bdd)-min(bdd),
                       projection_error=1e-15)
    (primary/"summary.toml").write_bytes(_toml(original))
    _resume(primary, replay)
    t = _read(replay)
    args = replay, t, t["configuration"], _files(replay, t), primary
    result = checkpoint(*args)
    assert max(result["repeated_vertex_errors_A_cm2"].values()) == 0.
    new = t["matsubara"]["continuation"]
    new["vertex"]["first_end"] = [.002, -.002, 0.]
    new["vertex"]["second_end"] = [-.002, .002, 0.]
    with pytest.raises(ValueError, match="repeated vertex first_end"):
        checkpoint(*args)
    del new["vertex"]
    with pytest.raises(ValueError, match="restart vertex availability"):
        checkpoint(*args)


def _files(root, t):
    cfg, p, b = t["configuration"], t["passport"], t["matsubara"]
    field_options(t, cfg)
    return m._read(root, t, cfg, p, eq._measure(cfg, p), len(b["indices"]))


@pytest.mark.parametrize("key,value", [
    ("field_stride", True), ("field_stride", 0), ("field_steps", False),
    ("field_audit_period", 2), ("field_kinetics", "packed"), ("field_phase_check", False),
    ("field_quadrature", "paired"), ("matsubara_contour", False),
    ("seed_meV", 0), ("rings", 1), ("poisson_interval", False), ("lo_steps", 3.),
    ("energy_lo_min", 0), ("unexpected_option", True), ("impurity_radial", "cell"),
])
def test_wrong_card_option(exported, key, value):
    t = _read(exported)
    t["configuration"][key] = value
    with pytest.raises(ValueError):
        field_options(t, t["configuration"])


@pytest.mark.parametrize("key,value", [
    ("resume", True), ("checkpoint", False), ("free_count", False), ("stride", -1),
    ("shift", 1), ("voltage_mV", .001), ("axes", "energy,ring,rank,rank"),
    ("closure", "raw"), ("physical_validation", "accepted"), ("measure", "SI"),
    ("mu", .01), ("potential", [0.]*3), ("mode", "free"),
    ("flux_rule", "complex-energy-v2"), ("flux_rule", False), ("flux_rule", "legacy"),
])
def test_wrong_field_metadata(exported, key, value):
    t = _read(exported)
    t["matsubara"]["continuation"][key] = value
    with pytest.raises(ValueError):
        _files(exported, t)


@pytest.mark.parametrize("kind", ["file", "missing", "extra", "stray", "type", "axes", "bytes", "digest"])
def test_mode_metadata_and_file_corruption(exported, trial, kind):
    shutil.copytree(exported, trial, dirs_exist_ok=True)
    t = _read(trial)
    files = t["mode_files"]
    if kind == "file":
        path = trial/"bdd_fresh_n.bin"
        with path.open("r+b") as f:
            f.write(b"altered!")
    elif kind == "missing":
        del files["bdd_prepared_U"]
    elif kind == "extra":
        files["bdd_unknown"] = files["bdd_used_U"]
    elif kind == "stray":
        (trial/"bdd_previous.bin").write_bytes(b"unexpected")
    elif kind == "type":
        files["bdd_used_U"]["element"] = "ComplexF64"
    elif kind == "axes":
        files["bdd_used_p"]["shape"] = [3, 3, 2, 882]
    elif kind == "bytes":
        t["environment"]["field_storage"]["disk"] -= 1
    else:
        files["bdd_lower"]["sha256"] = "f"*64
    with pytest.raises(ValueError):
        _files(trial, t)


@pytest.mark.parametrize("kind", ["digest", "thermal", "source", "card", "prepared", "input", "tail", "truncated"])
def test_restart_requires_matching_origin(exported, trial, kind):
    source, replay = trial/"source", trial/"replay"
    shutil.copytree(exported, source)
    _resume(source, replay)
    original, t = _read(source), _read(replay)
    if kind == "digest":
        t["restart_sha256"] = "0"*64
    elif kind == "thermal":
        original["matsubara"]["history"][0]["number"] -= 1e-4
    elif kind == "source":
        original["source_identity"]["runner"]["source_tree_sha256"] = "9"*64
    elif kind == "card":
        original["configuration"]["field_stride"] *= -1
    elif kind == "prepared":
        (source/"bdd_prepared_h.bin").write_bytes(b"partial")
    elif kind == "input":
        original["matsubara"]["continuation"]["history"][1]["spread"] += .001
    elif kind == "tail":
        original["matsubara"]["continuation"]["history"][-1]["seam_L1"] += .001
    else:
        (replay/"bdd_checkpoint.toml").write_bytes(b"partial")
    if kind != "digest":
        raw = _toml(original)
        (source/"summary.toml").write_bytes(raw)
        t["restart_sha256"] = _sha(raw)
    with pytest.raises(ValueError):
        checkpoint(replay, t, t["configuration"], _files(replay, t), source)


def test_interrupted_after_checkpoint(exported, trial):
    source, replay = trial/"source", trial/"replay"
    shutil.copytree(exported, source)
    _resume(source, replay)
    original, t = _read(source), _read(replay)
    original.update(process="cancelled", discrete_stationary=False)
    before = original["matsubara"]["continuation"]
    before.update(status="prepared", free_count=0)
    for key in ("history", "charge", "currents", "gauss"):
        del before[key]
    original["mode_files"] = {k: v for k, v in original["mode_files"].items()
                              if not k.startswith(("bdd_used_", "bdd_fresh_"))}
    raw = _toml(original)
    (source/"summary.toml").write_bytes(raw)
    t["restart_sha256"] = _sha(raw)
    result = checkpoint(replay, t, t["configuration"], _files(replay, t), source)
    assert result["restart_origin_checked"] and not result["replay_row_compared"]
    assert result["repeated_free_steps"] == 0


def test_new_sha_cannot_replace_contents_or_local_positivity(exported, trial):
    shutil.copytree(exported, trial, dirs_exist_ok=True)
    t = _read(trial)
    f = t["matsubara"]["continuation"]
    files = _files(trial, t)
    # Меняем смысл документа и честно сообщаем новый хеш.
    path = trial/"bdd_checkpoint.toml"
    seal = tomllib.loads(path.read_text())
    path.write_bytes(_toml(seal | dict(stride=True)))
    f["checkpoint_sha256"] = _sha(path.read_bytes())
    with pytest.raises(ValueError, match="checkpoint contents"):
        checkpoint(trial, t, t["configuration"], files, None)
    # Отрицательный блок в почти пустой полосе. Пересобираем все хеши.
    a = files["bdd_prepared_n"].copy()
    a[:, :, 0, 0] = -1e-90*np.eye(3)
    del files
    _save(trial, t, "bdd_prepared_n", a)
    f["checkpoint_sha256"] = _seal(trial, t)
    (trial/"summary.toml").write_bytes(_toml(t))
    with pytest.raises(ValueError, match="prepared positivity"):
        _verify(trial)


def test_swapped_prepared_sources_even_with_valid_hashes_and_psd(exported, trial):
    shutil.copytree(exported, trial, dirs_exist_ok=True)
    t = _read(trial)
    files = _files(trial, t)
    n, p = (files["bdd_prepared_"+key].copy() for key in "np")
    del files
    _save(trial, t, "bdd_prepared_n", p)
    _save(trial, t, "bdd_prepared_p", n)
    t["matsubara"]["continuation"]["checkpoint_sha256"] = _seal(trial, t)
    (trial/"summary.toml").write_bytes(_toml(t))
    with pytest.raises(ValueError, match="prepared measurement"):
        _verify(trial)


def test_cli_refuses_unrelated_restart(exported, trial, monkeypatch, capsys):
    argv = ["results", "verify-equilibrium", str(exported/"input.toml"), str(exported), "--restart", str(trial)]
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 2 and "unexpected restart" in capsys.readouterr().err
