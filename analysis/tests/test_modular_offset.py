"""Контроль двух смещений БДД на маленькой цепочке с полным обращением."""
from copy import deepcopy
import json
import math

import numpy as np
import pytest
from test_modular_green import _dense, _point
from test_modular_kernels import _explicit

from qcl_negf_results.modular_kernels import Kernel
from qcl_negf_results.modular_offset import _regions, verify_offset
from qcl_negf_results.modular_offset_chain import carry, diagonals, move, plan, response, scatter, thermal


def _sample(tmp_path, shift, dispersion="causal"):
    t, files = _point(tmp_path, shift, dispersion)
    a = t["axes"]
    a["current_scale"] = 2.e3
    c = np.arange(18, dtype=float).reshape(3, 1, 2, 3)/31+.02
    m = dict(group=[1, 2], shifts=[0, 2], emission=[.5, 1.25], absorption=[.5, .25])
    kernels = {"acoustic": Kernel(**m, covariance=c, probes=None)}
    for key in ("used_n", "used_p"):
        x = files[key]
        x *= np.eye(3)[:, :, None, None]
        x.imag.fill(0.)
    if not shift:
        _thermal(t, files, "used")
    _step(t, files, m, c)
    return t, files, kernels


def _thermal(t, files, side):
    a = t["axes"]
    for e, value in enumerate(a["en"]):
        x = (value-t["mu"])/a["kT"]
        width = files[side+"_n"][:, :, e]+files[side+"_p"][:, :, e]
        files[side+"_n"][:, :, e] = width/(1+math.exp(x))
        files[side+"_p"][:, :, e] = width/(1+math.exp(-x))


def _step(t, files, meta, c):
    for e, k in np.ndindex(5, 2):
        _dense(t, files, e, k)
    for key in ("L", "P"):
        files[key] = .5*(files[key]+files[key].conj().swapaxes(0, 1))
    n, p, _ = _explicit(t, files["L"], files["P"], meta, c, None)
    files.update(fresh_n=n, fresh_p=p)


def _shifted(t, files, kernels, offset):
    ref, raw = deepcopy(t), deepcopy(files)
    ref["axes"]["en"] = np.asarray(t["axes"]["en"])+offset*t["axes"]["step"]
    for key in ("used_n", "used_p", "fresh_n", "fresh_p"):
        for i in range(5):
            neighbor = i+(1 if offset > 0 else -1)
            raw[key][:, :, i] = .75*files[key][:, :, i]
            if neighbor in range(5):
                raw[key][:, :, i] += .25*files[key][:, :, neighbor]
    if not t["shift"]:
        for side in ("used", "fresh"):
            _thermal(ref, raw, side)
    carried = (raw["fresh_n"], raw["fresh_p"])
    k = kernels["acoustic"]
    _step(ref, raw, vars(k), k.covariance)
    return ref, raw, carried


@pytest.mark.parametrize("shift", [0, -1, 1, -2, 2, 3, -3])
@pytest.mark.parametrize("dispersion", ["causal", "truncated"])
def test_shifted_green_matches_dense_chain(tmp_path, shift, dispersion):
    t, files, kernels = _sample(tmp_path, shift, dispersion)
    budget = plan(t, kernels, 2**20, 2**28)
    budget["batch"] = 3
    for offset in (-.25, .25):
        ref, expected, _ = _shifted(t, files, kernels, offset)
        en = ref["axes"]["en"]
        occupation = thermal(t, en)
        pair = move(diagonals(files, "used"), offset, occupation)
        np.testing.assert_allclose(pair, diagonals(expected, "used"), atol=1e-14)
        pop, face, jump, kms = response(t, files, en, pair, occupation, budget)
        assert jump < 1.e-12 and kms < 1.e-12
        for i, key in enumerate(("L", "P")):
            np.testing.assert_allclose(pop[i], expected[key].diagonal(axis1=0, axis2=1).real,
                                       rtol=2.e-12, atol=1.e-14)
        np.testing.assert_allclose(face, expected["face_current"].transpose(1, 2, 0), rtol=1.e-11, atol=1.e-14)
        np.testing.assert_allclose(scatter(t, kernels, pop), diagonals(expected, "fresh"), atol=1.e-14)


def test_zero_neighbors_never_wrap():
    v = np.array([3., 5., 7.])
    assert carry(v, -.25).tolist() == [2.25, 4.5, 6.5]
    assert carry(v, .25).tolist() == [3.5, 5.5, 5.25]


