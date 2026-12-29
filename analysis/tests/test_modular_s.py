"""Подписанные профили S, инжекции одной группы и обе меры акустического ядра."""
from copy import deepcopy

import numpy as np
import pytest
from test_modular import _publish, _read, _sha, _toml
from test_modular_cell_joint_la import _joint as _plan
from test_modular_fill_start import _get
from test_modular_kernels import _raw, _sample
from test_modular_newton import _sample as _newton
from test_modular_offgrid_joint import _check, _joint
from test_modular_phase_power import fixture as _phase
from test_modular_phase_transfer import _template
from test_modular_resolved_pairs import _case

from qcl_negf_results.modular import _arrays, _model, verify_modular
from qcl_negf_results.modular_cells import verify_cell_plan
from qcl_negf_results.modular_discretization import expected_discretization
from qcl_negf_results.modular_groups import _direct, _errors, _support, _transfers
from qcl_negf_results.modular_kernels import read_kernels
from qcl_negf_results.modular_newton import verify_newton
from qcl_negf_results.modular_phase_power import verify_phase_power
from qcl_negf_results.modular_resolved_la import resolved_cost, verify_resolved_plan

_CHANNELS = {
    "S0": {"acoustic"},
    "S1": {"acoustic", "LO"},
    "S2": {"acoustic", "impurity"},
    "S3": {"acoustic", "LO", "impurity"},
    "S4": {"acoustic", "LO", "impurity", "alloy"},
    "S5": {"acoustic", "LO", "impurity", "alloy", "IFR"},
}
_BDD = "bdd_coordinates"
_RANKS = {_BDD: 0, "wannier_5": 5, "wannier_8": 8, "wannier_11": 11, "wannier_14": 14, "wannier_17": 17}
_PROFILES = [(name, rep) for name in _CHANNELS for rep in _RANKS
             if rep == _BDD or name not in ("S4", "S5")]


def _seal(root, t):
    """Заполнить сервисные поля нынешнего Runner для маленькой искусственной точки.

    Сводка графа здесь нужна как вход для чтения и отрицательных подмен.
    Независимые суммы по событиям, инжекции и мощности берутся из _explicit.
    """
    core = {"uuid": "25d1ffa8-5cfa-41e3-b02e-8fca5bf51027", "version": "0.1.0", "source_tree_sha256": "1"*64}
    runner = {**t["versions"]["runner"], "source_tree_sha256": "2"*64}
    z = t["axes"]["nz"]
    cfg = t["configuration"]
    cfg.update(bdd_coordinates=True, bdd_interface="local_product", roughness="exponential",
               lo_longitudinal="continuum", impurity_radial="node", matsubara_grid="standard",
               interface_count=0, rank=z)
    t["passport"].update(bdd_coordinates=True, bdd_interface="local_product", roughness="exponential",
                         lo_longitudinal="continuum", impurity_radial="node", radial_method="annular",
                         angular_method="uniform")
    base = root.parent/t["request"]["base"]
    base.write_bytes(_toml(cfg))
    t["base_sha256"] = _sha(base.read_bytes())
    t.update(source_identity={"core": core, "runner": runner}, energy_origin="Eref",
             measure="spin dE/(2pi) k dk/(2pi)", projector_re=np.eye(z).ravel(), projector_im=np.zeros(z*z),
             units={"energy": "E0", "voltage": "E0/e", "power": "W/cm^2", "current": "A/cm^2", "profile": "N0"})
    files, kernels = _arrays(root, t), read_kernels(root, t)
    graph, _, labels, rings, support = _support(t, kernels)
    bins, _, rows, moments = _direct(t, files, labels, rings)
    assert rings is None and graph["groups"] == 1
    channels, transfers, exchange, events = _transfers(t, files, labels, support)
    errors = _errors(t, bins, channels, rows, moments, events, labels, None)
    t["groups"] = {**graph, **bins, "channels": channels, "transfers": transfers,
                   "exchange": exchange, "errors": errors}
    if t["plan"]["modes"] >= 11 or t["model"]["id"].startswith("M6II"):
        m = t["model"]
        t["execution_route"] = dict(start="seed", origin_seed_factor=1., seed_meV=cfg["seed_meV"],
                                    model=m["id"], representation=m["representation"], groups=m["groups"],
                                    la=m["la"], shift=t["shift"], periods=3, prepare="none", steps=0,
                                    free=1, check_pairs=True, history=0, accelerator="none", discretization_version=1)
        t["discretization"] = expected_discretization(t)
    _publish(root, t)


