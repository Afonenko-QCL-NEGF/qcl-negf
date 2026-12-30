"""Искусственные матрицы на сетке с ячейками разной ширины и двумя кольцами."""
from copy import deepcopy
import json
import math
import tomllib

import numpy as np
import pytest
from test_equilibrium_bdd_assess import _cli
from test_equilibrium_bdd_export import _read, _sha, _toml

from qcl_negf_results.equilibrium import _E, _EPS0, _HBAR, _KB, _M0
from qcl_negf_results.modular import _model, verify_modular
from qcl_negf_results.modular_history import solver_failures
from qcl_negf_results.modular_observables import _failures, _minimum, projector


def _base(root, nz):
    root.mkdir(exist_ok=True)
    cfg = dict(schema="qcl-negf-equilibrium/v1", study="study.yaml", cells=[1, nz-1], rings=2,
               energy_lo_min=-2, energy_lo_max=2, lo_steps=1, phase=0., kmax_nm_inv=.1,
               donor_center_nm=.5, roughness="gaussian", acoustic_model="inelastic", la_cutoff_meV=36.7,
               modes=1, rank=3, periods=3, angles=4, qz_nodes=3, qmax_nm_inv=1., projection_limit=.1,
               eta_meV=0., seed_meV=.1, mix=.5, tolerance=1e-8, max_dress=16, free_steps=8, poisson_steps=8)
    base = _toml(cfg)
    (root/"equilibrium.toml").write_bytes(base)
    (root/"study.yaml").write_bytes(b"synthetic: true\n")
    cfg.update(fft=False, dump_modes=False, dump_sources=False, poisson_mix=.5, poisson_tolerance=1e-7)
    second = f"{2*(nz-1)}e-9 m"
    layers = [dict(thickness=w, longitudinal_relative_mass=m, transverse_relative_mass=m, doped=i == 0,
                   conduction_band_edge=e, relative_permittivity=eps)
              for i, (w, m, e, eps) in enumerate((("1e-9 m", .067, "0 eV", 12.), (second, .09, ".15 eV", 10.)))]
    raw = dict(layers=layers, interfaces=["0 m", "1e-9 m"], reference_energy="0 eV", spin_degeneracy=2,
               lattice_temperature="140 K", lo_temperature="140 K", lo_phonon_energy=".0367 eV",
               voltage_per_period="0 V", ionization_fraction=1., donor_sheet_density="3e14 m^-2",
               impurity_screening_wavenumber=".2 nm^-1", lo_screening_wavenumber=".4 nm^-1")
    physics = dict(physical=raw, scales=dict(energy=".2 eV", length="1e-9 m"),
                   physical_models=dict(screening_temperature_K=140., screening="fixed", lo_population="thermal"),
                   scattering=dict(acoustic_phonon=True, alloy_disorder=True, ionized_impurity=True,
                                   interface_roughness=True, lo_phonon=True))
    step, kt, edges = .0367/.2, _KB*140/(_E*.2), np.r_[0., 1.+2*np.arange(nz)]
    acoustic = dict(model="inelastic", elastic=False, cutoff=step, cutoff_meV=36.7, step=step, kT=kt, shifts=1,
                    temperature_K=140., algorithm="direct", vertex="cell", nangle=32, order=16, phase_limit=8.)
    wk = np.array([.0025, .0075])/(4*np.pi)
    p = dict(study_sha256=_sha(b"synthetic: true\n"), device_sha256="b"*64, author_inputs=[dict(sha256="b"*64)],
             cells=cfg["cells"], faces_nm=edges, required_faces_nm=[0., 1., edges[-1]], interfaces_nm=[0., 1.],
             donor_cells_cm2=[3e10]+[0.]*(nz-1), sheet_cm2=3e10, donor_centroid_nm=.5, donor_center_nm=.5,
             spin=2., E0_eV=.2, L0_m=1e-9, Eref_eV=0., lattice_K=140., lo_K=140., roughness="gaussian",
             lo_meV=36.7, lo_steps=1, width_meV=36.7, energy_meV=36.7*np.arange(-2, 3), k_nm_inv=[0., .1],
             radial_weights=wk, error_nm=0., tolerance_nm=16*edges[-1]*np.finfo(float).eps, resolved_physics=physics,
             voltage_per_period_V=0., causal_anchor="zero", bose=1/math.expm1(step/kt), screening_model="fixed",
             q_s_nm_inv=.2, q_lo_nm_inv=.4, acoustic=acoustic)
    w, mw = np.diff(edges), np.array([.067]+[.18]*(nz-1))
    links = -_HBAR**2/(_M0*_E*.2*1e-18)/(mw[:-1]+mw[1:])/np.sqrt(w[:-1]*w[1:])
    axes = dict(nz=nz, ne=5, nk=2, en=step*np.arange(-2, 3), wk=wk, step=step, kT=kt, spin=2.,
                target_dimless=3e-4, current_scale=_E**2*.2/(_HBAR*1e-14), energy_scale_eV=.2,
                links=links, faces_nm=edges)
    return cfg, _sha(base), p, axes


