"""Суммы погрешностей наблюдаемых на трёх правилах."""
import numpy as np
import pytest

from qcl_negf_results.modular_phase_evidence import phase_error_budget


def _case():
    tail = dict(available=True, rings=[dict(k=1, matrix_limit=1.e-6)], number_limit=1.e-13)
    b = dict(spread=0., seam_L1=0., continuity_L1=0., collision_used=0., collision_fresh=0.,
             field=0., used=0., fresh=0., field_plus_used=0., field_plus_fresh=0.,
             energy_continuity=0., seam_power=0.)
    trials = [dict(order=j, faces=[1., 1., 1.], profile=[[.25], [.75]], mass=[.0002],
                   number=1., rP=0., dU=0., limited=0, mean_products=b.copy(), phase_products=b.copy(),
                   previous=dict(mass=[1.e-6])) for j in (1, 2, -2)]
    return dict(trials=trials, tails=tail)


def test_errors_before_averaging():
    case = _case()
    trial = case["trials"][1]
    trial["profile"] = [[.25+3.e-11], [.75-3.e-11]]
    trial["mean_products"].update(channel_LO=.00002, channel_acoustic=-.00002)
    for i in (0, 2):
        case["trials"][i]["mean_products"].update(channel_LO=0., channel_acoustic=0.)
    report = phase_error_budget(case)
    assert report["failed"] == ["profile_L1", "mean_products.field_plus_fresh"]
    assert report["measures"]["mass.1"]["uncertainty"] == pytest.approx(3.e-6)
    assert report["measures"]["mean_products.field_plus_fresh"]["uncertainty"] == pytest.approx(8.e-5)


def test_thermal_measure_and_exterior_are_required():
    case = _case()
    thermal = dict(rings=[dict(full=[.25, .75], direct=[.25, .75])],
                   truncation=0., order_L1=0., raw_L1=0.)
    assert phase_error_budget(case, equilibrium=thermal)["failed"] == ["face.0", "face.1", "face.2"]
    thermal["rings"][0]["direct"] = [.15, .85]
    with pytest.raises(ValueError, match="different thermal"):
        phase_error_budget(case, equilibrium=thermal)
    case["tails"]["available"] = False
    with pytest.raises(ValueError, match="exterior"):
        phase_error_budget(case)
    case = _case()
    case["trials"][2]["rP"] = np.nan
    with pytest.raises(ValueError, match="invalid error"):
        phase_error_budget(case)

def test_peak_screen_needs_agreement_on_each_panel():
    from qcl_negf_results.modular_phase_evidence import phase_peak_screen

    case = dict(_case(), parent="e"*64, index=5)
    def change(n):
        return dict(sheet_L1=n, local_L1=n, net_L1=0.)
    row = dict(k=1, panels=4, arc_change=change(2.e-11), real_change=change(3.e-11),
               arc_vs_fine=change(2.e-11), negative_mass=0., sum_error=1.e-6)
    curves = dict(parent="e"*64, index=5, arcs=[12, 16], real=[4, 6], rings=[row])
    screen = phase_peak_screen(case, curves)
    assert screen["sheet"] == pytest.approx(7.e-11)
    assert not screen["unresolved"]
    row["real_change"] = change(6.e-11)
    assert "number" in phase_peak_screen(case, curves)["unresolved"]
    row["real_change"] = change(-1.)
    with pytest.raises(ValueError, match="invalid panel"):
        phase_peak_screen(case, curves)
    curves["parent"] = "b"*64
    with pytest.raises(ValueError, match="phase source"):
        phase_peak_screen(case, curves)
    with pytest.raises(ValueError, match="phase source"):
        phase_peak_screen(case, dict(curves, parent=case["parent"], index=1))
    curves.update(parent=case["parent"], rings=[])
    with pytest.raises(ValueError, match="rings"):
        phase_peak_screen(case, curves)

@pytest.mark.parametrize("damage", ["tail", "shape", "mass", "fermi", "limited", "orders", "channel"])
def test_missing_or_negative_evidence_cannot_improve_a_margin(damage):
    case = _case()
    trial = case["trials"][-1]
    if damage == "tail":
        case["tails"]["number_limit"] = -1.e-14
    elif damage == "shape":
        trial["profile"] = [[.25, 0.], [.75, 0.]]
    elif damage == "mass":
        trial["mass"].append(0.)
    elif damage == "limited":
        trial["limited"] = -2
    elif damage == "orders":
        case["trials"][1]["order"] = 0
        trial["order"] = 2
        case["trials"].append(dict(trial, order=-4))
    elif damage == "channel":
        trial["mean_products"]["channel_LO"] = 1.
    eq = None
    if damage == "fermi":
        eq = dict(rings=[dict(full=[.25, .75], direct=[.25, .75])],
                  truncation=1.e-16, order_L1=5.e-13, raw_L1=-1.e-13)
    with pytest.raises(ValueError):
        phase_error_budget(case, equilibrium=eq)


def test_step_evidence_preserves_first_failure_and_partial_checks():
    from qcl_negf_results.modular_phase_evidence import phase_step_evidence

    source = "e"*64
    runs = dict(_case(), index=1, parent=source)
    t = runs["trials"][0]
    t["mean"] = 1.
    t["identities"] = {k: {"relative": 0.} for k in (
        "sigma", "L", "P", "used_n", "used_p", "fresh_n", "fresh_p", "mass")}
    t["identities"]["face_current"] = {"physical_L1": 0.}
    m = dict(t["mean_products"], I=1., current_mean=1., wn=0., wp=0., width=0., dyson=0.,
             mean=0., jump=0., psd_relative=0., continuity_max=0.)
    row = dict(i=1, metrics=m, current=t["faces"], profile=[.25, .75],
               failures=["continuity_L1"], energy=dict(balance=t["phase_products"]))
    reading = dict(failures=row["failures"], kms={}, number=1., current=1., B0=0., Bphi=0.,
                   wn=1.e-7, wp=0.)
    state = dict(lines={k: {"worst": 0.} for k in ("L", "P", "sigma", "n", "p")}, potential=0., maximum=0.)

    def evidence():
        return phase_step_evidence(row, reading, state, runs, source=source, at_zero=False)

    assert evidence()["failed"][:2] == ["continuity_L1", "phase_wn"]
    assert evidence()["pending"] == ["peaks"]
    reading["direct_checks"] = dict(failed=["poisson"], disagreements={"poisson": {}})
    assert evidence()["failed"][:3] == ["continuity_L1", "poisson", "phase_wn"]
    assert evidence()["pending"] == ["direct.poisson", "peaks"]
    del reading["direct_checks"]
    state["lines"]["p"]["worst"] = 1.e-6
    with pytest.raises(ValueError):
        evidence()
    state["maximum"] = 1.e-6
    assert "state" in evidence()["failed"]
    runs["tails"]["available"] = False
    assert evidence()["pending"] == ["tail", "peaks"]
    runs["index"] = 2
    with pytest.raises(ValueError, match="unbound"):
        evidence()
