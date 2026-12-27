"""Контроли инерции прямым спектром короткой физической цепи."""
import math

import numpy as np
import pytest

from test_modular import _base, _model
from test_modular_radial_green import _radial

from qcl_negf_results.equilibrium import _E, _HBAR, _M0
from qcl_negf_results.modular_inertia import _counts, verify_inertia


def _case(tmp_path, shift, dispersion="causal", *, empty=False):
    t, files, _ = _radial(tmp_path, shift, dispersion=dispersion)
    t["operator"].update(radial_rank=8, radial_inertia=True)
    t["radial_faces"] = [0., .0025, .01]
    t["plan"] = dict(classes=abs(shift) or 5, pad=2*abs(shift) if dispersion == "causal" else 0)
    if empty:
        files["used_n"].fill(0.)
        files["used_p"].fill(0.)
    return t, files


def _chain(t, files, k, r, radius):
    """Полная эрмитова цепь и явный логарифмический интеграл по всем пяти источникам."""
    shift = t["shift"]
    physical = list(range(r, 5, abs(shift) or 5))
    if shift < 0:
        physical.reverse()
    rows = [physical[0]-2*shift, physical[0]-shift, *physical, physical[-1]+shift, physical[-1]+2*shift]
    w, mass = np.array([1., 2., 2.]), np.array([.067, .09, .09])
    kinetic = _HBAR**2/(2*_M0*_E*.2*1.e-18)
    c = 2*kinetic/(w*mass+np.roll(w*mass, -1))
    links = -c/np.sqrt(w*np.roll(w, -1))
    potential = (c+np.roll(c, 1))/w+np.array([0., .75, .75])+files["used_U"]
    potential += t["voltage"]*(.5-(np.array([.5, 2., 4.])-.3)/5.)
    potential += radius*kinetic/np.array([.082, .103, .103])
    off = np.tile(links, len(rows))[:-1]
    h = (-np.diag(off, 1)-np.diag(off, -1)).astype(complex)
    width = files["used_n"]+files["used_p"]
    for j, target in enumerate(rows):
        area = slice(3*j, 3*j+3)
        energy = (target-2)*t["axes"]["step"]
        h[area, area] += np.diag(energy-potential)
        if not (0 <= target < 5) and t["operator"]["dispersion"] == "truncated":
            continue
        for i in range(5):
            ratio = abs((target-i+.5)/(target-i-.5))
            h[area, area] -= width[:, :, i, k]*(math.log(ratio)/(2*math.pi))
    for edge in (0, -1):
        h[edge, edge] -= (kinetic/(mass[edge]*w[edge])-c[-1])/w[edge]
    return np.linalg.eigvalsh(h)


def _tune(t, files, k=0, r=0, fraction=.5):
    # Помещаем старшую собственную ветвь в заданную часть одного кольца.
    lo, hi = t["radial_faces"][k:k+2]
    files["used_U"] += _chain(t, files, k, r, lo+fraction*(hi-lo))[-1]


def _records(t, files):
    rings = []
    d = t["plan"]["classes"]
    for k in range(2):
        entries = []
        for r in range(d):
            low, high = [int((_chain(t, files, k, r, edge) > 0).sum()) for edge in t["radial_faces"][k:k+2]]
            zero = not any(files[name][:, :, r::d, k].any() for name in ("used_n", "used_p"))
            entries.append(dict(low=low, high=high, count=low-high, reason="ok", zero=zero))
        rings.append(dict(inertia=entries))
    return rings


@pytest.mark.parametrize("shift", [0, 1, -1, 2, -2, 3, -3, 4, -4])
@pytest.mark.parametrize("dispersion", ["causal", "truncated"])
def test_full_reference_for_signed_classes_and_external_hilbert_tail(tmp_path, shift, dispersion):
    t, files = _case(tmp_path, shift, dispersion)
    _tune(t, files)
    rings = _records(t, files)
    for data in files.values():
        data.flags.writeable = False
    result = verify_inertia(t, files, rings)
    assert result["total"] == result["checked"] == result["broadened"] == 2*(abs(shift) or 5)
    assert result["status"] == "checked" and not result["coverage_verified"]
    assert result["unverified"] == ["broadened_poles"] and result["checked_zero_crossings"] == 0
    assert result["crossings"] >= 1 and rings[0]["inertia"][0]["count"] == 1
    all_counts = [row["count"] for ring in rings for row in ring["inertia"]]
    assert result["inspection"] == dict(classes=len(all_counts), finite_width=len(all_counts), ambiguous=0,
                                        hits=sum(c > 0 for c in all_counts), poles=sum(all_counts), zero_hits=0)
    assert all(type(v) is int for v in result["inspection"].values())