def _poisson(profile, w, eps):
    # Проверим суммирование электрического смещения прямой линейной системой.
    nz = len(profile)
    a = np.zeros((nz, nz))
    for i in range(nz):
        j = (i+1) % nz
        h = 2/(w[i]/eps[i]+w[j]/eps[j])
        a[i, i] -= h
        a[j, j] -= h
        a[i, j] = a[j, i] = h
    u = np.array([.02, -.02*w[0]/w[1]]+[0.]*(nz-2))
    coupling = _E/(_EPS0*.2*1e-9)
    charge = coupling*3e-4*(np.array([1.]+[0.]*(nz-1))-profile)
    rp = np.linalg.norm((a@u-charge)/w)/(np.linalg.norm(charge/w)+coupling*1e-14)
    rhs = charge-w*sum(charge)/sum(w)
    a[-1], rhs[-1] = w, 0.
    fresh = np.linalg.solve(a, rhs)
    return u, fresh, dict(rP=rp, mean=0., dU=max(abs(fresh-u)))


def _matrices(axes, shift, passport):
    nz = axes["nz"]
    eye = np.eye(nz, dtype=complex)
    names = ("G", "L", "P", "used_n", "used_p", "fresh_n", "fresh_p")
    values = {k: np.zeros((nz, nz, 5, 2), complex) for k in names}
    face, profile = np.zeros((nz+1, 5, 2)), np.zeros(nz)
    flow, collision = np.zeros((5, nz+1)), np.zeros((5, 2))
    norms = np.zeros((3, 3))
    minimum = relative = math.inf
    for e, energy in enumerate(axes["en"]):
        for k, weight in enumerate(axes["wk"]):
            l = eye/(1+math.exp(energy/axes["kT"]))
            n = l/2
            change = 0.
            if shift:
                l = (.25+e/16+k/8)*eye
                l[0, 1], l[1, 0] = 1j*(k+1)/128, -1j*(k+1)/128
                l[1, 2], l[2, 1] = -1j*(e+1)/128, 1j*(e+1)/128
                n = eye/4
                n[1, 2], n[2, 1] = .01j, -.01j
                change = eye*((k+1)/32)
                face[0, e, k], face[-1, e, k] = .003*(e+1)*(k+1), .002*(e+2)*(k+1)
            p, hole = eye-l, eye/2-n
            blocks = dict(L=l, P=p, used_n=n, used_p=hole, fresh_n=n+change, fresh_p=hole-change)
            for key, block in blocks.items():
                values[key][:, :, e, k] = block
                vals = np.linalg.eigvalsh(block)
                minimum = min(minimum, vals[0])
                relative = min(relative, vals[0]/max(abs(vals)))
            values["G"][:, :, e, k] = -.5j*eye
            for j in range(nz-1):
                face[j+1, e, k] = 2*axes["links"][j]*l[j, j+1].imag
            a = weight*axes["step"]/np.pi
            profile += a*np.diag(l).real/axes["target_dimless"]
            flow[e] += a*axes["current_scale"]*face[:, e, k]
            for i, (x, y) in enumerate(((n, hole), (n+change, hole-change))):
                collision[e, i] += a*axes["current_scale"]*(np.vdot(x, p)-np.vdot(y, l)).real
            for i, (x, y) in enumerate(((n, n+change), (hole, hole-change), (n+hole, n+hole))):
                norms[i] += weight*np.array([np.linalg.norm(z)**2 for z in (x-y, x, y)])
    current = flow.sum(0)
    voltage = shift*axes["step"]
    field = voltage*.2*current[0]
    energies = .2*(axes["en"]-voltage/2)
    used, fresh = energies@collision
    seam = sum(abs((flow[i, -1] if 0 <= i < 5 else 0.)-(flow[i+shift, 0] if 0 <= i+shift < 5 else 0.))
               for i in range(min(0, -shift), max(5, 5-shift)))
    diff = flow[:, -1]-flow[:, 0]
    widths = np.diff(axes["faces_nm"])
    layers = passport["resolved_physics"]["physical"]["layers"]
    eps = np.repeat([row["relative_permittivity"] for row in layers], passport["cells"])
    u, trial, gauss = _poisson(profile, widths, eps)
    metrics = dict(gauss, I=sum(profile), jump=0., psd=minimum, psd_relative=relative,
                   current_mean=widths@(current[1:]+current[:-1])/(2*sum(widths)),
                   window=abs(1.-5*axes["step"]/(2*np.pi)),
                   spread=np.ptp(current), seam_L1=seam,
                   continuity_L1=sum(abs(diff-collision[:, 0])), collision_used=sum(collision[:, 0]),
                   collision_fresh=sum(collision[:, 1]), field=field, used=used, fresh=fresh,
                   energy_continuity=energies@diff-used, seam_power=field+energies@diff,
                   field_plus_used=field+used, field_plus_fresh=field+fresh)
    if not shift:
        metrics["kms"] = 0.
    for key, (d, x, y) in zip(("wn", "wp", "width"), norms, strict=True):
        metrics[key] = math.sqrt(d/max(x, y))
    values.update(used_U=u, fresh_U=trial, face_current=face, profile=profile, current=current)
    return values, metrics


