"""Контроли двух верхних дуг на малой полной цепи и изолированном полюсе."""
import json
import math

import numpy as np
import pytest
from test_modular_green import _point

from qcl_negf_results.modular import _model
from qcl_negf_results.modular_cell_contour import (
    _arc,
    _kernel,
    _plan,
    _plans,
    verify_cell_contour,
    verify_cell_contour_groups,
)
from qcl_negf_results.modular_green import _geometry


def _sample(tmp_path, shift=1, *, diagonal=False, order=4):
    t, files = _point(tmp_path, shift)
    t["operator"].update(quadrature="adaptive", guard_order=order)
    # Название модели специально противоречит структуре ширины.
    t["model"] = _model("M10" if diagonal else "M5")
    if diagonal:
        for key in ("used_n", "used_p"):
            files[key] *= np.eye(3)[:, :, None, None]
    return t, files


def _chain(t, files, e, k):
    shift = t["shift"]
    indices = [i for i in range(5) if (i-e) % shift == 0] if shift else [e]
    if shift < 0:
        indices.reverse()
    centre = indices.index(e)+2
    indices = [indices[0]-2*shift, indices[0]-shift, *indices, indices[-1]+shift, indices[-1]+2*shift]
    d, links, (hop, l, r) = _geometry(t, files)
    diagonal = np.concatenate([d[:, k]-(m-centre)*t["voltage"] for m in range(len(indices))])
    diagonal[0] += l
    diagonal[-1] += r
    bonds = np.tile(np.r_[links, hop], len(indices))[:-1]
    return np.diag(diagonal)+np.diag(bonds, 1)+np.diag(bonds, -1), indices, slice(3*centre, 3*centre+3)


def _blank_moments(files):
    a = files["L"]
    arrays = {f"{rule}_m{j}": np.zeros_like(a) for rule in ("low", "high", "real") for j in (1, 2)}
    return dict(arrays, low_edge=np.zeros(a.shape[2:]), high_edge=np.zeros(a.shape[2:]))


def _dense(t, files, e, k, degree, *, moments=None, label=None):
    # Независимый параметр — угол от положительной вещественной оси.
    # Все блоки обращаем вместе. Свёртку заменяет прямая сумма логарифмов.
    h, indices, centre = _chain(t, files, e, k)
    step = t["axes"]["step"]
    width = files["used_n"][:, :, :, k]+files["used_p"][:, :, :, k]
    result = np.zeros((3, 3), complex)
    nodes, weights = np.polynomial.legendre.leggauss(degree)
    for x, w in zip(nodes, weights, strict=True):
        y = (x+1.)/2.
        angle = math.pi*y**3/2.
        for phi in (angle, math.pi-angle):
            z = .5*np.exp(1j*phi)
            weight = -1j*z*(3*math.pi*y*y/4)*w*step/(2*math.pi)
            b = (t["axes"]["en"][e]+z*step)*np.eye(len(h))-h
            for m, index in enumerate(indices):
                lag = index-np.arange(5)
                coeff = (np.log(lag+.5+z)-np.log(lag-.5+z))/(2*np.pi)
                s = slice(3*m, 3*m+3)
                b[s, s] -= width@coeff
            local = np.linalg.inv(b)[centre, centre]
            g = weight*local
            result += 1j*(g-g.conj().T)
            if moments is not None:
                # На дуге 2φ = exp(iθ). Восстанавливаем также обе
                # граничные спектральные функции без интегрального веса.
                for j in (1, 2):
                    m = np.exp(1j*j*phi)*g
                    moments[f"{label}_m{j}"][:, :, e, k] += 1j*(m-m.conj().T)
                if x == nodes[0]:
                    spectral = 1j*(local-local.conj().T)
                    moments[label+"_edge"][e, k] += .5*step*z.imag*spectral.trace().real
    return result


def _masses(t, files, samples, *, moments=None):
    low, high = (np.zeros_like(files["used_n"]) for _ in range(2))
    for e, k in samples:
        for multiple, dest in ((1, low), (2, high)):
            dest[:, :, e, k] = _dense(t, files, e, k, multiple*t["operator"]["guard_order"],
                                       moments=moments, label="low" if multiple == 1 else "high")
    return low, high