@pytest.mark.parametrize("shift", [0, -2, 1])
def test_zero_and_smallest_nonzero_pair_are_distinct(tmp_path, shift):
    t, files = _case(tmp_path, shift, empty=True)
    _tune(t, files)
    rings = _records(t, files)
    result = verify_inertia(t, files, rings)
    assert result["checked_zero_crossings"] == result["crossings"] >= 1
    assert result["total"] == result["zero"] and not result["coverage_verified"]
    assert result["inspection"]["zero_hits"] == result["inspection"]["hits"]
    files["used_p"][1, 1, 0, 0] = np.nextafter(0., 1.)
    with pytest.raises(ValueError, match="width"):
        verify_inertia(t, files, rings)
    rings[0]["inertia"][0]["zero"] = False
    weak = verify_inertia(t, files, rings)
    assert weak["broadened"] == 1 and weak["checked_zero_crossings"] == result["crossings"]-1


def test_changed_potential_and_other_class_sources(tmp_path):
    t, files = _case(tmp_path, -2)
    _tune(t, files)
    rings = _records(t, files)
    files["used_U"] += .25
    with pytest.raises(ValueError, match="endpoint"):
        verify_inertia(t, files, rings)
    files["used_U"] -= .25
    # Γ из нечётного класса входит в дисперсию чётного.
    files["used_n"][:, :, 3, 0] += 4*np.eye(3)
    with pytest.raises(ValueError, match="endpoint at k=1, r=1"):
        verify_inertia(t, files, rings)


@pytest.mark.parametrize("edge", [0., 1.])
def test_exact_endpoint_requires_ambiguous_marker(tmp_path, edge):
    t, files = _case(tmp_path, 1, empty=True)
    _tune(t, files, fraction=edge)
    rings = _records(t, files)
    with pytest.raises(ValueError, match="reason"):
        verify_inertia(t, files, rings)
    rings[0]["inertia"][0].update(reason="ambiguous", low=-1, high=-1, count=-1)
    if edge:
        # Общая граница должна заблокировать оба соседних кольца.
        with pytest.raises(ValueError, match="reason at k=2"):
            verify_inertia(t, files, rings)
        rings[1]["inertia"][0].update(reason="ambiguous", low=-1, high=-1, count=-1)
    result = verify_inertia(t, files, rings)
    assert result["reasons"]["ambiguous"] == 1+int(edge)


def test_singular_prefix_forbids_count_even_when_complete_chain_is_invertible():
    # Ограничение относится к каждому дополнению Шура. Первый блок
    # вырожден, хотя полный определитель за счёт связи равен −1/4.
    g = (np.array([-1., 0.]), np.ones(2), np.zeros(1), (-.5, 0., -1.))
    sigma = np.zeros((1, 2, 2, 2), complex)
    _, _, bad, uncertain = _counts(g, np.array([0., .2]), np.array([0.]), 0., [0, 1], sigma)
    assert not bad[0] and uncertain[0]


def test_noncausal_has_priority(tmp_path):
    t, files = _case(tmp_path, -2)
    files["used_n"][0, 0, 3, 1] = -1.
    rings = _records(t, files)
    with pytest.raises(ValueError, match="reason"):
        verify_inertia(t, files, rings)
    rings[1]["inertia"][1].update(reason="noncausal", low=-1, high=-1, count=-1)
    assert verify_inertia(t, files, rings)["reasons"]["noncausal"] == 1


@pytest.mark.parametrize("factor,ambiguous", [(1., True), (2., False)])
def test_schur_margin_is_strict(factor, ambiguous):
    margin = 256*2*np.finfo(float).eps
    geometry = (np.array([-margin*factor, -.5]), np.ones(2), np.zeros(1), (0., 0., 0.))
    sigma = np.zeros((1, 1, 2, 2), complex)
    low, high, bad, uncertain = _counts(geometry, np.array([0., .25]), np.array([0.]), 0., [0], sigma)
    assert not bad[0] and bool(uncertain[0]) is ambiguous
    if not ambiguous:
        assert low[0] == 2 and high[0] == 1


def test_physical_gamma_before_adding_hopping():
    # Если сначала прибавить действительную связь, округление ошибочно
    # сделает положительную полуопределённую Γ знакопеременной.
    gamma = 2.3e-16*np.array([[1., 1j], [-1j, 1.]])
    sigma = -.5j*gamma
    link = np.array([[0., 1.], [1., 0.]])
    a = -link-sigma
    assert np.linalg.eigvalsh(-1j*(a-a.conj().T))[0] < -1.e-17
    geometry = (np.array([-2., -3.]), np.ones(2), np.ones(1), (0., 0., 0.))
    _, _, bad, uncertain = _counts(geometry, np.array([0., .25]), np.array([0.]), 0., [0], sigma[None, None])
    assert not bad[0] and not uncertain[0]


