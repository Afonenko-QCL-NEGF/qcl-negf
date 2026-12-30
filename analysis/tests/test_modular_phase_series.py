"""Сверка назначенного старта V843 до чтения матриц."""
from copy import deepcopy
import tomllib

import pytest

from test_equilibrium_bdd_export import _toml, _sha
from qcl_negf_results.modular_phase_run import _series_card, verify_modular_phases


def _series(root, marked=True, *, model="S3", preview=False, measure=None, versioned=True, base_patch=None,
            phase_la="aligned", balance_flux=False):
    cards, rows = {}, {}
    n, m = measure or ((64, 2) if preview else (192, 12) if model == "S3" else (256, 9))
    shift = n//64
    depth = 16 if model.startswith("S") else 20
    cfg = dict(lo_steps=n, energy_lo_min=-8, energy_lo_max=36, bdd_coordinates=True, bdd_periods=9,
               rank=11, cells=[1, 2, 1, 1, 1, 2, 1, 2], eta_meV=0., phase=0., study="zero-140K.yaml",
               rings=4, kmax_nm_inv=.6, gauss_edges=[0., 1/36, .25, .6944444444444445, 1.],
               gauss_orders=[1]*4, angles=64, la_order=16, la_nangle=16, la_cutoff_meV=19.,
               la_phase_limit=8., la_vertex="cell", seed_meV=.5)
    cfg.update(base_patch or {})
    base = _toml(cfg)
    (root/"expanded.toml").write_bytes(base)
    faces = [0., 4.4, 10.65, 11.74, 18.39, 20.67, 29.15, 30.06, 36.16]
    passport = dict(lattice_K=140., lo_K=140., lo_meV=36.7, lo_steps=n, device="dupont-v843",
                    spin=2., sheet_cm2=3.25e10, donor_center_nm=2.2, voltage_per_period_V=0.,
                    cells=cfg["cells"], required_faces_nm=faces, interfaces_nm=faces[:-1],
                    faces_nm=[0., 4.4, 7.525, 10.65, 11.74, 18.39, 20.67, 24.91, 29.15, 30.06, 33.11, 36.16])
    for role, parent, mode in (("F", "Z", "fresh"), ("C0", "p01-F", "used"),
                               ("H", "p01-F", "used"), ("C", "p01-C0", "used"),
                               ("Cr", "p01-C", "used")):
        name = "p01-"+role
        rule = dict(nodes=[(j+.5)/m-.5 for j in range(m)], weights=[1./m]*m, gamma_degree=7, transfer="resolved",
                    phase_la=phase_la, grouped_free_la=True, flux_steps=0, reduce_la=False,
                    regularize=False, real_history=False)
        if role == "C0":
            rule["exchange"] = .01
        req = dict(schema="qcl-modular-phase-input/v1", model=model, base="expanded.toml",
                   shift=shift, offgrid=3, phase_rule=rule, save_free=True,
                   free=8 if role in ("H", "C") else 1,
                   prepare="transfer" if role in ("H", "C") else "none", steps=1040 if role in ("H", "C") else 0)
        if marked:
            req["series_stage"] = name
            req.update(history=depth if role in ("H", "C") else 10, blend=.5, check_pairs=True, la_sampling="resolved")
            if role in ("H", "C"):
                rule.update(charge_method="legacy", real_history=True, reduce_la=True, regularize=True,
                            flux_steps=16 if balance_flux else 0)
        raw = _toml(req)
        (root/(name+".toml")).write_bytes(raw)
        cards[name] = dict(index=1, shift=shift, mV=.5734375, parent=parent, repeat=role == "Cr",
                           sha256=_sha(raw), **{"from": mode})
        rows[role] = dict(request=req, input_sha256=_sha(raw), base_sha256=_sha(base), model=dict(id=model),
                          shift=3*shift, voltage=.0005734375, axes=dict(energy_scale_eV=1.),
                          passport=deepcopy(passport), configuration=deepcopy(cfg),
                          restart_mode=mode, checks=[{}]*req["free"])
    rows["C0"]["exchange"] = dict(fraction=.01)
    rows["Cr"].update(previous_sha256="b"*64, replay=[dict(summary_sha256="b"*64, step=8)])
    index = dict(schema="qcl-v843-phase-cards/v1", model=model, base_sha256=_sha(base),
                 profile_sha256="a"*64, cards=cards)
    if marked:
        index["preview"] = preview
        index["settings"] = dict(phase_la=phase_la, charge_method="legacy", balance_flux=balance_flux,
                                 positive_flux_steps=16, transfer_steps=1040, thermal_steps=256 if n == 256 else 224,
                                 thermal_history=10, field_history=depth, midpoints=m, lo_steps=n)
        src = dict(schema="qcl-v843-phase-profile/v1", base="modular-140K.toml", unit_mV=.5734375,
                   points=[0, -1, 1, 27, 35], energy_lo_min=-8, energy_lo_max=36, offgrid=3,
                   gamma_degree=7, thermal_free=5, thermal_history=10, field_free=8, exchange=.01,
                   positive_flux_steps=16, transfer_steps=1040,
                   S3=dict(thermal_steps=224, field_history=16, midpoints=12, lo_steps=192),
                   M6=dict(thermal_steps=256, field_history=20, midpoints=9, lo_steps=256))
        if not preview and model in src:
            src[model].update(lo_steps=n, midpoints=m, thermal_steps=index["settings"]["thermal_steps"])
        profile = _toml(src)
        (root/"profile.toml").write_bytes(profile)
        index["profile_sha256"] = _sha(profile)
        if versioned:
            index["series_version"] = 1
            for row in rows.values():
                row["series"] = {k: deepcopy(index[k]) for k in ("profile_sha256", "settings", "preview")}
    (root/"index.toml").write_bytes(_toml(index))
    return rows, index


