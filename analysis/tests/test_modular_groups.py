"""Контроль графа и потоков явным перечислением переходов между двумя кольцами."""
import json
import math
from itertools import product

import numpy as np
import pytest
from test_modular import _publish, _read
from test_modular_kernels import _sample

from qcl_negf_results.modular import _arrays, verify_modular
from qcl_negf_results.modular_groups import _support, verify_groups
from qcl_negf_results.modular_kernels import Kernel, read_kernels


def _example(*, m=2, stride=0, split=False):
    # Мера dE*spin/(2π)=1, два кольца с различными весами. Для всех
    # проверяемых комбинаций полей группы известны по чётности либо по E.
    ne, nk, wk = 5, 2, [1., 2.]
    name = "LO" if m else "acoustic"
    period = m or abs(stride) or ne
    labels = [i % period for i in range(ne)]
    axes = dict(nz=1, nk=nk, ne=ne, step=math.pi, wk=wk, en=[(i-2)*math.pi for i in range(ne)],
                spin=2., current_scale=1., target_dimless=2., energy_scale_eV=2/math.pi, kT=math.pi/math.log(2))
    t = dict(shift=stride, voltage=stride*math.pi, axes=axes, kernel_witness={name: {}})
    em, ab = (1., .25) if m else (.5, .5)
    c = np.array([[1., 0. if split else 2.], [0. if split else 2., 4.]])
    kernel = Kernel([1, 2], [m], [em], [ab], c[np.triu_indices(2)].reshape(1, 1, 1, 3), None)
    l = 1.+np.arange(ne*nk).reshape(ne, nk)
    p = 12.-l
    n, holes = np.zeros_like(l), np.zeros_like(p)
    left = 2*l+1
    right = p+np.arange(ne)[:, None]
    flows = dict(elastic=np.zeros(period), absorption=np.zeros(period), emission=np.zeros(period))
    event = np.zeros(ne)
    for i, j, e in product(range(nk), range(nk), range(ne-m)):
        lower, upper = (e, i), (e+m, j)
        pairs = [(lower, upper, 1., "elastic")] if not m else [
            (lower, upper, ab, "absorption"), (upper, lower, em, "emission")]
        for src, dst, factor, key in pairs:
            rate = c[i, j]*factor*l[src]*p[dst]*wk[i]*wk[j]
            flows[key][labels[e]] += rate
            n[dst] += wk[src[1]]*c[i, j]*factor*l[src]
            holes[src] += wk[dst[1]]*c[i, j]*factor*p[dst]
            event[src[0]] -= rate
            event[dst[0]] += rate
    files = {key: value[None, None].astype(complex) for key, value in dict(
        L=l, P=p, used_n=l, used_p=0*p, fresh_n=n, fresh_p=holes).items()}
    files["face_current"] = np.stack([left, right])
    energy = 2*np.arange(ne)-4
    charge, u, f = l*wk/2, l*p*wk, (n*p-holes*l)*wk

    def balances(separate):
        names = ("sizes", "charge", "charge_energy_eV", "collision_used", "collision_fresh", "used", "fresh",
                 "field", "continuity_L1", "seam_L1")
        bins = {key: [0]*(period*nk if separate else period) for key in names}
        for e, b in enumerate(labels):
            for rings in ([[0], [1]] if separate else [[0, 1]]):
                group = b*nk+rings[0] if separate else b
                q, source, trial = (sum(x[e, k] for k in rings) for x in (charge, u, f))
                lo, hi = (sum(wk[k]*x[e, k] for k in rings) for x in (left, right))
                j = e+stride
                seam = abs(hi-sum(wk[k]*left[j, k] for k in rings)) if j in range(ne) else abs(hi)
                if e-stride not in range(ne):
                    seam += abs(lo)
                values = (1, q, energy[e]*q, source, trial, (energy[e]-stride)*source, (energy[e]-stride)*trial,
                          2*stride*lo, abs(hi-lo-source), seam)
                for key, value in zip(names, values, strict=True):
                    bins[key][group] += value
        return bins

    bins = balances(False)
    moments = {key: sum(bins[key]) for key in ("collision_used", "collision_fresh", "used", "fresh",
                                               "field", "continuity_L1", "seam_L1")}
    t["metrics"] = dict(moments, I=charge.sum(), field_plus_used=moments["field"]+moments["used"],
                        field_plus_fresh=moments["field"]+moments["fresh"])
    rates = {key: float(sum(x)) for key, x in flows.items()}
    gain = sum(rates.values())
    t["channels"] = {name: dict(gain=gain, loss=gain, collision=0., power=moments["fresh"])}
    channel = dict(flows, collision=[0.]*period, power=[sum(event[b::period]*(energy[b::period]-stride))
                                                      for b in range(period)],
                   errors=dict(collision=0., power=0., gain=0., loss=0.))
    weight = float(np.array(wk)@c@wk)
    transfer = dict(channel=name, shift=m, within_window=True, active=True, mutual=True,
                    ring_pairs=2 if split else 4, covariance_weight=weight,
                    absorption_weight=weight*ab if m else 0., emission_weight=weight*em if m else 0.,
                    thermal_error=0., edges=ne-m if m else 0, observed_edges=ne-m if m else 0,
                    **rates, net_L1=abs(event[:2]).sum()+abs(event[-1]) if m else 0., power=moments["fresh"])
    rings = dict(groups=period, split=split, labels=[])
    if split:
        rings.update(groups=period*nk, labels=[b*nk+k+1 for b in labels for k in range(nk)], **balances(True))
    difference = dict(energy_index=1, group=1, value=0., L1=0.)
    errors = dict.fromkeys(t["metrics"], 0.)
    errors.update(pair_collision=0., pair_power=0., used_rows=difference.copy(), fresh_rows=difference.copy(),
                  pair_rows=difference.copy())
    t["groups"] = dict(n=ne, stride=stride, shifts=[m], active=[True], offsets=[period] if period < ne else [],
                       period=period, labels=list(range(1, period+1)), groups=period, gcd_offset=m or abs(stride),
                       planned_groups=period, plan_matches=True, rings=rings, **bins, transfers=[transfer],
                       channels={name: channel}, exchange=flows["absorption"]+flows["emission"], errors=errors)
    return t, files, {name: kernel}


