"""Контроль свёртки перечислением отдельных направленных переходов."""
from copy import deepcopy
from itertools import product
import math

import numpy as np
import pytest

from test_modular import _point, _publish, _read, _series, _sha, _toml

from qcl_negf_results.modular import verify_modular
from qcl_negf_results.modular_history import solver_failures
from qcl_negf_results.modular_kernels import Kernel, _groups
from qcl_negf_results.modular_scatter import _pairs, _transfer


def _raw(path, values):
    complex_ = np.iscomplexobj(values)
    raw = values.astype("<c16" if complex_ else "<f8").tobytes(order="F")
    path.write_bytes(raw)
    return dict(sha256=_sha(raw), shape=list(values.shape), element="ComplexF64" if complex_ else "Float64")


def _weights(name, t):
    p = t["passport"]
    if name == "LO":
        return [1], [1.+p["bose"]], [p["bose"]]
    if name == "acoustic" and t["model"]["la"] == "inelastic_paired":
        x = t["axes"]["step"]/t["axes"]["kT"]
        return [0, 1], [.5, x*(1+p["bose"])/2], [.5, x*p["bose"]/2]
    return [0], [.5], [.5]


def _kernel(root, t, name, amplitude):
    model, nz = t["model"], t["axes"]["nz"]
    multiple = name != "alloy" and (model["groups"] == "all_rings"
                                     or (name == "LO" and model["groups"] == "two_lo_one_elsewhere"))
    g = [1, 2] if multiple else [1, 1]
    shifts, em, ab = _weights(name, t)
    probes = np.arange(2*nz, dtype=float).reshape((2, nz))/nz if amplitude and name == "IFR" else None
    diag = model["covariance"] == "D" or name == "alloy"
    base = np.linspace(.7, 1.1, nz)
    block = base[:, None] if diag else np.diag(base)+.25
    if probes is not None:
        block = np.ones((1, 1))
    C = np.zeros((*block.shape, len(shifts), 3 if multiple else 1))
    for r, pair in product(range(len(shifts)), range(C.shape[-1])):
        C[:, :, r, pair] = block*(1.+pair+.1*r)
    meta = dict(group=g, shifts=shifts, emission=em, absorption=ab,
                covariance=_raw(root/"kernels"/(name+"_covariance.bin"), C))
    if probes is not None:
        meta["probes"] = _raw(root/"kernels"/(name+"_probes.bin"), probes)
    return meta, C, probes


def _explicit(t, L, P, meta, C, probes):
    # Перечисляем источник и назначение каждого перехода. Один переход меняет
    # n в точке назначения и p в исходной точке, с разными весами колец.
    a = t["axes"]
    ne, nk, wk = a["ne"], a["nk"], a["wk"]
    n, p = np.zeros_like(L), np.zeros_like(P)
    gain, loss = np.zeros((ne, nk)), np.zeros((ne, nk))
    scale = a["spin"]*a["step"]*a["current_scale"]/(2*math.pi)
    rates = dict(elastic=0., absorption=0., emission=0.)
    for r, m in enumerate(meta["shifts"]):
        # Энергия снаружи сохраняет один порядок сложения по входным
        # кольцам у всех выходных, не копируя между ними результат.
        for e, i, j in product(range(ne-m), range(nk), range(nk)):
            u, v = (e, i), (e+m, j)
            index = {(1, 1): 0, (1, 2): 1, (2, 1): 1, (2, 2): 2}[meta["group"][i], meta["group"][j]]
            block = C[:, :, r, index]

            def projected(x, block=block):
                if probes is not None:
                    return block.item()*sum(np.outer(q, q)*(q@x@q).real for q in probes)
                return (np.diag(block[:, 0]) if block.shape[1] == 1 else block)*x

            jumps = [(u, v, "elastic", 1.)] if not m else [
                (u, v, "absorption", meta["absorption"][r]), (v, u, "emission", meta["emission"][r])]
            for src, dst, kind, coefficient in jumps:
                X = projected(L[:, :, *src])
                Y = P[:, :, *dst]
                n[:, :, *dst] += wk[src[1]]*coefficient*X
                p[:, :, *src] += wk[dst[1]]*coefficient*projected(Y)
                value = scale*wk[src[1]]*wk[dst[1]]*coefficient*np.trace(X@Y).real
                gain[dst] += value
                loss[src] += value
                rates[kind] += value
    net = gain-loss
    energy = (np.array(a["en"])-.5*t["voltage"])*a["energy_scale_eV"]
    power = net*energy[:, None]
    quantum = a["step"]*a["energy_scale_eV"]
    pairs = dict(rates, absorption_power=rates["absorption"]*quantum, emission_power=rates["emission"]*quantum,
                 power=(rates["absorption"]-rates["emission"])*quantum, gain_error=0., loss_error=0., power_error=0.)
    metrics = dict(collision=net.sum(), power=power.sum(), gain=gain.sum(), loss=loss.sum(),
                   collision_L1=abs(net).sum(), power_L1=abs(power).sum(), pairs=pairs)
    return n, p, metrics


