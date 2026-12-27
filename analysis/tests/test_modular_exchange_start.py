"""Подписанные входы F и C на двух кольцах вместе с отдельными прямыми центрами."""
from copy import deepcopy
import json
import math

import numpy as np
import pytest

from test_modular import _sha, _toml
from test_modular_cell_joint_la import _joint
from test_modular_fill_start import _get
from test_modular_kernels import _raw

from qcl_negf_results.modular_cell_history import _cell_rule
from qcl_negf_results.modular_cell_panels import panel_layout, panel_rules
from qcl_negf_results.modular_cells import verify_cell_plan
from qcl_negf_results.modular_exchange_start import exchange_cost, verify_exchange_start
from qcl_negf_results.modular_models import model
from qcl_negf_results.modular_offgrid import _resources
from qcl_negf_results.modular_resolved_la import resolved_cost, verify_resolved_plan


def _raw_set(root, matrices):
    root.mkdir(exist_ok=True, parents=True)
    return {key: _raw(root/(key+".bin"), array) for key, array in matrices.items()}


def _rule(level):
    if level == 5:
        bounds, orders, *_ = panel_layout([], level)
        rule = panel_rules(bounds, orders, level).high
    else:
        rule = _cell_rule(level, "fejer2")
    return dict(nodes=[float(x) for x, _ in rule], weights=[float(w) for _, w in rule])


def _profile(x):
    # При spin=2, step=π, target_dimless=1 вес кольца равен wk.
    return [float(.25*x[i, i, :, 0].real.sum()+.75*x[i, i, :, 1].real.sum()) for i in range(3)]


def _state(root, pair, kinetic, centre, *, free, level, name):
    operator = dict(offgrid=3, backend="band", dispersion="causal", quadrature="adaptive",
                    la_sampling="resolved", cell_level=5 if level == 5 else 3,
                    cell_rule="resonance" if level == 5 else "fejer2")
    area = root if free == 1 else root/"free_1"
    first = _raw_set(area, {**pair, **kinetic})
    direct = _raw_set(area/"cell"/"centres", {**pair, **centre})
    last = first if free == 1 else _raw_set(root, {**pair, **kinetic, "used_n": 2.*pair["used_n"]})
    profile = _profile(kinetic["L"])
    row = dict(profile=profile, metrics=dict(I=math.fsum(profile)), cell=_rule(level))
    control = dict(mode_files=direct, metrics=dict(I=math.fsum(_profile(centre["L"]))))
    return dict(request=dict(operator, model=name, shift=-1, save_free=True, free=free, accelerator="diagonal"),
                operator=operator, iteration=dict(accelerator="diagonal", prepare="none", steps=0, free=free,
                                                  check_pairs=True),
                axes=dict(nz=3, ne=9, nk=2, step=math.pi, wk=[.25, .75], target_dimless=1., spin=2.),
                model=model(name), mu=-.053, shift=-3, kernel_witness={"LO": {}}, la_pairs={}, inherited_kernels={},
                plan=dict(matrix=2592, cell={}, la_sampling={}, joint_la={}), checks=[deepcopy(row) for _ in range(free)],
                preparation=[], cell_files=[dict(control, step=i+1) for i in range(free)],
                mode_files=last, free_files=[] if free == 1 else [first])


def _transfer(n, p, a, b):
    x, y = n.copy(), p.copy()
    for k in range(2):
        for e in range(9):
            for i in range(3):
                ix = i, i, e, k
                u, v = float(n.real[ix]), float(p.real[ix])
                gamma = u+v
                if gamma == 0.:
                    continue
                l, r = (1.-a)*u+b*v, a*u+(1.-b)*v
                if l <= r:
                    r = gamma-l
                    if l+r != gamma:
                        l = gamma-r
                else:
                    l = gamma-r
                    if l+r != gamma:
                        r = gamma-l
                x.real[ix], y.real[ix] = l, r
    return x, y