@pytest.mark.parametrize("shift", [0, 1, -1, 2, -2, 3, -3])
@pytest.mark.parametrize("diagonal", [False, True])
def test_full_inverse_matches_selected_blocks_and_actual_width(tmp_path, shift, diagonal):
    t, files = _sample(tmp_path, shift, diagonal=diagonal)
    samples = [(0, 0), (1, 0), (3, 0), (4, 0), (2, 1)]
    low, high = _masses(t, files, samples)
    for x in (*files.values(), low, high):
        x.flags.writeable = False
    report = verify_cell_contour(t, files, low, high, samples)
    json.dumps(report, allow_nan=False)
    assert report["status"] == "checked" and not report["coverage_verified"]
    assert report["orders"] == dict(low=4, high=8) and report["max_error"] < 5.e-13
    for row, (e, k) in zip(report["samples"], samples, strict=True):
        assert row["e"] == e and row["k"] == k and row["diagonal"] is diagonal
        assert row["origin"]+row["offset"]*shift == e
        assert row["guard_error"] == pytest.approx(np.linalg.norm(low[:, :, e, k]-high[:, :, e, k])/math.sqrt(3))
    if not diagonal:
        assert abs(high[:, :, 2, 1].imag).max() > 1.e-7


def test_exact_projector_of_hidden_pole_and_per_step_peak(tmp_path):
    t, files = _sample(tmp_path, 0, order=64)
    for key in ("used_n", "used_p"):
        files[key].fill(0.)
    h, _, centre = _chain(t, files, 2, 0)
    eigenvalues, vectors = np.linalg.eigh(h)
    # Помещаем первый полюс между центром и границей. При нулевой
    # ширине точная спектральная масса — сумма проекций собственных мод.
    step = t["axes"]["step"]
    delta = .13*step-eigenvalues[0]
    files["used_U"] += delta
    poles = eigenvalues+delta
    high = np.zeros_like(files["L"])
    for e in range(5):
        modes = vectors[centre, abs(poles-t["axes"]["en"][e]) < step/2]
        high[:, :, e, 0] = modes@modes.T
    assert np.linalg.norm(high[:, :, 2, 0]) > .1
    # На вещественных узлах L=P=0 пропускают эту массу.
    # Итоговая строка из другого шага содержит заведомо неверный пик.
    t["checks"] = [{"cell": {"history": [{"mass": {"peak": dict(e=1, k=2, value=9.)}}]}}]
    peak = int(np.linalg.norm(high[:, :, :, 0], axis=(0, 1)).argmax())
    report = verify_cell_contour(t, files, high.copy(), high)
    first, second = report["samples"]
    assert first["e"] == peak and first["k"] == 0 and first["mass_error"] > .05
    assert abs(first["e"]-second["e"]) == 1 and second["k"] == 0
    assert report["max_error"] < 1.e-9


def test_positive_width_below_sample_resolution(tmp_path):
    # Синтетический контроль риска b20-risk-v58. Скалярная Γ на всей
    # полосе оставляет собственные векторы полной БДД неизменными.
    t, files = _sample(tmp_path, 0, order=32)
    gamma = 2.44e-4*2.**-40
    e, k = 2, 1
    step = t["axes"]["step"]
    h, _, centre = _chain(t, files, e, k)
    values, states = np.linalg.eigh(h)
    shift = .21*step-values[0]
    files["used_U"] += shift
    poles = values+shift
    for key in ("used_n", "used_p"):
        files[key][:] = .5*gamma*np.eye(3)[:, :, None, None]
    # В центре симметричного окна дисперсия равна нулю. На этой
    # вещественной энергии высота узкой линии мала.
    amplitude = gamma/(poles**2+(.5*gamma)**2)
    spectral = (states[centre]*amplitude)@states[centre].T
    files["L"][:, :, e, k] = files["P"][:, :, e, k] = .5*spectral
    low, high = _masses(t, files, [(e, k)])
    modes = states[centre, abs(poles) < step/2]
    assert np.linalg.norm(spectral)*step < 1.e-10
    assert np.linalg.norm(high[:, :, e, k]-modes@modes.T) < 1.e-9
    row = verify_cell_contour(t, files, low, high, [(e, k)])["samples"][0]
    assert row["mass_error"] > .05 and row["guard_error"] < 1.e-6


