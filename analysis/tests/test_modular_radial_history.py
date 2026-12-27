"""Синтетические проверки плана и свободных шагов без решения Грина."""
import math

import pytest

from qcl_negf_results.modular_radial_history import radial_controls, radial_history


# nz=9, ne=5, nk=2, пять физических периодов, порядок 8.
# Для каждого класса заданы ранг, сумма рангов, память полюсов и всего этапа.
_REFERENCE = {
    (0, 0): (45, 225, 967392, 7177584),
    (1, 0): (81, 81, 2724768, 8898096),
    (-2, 0): (63, 117, 1731456, 7914000),
    (-2, 5): (35, 65, 681408, 6850640),
    (0, 8): (40, 200, 803312, 7007104),
}


def _point(shift=-2, modes=0, *, gauss=False, limit=256, save=False, fill=False):
    req = dict(radial_rule="gauss" if gauss else "rational", free=3, steps=4, prepare="damped", save_free=save)
    if limit != 256:
        req["radial_rank"] = limit
    opts = dict(radial_rule=req["radial_rule"], radial_order=8, radial_nodes=256, radial_rank=limit)
    rank, count, pole, extra = _REFERENCE[shift, modes]
    use = not gauss and rank <= limit
    radial = dict(opts, rank=rank, candidates=count, use_poles=use, pole_bytes=pole if use else 0,
                  extra_bytes=extra if use else 5644688, control_order=16, max_real=273 if use else 25)
    copies = 3 if save else 1
    logs = copies*2*(16384+1024*radial["max_real"])+7*16384
    memory = 2000000+radial["extra_bytes"]+3*logs
    disk = 3*copies*(7*12960+800+288+65536)+50000+2**24+2048*86+7*(32768+1152)+2*logs
    plan = dict(radial=radial, nz=9, ne=5, nk=2, periods=5, shift=shift, modes=modes, matrix=12960,
                classes=abs(shift) or 5, lengths={0: [1], 1: [5], -2: [2, 3]}[shift],
                required_bytes=memory, kernel_bytes=50000)
    if fill:
        req["start_fraction"] = .5
        memory += 2*12960+72
        disk += 2*12960+72+65536
    return dict(request=req, operator=dict(opts, periods=5, quadrature="centres"), configuration=dict(bdd_periods=5),
                iteration=dict(opts, prepare="damped", free=3, steps=4), shift=shift, plan=plan,
                channels={"acoustic": {}}, kernel_witness={"acoustic": {}},
                axes=dict(nz=9, ne=5, nk=2, wk=[1./(4*math.pi), 3./(4*math.pi)]),
                passport=dict(L0_m=1.e-9, k_nm_inv=[0., 2.]), storage=dict(required_bytes=2000000),
                model=dict(representation=f"wannier_{modes}" if modes else "bdd_coordinates"),
                environment=dict(required_memory_bytes=memory, required_disk_bytes=disk),
                radial_faces=[0., 1., 4.], radial_files=[dict(step=i) for i in ([1, 2, 3] if save else [3])])


def _row(free, fallback=0, primary=8):
    change = dict(profile=1.e-10, L=1.e-8, P=1.e-8, wn=1.e-8, wp=1.e-8, width=1.e-8)
    info = dict(coverage_verified=False, evaluations=primary+16+int(free), fallback=fallback, change=change,
                gates=["radial_fallback"] if fallback else [])
    if free:
        change.update(current=.05, power=5.e-5, channel=5.e-5)
        # Отличие от исходного радиуса — диагностическая величина.
        info["direct"] = dict(change, current=12.)
    return dict(radial=info)


def test_legacy_and_disabled_do_not_require_new_fields():
    assert radial_controls({}) == {}
    assert radial_controls(dict(model={}, request={}, operator=dict(quadrature="centres"))) == {}
    assert radial_history({}, {}, free=True) == []
    for bad in (dict(request=dict(radial_nodes=256)), dict(operator=dict(radial_rule="gauss")),
                dict(iteration=dict(radial_rank=8)), dict(plan=dict(radial={})), dict(radial_files=[]),
                dict(radial_faces=[]), dict(checks=[dict(radial={})]), dict(preparation=[dict(radial={})])):
        with pytest.raises(ValueError, match="radial"):
            radial_controls(bad)


def test_missing_or_unrelated_kernels_and_reordered_free_steps():
    t = _point(save=True)
    witness = t.pop("kernel_witness")
    with pytest.raises(ValueError, match="kernel witness"):
        radial_controls(t)
    t["kernel_witness"] = {"other": {}}
    with pytest.raises(ValueError, match="kernel witness"):
        radial_controls(t)
    t["kernel_witness"] = witness
    records = t["radial_files"]
    records[0], records[1] = records[1], records[0]
    with pytest.raises(ValueError, match="recorded steps"):
        radial_controls(t)


@pytest.mark.parametrize("shift,modes", _REFERENCE)
def test_rank_class_lengths_storage_and_model(shift, modes):
    t = _point(shift, modes, save=True)
    assert radial_controls(t) == dict(radial_rule="rational", radial_order=8, radial_nodes=256, radial_rank=256)
    assert radial_history(t, _row(False, primary=256), free=False) == []
    assert radial_history(t, _row(True, primary=16), free=True) == []


@pytest.mark.parametrize("gauss,limit,use,fallback", [(False, 63, True, 0), (False, 62, False, 2),
                                                      (True, 256, False, 0)])