def _delta(old, new):
    scale = max(float(old.real.max()), float(new.real.max()))
    a = b = d = 0.
    for k in range(2):
        for e in range(9):
            for i in range(3):
                x, y = float(old[i, i, e, k].real), float(new[i, i, e, k].real)
                u, v, w = x/scale, y/scale, (x-y)/scale
                a += u*u
                b += v*v
                d += w*w
    return math.sqrt(d/max(a, b))


def _case(tmp_path, *, free=2, changed=False, inert=False, name="S1", resonance=False):
    prior, root = tmp_path/"F", tmp_path/"C"
    n, p, left, right = (np.zeros((3, 3, 9, 2), complex) for _ in range(4))
    for i in range(3):
        n[i, i] = 1. if inert else float(i)
        p[i, i] = 3. if inert else float(2-i)
        left[i, i] = i+1.
        right[i, i] = 10. if i == 0 else 4.
    left[1, 0], right[1, 0] = .25+.125j, -.125j
    left[0, 1], right[0, 1] = left[1, 0].conj(), right[1, 0].conj()
    n[0, 0, 0, 0] = complex(-0., -0.)
    p[0, 0, 0, 0] = 0.
    n[0, 2, 0, 0] = complex(-0., -0.)
    if not inert:
        n[1, 1, 4, 1], p[1, 1, 4, 1] = 1.e-300, 2.e-299
    pair = dict(used_U=np.asarray([.25, -.25, 0.]), used_n=n, used_p=p)
    results = dict(L=left, P=right)
    direct = dict(L=.5*left, P=2.*right)
    old = _state(prior, pair, results, direct, free=1, level=5 if resonance else 3, name=name)
    (prior/"summary.toml").write_bytes(_toml(old))
    number, holes, f = math.fsum(_profile(left)), math.fsum(_profile(right)), .01
    a, b = f*(holes/(number+holes)), f*(number/(number+holes))
    x, y = _transfer(n, p, a, b)

    def apply(response):
        return dict(L=(1.-a)*response["L"]+b*response["P"], P=a*response["L"]+(1.-b)*response["P"])

    t = _state(root, dict(pair, used_n=x, used_p=y), apply(results), apply(direct),
               free=free, level=5 if resonance else 2 if changed else 3, name=name)
    t["request"]["start_exchange"] = f
    t["restart_mode"] = "used"
    t["previous_sha256"] = _sha((prior/"summary.toml").read_bytes())
    t["plan"]["exchange_start"] = dict(version=1, extra_bytes=4*2592+2**20+512*3+32*9, disk_bytes=4*2592+2**16)
    copies = _raw_set(root/"exchange_start", dict(results, used_n=n, used_p=p))
    t["exchange_start"] = dict(version=1, fraction=f, number=number, holes=holes, a=a, b=b, files=copies,
                               delta_n=_delta(n, x), delta_p=_delta(p, y), U=deepcopy(old["mode_files"]["used_U"]),
                               mu=old["mu"], source_sha256=t["previous_sha256"], **_rule(5 if resonance else 3),
                               same_rule=not changed, sheet_error=t["checks"][0]["metrics"]["I"]-number)
    return root, t, (prior, old)


@pytest.mark.parametrize("free,name,resonance", [(1, "M5", False), (2, "S1", True), (2, "S3", False)])
def test_f_to_first_c_then_restart_without_f(tmp_path, free, name, resonance):
    root, t, source = _case(tmp_path, free=free, name=name, resonance=resonance)
    prior, old = source
    assert verify_exchange_start(prior, old) is None
    saved = {k: _get(root, t["mode_files"], k) for k in t["mode_files"]}
    r = verify_exchange_start(root, t, source=source, saved=saved)
    assert r["comparison_verified"] and r["first_free_verified"] and r["source_verified"]
    assert not r["measure_changed"] and not r["diagnostic_failures"] and not r["coverage_verified"]
    assert r["relative_L"] == r["relative_P"] == 0.
    assert abs(r["number_error"]) < 1.e-12 and r["centres"]["comparison_verified"]
    assert abs(r["centres"]["sheet_change"]) > .1
    json.dumps(r, allow_nan=False)
    prior.rename(tmp_path/"unavailable")
    parent = verify_exchange_start(root, t)
    assert parent["comparison_verified"] and not parent["source_verified"] and parent["centres"] is None
    assert all(parent[key] == r[key] for key in ("delta_n", "delta_p", "number", "holes", "a", "b"))