def test_fortran_order_and_signed_width_cancellation(tmp_path):
    t, files = _sample(tmp_path, -1, diagonal=True)
    # Две непустые внедиагональные пары дают ровно диагональную Γ.
    for name, sign in (("used_n", 1), ("used_p", -1)):
        files[name][0, 1] = sign*.01j
        files[name][1, 0] = -sign*.01j
    files = {k: np.asfortranarray(x) for k, x in files.items()}
    samples = [(2, 0)]
    low, high = _masses(t, files, samples)
    assert verify_cell_contour(t, files, low, high, samples)["samples"][0]["diagonal"]
    files["used_n"][0, 1, 0, 0] += 1.e-12j
    files["used_n"][1, 0, 0, 0] -= 1.e-12j
    low, high = _masses(t, files, samples)
    assert not verify_cell_contour(t, files, low, high, samples)["samples"][0]["diagonal"]


def test_last_cell_uses_left_neighbor_and_only_current_step(tmp_path):
    t, files = _sample(tmp_path, 2)
    t["operator"]["backend"] = "direct"
    t["model"] = _model("E0", "bdd_coordinates")
    points = [(4, 1), (3, 1)]
    low, high = _masses(t, files, points)
    files["P"][1, 1, -1, 1] = 100.
    t["checks"] = [{"cell": {"history": []}}]
    result = verify_cell_contour(t, files, low, high)
    assert [(s["e"], s["k"]) for s in result["samples"]] == points
    assert result["samples"][0]["mass_error"] > 1.
    # Границы, шаг и объявленный порядок обязательны и при прямом backend.
    t["plan"] = dict(pad=0)
    with pytest.raises(ValueError, match="contour plan"):
        verify_cell_contour(t, files, low, high)
    t["plan"].update(pad=4, cell=dict(guard_order=8))
    with pytest.raises(ValueError, match="contour plan"):
        verify_cell_contour(t, files, low, high)
    t["plan"]["cell"]["guard_order"] = 4
    t["axes"]["en"][1] += .01
    with pytest.raises(ValueError, match="contour grid"):
        verify_cell_contour(t, files, low, high)


def test_complex_log_at_both_near_endpoints_and_telescoping_band():
    side, z, _ = _arc(128, 1.)
    fft = _kernel(side, z, 7, 16)
    values = np.fft.ifft(fft, axis=1)
    assert np.isfinite(values).all() and np.all(values[:, 0].imag < 0.)
    assert z[0].real > 0. and z[1].real < 0. and 1.+z[1].real == 1.
    for i, (edge, d) in enumerate(zip(side, z, strict=True)):
        # Выбираем лаги по обе стороны от ближайшего края.
        for lag in (-1, 0, 1):
            exact = (np.log((lag+edge)+d)-np.log((lag+edge-1)+d))/(2*np.pi)
            assert abs(values[i, lag]-exact) < 3.e-15
        total = values[i, np.arange(-3, 4)].sum()
        expected = (np.log((3+edge)+d)-np.log((-4+edge)+d))/(2*np.pi)
        assert abs(total-expected) < 3.e-15


def test_both_orders_off_diagonal_and_same_used_state_are_required(tmp_path):
    t, files = _sample(tmp_path, -2)
    samples = [(3, 1)]
    low, high = _masses(t, files, samples)
    for label, saved in (("low", low), ("high", high)):
        old = saved.copy()
        saved[0, 1, 3, 1] += .003j
        saved[1, 0, 3, 1] -= .003j
        with pytest.raises(ValueError, match="contour "+label):
            verify_cell_contour(t, files, low, high, samples)
        saved[:] = old
    for key in ("used_n", "used_p", "used_U"):
        changed = dict(files, **{key: files[key].copy()})
        if key == "used_U":
            changed[key][0] += .2
        else:
            # Вне целевой энергии, но участвует в дисперсии.
            changed[key][1, 1, 0, 1] += .2
        with pytest.raises(ValueError, match="contour low"):
            verify_cell_contour(t, changed, low, high, samples)


