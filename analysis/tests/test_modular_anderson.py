"""Сравнение с прямой сборкой всех шести блоков на малом окне."""
import json
import math

import numpy as np
import pytest

from qcl_negf_results.equilibrium import _E, _EPS0
from qcl_negf_results.modular_anderson import verify_anderson


def _entry(i, *, number=.0, du=.0, profile=.0):
    a = np.eye(8)[i]
    b = np.roll(a, 2)
    return dict(n=a+.2*b, p=.3*a-b, dU=[du, -.25*du, -.5*du],
                profile=[profile, -profile, 0.], number=number)


def _point(items=None, *, mode="joint_floor", depth=3, prepare="thermal"):
    if items is None:
        items = [_entry(i, number=.125 if i == 1 else 0., du=.05 if i == 0 else 1.e-14,
                        profile=.02 if i < 3 else 1.e-15) for i in range(7)]
    axes = dict(nz=3, ne=7, nk=2, kT=.0625)
    request = dict(anderson=mode, history=depth, prepare=prepare, steps=len(items))
    out = dict(axes=axes, request=request, preparation=[])
    floor = np.zeros(6)
    if mode == "joint_floor":
        floor[3:] = np.square([1.e-10*axes["kT"], 1.e-10/math.sqrt(axes["nz"]), 1.e-11])
    all_vectors = []
    for step, item in enumerate(items, 1):
        n, p = np.asarray(item["n"]), np.asarray(item["p"])
        before = float(1.+item["number"])
        profile = np.array(item["profile"], dtype=float)
        m = dict(I=before, mean=0., dU=float(max(map(abs, item["dU"]))))
        if prepare == "thermal":
            m.update(I=1., before=before)
        elif prepare in ("transfer", "charge", "transfer_newton"):
            m.update(after=1.)
        else:
            profile[-1] += before-1.
        joint = dict(dU=list(map(float, item["dU"])), profile=profile.tolist(), number=before-1.)
        # Эталон каждый раз начинает с исходных невязок. В журнале
        # остаётся только последний столбец каждого из первых трёх блоков.
        all_vectors.append((n+p, n, p, joint["dU"], profile, [joint["number"]]))
        window = all_vectors[-depth:]
        blocks = []
        for column in zip(*window, strict=True):
            blocks.append(np.array([[np.dot(i, j) for j in column] for i in column]))
        for name, block in zip(("width", "n", "p"), blocks[:3], strict=True):
            joint[name] = block[:, -1].tolist()
        maxima = np.array([b.diagonal().max() for b in blocks])
        scales = np.maximum(maxima, floor)
        joint.update(denominators=scales.tolist(), limited=(maxima < floor)[3:].tolist())
        size = len(window)
        gram = np.zeros((size, size))
        for block, denominator in zip(blocks, scales, strict=True):
            if denominator > 0.:
                gram += block/denominator
        ridge = max(1.e-42, float(gram.diagonal().min())*1.e-12)
        joint["ridge"] = ridge
        try:
            c = np.linalg.solve(gram+ridge*np.eye(size), np.ones(size))
        except np.linalg.LinAlgError:
            ridge = max(ridge, float(np.max(abs(gram)))*1.e-12)
            joint["ridge"] = ridge
            c = np.linalg.solve(gram+ridge*np.eye(size), np.ones(size))
        c /= c.sum()
        peak = float(max(abs(c)))
        if peak > 50.:
            c[:] = np.eye(size)[-1]
        mix = dict(peak=peak, coeff=c.tolist(), clipped=0, amount=0., joint=joint)
        out["preparation"].append(dict(step=step, mode="transfer" if prepare == "transfer_newton" else prepare,
                                       metrics=m, mixing=mix))
    return out


def _scalar(value):
    return dict(_entry(0), n=[float(value)], p=[0.])


@pytest.mark.parametrize("prepare", ["thermal", "transfer", "charge", "damped", "transfer_newton"])
def test_six_independent_windows_and_first_floor_use(prepare):
    t = _point(prepare=prepare)
    t["preparation"][2]["mixing"].update(clipped=2, amount=.002)
    result = verify_anderson(t)
    json.dumps(result, allow_nan=False)
    assert result["steps"] == 7 and result["depth"] == 3 and result["clipped"] == 2
    assert result["limited"] == dict(dU=dict(count=4, first_step=4), number=dict(count=4, first_step=1),
                                      profile=dict(count=2, first_step=6))
    assert result["fallback"]["count"] == 0
    assert result["max_backward_error"] < 1.e-13
    assert result["max_coeff_error"] < 1.e-12
    assert result["status"] == "checked"
    assert "kinetic_products" in result["unverified"] and "poisson_profile" in result["unverified"]