def _point(tmp_path, name, rep=_BDD):
    modes = _RANKS[rep]
    z = modes or 3
    card, root = _sample(tmp_path, name, -1, nz=z)
    t = _read(root)
    t["configuration"]["bdd_periods"] = 3
    t["request"]["representation"] = rep
    t["model"]["representation"] = rep
    card.write_bytes(_toml(t["request"]))
    t["input_sha256"] = _sha(card.read_bytes())
    t["operator"] = {"phases": 17, "tails": int(bool(modes)), "dispersion": "causal", "periods": 3,
                     "backend": "band", "quadrature": "centres"}
    t["iteration"] = {"prepare": "none", "steps": 0, "free": 1, "blend": .5, "check_pairs": True}
    raw = 8*z*(1 if name == "E0" else 1+len(_CHANNELS[name]))
    kernel = raw+8*(z*(z+256)+(0 if name == "S0" else 6*z*z)+(4 if name == "S5" else 0))
    t["environment"] = {"julia_threads": 1}
    t["storage"] = {"kernel_bytes": raw+1024}
    t["plan"] = {"nz": z, "ne": 5, "nk": 2, "step": t["axes"]["step"], "periods": 3, "modes": modes,
                 "voltage": t["voltage"], "shift": -1, "history": 0, "pad": 1, "matrix": 16*z*z*5*2,
                 "kernel_bytes": kernel}
    _seal(root, t)
    return card, root


@pytest.mark.parametrize("name,rep", _PROFILES)
def test_signed_single_group_profiles(tmp_path, name, rep):
    assert len(_PROFILES) == 26 and _model(name) == _model(name, _BDD)
    card, root = _point(tmp_path, name, rep)
    row = verify_modular(card, root)
    spec, channels = row["model"], _CHANNELS[name]
    assert spec == {"id": name, "representation": rep, "groups": "one_per_channel", "covariance": "D",
                    "lo": "bulk_single_mode" if "LO" in channels else "off", "la": "inelastic_paired",
                    "impurity": "impurity" in channels, "alloy": "alloy" in channels, "ifr": "IFR" in channels}
    assert row["fresh_identical_by_ring"] and row["history"]["status"] == "checked"
    assert row["kernel_replay"]["channels"].keys() == channels and row["kernel_replay"]["saved_pairs_checked"]
    assert max(row["kernel_replay"]["fresh_relative"].values()) < 2.e-14
    assert row["group_replay"]["status"] == "checked" and row["group_replay"]["groups"] == 1
    assert row["group_replay"]["charge"] == pytest.approx(row["metrics"]["I"])
    assert row["sheet_cm2"] == 3.e10
    t = _read(root)
    assert all(v["group"] == [1, 1] and v["covariance"]["shape"][-1] == 1 for v in t["kernel_witness"].values())
    files = _arrays(root, t)
    assert np.any(files["L"][..., 0] != files["L"][..., 1])
    for key in ("fresh_n", "fresh_p"):
        assert files[key][..., 0].tobytes() == files[key][..., 1].tobytes()


@pytest.mark.parametrize("name", ["E0", "S3"])
@pytest.mark.parametrize("modes", [11, 14, 17])
def test_extended_wannier_import_and_resealed_rank(tmp_path, name, modes):
    rep = f"wannier_{modes}"
    card, root = _point(tmp_path, name, rep)
    report = verify_modular(card, root)
    assert report["model"]["representation"] == rep
    assert "wannier_projector_construction" in report["unverified"]
    t = _read(root)
    _publish(root, {k: v for k, v in t.items() if k not in ("execution_route", "discretization")})
    with pytest.raises(ValueError, match="missing modular discretization"):
        verify_modular(card, root)
    # Унаследованная конфигурация не отменяет фактического ранга в плане.
    t["plan"]["modes"] = t["configuration"]["modes"]
    _publish(root, t)
    with pytest.raises(ValueError, match="operator plan"):
        verify_modular(card, root)
    t["plan"]["modes"] = modes
    t["operator"]["tails"] = t["request"]["tails"] = 2
    card.write_bytes(_toml(t["request"]))
    t["input_sha256"] = _sha(card.read_bytes())
    _publish(root, t)
    with pytest.raises(ValueError, match="tails or periods"):
        verify_modular(card, root)