def _publish(root, t):
    seal = _toml({k: v for k, v in t.items() if k not in ("seal_sha256", "elapsed_seconds", "maxrss_bytes")})
    (root/"modular.toml").write_bytes(seal)
    t["seal_sha256"] = _sha(seal)
    (root/"summary.toml").write_bytes(_toml(t))


def _point(tmp_path, shift=1, previous=None, *, model="M3", nz=3, base=_base):
    cfg, base_sha, passport, axes = base(tmp_path/"base", nz)
    card, root = tmp_path/f"card{shift}.toml", tmp_path/f"point{shift}"
    root.mkdir()
    request = dict(schema="qcl-modular-input/v1", base="base/equilibrium.toml", shift=shift, model=model)
    card.write_bytes(_toml(request))
    versions = dict(tree_verified=True, core_revision="1"*40, core_git_tree_sha1="2"*40, julia="1.13.4",
                    runner=dict(uuid="5a147728-d76f-4a23-a474-c91379216907", version="0.1.0"))
    values, metrics = _matrices(axes, shift, passport)
    records = {}
    for name, value in values.items():
        raw = value.astype("<c16" if np.iscomplexobj(value) else "<f8").tobytes(order="F")
        (root/(name+".bin")).write_bytes(raw)
        records[name] = dict(element="ComplexF64" if np.iscomplexobj(value) else "Float64",
                             sha256=_sha(raw), shape=list(value.shape))
    t = dict(schema="qcl-modular/v1", process="completed", diagnostic_only=True, physical_validation="pending",
             input_sha256=_sha(card.read_bytes()), base_sha256=base_sha, versions=versions, configuration=cfg,
             passport=passport, model=_model(model), shift=shift, voltage=shift*axes["step"], axes=axes, mu=0.,
             mode_files=records, metrics=metrics, window=dict(by_ring=[metrics["window"]]*2, variation=0., trace=nz),
             elapsed_seconds=1., maxrss_bytes=42, additional=dict(step=1))
    if previous is not None:
        t["previous_sha256"] = _sha((previous/"summary.toml").read_bytes())
    _publish(root, t)
    return card, root


@pytest.mark.parametrize("shift", [-1, 0, 1])
def test_modular_cli(tmp_path, monkeypatch, capsys, shift):
    card, root = _point(tmp_path, shift)
    report = _cli(monkeypatch, capsys, "verify-modular", card, root)
    assert report["kind"] == "modular_point" and report["diagnostic_only"]
    assert report["physical_validation"] == "pending" and report["checked_arrays"] == 12
    assert report["bias_mV"] == pytest.approx(shift*36.7) and report["restart"] is None
    assert report["metrics"]["width"] == 0. and report["metrics"]["jump"] < 1e-14
    assert ("kms" in report["metrics"]) == (shift == 0)
    if shift:
        assert report["metrics"]["wn"] > 0. and report["metrics"]["wp"] > 0.
        assert report["metrics"]["seam_L1"] > 0. and report["metrics"]["field"]*shift > 0.
        assert report["metrics"]["collision_used"] != report["metrics"]["collision_fresh"]
    else:
        assert report["metrics"]["kms"] < 1e-14
    assert "direct_number" in report["diagnostic_failures"]
    assert report["metrics"]["window"] > 1e-3
    assert "window" in report["diagnostic_failures"]
    current = report["current_A_cm2"]
    assert report["mean_current_A_cm2"] == pytest.approx((current[0]+3*current[1]+4*current[2]+2*current[3])/10)
    assert report["replay_errors"]["fresh_U_E0"] < 1e-13
    assert report["metrics"]["current_mean"] == report["mean_current_A_cm2"]
    assert report["window"]["independent"] and not report["unverified_metrics"]


def test_missing_offset_cli_keeps_report(tmp_path, monkeypatch, capsys):
    card, root = _point(tmp_path)
    with pytest.raises(SystemExit) as exc:
        _cli(monkeypatch, capsys, "verify-modular", card, root, "--offset")
    assert exc.value.code == 1
    result = json.loads(capsys.readouterr().out)
    assert result["offset_replay"]["status"] == "unavailable"
    assert "offset_replay" in result["unverified"]


def test_model_ladder():
    last = _model("E0")
    assert last["lo"] == "off" and last["representation"] == "wannier_5"
    for j, key in enumerate(("lo", "representation", "representation", "groups", "la", "impurity", "alloy",
                             "ifr", "covariance", "groups"), 1):
        step = _model(f"M{j}")
        assert {k for k in step if step[k] != last[k]} == {"id", key}
        last = step
    assert last["covariance"] == "full" and last["groups"] == "all_rings"
    with pytest.raises(ValueError, match="model id"):
        _model("M11")
    for basis in ("wannier_5", "wannier_8", "wannier_11", "wannier_14", "wannier_17", "bdd_coordinates"):
        assert _model("E0", basis) == dict(_model("E0"), representation=basis)
        with pytest.raises(ValueError, match="control representation"):
            _model("M1", basis)


