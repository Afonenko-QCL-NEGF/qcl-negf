"""Контроль двух мер LA при интегрировании внутри каждой подъячейки БДД."""
from copy import deepcopy

import numpy as np
import pytest
from test_modular_cell_subcells import _plan
from test_modular_resolved_pairs import _case

from qcl_negf_results.modular import verify_modular
from qcl_negf_results.modular_cells import verify_cell_plan
from qcl_negf_results.modular_resolved_la import (
    check_rebuilt,
    joint_la,
    resolved_cost,
    verify_resolved_plan,
)


def _joint(s=3, shift=1, model="M5", method="fejer2"):
    """Малый план с двумя сохранёнными шагами и одной финальной опорой held."""
    t, (_, saved, logs) = _plan(s, shift, model, method)
    a, p, env = t["axes"], t["plan"], t["environment"]
    t["request"].update(model=model, la_sampling="resolved", check_pairs=True)
    t["operator"].update(la_sampling="resolved")
    t["passport"].update(voltage_per_period_V=0., lattice_K=140., lo_K=140.)
    a["energy_scale_eV"] = .2
    # Отсечка в 1.5 исходных шага. Последняя оболочка неполная
    # на обеих сетках, n не получается умножением исходного числа на s.
    t["passport"]["acoustic"].update(model="inelastic", elastic=False, cutoff=.375, cutoff_meV=75.,
                                     temperature_K=140., vertex="cell", nangle=4, order=8, phase_limit=8.,
                                     step=.25, kT=a["kT"])
    n = {3: 5, 5: 8}[s]
    t["inherited_kernels"] = deepcopy(t["kernel_witness"])
    t["kernel_witness"]["acoustic"].update(shifts=list(range(n+1)), covariance={"shape": [3, 1, n+1, 1]})
    t["la_pairs"] = {}
    for label in ("rebuilt", "retained", "held"):
        t["offgrid_files"][label] = {}
        t["offgrid_controls"][label] = {}
    t["offgrid"].update(exchange_actual={}, sources_inherited={}, within={}, within_inherited={},
                        exchange_integrated={})
    # Три пары колец, три координаты, нулевая оболочка каждой меры.
    matrix, e = 1440*s, 5*s
    rings = (72+5632)*(n+4)+2**20
    extra = 24*matrix+24*(259+32*(n+1))+9728*(n+1)+128*e+2**21+2*rings
    disk = 24*(n+7)+4096*(n+1)+2**20+rings
    joint = 12*matrix+2**20
    p["la_sampling"] = {"pair_version": 1, "coarse_shifts": 2, "fine_shifts": n, "step": a["step"],
                        "extra_bytes": extra, "disk_bytes": disk}
    p["joint_la"] = {"version": 1, "extra_bytes": joint}
    record = 7*matrix+64*e+96+65536
    # Два основных шага, transfer и пять исходных центров. По одному
    # набору ячеек на шаг. Для LA дополнительно rebuilt, retained и held.
    base = 3*record+76032+2**20+p["kernel_bytes"]+2**24+2048*(e+9)+5*(32768+384)+2*(saved+logs)
    total = 3*record+disk+2**20
    env.update(required_disk_bytes=base+total, required_memory_bytes=p["required_bytes"]+extra+joint)
    return t, base, (extra+joint, total)


@pytest.mark.parametrize("s,shift,model", [(3, 1, "M5"), (5, -1, "M6"), (3, 0, "M7"), (5, 1, "M8")])
@pytest.mark.parametrize("method", ["fejer2", "edge_cubic", "audit", "refine"])
def test_joint_budget_and_fixed_storage(s, shift, model, method):
    t, base, costs = _joint(s, shift, model, method)
    assert joint_la(t)
    coarse = t["plan"]["offgrid"]
    assert resolved_cost(t, coarse) == costs
    verify_cell_plan(t)
    verify_resolved_plan(t, coarse, base)
    for key in ("required_memory_bytes", "required_disk_bytes"):
        for delta in (-1, 1):
            bad = deepcopy(t)
            bad["environment"][key] += delta
            with pytest.raises(ValueError, match="budget"):
                verify_resolved_plan(bad, coarse, base)
    # В родительскую память нельзя записать число новых оболочек даже
    # после согласованной подмены всех сумм.
    bad = deepcopy(t)
    delta = 24*(t["plan"]["la_sampling"]["fine_shifts"]-2)
    bad["plan"]["kernel_bytes"] += delta
    bad["plan"]["required_bytes"] += delta
    bad["environment"]["required_memory_bytes"] += delta
    with pytest.raises(ValueError, match="kernel budget"):
        verify_cell_plan(bad)
    bad["inherited_kernels"] = deepcopy(bad["kernel_witness"])
    with pytest.raises(ValueError, match="inherited kernel"):
        verify_cell_plan(bad)


@pytest.mark.parametrize("field,key", [
    ("plan", "joint_la"), ("plan", "cell"), ("offgrid_files", "held"), ("offgrid_controls", "held"),
    ("offgrid", "exchange_integrated"), ("offgrid", "within_inherited"), ("offgrid", "within"),
    ("offgrid_files", "retained"), ("offgrid_controls", "retained"), ("request", "la_sampling"),
])
def test_joint_markers_are_inseparable(field, key):
    t, _, _ = _joint()
    del t[field][key]
    with pytest.raises(ValueError):
        joint_la(t)


