"""Носитель треугольных оболочек на двух кольцах, включая k=0."""
from copy import deepcopy
import json
import math

import numpy as np
import pytest

from qcl_negf_results.equilibrium import _E, _HBAR
from qcl_negf_results.modular import _model
from qcl_negf_results.modular_la_support import _minimum_angles, _pairs, verify_la_support
from test_modular import _base


def _sample(root, s=3, model="M5", sign=1):
    cfg, _, p, axes = _base(root, 3)
    cfg.update(la_nangle=2, la_cutoff_meV=1.16, lo_steps=2, bdd_coordinates=True,
               matsubara_grid="standard", interface_count=0, bdd_interface="local_product")
    raw = p["resolved_physics"]["physical"]
    raw.update(sound_velocity="9500 m/s", lo_phonon_energy=".001 eV")
    step = .0005/p["E0_eV"]
    p.update(lo_meV=1., lo_steps=2, width_meV=.5, energy_meV=.5*np.arange(-4, 5),
             bose=1/math.expm1(2*step/axes["kT"]), bdd_coordinates=True, bdd_interface="local_product")
    cap = .00116/p["E0_eV"]
    p["acoustic"].update(step=step, nangle=2, cutoff=cap, cutoff_meV=1.16, shifts=3)
    ne = 9*s
    axes.update(ne=ne, step=step/s, en=(np.arange(ne)-ne//2)*(step/s))
    shifts = [0, s, 2*s, 3*s]
    groups = dict(n=ne, period=s, labels=list(range(1, s+1)), groups=s, offsets=shifts[1:],
                  active=[True]*4, shifts=shifts, stride=s*sign)
    t = dict(schema="qcl-modular/v1", process="checked", diagnostic_only=True, physical_validation="pending",
             model=_model(model), axes=axes, configuration=cfg, passport=p, groups=groups,
             request=dict(model=model, shift=sign, offgrid=s), shift=sign*s, voltage=sign*s*(step/s),
             operator=dict(offgrid=s, dispersion="causal", quadrature="centres"),
             plan=dict(shift=sign*s, offgrid=dict(factor=s, ne=9, shift=sign, step=step)))
    units = dict(step="E₀", upper="E₀", min_energy="E₀", energy="эВ")
    r = dict(factor=s, model=model, shift=sign*s, parent_step=step, step=step/s, cutoff_eV=.00116,
             energy_scale_eV=p["E0_eV"], groups=s, period=s, labels=groups["labels"], units=units)
    # Мера двух колец в пропорции 1:3. Непрерывный порог пары (1,2)
    # равен 0,6253 мэВ. Минимальный угол пары (2,2) даёт 0,4786 мэВ.
    # Номера первых ненулевых оболочек зафиксированы вручную.
    minimum = _HBAR*9500*1.e8/(_E*p["E0_eV"])
    pairs = [dict(id=1, i=1, j=1, weight=1/16, min_energy=0.),
             dict(id=2, i=1, j=2, weight=6/16, min_energy=minimum),
             dict(id=3, i=2, j=2, weight=9/16, min_energy=0.)]

    terms = {}

    def kernel(name, indices, split):
        x = [i*axes["step"]/axes["kT"] for i in indices]
        em = [.5 if u == 0. else u/2 + u/(2*math.expm1(u)) for u in x]
        ab = [.5 if u == 0. else u/(2*math.expm1(u)) for u in x]
        cov = dict(sha256="2"*64, shape=[3, 1, len(indices), 3 if split else 1], element="Float64")
        terms[name] = dict(group=[1, 2] if split else [1, 1], shifts=indices,
                           emission=em, absorption=ab, covariance=cov)
        r[name] = dict(shifts=indices, active_shifts=indices, covariance_weight=1.,
                       energy_groups=1 if name.startswith("fine") else s)

    for name, count, stride, first_12, first_22 in (
            ("original", 3, s, 1, 0), ("fine", 7, 1, 3, 2) if s == 3 else ("fine", 12, 1, 6, 4)):
        rows = []
        indices = [m*stride for m in range(count+1)]
        for m, index in enumerate(indices):
            kin = [2] if m < first_12 else []
            angular = [3] if m < first_22 else []
            zero = (6*len(kin)+9*len(angular))/16
            rows.append(dict(native_shift=m, shift=index, upper=min(cap, (m+1)*stride*step/s),
                             opened_count=len(kin+angular), kinematic=kin, other_zeros=angular,
                             opened_ids=kin+angular, kinematic_weight=6*len(kin)/16,
                             zero_weight=zero, opened_weight=zero))
        r[name+"_support"] = dict(pairs=pairs, rows=rows)
        kernel(name, indices, False)
        kernel(name+"_rings", indices, True)
    kernel("elastic", [0], False)
    meta = dict(schema="m27/la-group/v1", process="completed", physical_validation="pending",
                plan=t, recipe=dict(id=model), result=r, terms=terms,
                diagnostic_plan=dict(coarse_shifts=3, fine_shifts=7 if s == 3 else 12),
                kernel_witness=dict(acoustic=terms["original"], LO=dict(shifts=[2*s])))
    return json.loads(json.dumps(meta, default=lambda x: x.tolist(), allow_nan=False))


@pytest.mark.parametrize("s,model,sign", [(3, "M5", 1), (5, "M8", -1)])
def test_angular_miss_is_not_a_kinematic_zero(tmp_path, s, model, sign):
    meta = _sample(tmp_path, s, model, sign)
    before = deepcopy(meta)
    out = verify_la_support(meta)
    assert before == meta and json.loads(json.dumps(out, allow_nan=False)) == out
    assert out["status"] == "checked" and not out["matrix_verified"] and not out["flows_verified"]
    old, fine = out["original"], out["fine"]
    assert old["zero_ids"] == [[2], [], [], []] and old["angular_only"] == 0
    assert old["energy_groups"] == s and old["cross_shifts"] == 0
    assert old["min_angles_for_support"] == 2
    assert fine["min_angles_for_support"] == (6 if s == 3 else 10)
    assert fine["zero_ids"][0] == [2, 3]
    assert math.isclose(fine["opened_weight"][0], 15/16, rel_tol=4*np.finfo(float).eps)
    assert fine["angular_only"] == (2 if s == 3 else 4)
    assert fine["kinematic"] == (3 if s == 3 else 6)
    assert fine["energy_groups"] == 1 and fine["cross_shifts"] == (5 if s == 3 else 10)
    assert fine["max_ratio_error"] < 1.e-14
    assert old["shifts"]*s > fine["shifts"]  # обе правые шляпки обрезаны на одной энергии


@pytest.mark.parametrize("path,value", [
    (("result", "fine_support", "pairs", 1, "id"), 1),
    (("result", "fine_support", "pairs", 1, "weight"), 3/16),
    (("result", "original_support", "pairs", 1, "min_energy"), .625),
    (("result", "original_support", "rows", 0, "kinematic"), [3]),
    (("result", "original_support", "rows", 1, "shift"), 1),
    (("result", "fine_support", "rows", 0, "other_zeros"), []),
    (("result", "fine_support", "rows", 0, "zero_weight"), 6/16),
    (("result", "fine_support", "rows", 1, "opened_ids"), [2]),
    (("result", "fine_support", "rows", 1, "opened_count"), 1),
    (("result", "fine_support", "rows", 1, "opened_weight"), .5),
    (("result", "fine_support", "rows", -1, "upper"), .006),
    (("terms", "fine_rings", "group"), [1, 1]),
    (("terms", "original", "shifts", 1), 1),
    (("terms", "elastic", "absorption", 0), 1.),
    (("terms", "fine", "emission", 1), float("nan")),
    (("terms", "fine_rings", "absorption", -1), 0.),
    (("plan", "passport", "resolved_physics", "physical", "sound_velocity"), "4500 m/s"),
    (("plan", "passport", "acoustic", "nangle"), 16),
    (("plan", "axes", "wk", 0), .1),
    (("plan", "shift"), 1),
    (("result", "labels", 0), True),
    (("result", "fine_rings", "energy_groups"), 3),
    (("result", "original", "covariance_weight"), .9),
    (("result", "elastic", "covariance_weight"), .9),
    (("diagnostic_plan", "fine_shifts"), 9),
])
def test_reject_modified_support_and_partner_witness(tmp_path, path, value):
    data = cursor = _sample(tmp_path)
    for key in path[:-1]:
        cursor = cursor[key]
    cursor[path[-1]] = value
    with pytest.raises(ValueError):
        verify_la_support(data)


def test_ratio_alone_does_not_fix_strength(tmp_path):
    meta = _sample(tmp_path)
    for name in ("fine", "fine_rings"):
        for k in ("absorption", "emission"):
            meta["terms"][name][k][1] *= 2.
    with pytest.raises(ValueError, match="normalization"):
        verify_la_support(meta)


@pytest.mark.parametrize("lo,minimum", [(64, (11, 16, 27)), (128, (11, 32, 53))])
def test_four_ring_mask_and_first_admissible_angle(lo, minimum):
    # По одному узлу Гаусса по k² на [0,.1], [.1,.3], [.3,.5], [.5,.6].
    edges = [0., .1, .3, .5, .6]
    k = [math.hypot(a, b)/math.sqrt(2.) for a, b in zip(edges, edges[1:])]
    p = dict(k_nm_inv=k, radial_weights=[1., 8., 16., 11.], acoustic=dict(nangle=16),
             E0_eV=.1, resolved_physics=dict(physical=dict(sound_velocity="5240 m/s")))
    pairs, hv = _pairs(p)
    closed = [x for x in pairs if x["min_energy"] >= .367/64]
    assert [(x["i"], x["j"]) for x in closed] == [(1, 3), (2, 3), (1, 4), (2, 4)]
    assert math.fsum(x["weight"] for x in closed) == 3/8
    for s, expected in zip((1, 3, 5), minimum, strict=True):
        step = .367/(lo*s)
        assert _minimum_angles(p, pairs, hv, step, .19) == expected

        def missed(count):
            trial, _ = _pairs(dict(p, acoustic=dict(nangle=count)))
            return [(x["id"], m) for x in trial for m in range(math.ceil(.19/step)+1)
                    if x["min_energy"] < min((m+1)*step, .19) <= x["sampled"]]

        assert missed(expected-1) and not missed(expected)
        if lo == 64 and s == 5:
            assert missed(16) == [(6, 0), (10, 0)]