def test_optional_diagnostics_and_coordinate_control(tmp_path):
    card, root = _point(tmp_path, 0)
    card.write_bytes(_toml(dict(schema="qcl-modular-input/v1", base="base/equilibrium.toml",
                                 shift=0, model="E0", representation="bdd_coordinates")))
    t = _read(root)
    t.update(input_sha256=_sha(card.read_bytes()), model=dict(t["model"], id="E0", lo="off"))
    t["metrics"]["kms"] = .01
    _publish(root, t)
    with pytest.raises(ValueError, match="modular kms"):
        verify_modular(card, root)
    for key in ("jump", "psd", "psd_relative", "kms", "energy_continuity", "seam_power", "window", "current_mean"):
        del t["metrics"][key]
    del t["window"]
    _publish(root, t)
    report = verify_modular(card, root)
    assert report["model"]["id"] == "E0" and report["model"]["representation"] == "bdd_coordinates"
    assert report["metrics"]["kms"] < 1e-14 and report["metrics"]["psd_relative"] == 1.
    card.write_bytes(_toml(dict(schema="qcl-modular-input/v1", base="base/equilibrium.toml", shift=0, model="E0")))
    t.update(input_sha256=_sha(card.read_bytes()), model=_model("E0"))
    _publish(root, t)
    with pytest.raises(ValueError, match="Wannier rank"):
        verify_modular(card, root)


def test_window_requires_each_ring_and_distinguishes_projection(tmp_path):
    card, root = _point(tmp_path)
    t = _read(root)
    t["metrics"]["dyson"] = 1e-15
    _publish(root, t)
    assert verify_modular(card, root)["unverified_metrics"] == ["dyson"]
    for key, value in (("trace", 2.), ("variation", .01), ("by_ring", [0., t["metrics"]["window"]])):
        changed = deepcopy(t)
        changed["window"][key] = value
        _publish(root, changed)
        with pytest.raises(ValueError, match="modular window "+key):
            verify_modular(card, root)


@pytest.mark.parametrize("model, rank", [("M1", 5), ("M2", 8)])
def test_wannier_measurement_cannot_use_identity_as_local_projector(tmp_path, model, rank):
    card, root = _point(tmp_path, nz=9, model=model)
    t = _read(root)
    t["window"] = dict(by_ring=[.11, .12], variation=.01, trace=float(rank))
    t["metrics"]["window"] = .12
    _publish(root, t)
    report = verify_modular(card, root)
    assert report["model"]["representation"] == f"wannier_{rank}"
    assert report["window"] == dict(independent=False, reason="wannier_projector_unavailable")
    assert report["unverified_metrics"] == ["window"] and "window" not in report["metrics"]
    assert "window" not in report["diagnostic_failures"]


def test_relative_psd_uses_scale_of_each_matrix(tmp_path):
    _, root = _point(tmp_path, 0)
    blocks = np.stack((np.eye(3), np.diag([1e-12, 0., -1e-14])))
    absolute, relative = _minimum(blocks, "L")
    assert absolute == -1e-14 and relative == pytest.approx(-.01)
    metrics = dict(_read(root)["metrics"], psd=absolute, psd_relative=relative)
    assert "psd" in _failures(metrics, 0.)


def test_drive_sign_checked_against_card_and_shifted_seam(tmp_path):
    card, root = _point(tmp_path)
    t = _read(root)
    t.update(shift=-1, voltage=-t["voltage"])
    _publish(root, t)
    with pytest.raises(ValueError, match="modular input"):
        verify_modular(card, root)
    card.write_bytes(_toml(dict(schema="qcl-modular-input/v1", base="base/equilibrium.toml", shift=-1, model="M3")))
    t["input_sha256"] = _sha(card.read_bytes())
    _publish(root, t)
    with pytest.raises(ValueError, match="modular seam_L1"):
        verify_modular(card, root)


def test_bad_axes_controls_or_metrics_even_after_resealing(tmp_path):
    card, root = _point(tmp_path)
    original = _read(root)
    for key, value, reason in (("shift", True, "shift"), ("voltage", -original["voltage"], "voltage"),
                               ("process", "started", "process"), ("physical_validation", "accepted", "process"),
                               ("model.lo", "off", "model"), ("axes.links", [1., 2.], "links"),
                               ("axes.en", [0.]*5, "energy nodes"), ("axes.wk", [.1, .2], "radial weights"),
                               ("axes.faces_nm", [0., 1., 3.1, 5.], "faces"), ("axes.current_scale", 1., "scale"),
                               ("axes.kT", 2., "scale"), ("axes.spin", True, "scale"), ("axes.nz", 3., "dimensions"),
                               ("versions.tree_verified", False, "versions"), ("configuration.mix", .8, "base card"),
                               ("passport.interfaces_nm", [0., .5], "interfaces_nm"),
                               ("mode_files.G.element", "Float64", "binary shape"),
                               ("mode_files.profile.shape", [1, 3], "binary shape")):
        t = deepcopy(original)
        *parents, field = key.split(".")
        dst = t
        for name in parents:
            dst = dst[name]
        dst[field] = value
        _publish(root, t)
        with pytest.raises(ValueError, match=reason):
            verify_modular(card, root)
    for key in original["metrics"]:
        t = deepcopy(original)
        t["metrics"][key] += 1.
        _publish(root, t)
        with pytest.raises(ValueError, match="modular "+key):
            verify_modular(card, root)


@pytest.mark.parametrize("name, reason", [("profile", "profile"), ("current", "current"),
                                          ("face_current", "internal current"), ("fresh_U", "fresh U"),
                                          ("used_n", "Hermitian"), ("G", "jump")])
