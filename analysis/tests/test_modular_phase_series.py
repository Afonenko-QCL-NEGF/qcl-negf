"""Сверка назначенного старта V843 до чтения матриц."""
import pytest

from test_equilibrium_bdd_export import _toml, _sha
from qcl_negf_results.modular_phase_run import _series_card, verify_modular_phases


def _series(root, marked=True):
    cards, rows = {}, {}
    base = _toml(dict(lo_steps=192))
    (root/"expanded.toml").write_bytes(base)
    for role, parent, mode in (("F", "Z", "fresh"), ("C0", "p01-F", "used"),
                               ("H", "p01-F", "used"), ("C", "p01-C0", "used"),
                               ("Cr", "p01-C", "used")):
        name = "p01-"+role
        rule = dict(nodes=[(j+.5)/12-.5 for j in range(12)], weights=[1./12]*12, gamma_degree=7, transfer="resolved",
                    phase_la="aligned", grouped_free_la=True, flux_steps=0, reduce_la=False,
                    regularize=False, real_history=False)
        if role == "C0":
            rule["exchange"] = .01
        req = dict(schema="qcl-modular-phase-input/v1", model="S3", base="expanded.toml",
                   shift=3, offgrid=3, phase_rule=rule, save_free=True,
                   free=8 if role in ("H", "C") else 1,
                   prepare="transfer" if role in ("H", "C") else "none", steps=int(role in ("H", "C")))
        if marked:
            req["series_stage"] = name
            req.update(history=10, blend=.5, check_pairs=True, la_sampling="resolved")
            if role in ("H", "C"):
                rule["charge_method"] = "legacy"
        raw = _toml(req)
        (root/(name+".toml")).write_bytes(raw)
        cards[name] = dict(index=1, shift=3, mV=.5734375, parent=parent, repeat=role == "Cr",
                           sha256=_sha(raw), **{"from": mode})
        rows[role] = dict(request=req, input_sha256=_sha(raw), base_sha256=_sha(base), model=dict(id="S3"),
                          shift=9, voltage=.0005734375, axes=dict(energy_scale_eV=1.),
                          passport=dict(lattice_K=140., lo_K=140., lo_meV=36.7),
                          configuration=dict(lo_steps=192), restart_mode=mode, checks=[{}]*req["free"])
    rows["C0"]["exchange"] = dict(fraction=.01)
    rows["Cr"].update(previous_sha256="b"*64, replay=[dict(summary_sha256="b"*64, step=8)])
    index = dict(schema="qcl-v843-phase-cards/v1", model="S3", base_sha256=_sha(base),
                 profile_sha256="a"*64, cards=cards)
    if marked:
        index["preview"] = False
        index["settings"] = dict(phase_la="aligned", charge_method="legacy", balance_flux=False,
                                 positive_flux_steps=16, transfer_steps=1, thermal_steps=224,
                                 thermal_history=10, field_history=10, midpoints=12, lo_steps=192)
        profile = _toml(dict(schema="qcl-v843-phase-profile/v1", positive_flux_steps=16, transfer_steps=1,
                             thermal_history=10, S3=dict(thermal_steps=224, field_history=10,
                                                         midpoints=12, lo_steps=192)))
        (root/"profile.toml").write_bytes(profile)
        index["profile_sha256"] = _sha(profile)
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


def test_public_reader_rejects_seed_in_place_of_c_before_arrays(tmp_path):
    rows, _ = _series(tmp_path)
    t = rows["C"]
    del t["restart_mode"]
    rule = t["request"]["phase_rule"]
    t.update(schema="qcl-modular-phases/v1", process="completed", versions=dict(tree_verified=True),
             physical_validation="pending", full_mass_verified=False, diagnostic_only=True, mode_endian="little",
             operator=dict(quadrature="fixed_phases", grouped_free_la=True,
                           rule={k: rule[k] for k in ("nodes", "weights", "gamma_degree", "transfer")}),
             phase_budget=dict(history=10), iteration=dict(prepare="transfer", steps=1, check_pairs=True, blend=.5))
    (tmp_path/"summary.toml").write_bytes(_toml(t))
    with pytest.raises(ValueError, match="phase series operation"):
        verify_modular_phases(tmp_path/"p01-C.toml", tmp_path)


def test_phase_start_report_checks_roles_before_ignoring_their_labels(tmp_path, monkeypatch):
    from qcl_negf_results import modular_phase_evolution as evolution

    # Здесь проверяем подлинные хеши и связь сводок до численного сравнения.
    monkeypatch.setattr(evolution, "_rule", lambda t: ([0.], [1.]))
    monkeypatch.setattr(evolution, "_arrays", lambda *args: {"used_U": [0.]})
    monkeypatch.setattr(evolution, "_exchange_witness", lambda *args: None)
    monkeypatch.setattr(evolution, "phase_start_difference", lambda *args: {})

    def source(name, parent=None, *, patch=None):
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
    for stage in ("p01-H", "m01-C", "p01-Cr"):
        with pytest.raises(ValueError, match="comparison stage"):
            evolution.phase_start_report(f, c0, [h], [source("C", c0, patch=dict(series_stage=stage))])
    for steps in (True, 2):
        bad = source("C", c0, patch=dict(phase_rule=dict(flux_steps=steps)))
        with pytest.raises(ValueError, match="different phase preparation"):
            evolution.phase_start_report(f, c0, [h], [bad])
