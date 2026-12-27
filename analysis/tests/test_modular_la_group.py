"""Перечисление одиночных событий LA на малой БДД с двумя кольцами."""
from itertools import combinations, product
import json
import math

import numpy as np
import pytest

from qcl_negf_results.modular_kernels import _groups, _thermal
from qcl_negf_results.modular_la_group import verify_la_group
from test_modular_kernels import _raw
from test_modular_offgrid import _point


def _term(root, name, group, shifts, em, ab, c):
    directory = root/name/"kernels"
    directory.mkdir(parents=True, exist_ok=True)
    record = _raw(directory/"acoustic_covariance.bin", c)
    return dict(group=group, shifts=shifts, emission=em, absorption=ab, covariance=record)


def _explicit(t, row, c, l, p):
    """Каждый переход уменьшает число в источнике и увеличивает в приёмнике."""
    a = t["axes"]
    s = t["request"]["offgrid"]
    scale = a["spin"]*a["current_scale"]*a["step"]/(2*math.pi)
    en = (np.array(a["en"])-.5*t["voltage"])*a["energy_scale_eV"]
    wk = a["wk"]
    gain = np.zeros((a["ne"], 2))
    loss = np.zeros_like(gain)
    flow, heat = np.zeros((s, s)), np.zeros((s, s))
    rates = dict.fromkeys(("elastic", "absorption", "emission", "absorption_power", "emission_power"), 0.)
    observed, weight = set(), 0.
    for r, m in enumerate(row["shifts"]):
        for i, j in product(range(2), repeat=2):
            # Порядок (0,0),(0,1),(1,1) при двух кольцах или один столбец.
            b = c[:, 0, r, i+j if c.shape[3] == 3 else 0]
            weight += wk[i]*wk[j]*float(b.sum())
            for e in range(a["ne"]-m):
                low, high = (e, i), (e+m, j)
                jumps = [(low, high, 1., "elastic")] if m == 0 else [
                    (low, high, row["absorption"][r], "absorption"),
                    (high, low, row["emission"][r], "emission")]
                for source, target, amplitude, kind in jumps:
                    u, v = source[0], target[0]
                    rate = sum(b[z]*l[z, z, *source].real*p[z, z, *target].real for z in range(len(b)))
                    value = float(scale*wk[i]*wk[j]*amplitude*rate)
                    gain[target] += value
                    loss[source] += value
                    rates[kind] += value
                    if m:
                        rates[kind+"_power"] += value*float(abs(en[v]-en[u]))
                        if value:
                            observed.add((e, m))
                    if u % s != v % s:
                        flow[u % s, v % s] += value
                        heat[u % s, v % s] += value*(en[v]-en[u])
    diff = gain-loss
    power = en[:, None]*diff
    incoming, outgoing = flow.sum(0), flow.sum(1)
    net, activity = incoming-outgoing, incoming+outgoing
    trace = np.array([diff[i::s].sum() for i in range(s)])
    direct = dict(gain=float(gain.sum()), loss=float(loss.sum()), collision=float(diff.sum()),
                  power=float(power.sum()), power_L1=float(abs(power).sum()), collision_L1=float(abs(diff).sum()))
    total = rates["elastic"]+rates["absorption"]+rates["emission"]
    rates.update(power=rates["absorption_power"]-rates["emission_power"],
                 gain_error=direct["gain"]-total, loss_error=direct["loss"]-total)
    rates["power_error"] = direct["power"]-rates["power"]
    old = dict(direct, pairs=rates.copy())
    rates["pair_power"] = rates.pop("power")
    err = float(abs(net-trace).max())
    limit = max(64*math.ulp(1.)*max(direct["gain"], direct["loss"]), err, abs(direct["collision"]),
                abs(rates["gain_error"]), abs(rates["loss_error"]), abs(sum(net.tolist())))

    def ratio(n, active):
        return dict(relative=float(n/active) if active > limit else 0.,
                    resolved=bool(active > limit), sign_resolved=bool(abs(n) > limit))

    cuts = []
    for i, j in combinations(range(s), 2):
        u, v = float(flow[i, j]), float(flow[j, i])
        cuts.append(dict(a=i+1, b=j+1, a_to_b=u, b_to_a=v, net_to_a=v-u,
                         activity=u+v, power=float(heat[i, j]+heat[j, i]), **ratio(v-u, u+v)))
    masks = [ratio(x, y) for x, y in zip(net, activity, strict=True)]
    groups = 1 if 1 in row["shifts"] else s
    result = dict(groups=groups, energy_groups=groups, shifts=row["shifts"], active_shifts=row["shifts"],
                  covariance_weight=weight, thermal_error=0., observed_edges=len(observed), incoming=incoming.tolist(),
                  outgoing=outgoing.tolist(), net=net.tolist(), activity=activity.tolist(), trace=trace.tolist(),
                  trace_error=err, sum_error=0., cuts=cuts, cross_power=float(heat.sum()), threshold=limit,
                  **{k: [r[k] for r in masks] for k in masks[0]}, **direct, **rates)
    return result, old