@pytest.mark.parametrize("marked", [False, True])
def test_distinguish_actual_parents_even_with_equal_legacy_cards(tmp_path, marked):
    t, plan = _series(tmp_path, marked)
    for name, parent, other in (("H", "F", "C0"), ("C", "C0", "F")):
        f = tmp_path/f"p01-{name}.toml"
        assert _series_card(f, t[name], t[parent]) == _sha(_toml(plan))
        for wrong in (None, t[other], dict(t[parent], input_sha256="a"*64)):
            with pytest.raises(ValueError, match="phase series"):
                _series_card(f, t[name], wrong)
        with pytest.raises(ValueError, match="phase series"):
            _series_card(f, dict(t[name], restart_mode="fresh"), t[parent])
    f = tmp_path/"p01-C.toml"
    plan["cards"]["p01-C"]["parent"] = "p01-F"
    (tmp_path/"index.toml").write_bytes(_toml(plan))
    with pytest.raises(ValueError, match="phase series index"):
        _series_card(f, t["C"], t["F"])


def test_only_last_step_of_signed_parent_can_repeat(tmp_path):
    t, _ = _series(tmp_path)
    f = tmp_path/"p01-Cr.toml"
    _series_card(f, t["Cr"], t["C"])
    for step, sha in ((1, "b"), (8, "c"), (True, "b")):
        with pytest.raises(ValueError, match="phase series replay"):
            _series_card(f, dict(t["Cr"], replay=[dict(step=step, summary_sha256=sha*64)]), t["C"])
    with pytest.raises(ValueError, match="phase series parent"):
        _series_card(f, t["Cr"], t["H"])


@pytest.mark.parametrize("versioned", [False, True])
@pytest.mark.parametrize("model,preview,measure", [
    ("S3", False, (192, 12)), ("M6", False, (256, 9)), ("M6", True, (64, 2)),
    ("S3IIAngle", True, (64, 3)), ("M6IIPairs", True, (64, 4)),
])
def test_current_and_archived_named_series(tmp_path, model, preview, measure, versioned):
    rows, plan = _series(tmp_path, model=model, preview=preview, measure=measure, versioned=versioned,
                         base_patch=dict(rings=16, gauss_orders=[4]*4, la_order=32, la_nangle=64))
    for role, parent in (("H", "F"), ("C", "C0"), ("Cr", "C")):
        assert _series_card(tmp_path/f"p01-{role}.toml", rows[role], rows[parent]) == _sha(_toml(plan))