def test_resealed_binary_tampering(tmp_path, name, reason):
    card, root = _point(tmp_path)
    t = _read(root)
    path = root/(name+".bin")
    data = np.fromfile(path, dtype="<f8")
    data[1] += .125
    if name == "G":
        # Уничтожаем изменение интеграла по окну, оставляя локальный скачок.
        data[1+2*3*3] -= .125
    path.write_bytes(data.tobytes())
    t["mode_files"][name]["sha256"] = _sha(path.read_bytes())
    _publish(root, t)
    with pytest.raises(ValueError, match=reason):
        verify_modular(card, root)


def test_seal_file_set_and_input_identity(tmp_path):
    card, root = _point(tmp_path)
    original = _read(root)
    (root/"summary.toml").write_bytes(_toml(dict(original, additional=dict(step=2))))
    with pytest.raises(ValueError, match="seal"):
        verify_modular(card, root)
    _publish(root, original)
    for path in (card, tmp_path/"base/equilibrium.toml", tmp_path/"base/study.yaml", root/"modular.toml",
                 root/"fresh_p.bin"):
        raw = path.read_bytes()
        path.write_bytes(bytes([raw[0] ^ 1])+raw[1:] if path.suffix == ".bin" else raw+b"\n")
        with pytest.raises(ValueError, match="seal|SHA-256"):
            verify_modular(card, root)
        path.write_bytes(raw)
    (root/"L.bin").rename(root/"other.bin")
    with pytest.raises(ValueError, match="file set"):
        verify_modular(card, root)


def test_restart_allows_changed_bias_and_adaptive_input(tmp_path):
    _, parent = _point(tmp_path, 0)
    card, root = _point(tmp_path, 1, parent)
    result = verify_modular(card, root, restart=parent)
    assert not result["restart"]["same_bias"] and not any(result["restart"]["fresh_matches_input"].values())
    with pytest.raises(ValueError, match="restart presence"):
        verify_modular(card, root)
    t, old = _read(root), _read(parent)
    for name, key in (("versions", "julia"), ("model", "lo"), ("axes", "spin"), ("passport", "lattice_K")):
        changed = deepcopy(old)
        changed[name][key] = "changed"
        _publish(parent, changed)
        with pytest.raises(ValueError, match="restart SHA-256"):
            verify_modular(card, root, restart=parent)
        t["previous_sha256"] = _sha((parent/"summary.toml").read_bytes())
        _publish(root, t)
        with pytest.raises(ValueError, match="restart "+name):
            verify_modular(card, root, restart=parent)


def test_restart_requires_complete_previous_files(tmp_path):
    _, parent = _point(tmp_path, 0)
    card, root = _point(tmp_path, -1, parent)
    (parent/"fresh_p.bin").rename(parent/"missing")
    with pytest.raises(ValueError, match="modular file set"):
        verify_modular(card, root, restart=parent)
    old = _read(parent)
    del old["metrics"]["wp"]
    _publish(parent, old)
    _publish(root, dict(_read(root), previous_sha256=_sha((parent/"summary.toml").read_bytes())))
    with pytest.raises(ValueError, match="modular metrics"):
        verify_modular(card, root, restart=parent)


def _series(card, root, mode=None, *, free=1, prepare="none", steps=0):
    t = _read(root)
    m = t["metrics"]
    m.update(dyson=0., continuity_max=0.)
    request = tomllib.loads(card.read_text())
    request.update(free=free, prepare=prepare, steps=steps)
    card.write_bytes(_toml(request))
    prep = [dict(step=i, mode=prepare, mu=t["mu"], metrics=m, mixing=dict(peak=1.))
            for i in range(1, steps+1)]
    row = dict(mode="free", mu=t["mu"], metrics=m, failures=solver_failures(m, t["shift"]), tail=0,
               profile=np.fromfile(root/"profile.bin", "<f8"), current=np.fromfile(root/"current.bin", "<f8"))
    checks = [dict(row, step=i) for i in range(steps+1, steps+free+1)]
    t.update(input_sha256=_sha(card.read_bytes()), request=request, preparation=prep, checks=checks,
             steps=steps+free, tail=0)
    if mode is not None:
        t["restart_mode"] = mode
    _publish(root, t)
    return _read(root)


def test_zero_maximum_current_each_free_step_and_legacy(tmp_path):
    card, root = _point(tmp_path, 0)
    t = _series(card, root, free=5, prepare="thermal", steps=1)
    legacy = verify_modular(card, root)["history"]
    assert legacy["status"] == "checked" and legacy["free"] == 5
    for row in t["checks"]:
        row["metrics"]["maximum_current"] = max(map(abs, row["current"]))
    t["metrics"]["maximum_current"] = t["checks"][-1]["metrics"]["maximum_current"]
    _publish(root, t)
    assert verify_modular(card, root)["history"] == legacy

    for i in (0, 2, 4):
        changed = deepcopy(t)
        changed["checks"][i]["metrics"]["maximum_current"] = .025
        if i == 4:
            changed["metrics"]["maximum_current"] = .025
        _publish(root, changed)
        with pytest.raises(ValueError, match="modular (zero current|maximum_current)"):
            verify_modular(card, root)
    changed = deepcopy(t)
    del changed["checks"][2]["metrics"]["maximum_current"]
    _publish(root, changed)
    with pytest.raises(ValueError, match="free correction"):
        verify_modular(card, root)

    row = t["checks"][0]
    for value in (.05, .06):
        row["current"] = [-value]*len(row["current"])
        row["metrics"].update(current_mean=-value, maximum_current=value)
        row["failures"] = solver_failures(row["metrics"], 0)
        assert ("maximum_current" in row["failures"]) == (value > .05)
        _publish(root, t)
        verify_modular(card, root)
    row["failures"].remove("maximum_current")
    _publish(root, t)
    with pytest.raises(ValueError, match="failures or tail"):
        verify_modular(card, root)


