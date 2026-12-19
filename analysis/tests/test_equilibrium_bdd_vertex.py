"""Оба конца токовой вершины и координатный профиль при сохранённом БДД."""
import pytest

from qcl_negf_results.equilibrium_bdd_vertex import verify_vertex


def _report():
    # Координатный БДД неоднороден. Добавка даёт ровный профиль.
    # Результат свободного участка при этом остаётся unbalanced.
    v = dict(first_end=[.25, -.5, .25], second_end=[.75, -1., .25],
             cells=[.5, -.75, .25], correction=[0., -.5, .25, 0.],
             bdd=[2., 2.5, 1.75, 2.], current=[2.]*4, spread=0., projection_error=1e-13)
    c = dict(current=v["bdd"].copy(), balance=dict(spread=.75, collision_fresh=0.),
             seam=[[3., -1.], [1., 1.]], collision=[[1., -1.], [.7, -.7]])
    return dict(status="unbalanced", vertex=v, currents=c)


def test_two_orientations_and_declared_limit():
    f = _report()
    v = verify_vertex(f, 3)
    assert v["bdd_spread_A_cm2"] == .75 and v["spread"] == 0.
    assert v["peak_correction_A_cm2"] == .5 and v["trace_error_A_cm2"] == 0.
    assert not v["independent_replay"] and v["verification"] == "arithmetic_only"
    assert f["status"] == "unbalanced"


@pytest.mark.parametrize("kind", [
    "transfer", "orientation", "cells", "correction", "current", "bdd", "spread", "projection",
    "drift", "axis", "empty", "seam", "collision", "bool", "nan", "accepted",
])
def test_bad_vertex(kind):
    f = _report()
    v = f["vertex"]
    if kind == "transfer":
        # Сохраняет профиль поправки, меняет только два полных следа.
        v["first_end"][0] += .1
        v["second_end"][0] -= .1
    elif kind == "orientation":
        v["second_end"].reverse()
    elif kind in ("cells", "correction", "current", "bdd"):
        v[kind][1] += .01
    elif kind == "spread":
        v[kind] = .75
    elif kind == "projection":
        v["projection_error"] = 1.1e-8
    elif kind == "drift":
        f["status"] = "drift"
    elif kind == "axis":
        v["first_end"] = [v["first_end"]]
    elif kind == "empty":
        del v["second_end"]
    elif kind in ("seam", "collision"):
        f["currents"][kind][1][0] -= .01
    elif kind == "bool":
        v["correction"][-1] = False
    elif kind == "nan":
        v["cells"][0] = float("nan")
    else:
        v["accepted"] = True
    with pytest.raises(ValueError):
        verify_vertex(f, 3)