@pytest.mark.parametrize("model,measure", [
    ("S3", (192, 12)), ("S4", (192, 12)), ("S5", (192, 12)),
    ("M6", (256, 9)), ("M7", (256, 9)), ("M8", (256, 9)),
])
def test_iv_series_keeps_signed_parents(tmp_path, model, measure):
    rows, plan = _series(tmp_path, model=model, measure=measure, phase_la="overlap", balance_flux=True)
    for role, parent in (("H", "F"), ("C", "C0"), ("Cr", "C")):
        card = tmp_path/f"p01-{role}.toml"
        assert _series_card(card, rows[role], rows[parent]) == _sha(_toml(plan))


@pytest.mark.parametrize("model,measure", [
    ("S4", (192, 12)), ("S5", (192, 12)), ("M7", (256, 9)), ("M8", (256, 9)),
])
def test_iv_family_measure_requires_versioned_index(tmp_path, model, measure):
    rows, _ = _series(tmp_path, model=model, measure=measure, versioned=False)
    with pytest.raises(ValueError, match="phase series measure"):
        _series_card(tmp_path/"p01-C.toml", rows["C"], rows["C0"])


def test_iv_same_measure_cannot_substitute_parent_model(tmp_path):
    rows, plan = _series(tmp_path, model="S5", measure=(192, 12))
    parent = rows["C0"]
    parent["request"]["model"] = parent["model"]["id"] = "S4"
    raw = _toml(parent["request"])
    (tmp_path/"p01-C0.toml").write_bytes(raw)
    plan["cards"]["p01-C0"]["sha256"] = parent["input_sha256"] = _sha(raw)
    (tmp_path/"index.toml").write_bytes(_toml(plan))
    with pytest.raises(ValueError, match="phase series parent"):
        _series_card(tmp_path/"p01-C.toml", rows["C"], parent)


@pytest.mark.parametrize("model,measure", [
    ("S3", (256, 9)), ("M6", (192, 12)), ("M6", (128, 18)), ("S3", (64, 36)),
    ("S4", (256, 9)), ("S5", (256, 9)), ("M7", (192, 12)), ("M8", (192, 12)),
    ("S3IIAngle", (192, 12)), ("M6IIArea", (256, 9)), ("S2", (192, 12)), ("M9", (256, 9)),
])
def test_equal_total_cannot_replace_model_measure(tmp_path, model, measure):
    # Поменяны также обе карточки, сдвиги, профиль, раскрытая база, хеши и сводки.
    rows, _ = _series(tmp_path, model=model, measure=measure)
    assert measure[0]*3*measure[1] == 6912
    with pytest.raises(ValueError, match="phase series measure"):
        _series_card(tmp_path/"p01-C.toml", rows["C"], rows["C0"])


@pytest.mark.parametrize("patch", [
    dict(energy_lo_min=-7), dict(energy_lo_max=20), dict(phase=.5), dict(bdd_periods=5),
    dict(cells=[1, 1, 2, 1, 1, 2, 1, 2]), dict(eta_meV=.01), dict(kmax_nm_inv=.59),
    dict(gauss_edges=[0., .1, .25, .6944444444444445, 1.]), dict(gauss_orders=[1, 1, 2, 0]),
    dict(angles=32), dict(la_order=8), dict(la_nangle=8), dict(la_cutoff_meV=18.),
    dict(la_phase_limit=8.1), dict(la_vertex="point"), dict(seed_meV=.25),
])
def test_resealed_series_base_cannot_coarsen_measure(tmp_path, patch):
    rows, _ = _series(tmp_path, base_patch=patch)
    with pytest.raises(ValueError):
        _series_card(tmp_path/"p01-C.toml", rows["C"], rows["C0"])


