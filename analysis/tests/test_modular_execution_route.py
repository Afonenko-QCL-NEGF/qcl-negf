"""Выбор базового паспорта и реально действующих параметров модульного Solver."""

from copy import deepcopy

import pytest
from test_equilibrium_bdd_export import _sha, _toml
from test_modular_discretization import plan

from qcl_negf_results.modular import _centre_control, _check_execution_route
from qcl_negf_results.modular_discretization import expected_discretization
from qcl_negf_results.modular_phase_run import _replay_source


def test_effective_model_and_seed():
    route = dict(model="M3", la="elastic_cutoff", representation="bdd_coordinates",
                 groups="one_per_channel", periods=5, shift=0, prepare="none", steps=0,
                 history=0, free=1, check_pairs=True, accelerator="none",
                 start="seed", origin_seed_factor=.4, seed_meV=.2)
    record = dict(request=dict(model="M3", shift=0, seed_factor=.4),
                  configuration=dict(acoustic_model="inelastic", periods=3,
                                     bdd_periods=5, seed_meV=.5, free_steps=8),
                  operator=dict(quadrature="centres"), execution_route=route)
    _check_execution_route(record)
    for changed in (dict(la="inelastic_paired"), dict(periods=3),
                    dict(seed_meV=.5), dict(free=8), dict(shift=True)):
        with pytest.raises(ValueError, match="execution route"):
            _check_execution_route(dict(record, execution_route=route | changed))
    for mode in ("history", "used", "fresh"):
        resumed = dict(route, start=mode)
        del resumed["seed_meV"]
        child = dict(record, restart_mode=mode, execution_route=resumed)
        _check_execution_route(child, record)
        for changed in (dict(model="S3"), dict(representation="wannier_11"),
                        dict(periods=3), dict(groups="two_lo_one_elsewhere")):
            with pytest.raises(ValueError, match="parent execution route"):
                _check_execution_route(child, dict(record, execution_route=route | changed))
        with pytest.raises(ValueError, match="seed_factor"):
            _check_execution_route(dict(child, request=record["request"] | {"seed_factor": .8}), record)


def test_effective_phase_route_and_legacy():
    route = dict(model="S3", la="inelastic_paired", representation="bdd_coordinates",
                 groups="one_per_channel", periods=9, shift=9, prepare="none", steps=0,
                 history=0, free=1, check_pairs=True, accelerator="diagonal",
                 start="used", origin_seed_factor=1., phase_la="overlap", free_transfer="resolved",
                 flux_steps=0, exchange_fraction=.01)
    record = dict(request=dict(model="S3", shift=3, offgrid=3, history=10),
                  configuration=dict(bdd_periods=9), restart_mode="used", exchange=dict(fraction=.01),
                  operator=dict(quadrature="fixed_phases", rule=dict(phase_la="overlap_v1", transfer="resolved")))
    _check_execution_route(record, record)
    record["request"]["series_stage"] = "p01-C0"
    with pytest.raises(ValueError, match="missing modular execution route"):
        _check_execution_route(record, record)
    _check_execution_route(dict(record, execution_route=route), record)
    with pytest.raises(ValueError, match="centre_control"):
        _check_execution_route(dict(record, execution_route=route),
                               dict(record, centre_control=dict(explicit=True, reference=False)))
    for changed in (dict(phase_la="aligned"), dict(exchange_fraction=.1), dict(history=10),
                    dict(shift=3), dict(start="fresh"), dict(charge_method="metric")):
        with pytest.raises(ValueError, match="execution route"):
            _check_execution_route(dict(record, execution_route=route | changed), record)


@pytest.mark.parametrize("model", ["S3", "M6", "S3IIAngle", "S3IIArea", "S3IIPairs",
                                   "M6IIAngle", "M6IIArea", "M6IIPairs"])