def _fixture(root, s=3, shift=1, model="M5", pulse=None, opened=False):
    t, _, _, _ = _point(s=s, shift=shift, model=model)
    a, passport = t["axes"], t["passport"]
    a.update(spin=2., current_scale=1.e4, energy_scale_eV=.2)
    passport["acoustic"].update(kT=a["kT"], step=.25, cutoff=.4, vertex="cell")
    labels = list(range(1, s+1))
    graph = dict(shifts=[0, s, 2*s], active=[True]*3, labels=labels, groups=s, offsets=[s, 2*s],
                 n=a["ne"], period=s, stride=s*shift)
    t.update(groups=graph, mode_endian="little", diagnostic_only=True)
    nf = math.ceil(.4/a["step"])
    units = dict(energy="эВ", flux="А/см²", power="Вт/см²", net="приток − отток",
                 net_to_a="b_to_a − a_to_b", positive_power="нагрев электронов")
    result = dict(model=model, factor=s, groups=s, labels=labels, period=s, shift=t["shift"], step=a["step"],
                  energy_scale_eV=.2, parent_step=.25, cutoff_eV=.08, units=units)
    z, e, k = np.indices((3, a["ne"], 2))
    unit = np.eye(3, dtype=complex)[:, :, None, None]
    l = unit*(.31+.075*z+.03*(e % s)+.025*k)[None]
    p = unit*(.91-.012*z+.015*e+.027*k)[None]
    if pulse is not None:
        e, sign, amplitude = pulse
        l.fill(0.)
        p.fill(0.)
        x, y = (l, p) if sign > 0 else (p, l)
        x[0, 0, e, 1] = amplitude
        y[0, 0, e+1, 0] = 1.
    source = {key: dict(element="ComplexF64", shape=list(l.shape)) for key in ("L", "P")}
    terms, witness = {}, {}
    meta = dict(schema="m27/la-group/v1", process="completed", physical_validation="pending", source=source,
                diagnostic_plan=dict(coarse_shifts=2, fine_shifts=nf), plan=t, kernel_witness=witness,
                result=result, terms=terms)
    fine = .0005*(1+np.arange(9*(nf+1))).reshape(3, 1, nf+1, 3)
    fine[:, :, 0, 1] = 0.
    if opened:
        fine[:, :, :s, 1] = 0.
    coarse = np.zeros((3, 1, 3, 3))
    for m in range(3):
        for r in range(nf+1):
            coarse[:, :, m] += max(0., 1-abs(s*m-r)/s)*fine[:, :, r]
    wk = np.array(a["wk"])/sum(a["wk"])
    weights = np.array([wk[0]**2, 2*wk[0]*wk[1], wk[1]**2])
    grouped = {key: (x @ weights)[..., None] for key, x in (("original", coarse), ("fine", fine))}
    for key, x in (("original", coarse), ("fine", fine)):
        rows = []
        for m in range(x.shape[2]):
            zeros = [2] if not x[:, 0, m, 1].any() else []
            rows.append(dict(native_shift=m, shift=m*(s if key == "original" else 1), kinematic=zeros,
                             other_zeros=[], opened_ids=zeros, opened_count=len(zeros)))
        result[key+"_support"] = dict(rows=rows)
    controls = dict(**grouped, original_rings=coarse, fine_rings=fine,
                    elastic=grouped["fine"].sum(axis=2, keepdims=True))
    for name, c in controls.items():
        shifts = [m*(s if name.startswith("original") else 1) for m in range(c.shape[2])]
        em = [.5 if m == 0 else -.5*m*a["step"]/a["kT"]/math.expm1(-m*a["step"]/a["kT"]) for m in shifts]
        ab = [y*math.exp(-m*a["step"]/a["kT"]) for m, y in zip(shifts, em, strict=True)]
        group = [1, 2] if name.endswith("_rings") else [1, 1]
        row = terms[name] = _term(root, name, group, shifts, em, ab, c)
        result[name], old = _explicit(t, row, c, l, p)
        if name == "original":
            meta["old"] = old
            witness["acoustic"] = _term(root, "measured", group, shifts, em, ab, c)
    for name in set(t["channels"])-{"acoustic"}:
        group, pairs = _groups(t["model"], name, 2)
        shifts, em, ab = _thermal(t, name)
        c = np.ones((3, 1, len(shifts), pairs))
        record = _raw(root/"measured"/"kernels"/(name+"_covariance.bin"), c)
        witness[name] = dict(group=group, shifts=shifts, emission=em, absorption=ab, covariance=record)
    return meta, l, p