@pytest.mark.parametrize("shift", [-1, 1])
def test_bias_forbids_zero_only_maximum_current(tmp_path, shift):
    card, root = _point(tmp_path, shift)
    t = _series(card, root)
    row = t["checks"][0]
    t["metrics"]["maximum_current"] = row["metrics"]["maximum_current"] = max(map(abs, row["current"]))
    _publish(root, t)
    with pytest.raises(ValueError, match="free correction"):
        verify_modular(card, root)


def test_free_order_results_and_no_corrections(tmp_path):
    card, root = _point(tmp_path)
    t = _series(card, root, free=2, prepare="damped", steps=1)
    report = verify_modular(card, root)
    log = report["history"]
    assert log["free"] == 2 and log["prepared"] == 1 and log["tail"] == 0
    assert log["last_failures"][0] == "direct_number" and log["last_failures"][-1] == "window"
    assert "intermediate_step_matrices" in report["unverified"]
    for key, value, reason in (("step", 1, "history free"), ("mode", "damped", "history free"),
                               ("mixing", dict(peak=1.), "history free"), ("mu", .02, "free mu"),
                               ("tail", 1, "failures or tail"), ("failures", [], "failures or tail"),
                               ("profile", [0.]*3, "free I"), ("current", [0.]*4, "free spread")):
        changed = deepcopy(t)
        changed["checks"][0][key] = value
        _publish(root, changed)
        with pytest.raises(ValueError, match=reason):
            verify_modular(card, root)
    for key, value, reason in (("request", dict(t["request"], free=1), "request"),
                               ("checks", t["checks"][:1], "history plan"),
                               ("preparation", [], "history plan"), ("tail", 1, "history totals")):
        _publish(root, dict(t, **{key: value}))
        with pytest.raises(ValueError, match=reason):
            verify_modular(card, root)
    for key in ("preparation", "checks", "request"):
        _publish(root, {k: v for k, v in t.items() if k != key})
        with pytest.raises(ValueError, match="history fields"):
            verify_modular(card, root)
    for field in ("metrics", "profile"):
        row = deepcopy(t)
        saved = row["checks"][-1][field]
        if field == "metrics":
            saved["wn"] += .001
        else:
            saved[0] += .01
            saved[1] -= .01
        _publish(root, row)
        with pytest.raises(ValueError, match="free final output"):
            verify_modular(card, root)


def test_preparation_can_stop_early_only_if_ready(tmp_path):
    card, root = _point(tmp_path, 0)
    t = _series(card, root, prepare="thermal", steps=2)
    t["preparation"].pop()
    t["steps"] = t["checks"][0]["step"] = 2
    _publish(root, t)
    with pytest.raises(ValueError, match="preparation stop"):
        verify_modular(card, root)
    t["preparation"][0]["metrics"] = dict(wn=0., wp=0., width=0., rP=0., dU=0., I=1., dmu=1e-14)
    _publish(root, t)
    assert verify_modular(card, root)["history"]["prepared"] == 1


@pytest.mark.parametrize("mode", ["used", "fresh"])
def test_restart_checks_selected_side_and_mu(tmp_path, mode):
    _, parent = _point(tmp_path, 1)
    card, root = _point(tmp_path, -1, parent)
    if mode == "fresh":
        old = _read(parent)
        for key in ("n", "p", "U"):
            (parent/f"fresh_{key}.bin").write_bytes((parent/f"used_{key}.bin").read_bytes())
            old["mode_files"]["fresh_"+key] = old["mode_files"]["used_"+key]
        _publish(parent, old)
        _publish(root, dict(_read(root), previous_sha256=_sha((parent/"summary.toml").read_bytes())))
    t = _series(card, root, mode)
    restart = verify_modular(card, root, restart=parent)["restart"]
    assert restart["mode"] == mode and restart["input_verified"]
    for key in ("n", "p", "U"):
        raw = (parent/f"{mode}_{key}.bin").read_bytes()
        changed = bytes([raw[0] ^ 1])+raw[1:]
        (parent/f"{mode}_{key}.bin").write_bytes(changed)
        old = _read(parent)
        old["mode_files"][mode+"_"+key]["sha256"] = _sha(changed)
        _publish(parent, old)
        _publish(root, dict(t, previous_sha256=_sha((parent/"summary.toml").read_bytes())))
        with pytest.raises(ValueError, match="restart "+mode+" "+key):
            verify_modular(card, root, restart=parent)
        (parent/f"{mode}_{key}.bin").write_bytes(raw)
        old["mode_files"][mode+"_"+key]["sha256"] = _sha(raw)
        _publish(parent, old)
    _publish(parent, dict(_read(parent), mu=.12))
    _publish(root, dict(t, previous_sha256=_sha((parent/"summary.toml").read_bytes())))
    with pytest.raises(ValueError, match="restart mu"):
        verify_modular(card, root, restart=parent)