def _readout(t, files):
    a = t["axes"]
    profile, currents, collision = np.zeros((5, 3)), np.zeros((5, 4)), np.zeros((5, 2))
    for (e, k) in np.ndindex(5, 2):
        scale = a["wk"][k]*a["step"]*a["spin"]/(2*math.pi)
        L, P = (files[name][:, :, e, k] for name in ("L", "P"))
        profile[e] += scale*L.diagonal().real/a["target_dimless"]
        amps = scale*a["current_scale"]
        currents[e] += amps*files["face_current"][:, e, k]
        for i, key in enumerate(("used", "fresh")):
            n, p = (files[key+"_"+x][:, :, e, k] for x in ("n", "p"))
            collision[e, i] += amps*(np.vdot(n, P)-np.vdot(p, L)).real
    j, shift = currents.sum(axis=0), t["shift"]
    voltage = t["voltage"]*a["energy_scale_eV"]
    energy = np.array(a["en"])*a["energy_scale_eV"]-voltage/2
    field, (used, fresh) = j[0]*voltage, energy@collision
    seam = sum(abs((currents[e, -1] if 0 <= e < 5 else 0.)-(currents[e+shift, 0] if 0 <= e+shift < 5 else 0.))
               for e in range(-5, 10))
    diff = currents[:, -1]-currents[:, 0]
    return profile, currents, dict(used=used, fresh=fresh, field=field, spread=np.ptp(j), seam_L1=seam,
                                   continuity_L1=abs(diff-collision[:, 0]).sum(),
                                   collision_used=collision[:, 0].sum(), collision_fresh=collision[:, 1].sum(),
                                   energy_continuity=energy@diff-used, seam_power=field+energy@diff,
                                   field_plus_used=field+used, field_plus_fresh=field+fresh)


def _obs(profile, current):
    avg = (current[0]+3*current[1]+4*current[2]+2*current[3])/10
    return dict(I=profile.sum(), current_mean=avg, profile=profile, current=current)


def _norms(t, files, other=None, sl=slice(None)):
    x, y = [files["fresh_"+k] for k in ("n", "p")]
    a, b = [files["used_"+k] for k in ("n", "p")] if other is None else other
    weight = np.sqrt(t["axes"]["wk"])

    def diff(left, right):
        first, second = (z[:, :, sl, :]*weight for z in (left, right))
        return np.linalg.norm(first-second)/max(np.linalg.norm(first), np.linalg.norm(second))

    return dict(wn=diff(x, a), wp=diff(y, b), width=diff(x+y, a+b))


def _witness(tmp_path, shift):
    t, files, kernels = _sample(tmp_path, shift)
    profile, current, balance = _readout(t, files)
    t.update(metrics=dict(jump=0., kms=0.), request=dict(offset=True))
    base = _obs(profile.sum(axis=0), current.sum(axis=0))
    saved = dict(fraction=.25, required_bytes=2**20, interpolation="linear_pair" if shift else "linear_width_kms",
                 original=dict(base, balance=balance, jump=0., **_norms(t, files)))
    for name, f in (("plus", .25), ("minus", -.25)):
        ref, expected, carried = _shifted(t, files, kernels, f)
        a = ref["axes"]
        en, step = a["en"], a["step"]
        pl, j, balance = _readout(ref, expected)
        now = _obs(pl.sum(axis=0), j.sum(axis=0))
        edge, lost, lo, hi = (4, 0, 0, 4) if f > 0 else (0, 4, 1, 5)
        removed = _obs(.25*profile[lost], .25*current[lost])
        outer = _obs(.75*profile[edge], .75*current[edge])
        inner = {k: base[k]-removed[k]-outer[k] for k in base}

        def diff(after, before):
            return {"d"+k: after[k]-before[k] for k in before}

        def area(sl, before):
            obs = _obs(pl[sl].sum(axis=0), j[sl].sum(axis=0))
            return dict(obs, **diff(obs, before), **_norms(ref, expected, carried, sl))

        kms = dict(checked=not shift)
        if not shift:
            peak = 0.
            for e, k in np.ndindex(5, 2):
                full, empty = (expected[key][:, :, e, k] for key in ("fresh_n", "fresh_p"))
                width = full+empty
                target = width/(1+math.exp((en[e]-t["mu"])/a["kT"]))
                peak = max(peak, np.linalg.norm(full-target)/max(1., np.linalg.norm(width)))
            kms.update(original=0., value=peak)
        saved[name] = dict(now, **diff(now, base), **_norms(ref, expected, carried), offset=f,
                           delta_energy=f*step, shifted_residual=_norms(ref, expected), jump=0., balance=balance,
                           kms=kms, window=dict(first=en[0], last=en[-1], lower=en[0]-step/2, upper=en[-1]+step/2),
                           interior=dict(area(slice(lo, hi), inner), first_index=lo+1, last_index=hi),
                           edge=dict(area(slice(edge, edge+1), outer), removed=removed, removed_index=lost+1,
                                     missing_index=6 if f > 0 else 0, missing_weight=.25, index=edge+1))
    t["offset"] = saved
    return t, files, kernels