@pytest.mark.parametrize("s,shift,model", [(3, 1, "M5"), (3, -1, "M8"), (5, 1, "M8")])
def test_directed_events_and_physical_graph(tmp_path, s, shift, model):
    meta, l, p = _fixture(tmp_path, s, shift, model)
    l.flags.writeable = p.flags.writeable = False
    out = verify_la_group(tmp_path, meta, l, p)
    assert json.loads(json.dumps(out, allow_nan=False)) == out
    assert out["status"] == "checked" and not out["coverage_verified"]
    assert out["measured_kernels"] == (2 if model == "M5" else 5)
    assert out["groups"] == s and out["labels"] == list(range(1, s+1))
    assert max(x["relative"] for x in out["hat_projection"].values()) < 2.e-15
    assert max(out["max_error"].values()) < 1.e-10
    for name, row in out["controls"].items():
        assert row["power"] == pytest.approx(row["pair_power"], abs=1.e-12)
        assert row["trace"] == pytest.approx(row["net"], abs=1.e-12)
        if name.startswith("fine"):
            assert row["groups"] == row["energy_groups"] == 1
            assert max(abs(x) for x in row["net"]) > 1.e-6
            assert all(row["sign_resolved"])
        else:
            assert row["groups"] == row["energy_groups"] == s
            assert row["net"] == row["activity"] == [0.]*s
            assert row["cross_power"] == 0.
    assert out["controls"]["elastic"]["pair_power"] == 0.


@pytest.mark.parametrize("e,sign", [(0, 1), (0, -1), (2, 1), (2, -1)])
def test_one_electron_distinguishes_heat_from_direction(tmp_path, e, sign):
    meta, l, p = _fixture(tmp_path, pulse=(e, sign, 1.))
    out = verify_la_group(tmp_path, meta, l, p)
    for name in ("fine", "fine_rings"):
        row = out["controls"][name]
        cut, = (item for item in row["cuts"] if item["resolved"])
        assert row["observed_edges"] == 1
        assert cut["power"] == pytest.approx(row["pair_power"])
        assert row["power"]*sign > 0.
        assert cut["net_to_a"]*sign*(1 if e == 2 else -1) > 0.
        assert abs(cut["net_to_a"]) == cut["activity"]
        assert cut["a_to_b"] == 0. or cut["b_to_a"] == 0.


def test_empty_kinetic_line_does_not_remove_graph_edges(tmp_path):
    meta, l, p = _fixture(tmp_path, pulse=(0, 1, 0.))
    out = verify_la_group(tmp_path, meta, l, p)
    assert out["controls"]["fine"]["groups"] == 1
    for row in out["controls"].values():
        assert row["observed_edges"] == 0 and not any(row["sign_resolved"])
        assert row["power"] == row["threshold"] == 0.
        assert all(not cut["resolved"] and cut["relative"] == 0. for cut in row["cuts"])


@pytest.mark.parametrize("name", ["measured", "original", "original_rings", "fine", "fine_rings", "elastic"])
def test_sha256_of_every_operator(tmp_path, name):
    meta, l, p = _fixture(tmp_path)
    path = tmp_path/name/"kernels"/("LO_covariance.bin" if name == "measured" else "acoustic_covariance.bin")
    data = bytearray(path.read_bytes())
    data[0] ^= 1
    path.write_bytes(data)
    with pytest.raises(ValueError, match="SHA-256"):
        verify_la_group(tmp_path, meta, l, p)


@pytest.mark.parametrize("name", ["original_rings", "fine", "fine_rings", "elastic"])
def test_resealed_wrong_weights(tmp_path, name):
    meta, l, p = _fixture(tmp_path)
    row = meta["terms"][name]
    path = tmp_path/name/"kernels"/"acoustic_covariance.bin"
    values = np.fromfile(path, dtype="<f8").reshape(row["covariance"]["shape"], order="F")
    values[0, 0, 0, 0] *= 2.
    row["covariance"] = _raw(path, values)
    with pytest.raises(ValueError, match="ring average|elastic sum"):
        verify_la_group(tmp_path, meta, l, p)


@pytest.mark.parametrize("damage", ["thermal", "phase", "graph", "labels", "units", "parent",
                                    "mask", "source", "offgrid", "negative", "imag", "shape"])