def test_v843_centre_control_at_seed_and_restart(tmp_path):
    def base(folder, nz):
        cfg, _, p, a = _base(folder, nz)
        cfg["bdd_periods"] = 9
        raw = _toml(cfg)
        (folder/"equilibrium.toml").write_bytes(raw)
        study = folder/"study.yaml"
        study.write_text("schema: qcl-negf-study-v2\nconfiguration:\n  catalog: devices.yaml\n  device: dupont-v843\n")
        device = folder/"sample.yaml"
        device.write_bytes(b"value: 1\n")
        sha = _sha(device.read_bytes())
        (folder/"devices.yaml").write_text("schema: qcl-negf-device-catalog-v1\ndevices:\n  dupont-v843:\n"
                                           f"    - path: sample.yaml\n      sha256: {sha}\n")
        p.update(device="dupont-v843", device_sha256=sha, study_sha256=_sha(study.read_bytes()),
                 author_inputs=[dict(name=device.name, sha256=sha)])
        return cfg, _sha(raw), p, a

    explicit = dict(explicit=True, reference=False)
    archived = dict(explicit=None, reference=False, archived=True)
    seed, parent = _point(tmp_path, 1, model="M6", base=base)
    old = dict(_read(parent), operator=dict(quadrature="centres", periods=9, phases=17, tails=0,
                                          dispersion="causal", backend="band"))
    _publish(parent, old)
    assert verify_modular(seed, parent)["centre_control"] == archived
    card, root = _point(tmp_path, -1, parent, model="M6", base=base)
    t = dict(_series(card, root, "used"), operator=old["operator"], centre_control=explicit)
    _publish(root, t)
    report = verify_modular(card, root, restart=parent)
    assert report["centre_control"] == explicit and report["restart"]["centre_control"] == archived

    for saved in (explicit, dict(explicit=False, reference=False), dict(explicit=True, reference=True),
                  dict(explicit=1, reference=0), dict(explicit=True)):
        _publish(parent, dict(old, centre_control=saved))
        _publish(root, dict(t, previous_sha256=_sha((parent/"summary.toml").read_bytes())))
        if saved is explicit:
            assert verify_modular(seed, parent)["centre_control"] == explicit
            assert verify_modular(card, root, restart=parent)["restart"]["centre_control"] == explicit
        else:
            with pytest.raises(ValueError, match="centre_control"):
                verify_modular(seed, parent)
            with pytest.raises(ValueError, match="centre_control"):
                verify_modular(card, root, restart=parent)


def test_no_claim_about_restart_after_multiple_substitutions(tmp_path):
    _, parent = _point(tmp_path, 0)
    card, root = _point(tmp_path, -1, parent)
    _series(card, root, "fresh", free=2)
    report = verify_modular(card, root, restart=parent)
    assert not report["restart"]["input_verified"] and "initial_restart_state" in report["unverified"]


def test_wannier_local_projector_column_major_and_integral(tmp_path):
    card, root = _point(tmp_path, nz=9, model="M1")
    t = _read(root)
    matrix = .5*np.eye(9, dtype=complex)
    matrix[0, 0], matrix[0, 1], matrix[1, 0] = .7, .05j, -.05j
    value = np.linalg.norm(np.eye(9)*5*t["axes"]["step"]/(2*np.pi)-matrix)/np.linalg.norm(matrix)
    t["metrics"]["window"] = float(value)
    t.update(projector_re=matrix.real.flatten("F").tolist(), projector_im=matrix.imag.flatten("F").tolist(),
             window=dict(trace=float(matrix.trace().real), variation=.3, by_ring=[float(value)]*2))
    _publish(root, t)
    assert np.array_equal(projector(_read(root)), matrix)
    report = verify_modular(card, root)
    assert report["window"]["by_ring"] == pytest.approx([value]*2)
    assert report["window"]["independent"] and not report["window"]["variation_checked"]
    assert "window_variation" in report["unverified"] and "window" not in report["unverified_metrics"]
    for part, idx, changed, reason in (("projector_im", 1, 0., "Hermitian"),
                                       ("projector_re", 0, 2., "spectrum"),
                                       ("projector_re", 0, True, "shape or type"),
                                       ("window", "trace", 5., "trace"),
                                       ("window", "by_ring", [0., value], "by_ring")):
        bad = deepcopy(t)
        bad[part][idx] = changed
        _publish(root, bad)
        with pytest.raises(ValueError, match=reason):
            verify_modular(card, root)
    del t["projector_im"]
    _publish(root, t)
    with pytest.raises(ValueError, match="projector pair"):
        verify_modular(card, root)


