"""Пороги независимых измерений и журнала свободного шага."""
import math

import pytest

from qcl_negf_results.equilibrium_bdd_history import AMPS, POWER
from qcl_negf_results.modular_history import solver_failures
from qcl_negf_results.modular_observables import _failures


@pytest.mark.parametrize("shift", [0, -2, 1])
@pytest.mark.parametrize(("jump", "expected"), [
    (math.nextafter(1.e-10, 0.), []),
    (1.e-10, []),
    (math.nextafter(1.e-10, 1.), ["jump"]),
    (1.e-9, ["jump"]),
    (1.e-8, ["jump"]),
])
def test_spectral_identity_is_stricter_than_source_change(shift, jump, expected):
    m = dict.fromkeys((*AMPS, *POWER), 0.)
    m.update(I=1., rP=0., mean=0., dU=0., wn=1.e-8, wp=1.e-8, width=1.e-8, dyson=0.,
             psd_relative=0., jump=jump, continuity_max=0., window=0.)
    if not shift:
        m["kms"] = 0.
    assert _failures(m, 0.) == expected
    assert solver_failures(m, shift) == expected


def test_common_failure_order_and_missing_dyson():
    m = dict.fromkeys((*AMPS, *POWER), 0.)
    m.update(I=1., rP=0., mean=0., dU=0., wn=1.e-7, wp=0., width=0., dyson=2.e-8,
             psd_relative=-1.e-8, jump=0., continuity_max=.07, window=0.,
             field_plus_used=1e-4, seam_power=1e-4, energy_continuity=1e-4)
    reported = solver_failures(m, 1)
    assert reported == ["wn", "dyson", "psd", "continuity_max", "field_plus_used", "energy_continuity", "seam_power"]
    assert _failures(m, 0.) == [k for k in reported if k not in ("dyson", "continuity_max")]
