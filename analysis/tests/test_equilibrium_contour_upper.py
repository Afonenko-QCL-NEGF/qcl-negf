"""Сверка линейной свёртки верхнего нуля и обязательных возвратов к прямой сумме."""
import numpy as np
import pytest
from test_equilibrium_bdd_direct import _fixture
from test_equilibrium_contour import _case

from qcl_negf_results import equilibrium_bdd_direct as direct
from qcl_negf_results import equilibrium_contour as contour


def _input(path):
    t, cfg, measure, files = _case(path)
    b = t["matsubara"]
    rule = b["contour"]["rules"][0]
    _, stride, mu, kt = contour._grid(t, measure)
    vertices = contour._vertices(t["passport"], cfg, measure, files["bdd_frame"], kt, stride)
    used = files["contour_1_used"]
    z, g, *_ = contour._dyson(b, files, np.zeros(1), rule, used)
    args = files, vertices, rule["pad"], mu, kt, np.asarray(b["omega"]), z, g
    return args, files["contour_1_fresh"], used


def test_checked_fft_and_exact_fallback(tmp_path, monkeypatch):
    args, fresh, used = _input(tmp_path)
    expected = contour._fresh(*args)
    result, audit = contour._upper(*args, fresh, used)
    assert audit["method"] == "checked_fft" and audit["probe_error"] < 1e-13
    assert {0, 318, 635} <= set(audit["probe_indices"])
    np.testing.assert_allclose(result, expected, rtol=2e-13, atol=1e-13)
    # Приближение к порогу независимого остатка требует полной суммы.
    near = expected.copy()
    near[0, 0, 0, 0] += 1e-8
    value, audit = contour._upper(*args, fresh, near)
    assert audit["method"] == "direct_fallback"
    np.testing.assert_array_equal(value, expected)

    scatter = direct._scatter

    def wrong(*a, **kw):
        trial, edge, traces = scatter(*a, **kw)
        trial["h"][0, 318] += .005
        return trial, edge, traces

    # Повреждаем ожидаемый файл таким же образом. Прямая проба
    # срабатывает, хотя разность с подложным файлом пренебрежима.
    monkeypatch.setattr(direct, "_scatter", wrong)
    fake = fresh.copy()
    fake[:, :, 318, 0] += .005
    value, audit = contour._upper(*args, fake, used)
    assert audit["method"] == "direct_fallback" and audit["probe_error"] > 1e-4
    np.testing.assert_array_equal(value, expected)


def test_all_shifts_and_both_complex_orientations():
    frame, _, pad, vertices, values = _fixture()
    g = values["h"][0]
    z = np.arange(g.shape[1])*.01+.03j
    files = dict(bdd_frame=frame, matsubara_moment=np.array([.008, .015]),
                 matsubara_G=g[:, :2].transpose(2, 3, 1, 0))
    args = files, vertices, pad, .05, .01, np.array([.08, .11]), z, g
    expected = contour._fresh(*args)
    trial, record = contour._upper_candidate(*args, expected, expected)
    assert record["method"] == "checked_fft"
    np.testing.assert_allclose(trial, expected, rtol=3e-13, atol=3e-13)


def test_full_report_identifies_direct_controls(tmp_path):
    t, cfg, measure, files = _case(tmp_path)
    result = contour.verify_contour(tmp_path, t, cfg, measure, files)
    for row in result["rules"]:
        operator = row["source_operator"]
        assert operator["method"] == "checked_fft"
        assert operator["probe_error"] < 1e-12
        assert set(operator["probe_j"]) <= set(row["checked_j"])
        assert {-312, 6, 323} <= set(operator["probe_j"])


@pytest.mark.parametrize("reason", ["real", "uneven", "jump"])
def test_nonuniform_or_sharp_contour_uses_explicit_sum(tmp_path, monkeypatch, reason):
    args, fresh, used = _input(tmp_path)
    z, g = args[-2:]
    if reason == "real":
        z.imag[:] = 0.
    elif reason == "uneven":
        z[3] += .002
    else:
        g[:, 22] *= -1.
    monkeypatch.setattr(direct, "_scatter", lambda *a, **kw: pytest.fail("unexpected FFT"))
    trial, record = contour._upper(*args, fresh, used)
    assert record["method"] == "direct"
    np.testing.assert_array_equal(trial, contour._fresh(*args))