def test_resealed_rank_above_coordinate_dimension(tmp_path):
    card, root = _point(tmp_path, "S3", "wannier_11")
    t = _read(root)
    t["plan"]["modes"] = 17
    t["model"]["representation"] = t["request"]["representation"] = "wannier_17"
    card.write_bytes(_toml(t["request"]))
    t["input_sha256"] = _sha(card.read_bytes())
    _publish(root, t)
    with pytest.raises(ValueError, match="Wannier rank"):
        verify_modular(card, root)


@pytest.mark.parametrize("key, value", [("bdd_kernel_groups", 1), ("bdd_kernel_reduced", False)])
def test_base_cannot_override_modular_groups(tmp_path, key, value):
    card, root = _point(tmp_path, "S3")
    t = _read(root)
    t["configuration"][key] = value
    base = card.parent/t["request"]["base"]
    base.write_bytes(_toml(t["configuration"]))
    t["base_sha256"] = _sha(base.read_bytes())
    _publish(root, t)
    with pytest.raises(ValueError, match="kernel groups belong"):
        verify_modular(card, root)


@pytest.mark.parametrize("name,base", [("S1", "M5"), ("S3", "M6"), ("S4", "M7"), ("S5", "M8")])
def test_only_lo_grouping_changes(name, base):
    assert _model(name) == {**_model(base), "id": name, "groups": "one_per_channel"}


@pytest.mark.parametrize("name,rep", [("S0", ""), ("S0", "wannier_6"), ("S4", "wannier_5"),
                                       ("S4", "wannier_11"), ("S5", "wannier_14"), ("S3IIArea", "wannier_17"),
                                       ("S2", "wannier_011"), ("E0", "wannier_15"), ("E0", "wannier_18"),
                                       ("S4", "wannier_8"), ("S5", "wannier_5"), ("S5", "wannier_8"),
                                       ("S6", None), ("S01", _BDD), ("M5", _BDD), ("S0", False)])
def test_forbidden_profiles(name, rep):
    with pytest.raises(ValueError):
        _model(name, rep)


@pytest.mark.parametrize("name", _CHANNELS)
def test_coordinate_controls_keep_nonuniform_input_and_reject_wannier(tmp_path, name):
    _, _, t = _newton(tmp_path, name)
    assert verify_newton(t)["first_free_error"] == 0.
    point, files, kernels = _phase(model=name)
    report = verify_phase_power(point, files, kernels)
    assert report["channels"].keys() == _CHANNELS[name] and max(report["fresh_relative"].values()) < 2.e-14
    assert np.any(files["used_n"][..., 0] != files["used_n"][..., 1])
    assert np.array_equal(files["fresh_n"][..., 0], files["fresh_n"][..., 1])
    assert np.array_equal(files["fresh_p"][..., 0], files["fresh_p"][..., 1])
    t["model"]["representation"] = point["model"]["representation"] = "wannier_5"
    with pytest.raises(ValueError, match="Newton model"):
        verify_newton(t)
    with pytest.raises(ValueError, match="phase power operator"):
        verify_phase_power(point, files, kernels)


@pytest.mark.parametrize("key", ["fresh_n", "fresh_p"])
@pytest.mark.parametrize("zero", [False, True])
def test_single_changed_bit_after_resigning(tmp_path, key, zero):
    card, root = _point(tmp_path, "S2")
    t = _read(root)
    data = _get(root, t["mode_files"], key).copy()
    if zero:
        assert data[0, 1, -1, -1] == 0.
        data[0, 1, -1, -1] = complex(0., -0.)
    else:
        data[-1, -1, -1, -1] = np.nextafter(data[-1, -1, -1, -1].real, np.inf)
    t["mode_files"][key] = _raw(root/(key+".bin"), data)
    _publish(root, t)
    with pytest.raises(ValueError, match="S rings "+key):
        verify_modular(card, root)