def test_resealed_base_cannot_disagree_with_saved_configuration(tmp_path):
    rows, plan = _series(tmp_path)
    raw = _toml(rows["C"]["configuration"] | {"energy_lo_max": 20})
    (tmp_path/"expanded.toml").write_bytes(raw)
    plan["base_sha256"] = _sha(raw)
    (tmp_path/"index.toml").write_bytes(_toml(plan))
    for row in rows.values():
        row["base_sha256"] = _sha(raw)
    with pytest.raises(ValueError, match="phase series base"):
        _series_card(tmp_path/"p01-C.toml", rows["C"], rows["C0"])


@pytest.mark.parametrize("key,value", [
    ("energy_lo_min", -7), ("energy_lo_max", 20), ("offgrid", 1), ("gamma_degree", 5),
    ("unit_mV", .5), ("points", [0, -1, True, 27, 35]), ("M6", dict(lo_steps=192, midpoints=12,
                                                                 thermal_steps=256, field_history=20)),
])
def test_preview_still_checks_entire_profile_after_resealing(tmp_path, key, value):
    rows, plan = _series(tmp_path, preview=True)
    profile = tmp_path/"profile.toml"
    raw = _toml(tomllib.loads(profile.read_text()) | {key: value})
    profile.write_bytes(raw)
    plan["profile_sha256"] = _sha(raw)
    (tmp_path/"index.toml").write_bytes(_toml(plan))
    for row in rows.values():
        row["series"]["profile_sha256"] = _sha(raw)
    with pytest.raises(ValueError, match="phase series profile"):
        _series_card(tmp_path/"p01-C.toml", rows["C"], rows["C0"])


def test_parent_profile_must_match_even_when_requested_cards_are_unchanged(tmp_path):
    rows, plan = _series(tmp_path)
    index, profile, card = (tmp_path/name for name in ("index.toml", "profile.toml", "p01-C.toml"))
    # Допустимое изменение бюджета M6 не меняет ни C, ни C0 у S3.
    src = tomllib.loads(profile.read_text())
    src["M6"]["thermal_steps"] -= 1
    raw = _toml(src)
    profile.write_bytes(raw)
    plan["profile_sha256"] = _sha(raw)
    index.write_bytes(_toml(plan))
    with pytest.raises(ValueError, match="phase series stamp"):
        _series_card(card, rows["C"], rows["C0"])
    rows["C"]["series"].update(profile_sha256=_sha(raw), settings=plan["settings"])
    with pytest.raises(ValueError, match="phase series parent"):
        _series_card(card, rows["C"], rows["C0"])


@pytest.mark.parametrize("role,patch", [
    ("C", dict(number_transfer="odds")), ("C", dict(regularize=False)),
    ("C", dict(spaced_history=True)), ("C", dict(reduce_la=False)),
    ("C", dict(real_history=False)), ("C0", dict(grouped_free_la=False)),
    ("C0", dict(blocked_la=True)), ("C0", dict(reuse_pairs=True)),
])
def test_new_series_cannot_hide_a_different_method_in_card_or_parent(tmp_path, role, patch):
    rows, plan = _series(tmp_path)
    row = rows[role]
    row["request"]["phase_rule"].update(patch)
    raw = _toml(row["request"])
    name = row["request"]["series_stage"]
    (tmp_path/(name+".toml")).write_bytes(raw)
    plan["cards"][name]["sha256"] = row["input_sha256"] = _sha(raw)
    (tmp_path/"index.toml").write_bytes(_toml(plan))
    with pytest.raises(ValueError, match="phase series rule"):
        _series_card(tmp_path/"p01-C.toml", rows["C"], rows["C0"])


def test_resealed_parent_cannot_rescale_seed(tmp_path):
    rows, plan = _series(tmp_path)
    row = rows["C0"]
    row["request"]["seed_factor"] = .5
    raw = _toml(row["request"])
    (tmp_path/"p01-C0.toml").write_bytes(raw)
    plan["cards"]["p01-C0"]["sha256"] = row["input_sha256"] = _sha(raw)
    (tmp_path/"index.toml").write_bytes(_toml(plan))
    with pytest.raises(ValueError, match="phase series seed factor"):
        _series_card(tmp_path/"p01-C.toml", rows["C"], row)


