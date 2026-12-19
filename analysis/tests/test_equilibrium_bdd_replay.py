"""Одна полная подстановка, оба знака поля и нарушение каждого вида данных."""
import copy
from decimal import Decimal
import json

import numpy as np
import pytest
from test_equilibrium_contour import _case

from qcl_negf_results.equilibrium import _gauss_flux
from qcl_negf_results.equilibrium_bdd_chain import field_chain
from qcl_negf_results.equilibrium_bdd_direct import field_fresh
from qcl_negf_results.equilibrium_bdd_replay import _kinetic_relative, _matrices, replay_field
from qcl_negf_results.equilibrium_matsubara import _poisson


def _residuals(used, fresh, wk, f, fb):
    def weighted(a, b):
        norm = lambda x: np.sum(abs(x)**2*wk)
        return np.sqrt(norm(a-b)/max(norm(a), norm(b)))

    def peak(a, b):
        norm = lambda x: np.sqrt(np.sum(abs(x)**2, axis=(0, 1)))
        return np.max(norm(a-b)/np.maximum(1., np.maximum(norm(a), norm(b))))

    def both(a, b):
        return max(weighted(a, b), peak(a, b))

    def parts(s):
        w = s["n"]+s["p"]
        return s["r"]-.5j*w, w, fb*s["n"]-f*s["p"]

    s, width, excess = parts(used)
    r, new_width, new_excess = parts(fresh)
    return dict(r_sigma=both(s, r), r_upper=both(used["h"], fresh["h"]),
                r_width=weighted(width, new_width), r_excess=peak(excess, new_excess),
                r_n=weighted(used["n"], fresh["n"]), r_p=weighted(used["p"], fresh["p"]))


def _fixture(root, sign):
    t, cfg, measure, files = _case(root)
    p, b = t["passport"], t["matsubara"]
    rule = b["contour"]["rules"][0]
    p.update(cells=[2], donor_cells_cm2=[3e11, 4.5e11], k_nm_inv=[0., .01])
    wk = np.array([.015, .027])
    measure = np.arange(3.), np.ones(2), measure[2], wk
    cfg.update(rings=2, rank=2, field_stride=sign*2)
    b.update(hop=-.012, left=-.006, right=-.002)
    t["hartree_meV"] = [0., 0.]
    shift = 2*cfg["field_stride"]
    voltage = shift*rule["step"]
    field = b["continuation"] = dict(mu=0., potential=[0., 0.], rule=rule.copy(), shift=shift,
                                     voltage=voltage, voltage_mV=voltage*200.)
    x = rule["step"]*(np.arange(rule["length"])+rule["first"]+rule["phase"])
    f = 1/(1+np.exp(x[:, None]/b["kT"]))
    fb = 1/(1+np.exp(-x[:, None]/b["kT"]))
    eye = np.eye(2)[:, :, None, None]
    shape = 2, 2, len(x), 2
    files.update(bdd_frame=np.array([[.6, -.8], [.8, .6]]), bdd_links=np.array([-.019]),
                 bdd_diagonal=np.array([[.014, .016], [.072, .077]]),
                 bdd_lower=np.broadcast_to(-.012j*eye, shape),
                 contour_1_used=np.zeros(shape, complex),
                 matsubara_G=files["matsubara_G"]*eye*np.ones(2))
    fraction = .22+.1*np.sin(x[:, None]+[.11, .38])
    n = np.array([[.022, .001j], [-.001j, .013]])[:, :, None, None]*fraction
    h = np.array([[.011, .003], [.003, .023]], complex)[:, :, None, None]*(1.-fraction)
    r = np.broadcast_to(.004*eye, shape).astype(complex)
    used = dict(n=n, p=h, r=r, h=r-.5j*(n+h), U=np.array([.008, -.008]))
    inputs = dict(t=t, cfg=cfg, measure=measure, files=files, used=used, lower=files["bdd_lower"])
    green, first = field_chain(**inputs, fresh=used)
    out = field_fresh(t, cfg, measure, files, **green)
    fresh = {key: out[key].transpose(2, 3, 1, 0) for key in "rnph"}
    profile = first["charge"]["profile"]
    step, a = _poisson(p, used["U"], profile)
    fresh["U"] = used["U"]+step
    sheet = np.asarray(profile)*p["sheet_cm2"]*1e4*p["L0_m"]**2
    trial = _gauss_flux(p, 200.*fresh["U"], sheet)
    gauss = dict(r_P=a["r_P"], mean=a["mean"], delta_U=a["delta_U"],
                 linear=trial["r_P"], neutrality=a["neutrality"])
    _, result = field_chain(**inputs, fresh=fresh)
    charge, currents = result["charge"], result["currents"]
    row = _residuals(used, fresh, wk, f, fb)
    row.update(check=result["check"], jump_error=out["jump_error"], boundary=out["boundary"],
               current=currents["current"][0], **currents["balance"], **gauss)
    row.update({name: charge[name] for name in ("number", "direct_number", "direct_difference")})
    field.update(charge=charge, currents=currents, gauss=gauss, history=[row])
    for name, state in (("used", used), ("fresh", fresh)):
        files.update({f"bdd_{name}_{key}": np.asfortranarray(value) for key, value in state.items()})
    return t, cfg, measure, files


@pytest.fixture(scope="module")
def exported(tmp_path_factory):
    return _fixture(tmp_path_factory.mktemp("replay"), 1)