def test_change_of_measure_prevents_integrated_claim_even_for_identical_output(tmp_path):
    root, t, source = _case(tmp_path, changed=True)
    r = verify_exchange_start(root, t, source=source)
    assert r["measure_changed"] and not r["same_rule"] and not r["comparison_verified"]
    assert r["diagnostic_failures"] == ["measure_changed"] and r["centres"]["comparison_verified"]
    t["exchange_start"]["same_rule"] = True
    with pytest.raises(ValueError, match="measure"):
        verify_exchange_start(root, t, source=source)


@pytest.mark.parametrize("key", ["nodes", "weights"])
def test_same_rule_needs_exact_equality_including_one_ulp(tmp_path, key):
    root, t, source = _case(tmp_path)
    v = t["checks"][0]["cell"][key]
    v[0] = math.nextafter(v[0], math.inf)
    with pytest.raises(ValueError, match="measure"):
        verify_exchange_start(root, t, source=source)
    t["exchange_start"]["same_rule"] = False
    r = verify_exchange_start(root, t, source=source)
    assert r["measure_changed"] and not r["comparison_verified"]


def test_repeated_single_step_still_checks_the_full_u_record(tmp_path):
    root, t, _ = _case(tmp_path, free=1)
    saved = {k: _get(root, t["mode_files"], k) for k in t["mode_files"]}
    t["mode_files"]["used_U"]["extra"] = t["exchange_start"]["U"]["extra"] = 1
    with pytest.raises(ValueError, match="record used_U"):
        verify_exchange_start(root, t, saved=saved)


@pytest.mark.parametrize("line", ["L", "P"])
@pytest.mark.parametrize("centre", [True, False])
def test_response_off_diagonal_discrepancy_keeps_diagnostics(tmp_path, line, centre):
    root, t, source = _case(tmp_path)
    area, first = root/"free_1", t["free_files"][0]
    if centre:
        area, first = area/"cell"/"centres", t["cell_files"][0]["mode_files"]
    x = _get(area, first, line)
    x[0, 1, 5, 0] += .05j
    x[1, 0, 5, 0] -= .05j
    first[line] = _raw(area/(line+".bin"), x)
    r = verify_exchange_start(root, t, source=source)
    assert r["comparison_verified"] is centre and r["centres"]["comparison_verified"] is not centre
    assert r["diagnostic_failures"] == [("centre_" if centre else "")+line]


def test_proportional_injections_are_not_a_second_start(tmp_path):
    root, t, source = _case(tmp_path, inert=True)
    with pytest.raises(ValueError, match="indistinguishable"):
        verify_exchange_start(root, t, source=source)


@pytest.mark.parametrize("key,value", [
    ("fraction", 1), ("version", True), ("a", .006), ("b", .003), ("sheet_error", .1),
    ("same_rule", 1), ("mu", 0.), ("source_sha256", "a"*64), ("delta_n", .02), ("delta_p", .02),
    ("number", 0.), ("holes", 0.), ("nodes", [0.]), ("weights", [.5, 0., .5]), ("unknown", 1),
])
def test_record_mutations_also_rejected_without_grandparent(tmp_path, key, value):
    root, t, _ = _case(tmp_path)
    t["exchange_start"][key] = value
    with pytest.raises(ValueError):
        verify_exchange_start(root, t)