def test_joint_plan_fields_and_failures():
    t, base, _ = _joint()
    coarse = t["plan"]["offgrid"]
    for key, value in (("version", True), ("version", 2), ("extra_bytes", 2**20), ("disk_bytes", 0)):
        bad = deepcopy(t)
        bad["plan"]["joint_la"][key] = value
        with pytest.raises(ValueError, match="joint LA"):
            verify_cell_plan(bad)
    for key, value in (("step", .25/3), ("shifts", 5), ("elastic", True), ("cutoff_meV", .375)):
        bad = deepcopy(t)
        bad["passport"]["acoustic"][key] = value
        with pytest.raises(ValueError):
            verify_resolved_plan(bad, coarse, base)
    for key in ("impurity", "alloy", "ifr"):
        bad = deepcopy(t)
        bad["model"][key] = True
        with pytest.raises(ValueError, match="operator"):
            verify_resolved_plan(bad, coarse, base)


@pytest.mark.parametrize("s,shift,model", [(3, 1, "M6"), (5, -1, "M7")])
def test_signed_centres_before_adding_quadrature(tmp_path, s, shift, model):
    card, root = _case(tmp_path, s=s, shift=shift, model=model)
    result = verify_modular(card, root)
    controls = result["offgrid_replay"]
    assert controls["checked_arrays"] == 48 and "within" not in controls
    assert controls["la_sampling"]["pairs"]["support_verified"]
    assert controls["la_sampling"]["resolved"]["cross_shifts"] == s-1
    assert max(controls["retained_replay"]["fresh_relative"].values()) < 1.e-12


def _exchanges():
    """Отличающиеся по G,L,P центр и среднее, по две меры LA в каждом."""
    t, _, _ = _joint(model="M7")
    names = ("used_n", "used_p", "G", "L", "P", "fresh_n", "fresh_p", "face_current",
             "used_U", "fresh_U", "profile", "current")
    common = ("G", "L", "P", "used_n", "used_p", "number", "profile", "current", "potential")
    zero = dict.fromkeys(common, 0.)
    gaps = t["offgrid"]
    gaps.update(exchange_actual=dict(zero, power=2.), exchange_integrated=dict(zero, power=3.),
                sources=zero.copy(), sources_inherited=zero.copy(),
                within=dict(zero, L=.25), within_inherited=dict(zero, L=.25))
    data = {}
    for label, amplitude, power in (("retained", 1., -2.), ("direct", 1., -4.),
                                    ("held", 2., -1.), ("result", 2., -4.)):
        files = {k: np.zeros((3, 3, 15, 2), complex) for k in names[:7]}
        files.update(face_current=np.zeros((4, 15, 2)), profile=np.zeros(3), current=np.zeros(4),
                     used_U=np.zeros(3), fresh_U=np.zeros(3))
        for name in ("G", "L", "P"):
            files[name][0, 0, 0, 0] = amplitude
        files["fresh_n"][0, 0, 0, 0] = -power
        files["fresh_p"][1, 1, 0, 0] = 1.-power
        data[label] = files
        channels = {k: {"power": power if k == "acoustic" else 0.} for k in t["channels"]}
        summary = {"metrics": {"fresh": power, "I": amplitude}, "channels": channels, "window": {}}
        meta = {k: {"shape": list(x.shape), "first": float(x.real.flat[0])} for k, x in files.items()}
        if label in ("held", "retained"):
            t["offgrid_files"][label] = meta
            t["offgrid_controls"][label] = summary
        else:
            target = t if label == "result" else t["cell_files"][-1]
            target.update(summary, mode_files=meta)
    return t, data


def test_held_is_only_compared_to_means_and_retained_to_centres():
    t, data = _exchanges()
    check_rebuilt(t, data["retained"], data["direct"], actual=True)
    check_rebuilt(t, data["held"], data["result"], integrated=True)
    with pytest.raises(ValueError, match="rebuilt G"):
        check_rebuilt(t, data["retained"], data["result"], actual=True)
    with pytest.raises(ValueError, match="rebuilt G"):
        check_rebuilt(t, data["held"], data["direct"], integrated=True)
    for option in ("actual", "integrated"):
        ref, target = ("retained", "direct") if option == "actual" else ("held", "result")
        for key in ("impurity", "alloy", "LO"):
            bad = deepcopy(t)
            bad["offgrid_controls"][ref]["channels"][key]["power"] += .25
            with pytest.raises(ValueError, match="common outputs"):
                check_rebuilt(bad, data[ref], data[target], **{option: True})
        bad = deepcopy(data[target])
        bad["used_p"].real.flat[-1] = -0.
        with pytest.raises(ValueError, match="rebuilt used_p"):
            check_rebuilt(t, data[ref], bad, **{option: True})
    t["offgrid"]["within"]["L"] += 1.e-12
    with pytest.raises(ValueError, match="within common"):
        check_rebuilt(t, data["held"], data["result"], integrated=True)
