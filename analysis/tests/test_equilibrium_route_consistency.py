"""Данные траектории и данные состояния при повторном измерении БДД."""
import pytest

from qcl_negf_results.equilibrium_bdd_checkpoint import _compare, _compare_prepared
from qcl_negf_results.equilibrium_bdd_cutoffs import _tail_bytes


@pytest.mark.parametrize("event", ["halving", "occupied_transfer"])
def test_preparation_events_do_not_change_checkpoint_observables(event):
    old = dict(mode="prepare", step=3, amount=1e-14, current=.02)
    new = dict(mode="replay", step=1, amount=0., current=.02)
    _compare_prepared(old, new)
    old[event] = dict(fraction=.5)
    _compare_prepared(old, new)
    with pytest.raises(ValueError, match="restart row keys"):
        _compare(old, new)
    with pytest.raises(ValueError, match="restart row keys"):
        _compare_prepared(old, new | {event: old[event]})
    with pytest.raises(ValueError, match="repeated current"):
        _compare_prepared(old, new | {"current": .1})


def test_local_product_does_not_store_amplitude_probes():
    cfg = dict(cells=[1, 2], rank=3, rings=2, bdd_periods=3)
    p = dict(acoustic=dict(emission=[1., 2.]), interfaces_nm=[0., 1.])
    sizes = dict(k_prime=5, k=2)
    amplitude = _tail_bytes(dict(configuration=cfg, passport=p), sizes, 1)
    cfg["bdd_interface"] = "local_product"
    assert amplitude-_tail_bytes(dict(configuration=cfg, passport=p), sizes, 1) == 16*5*2