def test_invalid_source_or_grid(tmp_path, damage):
    meta, l, p = _fixture(tmp_path)
    if damage == "thermal":
        meta["terms"]["fine"]["emission"][1] *= .99
    elif damage == "phase":
        meta["terms"]["original_rings"]["shifts"][1] += 1
    elif damage == "graph":
        meta["plan"]["groups"]["active"][1] = False
    elif damage == "labels":
        meta["result"]["labels"] = [1, 3, 2]
    elif damage == "units":
        meta["result"]["units"]["net"] = "отток − приток"
    elif damage == "parent":
        meta["old"]["pairs"]["absorption"] += .001
    elif damage == "mask":
        meta["result"]["fine_support"]["rows"][0]["kinematic"] = []
    elif damage == "source":
        p[:, :, :3, 1] = p[:, :, 2::-1, 1].copy()
    elif damage == "offgrid":
        meta["result"]["parent_step"] *= .5
    elif damage == "negative":
        l[0, 0, 0, 0] = -.01
    elif damage == "imag":
        p[1, 1, 0, 0] += 1.e-40j
    else:
        p = p[:, :, :-1]
    with pytest.raises(ValueError):
        verify_la_group(tmp_path, meta, l, p)


@pytest.mark.parametrize("name", ["original", "original_rings", "fine", "fine_rings", "elastic"])
@pytest.mark.parametrize("damage", ["traffic", "heat", "rate", "flag", "edges", "threshold"])
def test_forged_report(tmp_path, name, damage):
    meta, l, p = _fixture(tmp_path)
    row = meta["result"][name]
    if damage == "traffic":
        # Приток и отток изменены одинаково при прежнем знаковом потоке.
        row["cuts"][0]["a_to_b"] += .001
        row["cuts"][0]["b_to_a"] += .001
    elif damage == "heat":
        row["cross_power"] += .001
    elif damage == "rate":
        row["absorption_power"] += .001
        row["emission_power"] += .001
    elif damage == "flag":
        row["resolved"][0] = not row["resolved"][0]
    elif damage == "edges":
        row["observed_edges"] += 1
    else:
        row["threshold"] += 1.e-12
    with pytest.raises(ValueError, match="LA group"):
        verify_la_group(tmp_path, meta, l, p)


def test_resolved_sign_even_below_absolute_current_tolerance(tmp_path):
    meta, l, p = _fixture(tmp_path, pulse=(0, 1, 1.e-10))
    cut = meta["result"]["fine"]["cuts"][0]
    assert cut["sign_resolved"] and 0. < abs(cut["net_to_a"]) < 1.e-7
    cut["net_to_a"] *= -1.
    with pytest.raises(ValueError, match="sign"):
        verify_la_group(tmp_path, meta, l, p)


@pytest.mark.parametrize("sign", [1, -1])
def test_only_newly_opened_pair_can_scatter(tmp_path, sign):
    meta, l, p = _fixture(tmp_path, opened=True, pulse=(2, sign, 1.))
    out = verify_la_group(tmp_path, meta, l, p)["controls"]
    row = out["fine"]
    assert out["fine_rings"]["observed_edges"] == 0
    assert row["observed_edges"] == 1 and row["opened"]["power"]*sign > 0.
    assert row["opened"]["net"] == row["net"]
    assert row["opened"]["cross_power"] == row["cross_power"]
    assert row["retained"]["activity"] == [0.]*3
    assert row["retained"]["power"] == 0.


def test_separated_traffic_totals_include_elastic_pairs(tmp_path):
    meta, l, p = _fixture(tmp_path, opened=True)
    controls = verify_la_group(tmp_path, meta, l, p)["controls"]
    for name in ("fine", "original"):
        row = controls[name]
        assert row["opened"]["elastic"] > 0. and row["retained"]["elastic"] > 0.
        for key in ("net", "incoming", "outgoing", "activity", "absorption", "emission", "elastic",
                    "power", "cross_power", "absorption_power", "emission_power"):
            total = np.asarray(row["opened"][key])+row["retained"][key]
            np.testing.assert_allclose(total, row[key], rtol=2.e-14, atol=1.e-14)
        for cut, a, b in zip(row["cuts"], row["opened"]["cuts"], row["retained"]["cuts"], strict=True):
            for key in ("net_to_a", "a_to_b", "b_to_a", "power"):
                assert cut[key] == pytest.approx(a[key]+b[key], abs=1.e-14)


def test_complex_hermitian_occupation(tmp_path):
    meta, l, p = _fixture(tmp_path)
    l[1, 0] = .02j
    l[0, 1] = -.02j
    verify_la_group(tmp_path, meta, l, p)
    l[1, 0, 3, 0] = .03j
    with pytest.raises(ValueError, match="Hermitian"):
        verify_la_group(tmp_path, meta, l, p)
