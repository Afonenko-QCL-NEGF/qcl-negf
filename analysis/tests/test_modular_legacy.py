"""Первое допустимое завершение подготовки и границы независимых измерений."""
from copy import deepcopy

import pytest

from test_modular_phase_integrity import _zero
from test_modular_phase_charge import _sample as _charge
from test_modular_steps import _advance, _publish, _sample
from qcl_negf_results.modular import verify_modular
from qcl_negf_results.modular_phase_charge import charge_usage
from qcl_negf_results.modular_phase_run import _phase_decision, _preparation


def _thermal(*pairs, steps=224):
    rows = [dict(step=i, mode="thermal", mu=mu,
                 metrics=dict(I=1., after=1., wn=0., wp=0., width=0., rP=0., dU=0., dmu=dmu))
            for i, (mu, dmu) in enumerate(pairs, 1)]
    return dict(preparation=rows, iteration=dict(prepare="thermal"), request=dict(steps=steps),
                shift=0, mu=rows[-1]["mu"])


def test_legacy_first_ready_and_budget():
    with pytest.raises(ValueError, match="preparation stop"):
        _preparation(_thermal((0., 1.)))
    with pytest.raises(ValueError, match="preparation stop"):
        _preparation(_thermal((0., 1.e-11), (0., 0.), steps=2))
    _preparation(_thermal((0., 1.), steps=1))
    _preparation(_thermal((0., 1.e-11)))
    _preparation(_thermal((0., 1.), (0., 0.)))


@pytest.mark.parametrize("target", ["mu", "dmu"])
def test_thermal_difference_between_rows(target):
    t = _thermal((0., 1.), (.5, .5), (.5, 0.))
    _preparation(t)
    row = t["preparation"][1]
    (row if target == "mu" else row["metrics"])[target] = .25
    with pytest.raises(ValueError, match="dmu"):
        _preparation(t)


def test_flux_does_not_stop_legacy_preparation():
    t = _thermal((0., 0.), (0., 0.))
    t.update(shift=1, flux_steps=1, iteration=dict(prepare="transfer"))
    for row in t["preparation"]:
        row["mode"] = "transfer"
        del row["metrics"]["dmu"]
    first, last = t["preparation"]
    first["mixing"] = dict(coeff=[1.], clipped=0)
    first["metrics"].update(flux_up=.5, flux_down=.7, flux_peak=.3, flux_offset=.01, flux_skipped=0)
    _preparation(t)
    last["metrics"]["width"] = 2.e-11
    with pytest.raises(ValueError, match="preparation stop"):
        _preparation(t)


def test_anderson_stops_on_legacy_criterion_even_if_charge_is_ready():
    t = _charge()
    t["iteration"]["steps"] = t["request"]["steps"] = 2
    c = t["preparation"][0]["charge"]
    c.update(ready=True, exhausted=False, Q=0., D=0., wn=0., wp=0., width=0., dU=0., rP=0.,
             residual=0., prediction_error=-.125)
    usage = t["method_usage"]["phase"]["charge"]
    usage.update(ready=True, exhausted=False)
    charge_usage(t)
    t["charge_method"] = c["method"] = usage["method"] = "anderson"
    del t["number_metric"]
    with pytest.raises(ValueError, match="first stop"):
        charge_usage(t)
    t["preparation"][0]["metrics"].update(I=1., before=1., wn=0., wp=0., width=0., dU=0., rP=0.)
    c["legacy_stop"] = usage["legacy_stop"] = True
    charge_usage(t)


@pytest.mark.parametrize("shift", [0, 1])
def test_dyson_without_independent_measurement(shift):
    row = deepcopy(_zero())
    m = row["metrics"]
    m.update(dyson=2.e-8, window=0., maximum_current=0.)
    row.update(window=dict(by_ring=[0.]), current=[0.], failures=["dyson"])
    result = _phase_decision(row, shift, dict(window=0.))
    assert result["unchecked_failures"] == ["dyson"]
    assert not result["failed"] and not result["independent_passed"]
    assert {"dyson", "continuity_max", "psd"} <= set(result["unchecked"])
    assert ("kms" in result["unchecked"]) == (shift == 0)


def test_ordinary_unchecked_dyson(tmp_path):
    card, root = _sample(tmp_path)
    t = _advance(card, root)
    first = t["checks"][0]
    first["metrics"]["dyson"] = 2.e-8
    first["failures"].insert(first["failures"].index("width")+1, "dyson")
    _publish(root, t)
    result = verify_modular(card, root)
    earlier, = result["history"]["earlier_free"]
    assert earlier["unchecked_failures"] == ["dyson"]
    assert not earlier["independent_passed"] and not result["independent_passed"]
