"""Подмены заголовка независимого Z, родителя и источника повтора до чтения матриц."""
from copy import deepcopy

import pytest

from test_equilibrium_bdd_export import _sha, _toml
from qcl_negf_results import modular_phase_run as phases
from qcl_negf_results.equilibrium_bdd_checkpoint import _PACKAGES


def _header():
    sources = {key: dict(uuid=uuid, version="0.2.0", source_tree_sha256="b"*64)
               for key, uuid in _PACKAGES.items()}
    rule = dict(nodes=[-.25, .25], weights=[.5, .5], gamma_degree=7, transfer="resolved")
    request = dict(schema="qcl-modular-phase-input/v1", base="base.toml", shift=0,
                   save_free=True, phase_rule=dict(rule, phase_la="aligned", grouped_free_la=False,
                                                  flux_steps=0, regularize=False, reduce_la=False, real_history=False))
    return dict(schema="qcl-modular-phases/v1", process="completed", diagnostic_only=True,
                physical_validation="pending", full_mass_verified=False, mode_endian="little",
                energy_origin="Eref", measure="spin dE/(2pi) k dk/(2pi)",
                units=dict(energy="E0", voltage="E0/e", current="A/cm^2", power="W/cm^2", profile="N0"),
                operator=dict(backend="band", dispersion="causal", quadrature="fixed_phases", rule=rule),
                versions=dict(core_revision="1"*40, core_git_tree_sha1="2"*40, tree_verified=True,
                              julia="1.13.4", runner=dict(uuid=_PACKAGES["runner"], version="0.2.0")),
                source_identity=sources, request=request,
                iteration=dict(blend=.5, check_pairs=True, prepare="none", steps=0, free=1),
                phase_budget=dict(history=0), checks=[dict(_zero(), files={})], shift=0,
                model={}, configuration={}, axes={}, passport={}, kernel_witness={}, mu=0.,
                base_sha256=_sha(b""), input_sha256="a"*64)


def _write(root, t):
    root.mkdir(exist_ok=True)
    data = _toml(t)
    (root/"summary.toml").write_bytes(data)
    return _sha(data)


def _read(tmp_path, monkeypatch, target, key, value, **kw):
    """Файлы имеют правильные хеши, но недопустимое содержание."""
    t = _header()
    card = tmp_path/"Z.toml"
    raw = _toml(t["request"])
    card.write_bytes(raw)
    (tmp_path/"base.toml").write_bytes(b"")
    t["input_sha256"] = _sha(raw)
    parent, ref = deepcopy(t), deepcopy(t)
    changed = {"Z": t, "parent": parent, "ref": ref}[target]
    parts = key.split(".")
    for section in parts[:-1]:
        changed = changed[section]
    changed[parts[-1]] = value
    if target != "Z":
        digest = _write(tmp_path/"parent", parent)
        t.update(previous_sha256=digest, restart_mode="used")
        kw.update(restart=tmp_path/"parent", digest=digest)
    if target == "ref":
        digest = _write(tmp_path/"source", ref)
        (tmp_path/"source"/"step_1").mkdir(exist_ok=True)
        t.update(schema="qcl-modular-phase-replay/v1", replay=[dict(summary_sha256=digest, step=1)])
        kw["replay"] = [(tmp_path/"source", digest, 1)]
    _write(tmp_path, t)

    def reached(*args):
        raise AssertionError("matrix stage")

    monkeypatch.setattr(phases, "_base_inputs", reached)
    return phases.verify_modular_phases(card, tmp_path, **kw)


@pytest.mark.parametrize("target", ["Z", "parent", "ref"])
@pytest.mark.parametrize("key,value", [
    ("operator.backend", "direct"), ("operator.dispersion", "truncated"),
    ("units.current", "A/m^2"), ("measure", "dE"), ("energy_origin", "unknown"),
    ("source_identity.core.uuid", "wrong"), ("source_identity.runner.uuid", "wrong"),
    ("versions.runner.uuid", "wrong"), ("source_identity.runner.version", "0.1.0"),
    ("source_identity.core.version", "wrong"), ("source_identity.core.source_tree_sha256", "1234"),
    ("versions.core_git_tree_sha1", "f"*39), ("versions.core_revision", "x"*40),
    ("versions.tree_verified", False), ("versions.julia", ""),
])
def test_header_mutations_are_rejected_before_arrays(tmp_path, monkeypatch, target, key, value):
    with pytest.raises(ValueError, match="phase|BDD"):
        _read(tmp_path, monkeypatch, target, key, value)


@pytest.mark.parametrize("target", ["Z", "parent", "ref"])
def test_well_formed_header_can_be_bound_to_trusted_versions(tmp_path, monkeypatch, target):
    header = _header()
    pin = {key: header[key] for key in ("versions", "source_identity")}
    with pytest.raises(AssertionError, match="matrix stage"):
        _read(tmp_path, monkeypatch, target, "versions.julia", "1.13.4", expected_packages=pin)
    for key, value in (("versions.core_git_tree_sha1", "c"*40), ("versions.core_revision", "a"*40),
                       ("source_identity.core.version", "0.9.9"), ("source_identity.core.source_tree_sha256", "f"*64)):
        with pytest.raises(ValueError, match="phase packages"):
            _read(tmp_path, monkeypatch, target, key, value, expected_packages=pin)


def _zero():
    m = dict.fromkeys(("rP", "mean", "dU", "wn", "wp", "width", "dyson", "psd_relative", "jump",
                       "spread", "seam_L1", "continuity_L1", "collision_used", "collision_fresh", "kms",
                       "continuity_max", "field_plus_used", "field_plus_fresh", "energy_continuity",
                       "seam_power"), 0.)
    m.update(I=1., maximum_current=.07, window=.002)
    energy = dict(channel_gap=0., pair_error=0., balance=m)
    return dict(i=1, metrics=m, rows=[m], energy=energy, failures=["maximum_current", "window"],
                window=dict(by_ring=[.0001, .002]), current=[0., -.07, .01])


@pytest.mark.parametrize("bad", [.5, .0001])
def test_window_maximum_must_agree_even_on_same_side_of_threshold(bad):
    row = _zero()
    measured = dict(window=.002, maximum_current=.07)
    assert phases._phase_decision(row, 0, measured)["failed"] == ["maximum_current", "window"]
    with pytest.raises(ValueError, match="window"):
        phases._phase_decision(row, 0, dict(measured, window=bad))
    with pytest.raises(ValueError, match="window"):
        phases._phase_decision(dict(row, window=dict(by_ring=[.0001, bad])), 0, measured)
    with pytest.raises(ValueError, match="current"):
        phases._phase_decision(dict(row, current=[-.001, 0., .01]), 0, measured)


def test_only_first_ring_of_first_step_changed():
    t = _header()
    t["request"]["free"] = t["iteration"]["free"] = 5
    t["checks"] = [dict(_zero(), i=i) for i in range(1, 6)]
    phases._phase_header(t)
    t["checks"][0]["window"]["by_ring"][0] = .5
    with pytest.raises(ValueError, match="window maximum"):
        phases._phase_header(t)