def test_centre_control_is_specific_to_v843_140k(model):
    record = plan(model)
    record["passport"].update(lattice_K=140., lo_K=140.)
    explicit = dict(explicit=True, reference=False)
    assert _centre_control(dict(record, centre_control=explicit))["centre_control"] == explicit
    for patch in (dict(model=dict(id="S4")), dict(operator=dict(quadrature="fixed_phases")),
                  dict(operator=dict(quadrature="adaptive")), dict(passport=dict(device="other")),
                  dict(passport=record["passport"] | {"lo_K": 50.})):
        assert _centre_control(record | patch) == {}
        with pytest.raises(ValueError, match="centre_control"):
            _centre_control(dict(record | patch, centre_control=explicit))


def test_phase_replay_rejects_resealed_source_discretization(tmp_path):
    # При длинном повторе родитель и источник отдельных шагов могут различаться.
    # Переподписываем сводку и ссылку на неё после каждой отдельной подмены.
    point = plan("M6")
    point["operator"].update(quadrature="fixed_phases", rule={"nodes": [-.25, .25], "transfer": "resolved"})
    point["configuration"]["seed_meV"] = .5
    point["request"]["shift"] = 1
    point["plan"]["shift"] = 1
    point["iteration"] = dict(prepare="none", steps=0, free=1, check_pairs=True)
    point.update(schema="qcl-modular-phases/v1", process="completed", diagnostic_only=True,
                 physical_validation="pending", versions={}, base_sha256="b"*64, source_identity={},
                 axes={}, units={}, measure="test", shift=1, mu=0., kernel_witness={}, checks=[dict(i=1, files={})])
    point["execution_route"].update(model="M6", representation="bdd_coordinates", shift=1, periods=9,
                                    la="inelastic_paired", groups="two_lo_one_elsewhere", phase_la="aligned",
                                    free_transfer="resolved", flux_steps=0, start="seed", origin_seed_factor=1.,
                                    seed_meV=.5, prepare="none", steps=0, history=0, free=1, check_pairs=True,
                                    accelerator="diagonal")
    point["discretization"] = expected_discretization(point)

    def replay(source, target=point):
        body = _toml(source)
        (tmp_path/"summary.toml").write_bytes(body)
        digest = _sha(body)
        record = dict(target, replay=[dict(summary_sha256=digest, step=1)])
        return _replay_source(record, 1, (tmp_path, digest, 1))

    (tmp_path/"step_1").mkdir()
    assert replay(point) == tmp_path/"step_1"
    resumed = deepcopy(point)
    resumed.update(restart_mode="used", previous_sha256="a"*64)
    resumed["execution_route"].update(start="used", origin_seed_factor=.75)
    del resumed["execution_route"]["seed_meV"]
    assert replay(resumed) == tmp_path/"step_1"
    legacy = {key: value for key, value in point.items() if key not in ("execution_route", "discretization")}
    assert replay(legacy, legacy) == tmp_path/"step_1"
    with pytest.raises(ValueError, match="discretization"):
        replay(legacy)
    for key, change in (("execution_route", dict(discretization_version=True)),
                        ("execution_route", dict(groups="one_per_channel")),
                        ("execution_route", dict(free=3)),
                        ("execution_route", dict(phase_la="overlap")),
                        ("execution_route", dict(free_transfer="mean")),
                        ("execution_route", dict(seed_meV=.4)),
                        ("iteration", dict(free=2)),
                        ("plan", dict(shift=-1)),
                        ("discretization", dict(rings=16))):
        old = deepcopy(point)
        old[key].update(change)
        with pytest.raises(ValueError, match="discretization|parent execution route"):
            replay(old)
    for key, value in (("shift", 2), ("free", 3)):
        old = deepcopy(point)
        old["execution_route"][key] = old["request"][key] = value
        old["plan" if key == "shift" else "iteration"][key] = value
        old["discretization"] = expected_discretization(old)
        with pytest.raises(ValueError, match="parent execution route"):
            replay(old)