def test_floor_does_not_change_kinetic_blocks_or_rows_above_threshold():
    items = [_entry(i, number=.125, du=.25, profile=.05 if i < 2 else 1.e-14) for i in range(6)]
    a, b = (_point(items, mode=mode) for mode in ("joint", "joint_floor"))
    assert a["preparation"][:4] == b["preparation"][:4]
    for row_a, row_b in zip(a["preparation"], b["preparation"], strict=True):
        x, y = row_a["mixing"]["joint"], row_b["mixing"]["joint"]
        assert x["denominators"][:3] == y["denominators"][:3]
    assert verify_anderson(a)["limited"]["profile"] == dict(count=0, first_step=None)
    assert verify_anderson(b)["limited"]["profile"] == dict(count=2, first_step=5)


@pytest.mark.parametrize("mode", ["joint", "joint_floor"])
def test_zero_blocks_minimum_ridge_and_strict_floor_boundary(mode):
    t = _point([_scalar(0.) for _ in range(4)], mode=mode)
    result = verify_anderson(t)
    assert result["max_condition"] == pytest.approx(1.)
    assert result["limited"]["dU"]["count"] == (4 if mode == "joint_floor" else 0)
    last = t["preparation"][-1]["mixing"]
    assert last["coeff"] == pytest.approx([1/3]*3)
    assert last["joint"]["ridge"] == 1.e-42
    last["joint"]["ridge"] *= 2.
    with pytest.raises(ValueError, match="ridge"):
        verify_anderson(t)
    t = _point([dict(_scalar(1.), dU=[.0625e-10, 0., 0.])], mode=mode)
    assert verify_anderson(t)["limited"]["dU"]["count"] == 0
    t["preparation"][0]["mixing"]["joint"]["limited"][0] = True
    with pytest.raises(ValueError, match="floors"):
        verify_anderson(t)


def test_badly_conditioned_pair_falls_back_to_last_trial_without_silent_acceptance():
    t = _point([_scalar(1.), _scalar(.999)], mode="joint")
    mix = t["preparation"][-1]["mixing"]
    assert mix["peak"] > 900. and mix["coeff"] == [0., 1.]
    result = verify_anderson(t)
    assert result["max_condition"] > 1.e10
    assert result["fallback"] == dict(first_step=2, count=1)
    assert result["coefficient_steps"] == 1
    assert "coefficients_before_fallback" in result["unverified"]
    mix["coeff"] = [.1, .9]
    with pytest.raises(ValueError, match="fallback"):
        verify_anderson(t)
    mix.update(coeff=[0., 1.], peak=51.)
    with pytest.raises(ValueError, match="fallback"):
        verify_anderson(t)
    # Полная матрица почти вырождена, но минимум на прямой Σc=1
    # разрешён достаточно хорошо, чтобы отвергнуть и небольшую подмену.
    mix["peak"] = 1001.
    with pytest.raises(ValueError, match="fallback"):
        verify_anderson(t)


@pytest.mark.parametrize("mode", ["joint", "joint_floor"])
def test_sixteen_vectors_multiple_evictions_and_small_overlapping_residuals(mode):
    items = []
    rng = np.random.default_rng(42)
    for i in range(24):
        scale = .2**i
        n = scale*rng.standard_normal(21)
        p = scale*rng.standard_normal(21)
        items.append(dict(n=n, p=p, dU=(scale*rng.standard_normal(3)).tolist(),
                          profile=[scale, -.75*scale, -.25*scale], number=.1*scale))
    result = verify_anderson(_point(items, mode=mode, depth=16))
    assert result["coefficient_steps"] == 24 and not result["unresolved"]
    assert result["max_backward_error"] < 1.e-13
    assert result["max_coeff_error"] < 1.e-9
    json.dumps(result, allow_nan=False)