def test_reject_unsupported_or_over_budget_and_split_batches(tmp_path):
    t, files = _sample(tmp_path)
    points = [(2, 0)]
    low, high = _masses(t, files, points)
    report = verify_cell_contour(t, files, low, high, points)
    small = verify_cell_contour(t, files, low, high, points, max_bytes=report["estimated_bytes"]//3)
    assert small["max_error"] < 1.e-12 and small["estimated_bytes"] < report["estimated_bytes"]
    for kw in (dict(max_bytes=4096), dict(max_work=report["estimated_work"]-1)):
        with pytest.raises(ValueError, match="budget"):
            verify_cell_contour(t, files, low, high, points, **kw)
    for op in (dict(guard_order=65), dict(guard_order=True), dict(quadrature="centres"), dict(dispersion="truncated")):
        with pytest.raises(ValueError, match="operator"):
            verify_cell_contour(dict(t, operator=dict(t["operator"], **op)), files, low, high, points)
    with pytest.raises(ValueError, match="operator"):
        verify_cell_contour(dict(t, model=_model("M2")), files, low, high, points)
    with pytest.raises(ValueError, match="matrix"):
        verify_cell_contour(t, files, low[:, :, :-1], high, points)
    for bad in ([], points*2, [(True, 1)], [(5, 0)]):
        with pytest.raises(ValueError, match="sample|indices"):
            verify_cell_contour(t, files, low, high, bad)


@pytest.mark.parametrize("shift,diagonal", [(0, True), (1, False), (-2, True)])
def test_complex_moments_and_both_edge_nodes(tmp_path, shift, diagonal):
    t, files = _sample(tmp_path, shift, diagonal=diagonal)
    points = [(1, 0), (3, 0), (2, 1)]
    moments = _blank_moments(files)
    low, high = _masses(t, files, points, moments=moments)
    for array in moments.values():
        array.flags.writeable = False
    result = verify_cell_contour(t, files, low, high, points, moments=moments)
    assert result["max_error"] < 2.e-12
    for row in result["samples"]:
        assert row["errors"].keys() == {"low", "high", "low_m1", "low_m2", "high_m1", "high_m2",
                                       "low_edge", "high_edge"}
    assert result["max_error"] == max(max(row["errors"].values()) for row in result["samples"])
    json.dumps(result, allow_nan=False)


def test_one_node_batch_and_each_new_error_enters_maximum(tmp_path):
    t, files = _sample(tmp_path, 1)
    points = [(2, 1)]
    m = _blank_moments(files)
    low, high = _masses(t, files, points, moments=m)
    ordinary = verify_cell_contour(t, files, low, high, points)
    split = verify_cell_contour(t, files, low, high, points, moments=m, max_bytes=40*1024)
    assert split["samples"][0]["phase_batch"] == 1 and split["max_error"] < 2.e-12
    assert split["estimated_bytes"] <= 40*1024 and split["estimated_work"] > ordinary["estimated_work"]
    with pytest.raises(ValueError, match="work budget"):
        verify_cell_contour(t, files, low, high, points, moments=m, max_work=ordinary["estimated_work"])
    for key in ("low_m1", "low_m2", "high_m1", "high_m2", "low_edge", "high_edge"):
        index = (2, 1) if key.endswith("edge") else (0, 1, 2, 1)
        delta = 3.e-9 if key.endswith("edge") else 3.e-9j
        old = m[key][index]
        m[key][index] += delta
        report = verify_cell_contour(t, files, low, high, points, moments=m)
        assert 1.e-10 < report["max_error"] == report["samples"][0]["errors"][key]
        m[key][index] += 1.e-3
        with pytest.raises(ValueError, match=key):
            verify_cell_contour(t, files, low, high, points, moments=m)
        m[key][index] = old


def test_reflected_hidden_pole_has_same_mass_and_second_moment(tmp_path):
    t, files = _sample(tmp_path, 0, order=32)
    e, k = 2, 0
    for name in ("used_n", "used_p"):
        files[name].fill(0.)
    h, _, cut = _chain(t, files, e, k)
    values, states = np.linalg.eigh(h)
    step = t["axes"]["step"]
    offset = .2*step-values[0]
    files["used_U"] += offset
    position = 2*(values+offset-t["axes"]["en"][e])/step
    within = abs(position) < 1.
    modes = states[cut, within]
    m = _blank_moments(files)
    low, high = _masses(t, files, [(e, k)], moments=m)
    for j in (1, 2):
        exact = (modes*position[within]**j)@modes.T
        np.testing.assert_allclose(m[f"high_m{j}"][:, :, e, k], exact, rtol=0., atol=1.e-9)
    verify_cell_contour(t, files, low, high, [(e, k)], moments=m)
    m["high_m1"] *= -1.
    with pytest.raises(ValueError, match="high_m1"):
        verify_cell_contour(t, files, low, high, [(e, k)], moments=m)


@pytest.mark.parametrize("side", [-1, 1])
def test_boundary_pole_contributes_to_nearest_node_without_quadrature_weight(tmp_path, side):
    t, files = _sample(tmp_path, 0, order=4)
    e, k = 2, 0
    for key in ("used_n", "used_p"):
        files[key].fill(0.)
    h, _, cut = _chain(t, files, e, k)
    values, states = np.linalg.eigh(h)
    step = t["axes"]["step"]
    files["used_U"] += side*step/2-values[0]
    m = _blank_moments(files)
    low, high = _masses(t, files, [(e, k)], moments=m)
    # При совпадении полюса с краем предел этой пробы — его локальная масса.
    expected = np.square(states[cut, 0]).sum()
    assert expected > .05 and abs(m["high_edge"][e, k]-expected) < 1.e-7
    result = verify_cell_contour(t, files, low, high, [(e, k)], moments=m, max_bytes=32*1024)
    assert result["samples"][0]["phase_batch"] == 1
    for bad in (-1.e-16, np.nan, np.inf):
        m["high_edge"][e, k] = bad
        with pytest.raises(ValueError, match="high_edge"):
            verify_cell_contour(t, files, low, high, [(e, k)], moments=m)


@pytest.mark.parametrize("shift,diagonal,measure", [(0, True, False), (1, False, True), (-2, True, True)])
def test_grouped_contour_preserves_order_and_all_moments(tmp_path, shift, diagonal, measure):
    t, files = _sample(tmp_path, shift, diagonal=diagonal)
    points = [(2, 1), (3, 0), (0, 0), (1, 1), (4, 1)]
    moments = _blank_moments(files) if measure else None
    low, high = _masses(t, files, points, moments=moments)
    args = t, files, low, high
    direct = verify_cell_contour(*args, points, moments=moments)
    one = verify_cell_contour_groups(*args, points, moments=moments)
    assert len(one["batches"]) == 1 and one["samples"] == direct["samples"]
    assert one["estimated_bytes"] == direct["estimated_bytes"]
    limit = max(_plan(*args, [point], 128*2**20, 2**32, moments)[-1]["estimated_work"] for point in points)
    with pytest.raises(ValueError, match="work budget"):
        verify_cell_contour(*args, points, moments=moments, max_work=limit)
    result = verify_cell_contour_groups(*args, points, moments=moments, max_work=limit)
    batches = result["batches"]
    assert 1 < len(batches) <= len(points)
    assert result["samples"] == direct["samples"]
    assert result["orders"] == direct["orders"] == {"low": 4, "high": 8}
    assert result["sample_coverage_verified"] and not result["coverage_verified"]
    assert sorted(i for part in batches for i in part["positions"]) == list(range(len(points)))
    assert result["work_limit_per_batch"] == limit < result["unsplit_estimated_work"] == direct["estimated_work"]
    assert all(b["estimated_work"] <= limit and b["estimated_bytes"] <= result["byte_limit_per_batch"]
               for b in batches)
    assert result["estimated_work"] == sum(b["estimated_work"] for b in batches)
    assert result["estimated_bytes"] == max(b["estimated_bytes"] for b in batches)
    assert result["max_error"] == max(b["max_error"] for b in batches)
    json.dumps(result, allow_nan=False)


def test_grouped_contour_rejects_last_changed_slice(tmp_path):
    t, files = _sample(tmp_path, -2, diagonal=True)
    points = [(1, 1), (2, 0), (3, 1), (0, 0)]
    moments = _blank_moments(files)
    low, high = _masses(t, files, points, moments=moments)
    args = t, files, low, high
    # По две энергии в каждом из двух классов, перемежающиеся на входе.
    limit = max(_plan(*args, points[j::2], 128*2**20, 2**32, moments)[-1]["estimated_work"] for j in (0, 1))
    result = verify_cell_contour_groups(*args, points, moments=moments, max_work=limit)
    assert [b["positions"] for b in result["batches"]] == [[3, 1], [0, 2]]
    for key, array in (("low", low), ("high", high), *moments.items()):
        if key.startswith("real_"):
            continue
        index = (3, 1) if key.endswith("_edge") else (0, 1, 3, 1)
        old = array[index]
        array[index] += .02
        with pytest.raises(ValueError, match=key):
            verify_cell_contour_groups(*args, points, moments=moments, max_work=limit)
        array[index] = old


def test_grouped_contour_rejects_unaffordable_single_cut_before_geometry(tmp_path, monkeypatch):
    t, files = _sample(tmp_path, 2)
    points = [(3, 1), (4, 0)]
    low = high = np.zeros_like(files["G"])
    args = t, files, low, high
    limit = max(_plan(*args, [point], 128*2**20, 2**32)[-1]["estimated_work"] for point in points)
    monkeypatch.setattr("qcl_negf_results.modular_cell_contour._geometry",
                        lambda *_: pytest.fail("contour geometry reached before admission"))
    for value in (1, limit-1, 2**32+1, True):
        with pytest.raises(ValueError, match="work budget"):
            verify_cell_contour_groups(*args, points, max_work=value)
    with pytest.raises(ValueError, match="memory budget"):
        verify_cell_contour_groups(*args, points, max_bytes=4096)
    with pytest.raises(ValueError, match="indices"):
        verify_cell_contour_groups(*args, points*2)


def test_grouped_contour_requires_each_moment(tmp_path, monkeypatch):
    from qcl_negf_results import modular_cell_contour as contour

    t, files = _sample(tmp_path, 1)
    points = [(1, 0), (3, 1)]
    moments = _blank_moments(files)
    low, high = _masses(t, files, points, moments=moments)
    original = contour._integrals

    def incomplete(*args, **kwargs):
        for key, values in original(*args, **kwargs):
            if key != "high_edge":
                yield key, values

    monkeypatch.setattr(contour, "_integrals", incomplete)
    with pytest.raises(ValueError, match="incomplete orders or moments"):
        verify_cell_contour_groups(t, files, low, high, points, moments=moments)


def test_grouped_contour_keeps_implicit_peak_and_search_cost(tmp_path):
    t, files = _sample(tmp_path, 2)
    points = [(4, 1), (3, 1)]
    low, high = _masses(t, files, points)
    files["P"][1, 1, -1, 1] = 100.
    args = t, files, low, high
    direct = verify_cell_contour(*args)
    search = 6*3*3*5*2
    separate = [_plan(*args, [p], 128*2**20, 2**32)[-1]["estimated_work"] for p in points]
    result = verify_cell_contour_groups(*args, max_work=search+max(separate))
    assert len(result["batches"]) == 2 and result["samples"] == direct["samples"]
    assert result["estimated_work"] == search+sum(separate)
    assert result["unsplit_estimated_work"] == direct["estimated_work"]


def test_joint_v843_four_classes_plan_without_inverse(monkeypatch):
    # Нулевой скаляр задаёт все диагональные Γ через представление.
    # Проверяем только размеры и доступность порций для двух дуг 32/64.
    ne, nk, nz, step, shift = 10755, 4, 11, 2.**-12, 6
    axes = {"nz": nz, "ne": ne, "nk": nk, "step": step, "en": np.arange(ne)*step}
    op = {"quadrature": "adaptive", "dispersion": "causal", "guard_order": 32, "tails": 0,
          "backend": "band", "periods": 9, "offgrid": 3, "la_sampling": "resolved"}
    t = {"axes": axes, "shift": shift, "voltage": shift*step, "operator": op, "model": _model("M5"),
         "configuration": {"bdd_periods": 9}, "plan": {"pad": 24, "cell": {"guard_order": 32}}}
    matrix = np.broadcast_to(np.array(0j), (nz, nz, ne, nk))
    files = dict.fromkeys(("L", "P", "used_n", "used_p"), matrix)
    moments = dict.fromkeys(("low_m1", "low_m2", "high_m1", "high_m2",
                             "real_L1", "real_L2", "real_P1", "real_P2"), matrix)
    moments.update(low_edge=matrix[0, 0].real, high_edge=matrix[0, 0].real)
    points = [(5501, 3), (12, 1), (17, 0), (455, 2)]
    args = t, files, matrix, matrix, points, 128*2**20, 2**32, moments
    monkeypatch.setattr("qcl_negf_results.modular_cell_contour._diagonal", lambda *_: True)
    with pytest.raises(ValueError, match="work budget"):
        _plan(*args)
    whole, plans = _plans(*args)
    assert len(whole[1]) == 4 and whole[-1]["estimated_work"] > 2**32
    assert len(plans) == 2
    assert sorted(pair for plan in plans for pair in plan[0]) == sorted(points)
    for part in plans:
        assert part[-1]["estimated_work"] <= 2**32 and part[-1]["estimated_bytes"] <= 128*2**20
        assert part[3:6] == (32, 32768, 24)