def test_series_stamp_cannot_be_removed_at_one_end_or_in_index(tmp_path):
    rows, plan = _series(tmp_path)
    card, index = tmp_path/"p01-Cr.toml", tmp_path/"index.toml"
    for role in ("Cr", "C"):
        bad = deepcopy(rows)
        del bad[role]["series"]
        with pytest.raises(ValueError, match="phase series"):
            _series_card(card, bad["Cr"], bad["C"])
    for patch in (dict(series_version=True), dict(series_version=2), {}):
        plan.pop("series_version", None)
        index.write_bytes(_toml(plan | patch))
        with pytest.raises(ValueError, match="phase series stamp"):
            _series_card(card, rows["Cr"], rows["C"])


@pytest.mark.parametrize("field,i", [("faces_nm", 3), ("required_faces_nm", 2), ("interfaces_nm", 2)])
def test_identically_moved_layer_still_differs_from_v843(tmp_path, field, i):
    rows, _ = _series(tmp_path)
    for row in rows.values():
        row["passport"][field][i] -= 1e-8
    with pytest.raises(ValueError, match="phase series"):
        _series_card(tmp_path/"p01-C.toml", rows["C"], rows["C0"])


def test_index_binds_name_measure_and_base(tmp_path):
    t, plan = _series(tmp_path)
    f = tmp_path/"p01-C.toml"
    row = t["C"]
    for field in (dict(shift=3), dict(voltage=1.), dict(base_sha256="e"*64),
                  dict(configuration=dict(lo_steps=256)), dict(model=dict(id="M6")),
                  dict(checks=[{}]*7), dict(request=dict(row["request"], free=7), checks=[{}]*7),
                  dict(request=dict(row["request"], series_stage="p01-H"))):
        with pytest.raises(ValueError, match="phase series"):
            _series_card(f, row | field, t["C0"])
    for key, value in (("lattice_K", 50.), ("lo_K", 50.), ("lo_meV", 36.)):
        with pytest.raises(ValueError, match="phase series material"):
            _series_card(f, dict(row, passport=row["passport"] | {key: value}), t["C0"])
    with pytest.raises(ValueError, match="phase series operation"):
        _series_card(f, row, dict(t["C0"], exchange=dict(fraction=.1)))
    for field in (dict(mV=1.), dict(index=True), dict(shift=3.), dict(repeat=0), {"from": "fresh"}):
        cards = plan["cards"].copy()
        cards["p01-C"] = cards["p01-C"] | field
        (tmp_path/"index.toml").write_bytes(_toml(dict(plan, cards=cards)))
        with pytest.raises(ValueError, match="phase series"):
            _series_card(f, row, t["C0"])
    for key, value in (("transfer_steps", 17), ("phase_la", "overlap"), ("charge_method", "metric"),
                       ("balance_flux", True), ("field_history", 20)):
        settings = plan["settings"] | {key: value}
        (tmp_path/"index.toml").write_bytes(_toml(dict(plan, settings=settings)))
        with pytest.raises(ValueError, match="phase series preparation"):
            _series_card(f, row, t["C0"])
    (tmp_path/"index.toml").write_bytes(_toml(dict(plan, preview=True)))
    with pytest.raises(ValueError, match="phase series measure"):
        _series_card(f, row, t["C0"])
    (tmp_path/"index.toml").write_bytes(_toml(plan))
    (tmp_path/"profile.toml").write_bytes(b"")
    with pytest.raises(ValueError, match="phase series profile"):
        _series_card(f, row, t["C0"])
    (tmp_path/"index.toml").unlink()
    with pytest.raises(ValueError, match="phase file"):
        _series_card(f, row, t["C0"])
    assert _series_card(f, dict(request={}), None) is None