def test_pole_rank_cutoff_and_gauss(gauss, limit, use, fallback):
    t = _point(gauss=gauss, limit=limit)
    opts = radial_controls(t)
    assert opts["radial_rank"] == limit and t["plan"]["radial"]["use_poles"] is use
    expected = ["radial_fallback"] if fallback else []
    for free in (False, True):
        assert radial_history(t, _row(free, fallback), free=free) == expected
        if not use:
            with pytest.raises(ValueError, match="fallback"):
                radial_history(t, _row(free, 1), free=free)


def test_nondefault_order_and_partial_panel_budget():
    t = _point()
    opts = dict(radial_rule="rational", radial_order=3, radial_nodes=10, radial_rank=63)
    for data in (t["request"], t["operator"], t["iteration"], t["plan"]["radial"]):
        data.update(opts)
    t["plan"]["radial"].update(control_order=6, max_real=17, extra_bytes=3805712)
    assert radial_controls(t) == opts
    row = _row(True)
    row["radial"]["evaluations"] = 16
    assert radial_history(t, row, free=True) == []
    row["radial"]["evaluations"] = 17
    with pytest.raises(ValueError, match="panel count"):
        radial_history(t, row, free=True)


@pytest.mark.parametrize("path,value", [
    (("request", "radial_rank"), True), (("request", "radial_rank"), 4097), (("request", "radial_nodes"), 7),
    (("request", "radial_order"), 33), (("request", "radial_rule"), "original"),
    (("operator", "radial_nodes"), 256.), (("iteration", "radial_rule"), "gauss"),
    (("operator", "quadrature"), "adaptive"), (("request", "prepare"), "transfer_newton"),
    (("request", "accelerator"), "diagonal"), (("request", "offset"), True), (("request", "mass_order"), 2),
    (("request", "cell_rule"), "fejer2"), (("plan", "shift"), 2), (("plan", "modes"), 5),
    (("plan", "classes"), 1), (("plan", "lengths"), [3, 2]), (("passport", "L0_m"), -1.e-9),
    (("plan", "matrix"), 12961), (("radial_faces", 0), 0), (("radial_faces", 1), 1.00001),
    (("axes", "wk", 0), 1.), (("passport", "k_nm_inv", 1), .9), (("radial_files", 0, "step"), 1),
    (("plan", "radial", "rank"), 62), (("plan", "radial", "candidates"), 63),
    (("plan", "radial", "use_poles"), 1), (("plan", "radial", "pole_bytes"), 1731455),
    (("plan", "radial", "extra_bytes"), 7914001), (("plan", "radial", "control_order"), 8),
    (("plan", "radial", "max_real"), 272), (("plan", "required_bytes"), 7914000),
])
def test_altered_request_axes_and_report(path, value):
    t = _point()
    obj = t
    for key in path[:-1]:
        obj = obj[key]
    obj[path[-1]] = value
    with pytest.raises(ValueError, match="radial"):
        radial_controls(t)


@pytest.mark.parametrize("save,fill", [(True, False), (False, True), (True, True)])
@pytest.mark.parametrize("key", ["required_memory_bytes", "required_disk_bytes"])
def test_resources_for_each_saved_step_and_optional_initial_pair(save, fill, key):
    t = _point(save=save, fill=fill)
    radial_controls(t)
    t["environment"][key] -= 1
    with pytest.raises(ValueError, match="budget"):
        radial_controls(t)


@pytest.mark.parametrize("key", ["profile", "L", "P", "wn", "wp", "width", "current", "power", "channel"])
def test_exact_gate_boundary_and_order(key):
    t = _point()
    row = _row(True, fallback=1)
    info = row["radial"]
    assert radial_history(t, row, free=True) == ["radial_fallback"]
    info["change"][key] = math.nextafter(info["change"][key], math.inf)
    with pytest.raises(ValueError, match="gates"):
        radial_history(t, row, free=True)
    info["gates"].append("radial_order")
    assert radial_history(t, row, free=True) == ["radial_fallback", "radial_order"]
    info["gates"].reverse()
    with pytest.raises(ValueError, match="gates"):
        radial_history(t, row, free=True)


@pytest.mark.parametrize("changes", [dict(evaluations=26), dict(evaluations=True), dict(evaluations=281),
                                     dict(fallback=3), dict(fallback=False), dict(fallback=2, evaluations=33,
                                     gates=["radial_fallback"]), dict(coverage_verified=0), dict(extra=0)])
def test_bad_unrecorded_step_counts_and_fields(changes):
    row = _row(True)
    row["radial"].update(changes)
    with pytest.raises(ValueError, match="radial"):
        radial_history(_point(), row, free=True)


def test_preparation_has_no_original_solve_or_extra_metrics():
    t = _point()
    row = _row(False)
    row["radial"]["change"]["wn"] = .01
    row["radial"]["gates"] = ["radial_order"]
    assert radial_history(t, row, free=False) == ["radial_order"]
    with pytest.raises(ValueError, match="radial"):
        radial_history(t, row, free=True)
    row["radial"]["change"]["current"] = 0.
    with pytest.raises(ValueError, match="radial"):
        radial_history(t, row, free=False)
    row = _row(True)
    row["radial"]["direct"]["power"] = math.inf
    with pytest.raises(ValueError, match="radial"):
        radial_history(t, row, free=True)