def test_resealed_s_record_cannot_use_legacy_defaults(tmp_path):
    card, root = _point(tmp_path, "S1")
    saved = _read(root)
    for key in ("request", "operator", "iteration", "source_identity", "groups", "kernel_witness",
                "projector_im", "projector_re", "measure", "units", "energy_origin"):
        _publish(root, {k: v for k, v in saved.items() if k != key})
        with pytest.raises(ValueError, match="modular S"):
            verify_modular(card, root)
    for path, value in ((("model", "lo"), "off"), (("model", "groups"), "two_lo_one_elsewhere"),
                        (("units", "power"), "eV"), (("groups", "charge"), [0.]),
                        (("configuration", "eta_meV"), .001), (("passport", "donor_cells_cm2"), [0.]*3),
                        (("groups", "transfers"), []), (("kernel_witness", "LO", "group"), [1, 2]),
                        (("kernel_witness", "acoustic", "shifts"), [0, 2]),
                        (("plan", "kernel_bytes"), saved["plan"]["kernel_bytes"]+1)):
        changed = deepcopy(saved)
        obj = changed
        for field in path[:-1]:
            obj = obj[field]
        obj[path[-1]] = value
        _publish(root, changed)
        with pytest.raises(ValueError):
            verify_modular(card, root)


def test_resealed_s0_cannot_enable_lo_or_use_negative_rates(tmp_path):
    card, root = _point(tmp_path, "S0")
    t = _read(root)
    extra = deepcopy(t)
    for key in ("channels", "kernel_witness"):
        extra[key]["LO"] = extra[key]["acoustic"]
    _publish(root, extra)
    with pytest.raises(ValueError, match="kernel channels"):
        verify_modular(card, root)
    record = t["kernel_witness"]["acoustic"]
    path = root/"kernels"/"acoustic_covariance.bin"
    values = np.fromfile(path, dtype="<f8").reshape(record["covariance"]["shape"], order="F")
    values[-1, 0, -1, 0] *= -1.
    record["covariance"] = _raw(path, values)
    _publish(root, t)
    with pytest.raises(ValueError, match="S diagonal covariance acoustic"):
        verify_modular(card, root)


@pytest.mark.parametrize("name", _CHANNELS)
@pytest.mark.parametrize("s,shift", [(3, -1), (5, 0)])
def test_grouped_la_cost_and_joint_anchors(tmp_path, name, s, shift):
    t, disk, prices = _plan(s, shift, name, "refine")
    coarse = t["plan"]["offgrid"]
    verify_cell_plan(t)
    verify_resolved_plan(t, coarse, disk)
    assert resolved_cost(t, coarse) == prices
    bad = deepcopy(t)
    bad["inherited_kernels"].get("LO", bad["inherited_kernels"]["acoustic"])["covariance"]["shape"][-1] = 3
    with pytest.raises(ValueError, match="inherited kernel"):
        verify_cell_plan(bad)
    root, record = _joint(tmp_path, s=s, shift=shift, model=name)
    result = _check(root, record)
    la = result["la_sampling"]
    assert result["partners"].keys() == _CHANNELS[name] and result["partners"]["acoustic"] == list(range(s+1))
    assert la["inherited"]["energy_groups"] == s and la["resolved"]["energy_groups"] == 1
    assert la["pairs"]["projection_verified"] and la["pairs"]["support_verified"]
    assert result["exchange_integrated"]["power"] > 0. and abs(la["path_error_integrated_W_cm2"]) < 1.e-9


def test_held_is_subject_to_the_same_ring_check(tmp_path):
    root, t = _joint(tmp_path, model="S0")
    area, record = root/"offgrid"/"held", t["offgrid_files"]["held"]
    x = _get(area, record, "fresh_p").copy()
    x[0, 0, -1, -1] = np.nextafter(x[0, 0, -1, -1].real, np.inf)
    record["fresh_p"] = _raw(area/"fresh_p.bin", x)
    with pytest.raises(ValueError, match="S rings fresh_p"):
        _check(root, t)


@pytest.mark.parametrize("name", ("S0", "S2"))
def test_resolved_direct_step_and_restart_without_lo(tmp_path, name):
    template = _template(tmp_path)
    card, root = _case(tmp_path, template, model=name, dense=True)
    _seal(root, _read(root))
    row = verify_modular(card, root, green=True)
    assert row["fresh_identical_by_ring"] and row["offgrid_replay"]["checked_arrays"] == 48
    assert "LO" not in row["kernel_replay"]["channels"] and row["green_samples"]
    child, branch = _case(tmp_path, template, model=name, parent=root, label="next", shift=-1)
    _seal(branch, _read(branch))
    replay = verify_modular(child, branch, restart=root)
    assert replay["restart"]["input_verified"] and replay["restart"]["kernel_files_checked"]
    changed = _read(branch)
    del changed["plan"]["la_sampling"]["pair_version"]
    _publish(branch, changed)
    with pytest.raises(ValueError, match="pair version"):
        verify_modular(child, branch, restart=root)