def test_matrix_replay_and_signed_voltage(exported):
    result = replay_field(*exported)
    row = exported[0]["matsubara"]["continuation"]["history"][-1]
    json.dumps(result, allow_nan=False)
    assert result["voltage_mV"] == pytest.approx(4.)
    assert result["checked_blocks"] == 2*636
    assert max(result["fresh_error"].values()) < 1e-12
    assert result["r_sigma"] == pytest.approx(row["r_sigma"], abs=1e-13)
    assert result["check"]["r_K_n"] > .01
    assert set(result["channels"]) == {"LO", "acoustic", "IFR", "alloy", "impurity"}
    assert "passed" not in result and "physical_validation" not in result


def test_complex_flux_requires_its_own_profile_on_the_same_state(exported):
    t, cfg, measure, files = exported
    data = copy.deepcopy(t)
    field = data["matsubara"]["continuation"]
    legacy = replay_field(data, cfg, measure, files)
    audit = legacy["flux_audit"]
    assert not audit["complex_energy"] and audit["peak_W_cm2"] > 1e-6
    # Меняется только признак. У обеих версий совпадают швы, токи,
    # полный баланс и все файлы матриц. Ошибка видна внутри периода.
    field["flux_rule"] = "complex-energy-v1"
    with pytest.raises(ValueError, match="BDD replay flux"):
        replay_field(data, cfg, measure, files)
    flux = field["currents"]["flux"]
    field["currents"]["flux"] = (np.array(flux)+audit["correction_W_cm2"]).tolist()
    result = replay_field(data, cfg, measure, files)
    assert result["flux_audit"]["complex_energy"]
    assert result["flux_audit"]["local_error_W_cm2"] <= 1e-9
    assert result["balance"] == legacy["balance"]
    del field["flux_rule"]
    with pytest.raises(ValueError, match="BDD replay flux"):
        replay_field(data, cfg, measure, files)


def test_preparation_without_free_check(tmp_path):
    t, cfg, measure, files = _fixture(tmp_path, -1)
    del t["matsubara"]["continuation"]["history"][-1]["check"]
    result = replay_field(t, cfg, measure, files)
    assert result["voltage_mV"] == pytest.approx(-4.)
    assert len(result["check"]["minimum_psd"]) == 7


def test_kinetic_norm_on_mixed_scales():
    # Одна энергия не должна определять масштаб другой. Эталон делит
    # до округления нормы субнормального блока к ближайшему Float64.
    steps = np.array([0., 1e-310, 1e-275, 1e-180, 1e-15, 1., 1e170])
    a = np.array([[1., .25j], [-.25j, 2.]])[:, :, None]*steps
    b = np.array([[1., -.25j], [.25j, .95]])[:, :, None]*steps

    def norm(x):
        return sum(Decimal(float(v))**2 for part in (x.real, x.imag) for v in part.flat).sqrt()

    floor = Decimal(float(np.finfo(float).tiny))
    expected = [float(norm(x-y)/max(norm(x), norm(y), floor))
                for x, y in zip(a.T, b.T, strict=True)]
    np.testing.assert_allclose(_kinetic_relative(a, b), expected, rtol=2e-15)


@pytest.mark.parametrize("scale", [1e-70, 1e-180, 1e-275])
def test_shape_preserving_error_in_tiny_rate(exported, scale):
    t, _, measure, files = exported
    b = t["matsubara"]
    fresh = {key: files["bdd_fresh_"+key].copy() for key in "rnph"}
    fresh["n"][:, :, -1] *= scale
    direct = {key: value.transpose(3, 2, 0, 1).copy() for key, value in fresh.items()}
    # Масштаб блока изменён. Нормированный минимум PSD при этом сохраняется.
    fresh["n"][:, :, -1] *= 2.
    with pytest.raises(ValueError, match="kinetic tails"):
        _matrices(fresh, fresh, direct, measure[3], b["continuation"], b["kT"])


@pytest.mark.parametrize("target", [
    "r", "n", "p", "h", "U", "voltage_mV", "thermal", "by_ring", "seam", "collision",
    "flux", "linear", "current", "r_width", "r_excess", "r_K_p", "minimum_psd", "dispersion",
    "direct", "field_plus_used", "jump_error", "spectral_error_by_ring", "removed_current",
])
def test_bad_last_state(exported, target):
    original, cfg, measure, data = exported
    t, files = copy.deepcopy(original), data.copy()
    field = t["matsubara"]["continuation"]
    row = field["history"][-1]
    if target in ("r", "n", "p", "h", "U"):
        name = "bdd_fresh_"+target
        files[name] = files[name].copy()
        files[name].flat[-1] += .001
    elif target == "voltage_mV":
        field[target] *= .001
    elif target == "thermal":
        field["charge"][target] += .01
    elif target == "by_ring":
        field["charge"][target][0][0] += .001
        field["charge"][target][1][0] -= .001
    elif target in ("seam", "collision"):
        # Интеграл сохраняется.
        field["currents"][target][1][0] += .01
        field["currents"][target][1][1] -= .01
    elif target in ("direct", "flux"):
        field["currents"][target][1] += .001
    elif target == "linear":
        field["gauss"][target] += .001
    elif target in ("minimum_psd", "spectral_error_by_ring"):
        row["check"][target][-1] += .001
    elif target == "r_K_p":
        row["check"][target] += .001
    elif target in ("dispersion", "removed_current"):
        row["boundary"][target] += .001
    else:
        row[target] += .001
    with pytest.raises(ValueError, match="BDD"):
        replay_field(t, cfg, measure, files)