@pytest.mark.parametrize("shift", [0, -2, 1])
def test_complete_offset_witness(tmp_path, shift):
    t, files, kernels = _witness(tmp_path, shift)
    for a in files.values():
        a.flags.writeable = False
    result = verify_offset(t, files, kernels)
    json.dumps(result, allow_nan=False)
    assert result["status"] == "checked", result["differences"]
    assert not result["quadrature_convergence_assessed"] and not result["diagnostic_failures"]
    for side in ("minus", "plus"):
        x = result[side]
        assert x["kms"]["checked"] is (shift == 0)
        assert x["dI"] == pytest.approx(x["interior"]["dI"]+x["edge"]["dI"]-x["edge"]["removed_I"])
        for key in ("dI", "dcurrent_mean"):
            assert x["regions"][key]["sum"] == pytest.approx(x[key], abs=1.e-12)
            for window in x["regions"][key]["windows"]:
                peak = window["peak"]
                assert peak["value"] == pytest.approx(peak["observed"]-peak["reference"])
        assert x["regions"]["current_mean"]["sum"] == pytest.approx(x["current_mean"], abs=1.e-12)
        for key in ("wn", "wp"):
            assert x["regions"][key+"_squared"]["sum"] == pytest.approx(x[key]**2)


def test_mismatches_keep_localization(tmp_path):
    t, files, kernels = _witness(tmp_path, -1)
    t["offset"]["minus"]["current"][0] += .02
    t["offset"]["plus"]["interior"]["dI"] -= .05
    t["offset"]["plus"]["shifted_residual"]["wp"] += .001
    t["offset"]["minus"]["edge"]["wn"] += .01
    report = verify_offset(t, files, kernels)
    assert report["status"] == "mismatch" and report["diagnostic_failures"] == ["offset_replay"]
    assert {d["path"] for d in report["differences"]} == {
        "minus.current", "plus.interior.dI", "plus.shifted_residual.wp", "minus.edge.wn"}
    assert report["minus"]["regions"]["dI"]["windows"]


def test_invalid_phase_source_and_limits(tmp_path):
    t, files, kernels = _witness(tmp_path, 1)
    assert verify_offset(t, files, None)["status"] == "unavailable"
    for kw in (dict(max_bytes=32), dict(max_work=100)):
        with pytest.raises(ValueError, match="budget"):
            verify_offset(t, files, kernels, **kw)
    t["offset"]["minus"]["offset"] = .25
    with pytest.raises(ValueError, match="minus.offset"):
        verify_offset(t, files, kernels)
    t["offset"]["minus"]["offset"] = -.25
    files["used_n"][0, 1, 0, 0] = 1.e-15
    with pytest.raises(ValueError, match="non-diagonal"):
        verify_offset(t, files, kernels)
    t["model"]["covariance"] = "full"
    assert verify_offset(t, files, kernels)["status"] == "unavailable"


def test_peak_locations_before_cancellation(tmp_path):
    t, _ = _point(tmp_path, 1)
    x = np.zeros((23, 2))
    x[2] = [8., -9.]
    x[11, 0], x[22, 1] = -3., 1.
    r = _regions(t, np.arange(23), x)
    assert r["L1"] == 21. and r["sum"] == -3.
    assert r["negative_peak"]["value"] == -9. and r["positive_peak"]["value"] == 8.
    assert r["half_L1"]["first"] == r["half_L1"]["last"] == 3
    assert [(row["peak"]["e"], row["peak"]["k"]) for row in r["windows"]] == [(3, 2), (12, 1), (23, 2)]
    assert _regions(t, np.arange(23), x*0)["windows"] == []
    tiny = np.zeros_like(x)
    tiny[-1, 0] = np.finfo(float).smallest_subnormal
    assert _regions(t, np.arange(23), tiny)["half_L1"]["first"] == 23