@pytest.mark.parametrize("options,reason", [
    ({}, "operation"), (dict(measure=(256, 9)), "measure"), (dict(base_patch=dict(energy_lo_max=20)), "BDD or window"),
])
def test_public_reader_rejects_bad_series_before_arrays(tmp_path, options, reason):
    rows, _ = _series(tmp_path, **options)
    t = rows["C"]
    restart = {}
    if options:
        parent = tmp_path/"parent"
        parent.mkdir()
        raw = _toml(rows["C0"] | {"schema": "qcl-modular-phases/v1"})
        (parent/"summary.toml").write_bytes(raw)
        t["previous_sha256"] = _sha(raw)
        restart = dict(restart=parent, digest=_sha(raw))
    else:
        del t["restart_mode"]
    rule = t["request"]["phase_rule"]
    t.update(schema="qcl-modular-phases/v1", process="completed", versions=dict(tree_verified=True),
             physical_validation="pending", full_mass_verified=False, diagnostic_only=True, mode_endian="little",
             preparation_scatter="common", history_policy="regularize", history_storage="real",
             operator=dict(quadrature="fixed_phases", grouped_free_la=True,
                           rule={k: rule[k] for k in ("nodes", "weights", "gamma_degree", "transfer")}),
             phase_budget=dict(history=16), iteration=dict(prepare="transfer", steps=1040, check_pairs=True, blend=.5))
    (tmp_path/"summary.toml").write_bytes(_toml(t))
    with pytest.raises(ValueError, match="phase series "+reason):
        verify_modular_phases(tmp_path/"p01-C.toml", tmp_path, **restart)


def test_phase_start_report_checks_roles_before_ignoring_their_labels(tmp_path, monkeypatch):
    from qcl_negf_results import modular_phase_evolution as evolution

    # Здесь проверяем подлинные хеши и связь сводок до численного сравнения.
    monkeypatch.setattr(evolution, "_rule", lambda t: ([0.], [1.]))
    monkeypatch.setattr(evolution, "_arrays", lambda *args: {"used_U": [0.]})
    monkeypatch.setattr(evolution, "_exchange_witness", lambda *args: None)
    monkeypatch.setattr(evolution, "phase_start_difference", lambda *args: {})

    def source(name, parent=None, *, patch=None, series=None):
        folder = tmp_path/name
        folder.mkdir(exist_ok=True)
        req = dict(series_stage="p01-"+name, shift=3, phase_rule=dict(flux_steps=1))
        t = dict(schema="qcl-modular-phases/v1", process="completed", diagnostic_only=True,
                 request=req | (patch or {}), checks=[dict(i=1, files={})], shift=9, axes=dict(nz=1, ne=1, nk=1),
                 iteration=dict(free=1, prepare="none" if name in ("F", "C0") else "transfer"),
                 model={}, configuration=dict(lo_steps=192), versions={}, base_sha256="b"*64,
                 operator={}, mu=0., passport={}, kernel_witness={}, source_identity={}, units={},
                 measure={}, mode_endian="little")
        if parent:
            t.update(previous_sha256=parent[1], restart_mode="used")
        if series:
            t["series"] = series
        if name == "C0":
            t["exchange"] = dict(fraction=.01)
        raw = _toml(t)
        (folder/"summary.toml").write_bytes(raw)
        return folder, _sha(raw)

    f = source("F")
    c0 = source("C0", f)
    h = source("H", f)
    c = source("C", c0)
    assert evolution.phase_start_report(f, c0, [h], [c])["free"] == [{}]
    with pytest.raises(ValueError, match="different problems"):
        evolution.phase_start_report(f, c0, [h], [source("C", c0, series=dict(profile_sha256="b"*64))])
    for stage in ("p01-H", "m01-C", "p01-Cr"):
        with pytest.raises(ValueError, match="comparison stage"):
            evolution.phase_start_report(f, c0, [h], [source("C", c0, patch=dict(series_stage=stage))])
    for steps in (True, 2):
        bad = source("C", c0, patch=dict(phase_rule=dict(flux_steps=steps)))
        with pytest.raises(ValueError, match="different phase preparation"):
            evolution.phase_start_report(f, c0, [h], [bad])