def test_repeated_columns_and_columns_on_very_different_scales():
    a = verify_anderson(_point([_scalar(1.)]*3))
    assert a["status"] == "sensitive"
    assert a["uncertain"]["first_step"] == 2
    assert a["max_backward_error"] < 1.e-12
    t = _point([_scalar(1.), _scalar(0.)])
    r = verify_anderson(t)
    assert r["status"] == "checked" and r["max_condition"] == pytest.approx(1.)
    t["preparation"][-1]["mixing"].update(peak=1., coeff=[1., 0.])
    with pytest.raises(ValueError, match="stationary"):
        verify_anderson(t)


def test_pairwise_cauchy_bounds_alone_do_not_certify_the_whole_gram_matrix():
    rows = [dict(_scalar(0.), n=n) for n in ([1., 0., 0.], [-.8, .6, 0.], [0., 0., 1.])]
    t = _point(rows)
    last = t["preparation"][-1]["mixing"]["joint"]
    # Все три корреляции равны −0.8. Каждая отдельная пара возможна,
    # однако квадрат нормы суммы трёх векторов получился бы отрицательным.
    last["width"][:2] = [-.8, -.8]
    with pytest.raises(ValueError, match="Gram positivity width"):
        verify_anderson(t)


def test_unresolved_singular_reconstruction_is_reported_without_claiming_forward_agreement():
    t = _point([_scalar(1.)]*3)
    mix = t["preparation"][-1]["mixing"]
    mix.update(peak=1., coeff=[0., 0., 1.])
    mix["joint"].update(width=[0.]*3, n=[0.]*3, ridge=1.e-42)
    report = verify_anderson(t)
    assert report["unresolved"] == 1 and report["status"] == "sensitive"
    assert report["coefficient_steps"] == 2 and "sensitive_coefficients" in report["unverified"]
    json.dumps(report, allow_nan=False)


def test_no_legacy_or_empty_restart_regression():
    assert verify_anderson({}) == {}
    old = dict(request=dict(history=2), preparation=[dict(mixing=dict(peak=1., coeff=[1.]))])
    assert verify_anderson(old) == {}
    t = _point([], prepare="none")
    r = verify_anderson(t)
    assert r["steps"] == 0 and not r["fallback"]["count"]
    t = _point()
    del t["request"]["anderson"]
    with pytest.raises(ValueError, match="unexpected"):
        verify_anderson(t)
    t["request"]["anderson"] = "joint_floor"
    del t["preparation"][0]["mixing"]["joint"]
    with pytest.raises(ValueError, match="fields"):
        verify_anderson(t)


@pytest.mark.parametrize("fields", [dict(history=1), dict(history=True), dict(history=25),
                                     dict(anderson="fixed"), dict(anderson="other")])
def test_disabled_and_invalid_modes(fields):
    t = _point()
    t["request"].update(fields)
    with pytest.raises(ValueError, match="option or depth"):
        verify_anderson(t)


@pytest.mark.parametrize("label,change", [
    ("columns", lambda d: d["joint"]["width"].append(1.)),
    ("columns", lambda d: d["joint"]["n"].__setitem__(1, 0)),
    ("columns", lambda d: d["joint"]["limited"].__setitem__(1, 1)),
    ("columns", lambda d: d["joint"]["p"].__setitem__(2, math.inf)),
    ("columns", lambda d: d["joint"].update(number=False)),
    ("denominator", lambda d: d["joint"]["denominators"].__setitem__(4, 0.)),
    ("floors", lambda d: d["joint"]["limited"].__setitem__(1, False)),
    ("positivity", lambda d: d["joint"]["width"].__setitem__(0, 100.)),
    ("stationary", lambda d: d["joint"]["n"].__setitem__(1, .05)),
    ("stationary", lambda d: d.update(peak=.9, coeff=[.9, .1, 0.])),
    ("fallback", lambda d: d.update(peak=75., coeff=[0., 0., 1.])),
    ("coefficient peak", lambda d: d.update(peak=1.5)),
    ("affine", lambda d: d.update(peak=math.nan)),
    ("affine", lambda d: d.update(coeff=[.25, .25, .25])),
    ("affine", lambda d: d.update(coeff=[.25, .75])),
    ("clipping", lambda d: d.update(clipped=True)),
    ("clipping", lambda d: d.update(clipped=29)),
    ("clipping", lambda d: d.update(amount=.1)),
    ("initial number", lambda d: d["joint"].update(number=.01)),
    ("dU", lambda d: d["joint"]["dU"].__setitem__(0, .1)),
    ("profile charge", lambda d: d["joint"]["profile"].__setitem__(0, .1)),
])
def test_invalid_last_column_flags_or_coefficients(label, change):
    t = _point()
    change(t["preparation"][-1]["mixing"])
    with pytest.raises(ValueError, match=label):
        verify_anderson(t)


