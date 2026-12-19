"""Контрпримеры к приёмке по конечному шагу, сумме листа и успешному рестарту."""
from copy import deepcopy

import pytest

from qcl_negf_results.equilibrium_bdd_screen import RULE, evaluate_screen, verify_screen


def _case():
    row = dict(number=1., direct_number=1., r_P=1e-12, jump_error=1e-11, direct_difference=0.,
               check=dict(minimum_psd=[0.], spectral_error_by_ring=[.905, .0005]))
    rows = [dict(row, mode="replay", step=1, direct_difference=.5)]
    rows += [dict(deepcopy(row), mode="free", step=i) for i in range(2, 10)]
    return dict(status="stationary", history=rows, bridge=dict(passed=True),
                vertex_window=dict(status="bounded", passed=True))


def test_no_certificate_from_one_run():
    f = _case()
    s = verify_screen(f)
    assert s["verdict"] == "unknown" and not s["failed"]
    assert s["measured_free_steps"] == 8
    assert "spectral_mass_and_occupation" in s["missing"] and "independent_read" in s["missing"]
    assert s["metrics"]["sampled_mass_error"]["value"] == .905
    assert "current_power" not in s["missing"]
    f["vertex_window"] = dict(status="unknown", passed=False)
    assert "current_power" in verify_screen(f)["missing"]
    f["vertex_window"]["status"] = "direct"
    assert verify_screen(f)["failed"] == ["current_power"]


def test_reject_earlier_profile_even_if_total_matches():
    f = _case()
    f["history"][3]["direct_difference"] = 1e-10
    assert not evaluate_screen(f)["failed"]
    f["history"][3]["direct_difference"] = .00147531
    s = verify_screen(f)
    assert s["verdict"] == "rejected" and s["failed"] == ["profile_L1"]
    assert s["metrics"]["profile_L1"] == dict(value=.00147531, limit=1e-10, unit="N0", step=4)


def test_two_integrals_and_poisson_checked_jointly():
    f = _case()
    f["history"][6].update(direct_number=1.000277533, direct_difference=.001785923, r_P=6.4e-5)
    assert verify_screen(f)["failed"] == ["direct_number", "number_difference", "profile_L1", "poisson"]
    f["bridge"]["free_zero"] = dict(measured_count=5, charge_passed=False, numerical_passed=True,
                                    spectral_window_passed=False)
    assert verify_screen(f)["failed"][0] == "zero_charge"


@pytest.mark.parametrize("bad", ["rule", "verdict", "metric", "failures", "omitted", "number"])
def test_verify_every_decision_field(bad):
    f = _case()
    f["history"][4]["direct_difference"] = .0032
    f.update(screen_rule=RULE, screen=evaluate_screen(f))
    verify_screen(f)
    if bad == "rule":
        f.pop("screen_rule")
    elif bad == "verdict":
        f["screen"]["verdict"] = "accepted"
    elif bad == "metric":
        f["screen"]["metrics"]["profile_L1"]["limit"] = .01
    elif bad == "failures":
        f["screen"]["failed"].clear()
    elif bad == "omitted":
        f.pop("screen")
    else:
        f["screen"]["measured_free_steps"] = True
    with pytest.raises(ValueError):
        verify_screen(f)


def test_blocked_zero_and_drift():
    assert verify_screen(dict(status="blocked_zero"))["verdict"] == "unknown"
    f = _case()
    f["status"] = "drift"
    assert verify_screen(f)["failed"] == ["free_drift"]