def _refresh(t, files):
    norms = {}
    wk = np.array(t["axes"]["wk"])
    for key in ("n", "p", "width"):
        def part(side, key=key):
            return (files[side+"_n"]+files[side+"_p"] if key == "width" else files[side+"_"+key])*np.sqrt(wk)
        used, fresh = part("used"), part("fresh")
        norms["width" if key == "width" else "w"+key] = np.linalg.norm(used-fresh)/max(
            np.linalg.norm(used), np.linalg.norm(fresh))
    values = np.stack([np.linalg.eigvalsh(files[name].transpose(2, 3, 0, 1))
                       for name in ("used_n", "used_p", "fresh_n", "fresh_p", "L", "P")])
    m = t["metrics"]
    power = sum(v["power"] for v in t["channels"].values())
    m.update(norms, fresh=power, field_plus_fresh=m["field"]+power,
             collision_fresh=sum(v["collision"] for v in t["channels"].values()),
             psd=values.min(), psd_relative=(values[..., 0]/abs(values).max(-1)).min())
    t["checks"][-1].update(metrics=m, failures=solver_failures(m, t["shift"]))


def _sample(tmp_path, model="M10", shift=1, *, amplitude=False, check=True, previous=None, nz=None, kernel=_kernel):
    if nz is None:
        nz = 5 if model == "E0" else 3
    card, root = _point(tmp_path, shift, previous, model=model, nz=nz)
    t = _series(card, root, "used" if previous else None)
    t["request"]["check_pairs"] = check
    card.write_bytes(_toml(t["request"]))
    t.update(input_sha256=_sha(card.read_bytes()), kernel_witness={}, channels={})
    (root/"kernels").mkdir()
    files = {key: np.fromfile(root/(key+".bin"), "<c16").reshape(record["shape"], order="F")
             for key, record in t["mode_files"].items() if record["element"] == "ComplexF64"}
    files["fresh_n"].fill(0.)
    files["fresh_p"].fill(0.)
    names = ["acoustic"] if t["model"]["lo"] == "off" else ["LO", "acoustic"]
    names += [k for k in ("impurity", "IFR", "alloy") if t["model"][k.lower()]]
    for name in names:
        meta, C, probes = kernel(root, t, name, amplitude)
        n, p, direct = _explicit(t, files["L"], files["P"], meta, C, probes)
        files["fresh_n"] += n
        files["fresh_p"] += p
        t["kernel_witness"][name] = meta
        if not check:
            del direct["pairs"]
        t["channels"][name] = direct
    for key in ("fresh_n", "fresh_p"):
        t["mode_files"][key] = _raw(root/(key+".bin"), files[key])
    _refresh(t, files)
    _publish(root, t)
    return card, root


@pytest.mark.parametrize("model, shift, amplitude, check", [("E0", 1, False, True), ("M3", -1, False, True),
                                                           ("M4", 1, False, False), ("M5", 0, False, True),
                                                           ("M8", 1, False, True), ("M9", -1, True, True),
                                                           ("M10", 1, False, True)])
def test_source_and_pair_replay(tmp_path, model, shift, amplitude, check):
    card, root = _sample(tmp_path, model, shift, amplitude=amplitude, check=check)
    report = verify_modular(card, root)
    assert "fresh_injections" not in report["unverified"] and "kernel_construction" in report["unverified"]
    replay = report["kernel_replay"]
    assert replay["status"] == "checked" and replay["saved_pairs_checked"] == check
    assert not replay["pair_failures"] and max(replay["fresh_relative"].values()) < 2e-14
    for name, row in replay["channels"].items():
        assert row["power"] == pytest.approx(row["pairs"]["power"], abs=1e-10)
        if name == "LO" and shift:
            assert row["power"] < 0 and row["pairs"]["emission"] > row["pairs"]["absorption"] > 0
        if name in ("impurity", "IFR", "alloy") or model == "E0":
            assert row["pairs"]["elastic"] > 0 and abs(row["power"]) < 1e-10
    assert _groups(dict(groups="two_lo_one_elsewhere"), "LO", 5) == ([1, 1, 2, 2, 2], 3)