@pytest.mark.parametrize("key,value", [
    ("start_exchange", True), ("start_exchange", 0.), ("start_exchange", 1.), ("start_exchange", float("nan")),
    ("save_free", False), ("steps", 1), ("prepare", "transfer"), ("seed_factor", 1.), ("history", 2),
    ("offgrid", 7), ("check_pairs", False), ("model", "M4"), ("quadrature", "centres"),
])
def test_unsupported_request(tmp_path, key, value):
    root, t, source = _case(tmp_path)
    t["request"][key] = value
    with pytest.raises(ValueError):
        verify_exchange_start(root, t, source=source)


@pytest.mark.parametrize("change", ["accelerator", "model", "kernel", "operator", "measure", "U", "mu", "shift",
                                    "save", "repeat", "file"])
def test_source_substitution(tmp_path, change):
    root, t, source = _case(tmp_path)
    old = source[1]
    if change == "accelerator":
        old["iteration"]["accelerator"] = old["request"]["accelerator"] = "none"
    elif change == "model":
        old["model"], old["request"]["model"] = model("S3"), "S3"
    elif change == "kernel":
        old["kernel_witness"]["LO"]["extra"] = 1
    elif change == "operator":
        old["operator"]["cell_level"] = 4
    elif change == "measure":
        old["checks"][0]["cell"] = _rule(2)
    elif change == "U":
        old["mode_files"]["used_U"]["sha256"] = "b"*64
    elif change == "mu":
        old["mu"] += 1.e-8
    elif change == "shift":
        old["request"]["shift"], old["shift"] = 1, 3
    elif change == "save":
        old["request"]["save_free"] = False
    elif change == "repeat":
        old["request"]["start_exchange"] = .01
    else:
        old["mode_files"]["P"]["sha256"] = "b"*64
    with pytest.raises(ValueError):
        verify_exchange_start(root, t, source=source)


@pytest.mark.parametrize("change", ["n", "p", "same_width", "wrong_pair", "off_diagonal", "imaginary",
                                    "signed_zero", "U", "order", "shape", "wrong_free"])
def test_resealed_inputs_are_checked_even_without_f(tmp_path, change):
    root, t, _ = _case(tmp_path)
    area, first = root/"free_1", t["free_files"][0]
    n, p = (_get(area, first, key) for key in ("used_n", "used_p"))
    if change == "n":
        n[1, 1, 4, 1] = np.nextafter(n[1, 1, 4, 1].real, np.inf)
    elif change == "p":
        p[1, 1, 4, 1] = 0.
    elif change == "same_width":
        n[1, 1, 3, 0], p[1, 1, 3, 0] = 1., 1.
    elif change == "wrong_pair":
        n, p = p, n
    elif change == "off_diagonal":
        p[0, 2, 0, 0] = 1.e-300
    elif change == "imaginary":
        n[1, 1, 0, 0] += 1.e-300j
    elif change == "signed_zero":
        n[0, 2, 0, 0] = 0.j
    elif change == "U":
        first["used_U"] = _raw(area/"used_U.bin", np.zeros(3))
    elif change == "order":
        n = n[..., ::-1]
    elif change == "shape":
        n = n.transpose(0, 1, 3, 2)
    else:
        n = _get(root, t["mode_files"], "used_n")
    first["used_n"] = _raw(area/"used_n.bin", n)
    first["used_p"] = _raw(area/"used_p.bin", p)
    with pytest.raises(ValueError):
        verify_exchange_start(root, t)


@pytest.mark.parametrize("change", ["holes", "number", "nonhermitian", "stale_digest", "wrong_size", "U",
                                    "unexpected", "extra_record", "missing_marker", "orphan", "operator"])