@pytest.mark.parametrize("prepare", ["thermal", "charge", "transfer", "damped"])
def test_number_uses_uncorrected_total_and_profile_uses_corrected_total(prepare):
    t = _point(prepare=prepare)
    item = t["preparation"][1]
    item["metrics"]["before" if prepare == "thermal" else "I"] = 1.
    with pytest.raises(ValueError, match="initial number"):
        verify_anderson(t)


def _poisson_case():
    # Три слоя, неравномерные ячейки, один и тот же стык в начале
    # и конце периода. Эталон задаёт плотности через матрицу Пуассона.
    widths = np.array([1., 2., 3.])
    eps = np.array([12., 9., 10.])
    layers = [dict(thickness=f"{i}e-9 m", relative_permittivity=float(v)) for i, v in enumerate(eps, 1)]
    p = dict(L0_m=1.e-9, E0_eV=.2, cells=[1, 1, 1], resolved_physics=dict(physical=dict(layers=layers)))
    k = _E/(_EPS0*p["E0_eV"]*p["L0_m"])*3.e-4
    stiffness = np.zeros((3, 3))
    for i in range(3):
        j = (i+1) % 3
        h = 2./(widths[i]/eps[i]+widths[j]/eps[j])
        stiffness[i, i] += h
        stiffness[j, j] += h
        stiffness[i, j] = stiffness[j, i] = -h
    items = []
    for i in range(4):
        x = _entry(i, number=.03125*(1-i), du=(i+1)*1.e-5)
        # Ненулевую полную поправку распределяем по объёму. Последняя
        # компонента затем получает общий избыток листа в _point.
        charge = stiffness @ x["dU"]/k+x["number"]*widths/sum(widths)
        charge[-1] -= x["number"]
        x["profile"] = charge
        items.append(x)
    t = _point(items, prepare="damped")
    t["axes"]["target_dimless"] = 3.e-4
    t["passport"] = p
    for row in t["preparation"]:
        du = row["mixing"]["joint"]["dU"]
        row["metrics"]["mean"] = -float(widths @ du)/sum(widths.tolist())
    return t


@pytest.mark.parametrize("permuted", [("profile",), ("dU",), ("profile", "dU")])
def test_poisson_finds_consistent_permutation_in_all_rows_and_preserves_uniform_charge(permuted):
    t = _poisson_case()
    report = verify_anderson(t)
    assert "poisson_profile" not in report["unverified"]
    assert report["max_poisson_error"] < 1.e-15
    # Скалярные произведения, максимум dU и общий заряд не меняются.
    for row in t["preparation"]:
        for key in permuted:
            row["mixing"]["joint"][key].reverse()
    with pytest.raises(ValueError, match="Poisson"):
        verify_anderson(t)
    del t["passport"]
    assert "poisson_profile" in verify_anderson(t)["unverified"]


def test_poisson_detects_wrong_gauge_even_with_unchanged_joint_matrices():
    t = _poisson_case()
    t["preparation"][-1]["metrics"]["mean"] += .001
    with pytest.raises(ValueError, match="gauge"):
        verify_anderson(t)


def test_rank_deficient_gram_allows_second_solve_but_full_rank_forbids_it():
    t = _point([_scalar(1.), _scalar(1.), _scalar(0.)], mode="joint")
    joint = t["preparation"][-1]["mixing"]["joint"]
    assert joint["ridge"] == 2.e-12
    assert verify_anderson(t)["rescued"] == dict(count=1, first_step=3)
    joint["failure"] = True
    with pytest.raises(ValueError, match="failed rescue"):
        verify_anderson(t)
    joint["failure"] = False
    with pytest.raises(ValueError, match="joint columns"):
        verify_anderson(t)
    t = _point([_entry(0), _entry(1)], mode="joint")
    joint = t["preparation"][-1]["mixing"]["joint"]
    joint["ridge"] *= 2.
    with pytest.raises(ValueError, match="ridge"):
        verify_anderson(t)