@pytest.mark.parametrize("down", [False, True])
def test_one_transition_crosses_chunk_boundaries_in_both_directions(down):
    C = np.array([.5, 3., 1.]).reshape(1, 1, 1, 3)
    kernel = Kernel([1, 2], [2], [2.5], [1.5], C, None)
    L = np.zeros((1, 1, 5, 2), complex)
    P = np.zeros_like(L)
    high, low = (2, 0), (0, 1)
    src, dst = (high, low) if down else (low, high)
    L[0, 0, *src], P[0, 0, *dst] = .7, .3
    wk, scale = [.01, .04], 3.
    events, n, p = np.zeros((1, 3)), np.zeros_like(L), np.zeros_like(P)
    for k in range(2):
        for start, stop in ((0, 1), (1, 3), (3, 5)):
            n[:, :, start:stop, k], p[:, :, start:stop, k] = _transfer(
                dict(L=L, P=P), kernel, wk, k, start, stop, scale, events)
    factor = 3.*(2.5 if down else 1.5)
    assert n[0, 0, *dst] == pytest.approx(.7*wk[src[1]]*factor)
    assert p[0, 0, *src] == pytest.approx(.3*wk[dst[1]]*factor)
    rate = .7*.3*wk[0]*wk[1]*scale*factor
    power = .20*rate*(-1 if down else 1)
    pair = _pairs(events, np.array([.20]), dict(gain=rate, loss=rate, power=power))
    assert pair["power"] == pytest.approx(power)
    assert pair["absorption" if down else "emission"] == 0.
    assert pair["emission" if down else "absorption"] == pytest.approx(rate)


def test_witness_indices_and_factors_even_after_resealing(tmp_path):
    card, root = _sample(tmp_path)
    original = _read(root)
    for channel, field, wrong, label in (("LO", "group", [1, 1], "indices"),
                                         ("acoustic", "shifts", [1, 0], "indices"),
                                         ("LO", "absorption", [0.], "absorption"),
                                         ("acoustic", "emission", [.4, .9], "emission"),
                                         ("alloy", "group", [1, 2], "indices"),
                                         ("IFR", "probes", dict(shape=[0, 3]), "probes")):
        t = deepcopy(original)
        t["kernel_witness"][channel][field] = wrong
        _publish(root, t)
        with pytest.raises(ValueError, match=label):
            verify_modular(card, root)
    for field, value in (("shape", [3, 3, 3, 1]), ("element", "ComplexF64")):
        t = deepcopy(original)
        t["kernel_witness"]["LO"]["covariance"][field] = value
        _publish(root, t)
        with pytest.raises(ValueError, match="kernel shape or type"):
            verify_modular(card, root)
    del original["kernel_witness"]["LO"]
    _publish(root, original)
    with pytest.raises(ValueError, match="kernel channels"):
        verify_modular(card, root)


def test_changed_channel_moments_and_untrusted_binary_kernel(tmp_path):
    card, root = _sample(tmp_path)
    original = _read(root)
    for key in ("collision_L1", "power", "gain", "power_error", "emission", "absorption_power"):
        t = deepcopy(original)
        channel = t["channels"]["LO"]
        row = channel if key in channel else channel["pairs"]
        row[key] += .1
        _publish(root, t)
        with pytest.raises(ValueError, match="modular kernel LO .*"+key):
            verify_modular(card, root)
    _publish(root, original)
    path = root/"kernels/LO_covariance.bin"
    values = np.fromfile(path, "<f8")
    values[0] *= 1.1
    path.write_bytes(values.tobytes())
    with pytest.raises(ValueError, match="SHA-256 LO_covariance"):
        verify_modular(card, root)
    original["kernel_witness"]["LO"]["covariance"]["sha256"] = _sha(path.read_bytes())
    _publish(root, original)
    with pytest.raises(ValueError, match="kernel fresh_n"):
        verify_modular(card, root)


def test_restart_rechecks_kernel_digests_and_metadata(tmp_path):
    _, parent = _sample(tmp_path, shift=1)
    card, root = _sample(tmp_path, shift=-1, previous=parent)
    assert verify_modular(card, root, restart=parent)["restart"]["kernel_files_checked"]
    path = parent/"kernels/LO_covariance.bin"
    values = np.fromfile(path, "<f8")
    values[0] *= 1.1
    path.write_bytes(values.tobytes())
    with pytest.raises(ValueError, match="SHA-256 LO_covariance"):
        verify_modular(card, root, restart=parent)
    old = _read(parent)
    old["kernel_witness"]["LO"]["covariance"]["sha256"] = _sha(path.read_bytes())
    _publish(parent, old)
    _publish(root, dict(_read(root), previous_sha256=_sha((parent/"summary.toml").read_bytes())))
    with pytest.raises(ValueError, match="restart kernels"):
        verify_modular(card, root, restart=parent)