def test_reference_matrices_are_used_and_signed(tmp_path, change):
    root, t, _ = _case(tmp_path, free=1)
    area, record = root/"exchange_start", t["exchange_start"]
    files = record["files"]
    if change in ("holes", "number", "nonhermitian", "stale_digest"):
        key = "L" if change == "number" else "P"
        data = _get(area, files, key)
        if change == "nonhermitian":
            data[0, 1, 1, 0] += 1.e-4
        else:
            data[1, 1, 1, 0] += .01
        new = _raw(area/(key+".bin"), data)
        if change != "stale_digest":
            files[key] = new
    elif change == "wrong_size":
        files["used_n"]["shape"] = [3, 3, 2, 9]
    elif change == "U":
        (root/"used_U.bin").write_bytes(b"")
    elif change == "unexpected":
        (area/"U.bin").write_bytes(b"")
    elif change == "extra_record":
        files["mu"] = record["mu"]
    elif change == "missing_marker":
        del t["plan"]["exchange_start"]
    elif change == "orphan":
        del t["exchange_start"], t["request"]["start_exchange"], t["plan"]["exchange_start"]
    else:
        t["operator"]["start_exchange"] = .01
    with pytest.raises(ValueError):
        verify_exchange_start(root, t)


def test_a_changed_charge_is_diagnostic_but_wrong_sheet_metadata_is_not(tmp_path):
    root, t, source = _case(tmp_path)
    area, first = root/"free_1", t["free_files"][0]
    x = _get(area, first, "L")
    x[0, 0, 7, 0] += .5
    first["L"] = _raw(area/"L.bin", x)
    row = t["checks"][0]
    row["profile"] = _profile(x)
    row["metrics"]["I"] = math.fsum(row["profile"])
    with pytest.raises(ValueError, match="sheet"):
        verify_exchange_start(root, t, source=source)
    t["exchange_start"]["sheet_error"] = row["metrics"]["I"]-t["exchange_start"]["number"]
    r = verify_exchange_start(root, t, source=source)
    assert r["number_error"] == pytest.approx(.125)
    assert r["diagnostic_failures"] == ["L", "number", "profile"]


@pytest.mark.parametrize("s,model_name", [(3, "M5"), (5, "M8"), (3, "S1"), (5, "S3")])
def test_exchange_is_counted_once_in_ram_and_disk_including_the_joint_plan(s, model_name):
    t, base, old_cost = _joint(s, 1, model_name)
    plan, env = t["plan"], t["environment"]
    coarse = plan["offgrid"]
    # Убираем три шага подготовки из исходной цены в обоих журналах.
    removed = 3*3*16384
    plan["required_bytes"] -= 3*removed
    base -= 2*removed+3*(32768+384)
    t["request"].update(prepare="none", steps=0, start_exchange=.01)
    t["iteration"].update(prepare="none", steps=0)
    t["exchange_start"] = {}
    ram = 4*1440*s+2**20+512*3+32*5*s
    disk = 4*1440*s+2**16
    plan["exchange_start"] = dict(version=1, extra_bytes=ram, disk_bytes=disk)
    env.update(required_memory_bytes=plan["required_bytes"]+old_cost[0]+ram,
               required_disk_bytes=base+old_cost[1]+disk)
    assert exchange_cost(t) == (ram, disk)
    assert resolved_cost(t, coarse) == (old_cost[0]+ram, old_cost[1]+disk)
    verify_cell_plan(t)
    verify_resolved_plan(t, coarse, base)
    _resources(t, coarse)
    for key in ("required_memory_bytes", "required_disk_bytes"):
        for delta in (-1, 1):
            bad = deepcopy(t)
            bad["environment"][key] += delta
            with pytest.raises(ValueError):
                _resources(bad, coarse)
            if key == "required_memory_bytes":
                with pytest.raises(ValueError):
                    verify_cell_plan(bad)
    for key in ("version", "extra_bytes", "disk_bytes"):
        bad = deepcopy(t)
        bad["plan"]["exchange_start"][key] += 1
        with pytest.raises(ValueError, match="exchange_start"):
            verify_cell_plan(bad)