@pytest.mark.parametrize("m,stride,split", [(0, 0, False), (0, -2, False), (0, 0, True), (2, 0, False),
                                            (2, 2, False), (2, -2, True), (2, 0, True)])
def test_charge_and_transitions(m, stride, split):
    t, files, kernels = _example(m=m, stride=stride, split=split)
    report = verify_groups(t, files, kernels)
    json.dumps(report, allow_nan=False)
    assert report["status"] == "checked" and not report["convergence_assessed"]
    assert not report["diagnostic_failures"] and report["charge"] == t["metrics"]["I"]
    assert report["groups"] == (m or abs(stride) or 5) and report["split"] is split
    assert report["ring_groups"] == report["groups"]*(2 if split else 1)
    assert report["extrema"]["charge"]["value"] == max(t["groups"]["charge"])
    assert report["pair_rows"]["L1"] == 0.
    if not m:
        assert report["exchange"] == report["edges"] == report["observed_edges"] == 0
        assert report["minimum_transfer"] is None and report["weak_exchange"]["exchange"] == 0.
    else:
        assert report["exchange"] == sum(t["groups"]["exchange"]) > 0.
        assert report["minimum_transfer"]["shift"] == 2 and report["edges"] == report["observed_edges"] == 3


@pytest.mark.parametrize("model,amplitude", [("E0", False), ("M3", False), ("M9", True), ("M10", False)])
def test_legacy_plan_and_kernels(tmp_path, model, amplitude):
    _, root = _sample(tmp_path, model, -1, amplitude=amplitude)
    t = _read(root)
    files = _arrays(root, t)
    kernels = read_kernels(root, t)
    assert verify_groups(t, files, kernels)["status"] == "unavailable"
    shifts = [0] if model == "E0" else [0, 1]
    t["groups"] = dict(n=5, stride=-1, shifts=shifts, active=[True]*len(shifts), offsets=[1],
                       period=1, groups=1, labels=[1])
    assert verify_groups(t, files, None)["status"] == "unavailable"
    r = verify_groups(t, files, kernels)
    assert r["status"] == "plan_only" and r["groups"] == 1 and not r["convergence_assessed"]
    assert not r["diagnostic_failures"]
    reference = sum(c["pairs"]["absorption"]+c["pairs"]["emission"] for c in t["channels"].values())
    assert r["exchange"] == pytest.approx(reference, rel=1e-12)
    t["groups"]["labels"] = [True]
    with pytest.raises(ValueError, match="groups plan"):
        verify_groups(t, files, kernels)


