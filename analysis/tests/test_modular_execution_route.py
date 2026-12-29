"""Выбор базового паспорта и реально действующих параметров модульного Solver."""

import pytest

from qcl_negf_results.modular import _check_execution_route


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
    for changed in (dict(phase_la="aligned"), dict(exchange_fraction=.1), dict(history=10),
                    dict(shift=3), dict(start="fresh"), dict(charge_method="metric")):
        with pytest.raises(ValueError, match="execution route"):
            _check_execution_route(dict(record, execution_route=route | changed), record)