@pytest.mark.parametrize("catalog", [False, True])
def test_author_input_order_catalog_and_digests(tmp_path, catalog):
    card, root = _point(tmp_path)
    t = _read(root)
    folder = tmp_path/"base"
    first, second = tmp_path/"seed.yaml", folder/"sample.yaml"
    first.write_bytes(b"value: 1\n")
    second.write_bytes(b"value: 2\n")
    sha, last = [_sha(path.read_bytes()) for path in (first, second)]
    study = folder/"study.yaml"
    content = "schema: qcl-negf-study-v2\nconfiguration:\n"
    if catalog:
        content += "  catalog: 'devices.yml'\n  device: sample-3 # reference\n"
        dev = folder/"devices.yml"
        dev.write_text("schema: qcl-negf-device-catalog-v1\ndevices:\n  sample-3:\n"
                       f"    - path: ../seed.yaml\n      sha256: {sha}\n"
                       f"    - path: sample.yaml\n      sha256: {last}\n")
        t["passport"]["device"] = "sample-3"
    else:
        content += "  sources:\n  - ../seed.yaml\n  - sample.yaml\n"
    study.write_text(content+"  overrides:\n    physical:\n      voltage: 0.0\n")
    receipts = [dict(name=first.name, sha256=sha), dict(name=second.name, sha256=last)]
    t["passport"].update(author_inputs=receipts, device_sha256=last, study_sha256=_sha(study.read_bytes()))
    _publish(root, t)
    chain = verify_modular(card, root)["author_chain"]
    assert chain["status"] == "checked" and chain["count"] == 2
    if catalog:
        assert chain["device"] == "sample-3" and chain["catalog_sha256"] == _sha(dev.read_bytes())
    for path in (first, second):
        raw = path.read_bytes()
        path.write_bytes(raw+b"\n")
        with pytest.raises(ValueError, match="author SHA-256"):
            verify_modular(card, root)
        path.write_bytes(raw)
    for count, values in ((1, receipts[1:]), (2, [dict(receipts[0], name="other.yaml"), receipts[1]])):
        changed = deepcopy(t)
        changed["passport"]["author_inputs"] = values
        _publish(root, changed)
        with pytest.raises(ValueError, match="input count" if count == 1 else "receipt"):
            verify_modular(card, root)
    if catalog:
        _publish(root, t)
        data = dev.read_text()
        dev.write_text(data.replace(sha, "0"*64))
        with pytest.raises(ValueError, match="author receipt"):
            verify_modular(card, root)
        dev.write_text(data.replace("  sample-3:", "  sample-3:\n  sample-3:"))
        with pytest.raises(ValueError, match="author key"):
            verify_modular(card, root)


@pytest.mark.parametrize("source", ["/other/host/seed.yaml", r"R:\execute\input\seed.yaml"])
def test_nonportable_sources_are_identified_without_following_them(tmp_path, source):
    card, root = _point(tmp_path)
    study = tmp_path/"base/study.yaml"
    study.write_text(f'schema: qcl-negf-study-v2\nconfiguration:\n  sources:\n    - "{source}"\n')
    t = _read(root)
    t["passport"]["author_inputs"][0]["name"] = "seed.yaml"
    t["passport"]["study_sha256"] = _sha(study.read_bytes())
    _publish(root, t)
    report = verify_modular(card, root)
    assert report["author_chain"]["status"] == "partial" and "author_chain" in report["unverified"]
    assert report["author_chain"]["unverified"] == ["seed.yaml"]


def test_runner_expanded_controls_plan_and_source_identity(tmp_path):
    card, root = _point(tmp_path, -1)
    t = _series(card, root)
    base = tmp_path/"base/equilibrium.toml"
    base.write_bytes(base.read_bytes()+b"bdd_periods=3\n")
    t["configuration"]["bdd_periods"] = 3
    t["base_sha256"] = _sha(base.read_bytes())
    t["request"]["history"] = 1
    card.write_bytes(_toml(t["request"]))
    t["input_sha256"] = _sha(card.read_bytes())
    t["operator"] = dict(phases=17, tails=0, dispersion="causal", periods=3, backend="band", quadrature="centres")
    t["iteration"] = dict(prepare="none", steps=0, free=1, blend=.5, check_pairs=True)
    t["plan"] = dict(nz=3, ne=5, nk=2, step=t["axes"]["step"], periods=3, modes=0, voltage=t["voltage"],
                     shift=-1, history=1, pad=1, matrix=16*9*5*2)
    core = dict(uuid="25d1ffa8-5cfa-41e3-b02e-8fca5bf51027", version="0.1.0", source_tree_sha256="1"*64)
    t["source_identity"] = dict(core=core, runner=dict(t["versions"]["runner"], source_tree_sha256="2"*64))
    _publish(root, t)
    assert verify_modular(card, root)["history"]["status"] == "checked"
    for group, key, wrong, label in (("operator", "dispersion", "truncated", "operator"),
                                     ("iteration", "blend", 1., "iteration"), ("plan", "pad", 0, "plan"),
                                     ("plan", "modes", 5, "plan"), ("plan", "step", .1, "plan"),
                                     ("source_identity", "core", dict(core, uuid="wrong"), "identity")):
        changed = deepcopy(t)
        changed[group][key] = wrong
        _publish(root, changed)
        with pytest.raises(ValueError, match=label):
            verify_modular(card, root)