def test_full_point_and_compact_report(tmp_path):
    card, root = _sample(tmp_path, "M3", -1)
    t = _read(root)
    a, metrics = t["axes"], t["metrics"]
    # На каждом кольце диагональ L линейна по E. Все сдвинутые
    # соседние пары дают один знак, а поле связывает всё окно.
    w = 3*a["spin"]*a["step"]/(2*math.pi*a["target_dimless"])
    charge = np.array([w*sum(a["wk"][k]*(.25+k/8+e/16) for k in range(2)) for e in range(5)])
    keys = ("collision_used", "collision_fresh", "used", "fresh", "field", "continuity_L1", "seam_L1")
    bins = {key: [metrics[key]] for key in keys}
    bins.update(sizes=[5], charge=[charge.sum()], charge_energy_eV=[(charge@a["en"])*a["energy_scale_eV"]])
    channels, transfers, exchange = {}, [], 0.
    for name in ("LO", "acoustic"):
        row, c = t["kernel_witness"][name], t["channels"][name]
        m = int(name == "LO")
        rates = {k: c["pairs"][k] for k in ("elastic", "absorption", "emission")}
        channels[name] = dict({k: [v] for k, v in rates.items()}, collision=[0.], power=[c["power"]],
                              errors=dict(gain=0., loss=0., collision=0., power=0.))
        weight = (.7+.9+1.1)*sum(a["wk"])**2
        transfers.append(dict(channel=name, shift=m, within_window=True, active=True, mutual=True, ring_pairs=4,
                              covariance_weight=weight, absorption_weight=m*weight*row["absorption"][0],
                              emission_weight=m*weight*row["emission"][0], thermal_error=0., edges=4*m,
                              observed_edges=4*m, net_L1=abs(rates["absorption"]-rates["emission"]),
                              power=c["power"], **rates))
        exchange += rates["absorption"]+rates["emission"]
    errors = dict.fromkeys((*keys, "I", "field_plus_used", "field_plus_fresh", "pair_collision", "pair_power"), 0.)
    for key in ("used_rows", "fresh_rows", "pair_rows"):
        errors[key] = dict(energy_index=1, group=1, L1=0., value=0.)
    t["groups"] = dict(n=5, stride=-1, shifts=[0, 1], active=[True, True], offsets=[1], labels=[1], groups=1,
                       gcd_offset=1, period=1, plan_matches=True, planned_groups=1,
                       rings=dict(groups=1, split=False, labels=[]), channels=channels, exchange=[exchange],
                       transfers=transfers, errors=errors, **bins)
    _publish(root, t)
    report = verify_modular(card, root)["group_replay"]
    assert report["status"] == "checked" and not report["diagnostic_failures"]
    assert report["groups"] == 1 and not report["convergence_assessed"]
    assert "labels" not in report and "transfers" not in report and report["exchange"] == pytest.approx(exchange)
    t["groups"]["transfers"].reverse()
    _publish(root, t)
    with pytest.raises(ValueError, match="groups transfer channel"):
        verify_modular(card, root)


def test_finite_window_and_tiny_active_edges():
    t, _, _ = _example()
    t["axes"]["ne"] = 6
    t["shift"] = 4
    kernel = Kernel([1, 1], [5, 6, 1], [1., 1., 1.], [0., .5, .5], np.array([1.e-100, 1., 0.]).reshape(1, 1, 3, 1),
                    None)
    graph, _, labels, _, support = _support(t, {"LO": kernel})
    assert graph["gcd_offset"] == 1 and graph["groups"] == 3 and not graph["plan_matches"]
    assert labels.tolist() == [0, 0, 1, 2, 0, 0]
    assert graph["active"] == [False, True, False]
    assert support[0][0]["active"] and not support[0][0]["mutual"]
    assert not support[1][0]["within_window"]


@pytest.mark.parametrize("key", ["charge", "charge_energy_eV", "collision_used", "collision_fresh", "used", "fresh",
                                 "field", "continuity_L1", "seam_L1", "sizes", "exchange", "labels", "active"])
def test_bad_bins(key):
    t, files, kernels = _example(stride=-2)
    t["groups"][key][0] += 1
    with pytest.raises(ValueError, match="groups"):
        verify_groups(t, files, kernels)


@pytest.mark.parametrize("key", ["ring_pairs", "covariance_weight", "emission_weight", "absorption_weight", "edges",
                                 "observed_edges", "net_L1", "power", "absorption", "emission", "thermal_error"])
def test_wrong_transfer(key):
    t, files, kernels = _example()
    t["groups"]["transfers"][0][key] += 1
    with pytest.raises(ValueError, match="groups"):
        verify_groups(t, files, kernels)


@pytest.mark.parametrize("fault", ["ring_axis", "energy_axis", "ring_charge", "seal", "measure", "weight", "row"])
def test_axes_and_direction(fault):
    t, files, kernels = _example(split=True)
    rings = t["groups"]["rings"]
    if fault == "ring_axis":
        rings["labels"] = np.reshape(rings["labels"], (5, 2)).T.ravel().tolist()
    elif fault == "energy_axis":
        files["L"] = files["L"].swapaxes(2, 3)
    elif fault == "ring_charge":
        rings["charge"][0] += 1
    elif fault == "seal":
        t["groups"]["channels"]["LO"]["absorption"][0] += 1
    elif fault == "measure":
        t["axes"]["wk"].reverse()
    elif fault == "weight":
        kernels["LO"].absorption[0] = .125
    else:
        t["groups"]["errors"]["pair_rows"]["energy_index"] = 3
    with pytest.raises(ValueError, match="groups"):
        verify_groups(t, files, kernels)