@pytest.mark.parametrize("patch", [
    dict(reason="unsure"), dict(reason="rank", count=-1, low=-1, high=-1), dict(extra=0),
    dict(low=False), dict(high=True), dict(count=1.), dict(zero=0), dict(zero=True),
    dict(low=20, high=20, count=0), dict(low=1, high=2, count=-1),
    dict(low=3, high=1, count=1), dict(reason="ambiguous", low=1, high=-1, count=-1),
    dict(reason="ambiguous", low=-1, high=-1, count=-1),
])
def test_inconsistent_rows_are_not_accepted(tmp_path, patch):
    t, files = _case(tmp_path, 3)
    rings = _records(t, files)
    rings[1]["inertia"][2].update(patch)
    with pytest.raises(ValueError, match="inertia"):
        verify_inertia(t, files, rings)


def test_resealed_correct_count_but_wrong_endpoints(tmp_path):
    t, files = _case(tmp_path, 0)
    rings = _records(t, files)
    row = rings[0]["inertia"][1]
    row["low"] += 1
    row["high"] += 1
    with pytest.raises(ValueError, match="endpoint at k=1, r=2"):
        verify_inertia(t, files, rings)


@pytest.mark.parametrize("path,value", [
    (("operator", "radial_inertia"), 1), (("operator", "periods"), 4), (("operator", "tails"), 1),
    (("operator", "quadrature"), "adaptive"), (("operator", "dispersion"), "truncated"),
    (("plan", "pad"), 0), (("plan", "classes"), 1), (("axes", "ne"), 7), (("radial_faces", 1), .004),
])
def test_invalid_layout(tmp_path, path, value):
    t, files = _case(tmp_path, 2)
    rings = _records(t, files)
    obj = t
    for key in path[:-1]:
        obj = obj[key]
    obj[path[-1]] = value
    with pytest.raises(ValueError, match="inertia"):
        verify_inertia(t, files, rings)


def test_deterministic_sample_and_mandatory_structural_checks(tmp_path):
    t, files = _case(tmp_path, 0)
    rings = _records(t, files)
    # Компоненты затрат для двух колец и двух классов из пяти на каждом.
    scan, fft, block = 180, 832, 1755
    work = scan+2*(fft+2*block)
    report = verify_inertia(t, files, rings, max_work=work)
    assert report["status"] == "sampled" and report["checked"] == 4 and report["total"] == 10
    assert report["estimated_work"] == work and "remaining_inertia_classes" in report["unverified"]
    row = rings[0]["inertia"][2]
    row["low"] += 1
    row["high"] += 1
    assert verify_inertia(t, files, rings, max_work=work)["status"] == "sampled"
    with pytest.raises(ValueError, match="endpoint"):
        verify_inertia(t, files, rings)
    row["count"] += 1
    with pytest.raises(ValueError, match="count"):
        verify_inertia(t, files, rings, max_work=work)


def test_budget_or_missing_class(tmp_path):
    t, files = _case(tmp_path, 0)
    rings = _records(t, files)
    for limits in (dict(max_work=2766), dict(max_bytes=2**20), dict(max_work=True)):
        with pytest.raises(ValueError, match="budget"):
            verify_inertia(t, files, rings, **limits)
    rings[1]["inertia"].pop()
    with pytest.raises(ValueError, match="records"):
        verify_inertia(t, files, rings)


@pytest.mark.parametrize("model,width", [("M1", 5), ("M2", 8)])
def test_wannier_only_structure_and_per_class_rank(tmp_path, model, width):
    cfg, _, passport, a = _base(tmp_path/"base", 8)
    cfg["bdd_periods"] = 5
    op = dict(periods=5, tails=1, dispersion="causal", quadrature="centres", backend="band",
              radial_inertia=True, radial_rank=6*width, radial_rule="gauss")
    t = dict(axes=a, model=_model(model), configuration=cfg, passport=passport, operator=op,
             plan=dict(pad=4, classes=2), shift=-2, voltage=-2*a["step"], radial_faces=[0., .0025, .01])
    files = dict(used_U=np.zeros(8), used_n=np.zeros((8, 8, 5, 2), complex), used_p=np.zeros((8, 8, 5, 2), complex))
    # Первый класс длины 7 превышает лимит, второй ровно на границе.
    files["used_n"][0, 0, 4, 1] = 1.e-40
    rings = [dict(inertia=[dict(low=-1, high=-1, count=-1, zero=k == 0, reason="rank"),
                           dict(low=2, high=0, count=2, zero=True, reason="ok")]) for k in range(2)]
    report = verify_inertia(t, files, rings)
    assert report["status"] == "structure_only" and report["checked"] == 0
    assert report["checked_zero_crossings"] == 0 and report["rank_limited"] == 2
    assert report["broadened"] == 1 and report["zero"] == 3 and "wannier_inertia" in report["unverified"]
    assert report["inspection"] == dict(classes=4, ambiguous=2, finite_width=1, hits=2, poles=4, zero_hits=2)
    rings[0]["inertia"][0]["zero"] = False
    with pytest.raises(ValueError, match="width"):
        verify_inertia(t, files, rings)
    rings[0]["inertia"][0].update(zero=True, reason="ok", low=2, high=1, count=1)
    with pytest.raises(ValueError, match="record"):
        verify_inertia(t, files, rings)
