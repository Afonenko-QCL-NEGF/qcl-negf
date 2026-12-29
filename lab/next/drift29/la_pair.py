"""Сверка двух дискретизаций LA по сохранённым Z₅. Запускать внутри задания HTCondor."""
from __future__ import annotations

import argparse
from dataclasses import replace
import json
import math
from pathlib import Path
import tomllib

import numpy as np

from qcl_negf_results.equilibrium_bdd_checkpoint import identical, source_identity
from qcl_negf_results.equilibrium_bdd_measurement import _array
from qcl_negf_results.modular import _base_inputs
from qcl_negf_results.modular_phase_exchange import acoustic_exchange
from qcl_negf_results.modular_phase_run import (
    OverlapKernel, _common_rates, _digest, _kernels, _phase_card, _rule,
)

# Пороги сверки тождеств, без допуска полевых точек.
LIMITS = dict(other_kernel_relative=1.e-12, nested_weight_L1=1.e-9, moment_relative=1.e-9,
              bose_relative=1.e-13, edge_relative=1.e-13, pair_relative=1.e-10,
              collision_A_cm2=1.e-6, power_W_cm2=1.e-9)
RULES = ("aligned", "overlap")


def require(ok, label):
    if not ok:
        raise ValueError(label)


def same_measure(x, y):
    """Между платформами допускаем до 32 единиц последнего разряда производных величин."""
    if type(x) is not type(y):
        return False
    if isinstance(x, float):
        return math.isfinite(x) and math.isfinite(y) and abs(x-y) <= 32*max(math.ulp(x), math.ulp(y))
    if isinstance(x, list):
        return len(x) == len(y) and all(same_measure(a, b) for a, b in zip(x, y, strict=True))
    if isinstance(x, dict):
        return x.keys() == y.keys() and all(same_measure(x[key], y[key]) for key in x)
    return x == y


def load(batch, name):
    """Проверить подписанные входы и повтор. Из массивов Z нужны только L и P шага 5."""
    def read(path):
        require(not path.is_symlink() and path.is_file(), f"missing regular file {path}")
        return tomllib.loads(path.read_text(encoding="utf-8"))

    meta = read(batch/"metrics.toml")
    model = meta["model"]
    require(model in ("S3", "M6") and meta["process"] == "completed" and not meta["preview"]
            and meta["phase_la"] == name, f"{name} batch")
    cards = batch/"cards"/model/"examples"/"v843-spectrum"
    index = read(cards/"index.toml")
    hashes = {}
    records = []
    for key in ("Z", "Zr"):
        root = batch/key
        summary = root/"summary.toml"
        t = read(summary)
        hashes[key] = _digest(summary)
        card = cards/(key+".toml")
        require(hashes[key] == meta["stages"][key]["sha256"]
                and identical(t["versions"], meta["versions"]) and t["versions"]["tree_verified"] is True
                and t["process"] == "completed" and t["mode_endian"] == "little" and t["shift"] == 0
                and t["model"]["id"] == model and t["physical_validation"] == "pending"
                and identical(t["request"], read(card)) and t["request"]["base"] == "expanded.toml"
                and t["input_sha256"] == _digest(card) == index["cards"][key]["sha256"]
                and t["request"]["phase_rule"]["phase_la"] == name, f"{name} {key} identity")
        _phase_card(t)
        _base_inputs(card, t, t["request"])
        source_identity(t)
        records.append(t)
    z, repeat = records
    require(z["schema"] == "qcl-modular-phases/v1" and z["iteration"]["prepare"] == "thermal"
            and len(z["checks"]) == z["iteration"]["free"] == 5 and "previous_sha256" not in z
            and repeat["schema"] == "qcl-modular-phase-replay/v1" and not repeat.get("preparation")
            and repeat["previous_sha256"] == hashes["Z"] and repeat["restart_mode"] == "used"
            and repeat["replay"] == [dict(summary_sha256=hashes["Z"], step=5)]
            and identical(repeat["checks"], [dict(z["checks"][-1], i=1)]), f"{name} Z5 replay")
    for key in ("operator", "model", "configuration", "axes", "passport", "kernel_witness",
                "source_identity", "versions", "base_sha256", "measure", "units", "mu"):
        require(identical(z[key], repeat[key]), f"{name} replay {key}")
    terms = _kernels(batch/"Z", z)
    _kernels(batch/"Zr", repeat)
    # _kernels проверил квитанции по формулам Analysis. Для сравнения
    # берём именно сохранённые множители, а не их контрольное вычисление.
    for key, term in terms.items():
        raw = z["kernel_witness"][key]
        terms[key] = replace(term, emission=raw["emission"], absorption=raw["absorption"])
    rule = _rule(z)
    a, p = z["axes"], z["passport"]
    n, m = {"S3": (192, 12), "M6": (256, 9)}[model]
    require(p["lo_steps"] == n and len(rule[0]) == m and p["lattice_K"] == p["lo_K"] == 140
            and p["error_nm"] <= p["tolerance_nm"] and z["configuration"]["bdd_periods"] == 9
            and p["sheet_cm2"] == 3.25e10 and p["spin"] == 2 and z["configuration"]["eta_meV"] == 0
            and a["ne"] == 3*(44*n+1)
            and a["nz"] == 11 and a["nk"] == 4 and z["request"]["offgrid"] == 3
            and z["request"]["la_sampling"] == "resolved" and z["operator"]["rule"]["gamma_degree"] == 7
            and z["operator"]["rule"]["transfer"] == "resolved", f"{name} refined measure")
    lines = tuple(_array(batch/"Z"/"step_5", k, z["checks"][-1]["files"][k], "little") for k in ("L", "P"))
    shape = a["nz"], a["ne"], a["nk"], m
    require(all(v.shape == shape and v.dtype == np.dtype("<f8") and v.min() >= 0. for v in lines),
            f"{name} Z5 kinetics")
    return dict(batch=batch, meta=meta, z=z, terms=terms, rule=rule, lines=lines,
                origin=dict(**hashes, card=z["input_sha256"], base=z["base_sha256"],
                            covariance=z["kernel_witness"]["acoustic"]["covariance"]["sha256"],
                            mu=z["mu"], host_os=z["toolchain"]["kernel"],
                            tree_method=z["versions"].get("tree_method", "git"),
                            free_failures=[r["failures"] for r in z["checks"]]))


def compatible(first, second):
    """На Windows та же Git-копия может проверяться с обычными правами файлов."""
    z, w = first["z"], second["z"]
    for key in ("app", "model", "script_sha256"):
        require(first["meta"][key] == second["meta"][key], "batch differs: "+key)
    for key in ("configuration", "model", "base_sha256", "source_identity",
                "iteration", "units", "measure", "voltage"):
        require(identical(z[key], w[key]), "operator input differs: "+key)
    for key in ("passport", "axes"):
        require(same_measure(z[key], w[key]), "physical measure differs: "+key)
    for key in ("versions", "operator", "request"):
        a, b = dict(z[key]), dict(w[key])
        if key == "versions":
            for d in (a, b):
                require(d.pop("tree_method", None) in (None, "windows-regular-files"), "tree verification")
        elif key == "operator":
            b["rule"] = {k: v for k, v in b["rule"].items() if k not in ("variant_id", "phase_la", "phase_la_plan")}
        else:
            b["phase_rule"] = dict(b["phase_rule"], phase_la="aligned")
        require(identical(a, b), "not an isolated LA change: "+key)
    require(set(first["terms"]) == set(second["terms"]), "different channels")
    differences = {}
    for key, x in first["terms"].items():
        if key == "acoustic":
            continue
        y = second["terms"][key]
        require(x.group == y.group and x.shifts == y.shifts
                and same_measure(x.emission, y.emission) and same_measure(x.absorption, y.absorption),
                "other channel factors differ: "+key)
        change = float(np.max(abs(x.covariance-y.covariance))/max(float(np.max(abs(x.covariance))), 1.e-300))
        require(change <= LIMITS["other_kernel_relative"], "other covariance differs: "+key)
        differences[key] = change
    return differences


def edge_check(k, wk, phases):
    """Проверка нижней и верхней границ двумя импульсами. Между их опорами есть зазор."""
    stride = 1 if isinstance(k, OverlapKernel) else phases
    lags = np.asarray(k.shifts)*stride
    ne = 2*(int(lags[-1])//phases+1)+1
    cov = k.covariance[:, 0, :, 0]
    v = np.zeros((len(cov), ne, len(wk), phases))
    v[:, 0, 0, 0] = v[:, -1, 0, -1] = 1./wk[0]
    n, p = _common_rates(k, v, v, wk)
    worst = 0.
    for line, lo, hi in ((n, k.absorption, k.emission), (p, k.emission, k.absorption)):
        expected = np.zeros((len(cov), ne*phases))
        expected[:, lags] = cov*lo
        expected[:, -1-lags] = cov*hi
        expected[:, 0] = expected[:, -1] = cov[:, 0]
        worst = max(worst, float(np.max(abs(line-expected.reshape(len(cov), ne, 1, phases)))/np.max(cov)))
    require(worst <= LIMITS["edge_relative"], f"edge, reverse weight or zero lag mismatch {worst}")
    return worst


def kernel(k, axes, rule):
    x, w = rule[:2]
    na = len(w)
    wk = np.asarray(axes["wk"])
    coupled = isinstance(k, OverlapKernel)
    stride = 1 if coupled else na
    shifts = np.asarray(k.shifts)
    cov = k.covariance[:, 0, :, 0]
    active = np.flatnonzero(cov.max(axis=0) > 0)
    require(np.array_equal(w, np.full(na, 1./na)) and np.array_equal(x, (np.arange(na)+.5)/na-.5)
            and np.min(wk) > 0 and set(k.group) == {1}, "phase or ring weights")
    require(np.array_equal(shifts, np.arange(len(shifts))) and np.isfinite(cov).all() and cov.min() >= 0
            and len(active) and active[-1] > 0 and shifts[-1]*stride <= na*(axes["ne"]-1), "inactive LA band")
    em, ab = np.asarray(k.emission), np.asarray(k.absorption)
    require(em[0] == ab[0] == .5 and np.min(ab) > 0 and np.min(em) > 0, "zero lag or partner sign")
    energy = shifts*(axes["step"]*stride/na)
    db = float(np.max(abs(ab/em*np.exp(energy/axes["kT"])-1.)))
    require(db <= LIMITS["bose_relative"], f"thermal pair weights {db}")
    # При полной внутренней полосе каждой фазе доступны все ненулевые лаги.
    components = math.gcd(na, *(int(m*stride) for m in active))
    require(components == (1 if coupled else na), f"unexpected phase components {components}")
    meV = energy*axes["energy_scale_eV"]*1.e3
    return dict(active_lags=len(active), max_lag=int(shifts[-1]), phase_components=components,
                first_active_lag=int(active[0]), last_active_lag=int(active[-1]),
                zero_active=bool(cov[:, 0].max() > 0),
                min_active_weight=float(np.min(cov[cov > 0])), zero_weight=float(cov[:, 0].sum()),
                edge_relative=edge_check(k, wk, na), bose_relative=db, step_meV=float(meV[1]),
                weight=float(cov.sum()), first_moment_meV=float((cov@meV).sum()),
                emission_moment_meV=float((cov@(meV*em)).sum()),
                absorption_moment_meV=float((cov@(meV*ab)).sum()))


def nested(aligned, overlap):
    """До множителей Бозе линейные шляпки грубой меры воспроизводятся на частой."""
    a, b = (k.covariance[:, 0, :, 0] for k in (aligned, overlap))
    require(np.all(a.sum(axis=1) > 0) and np.all(a[:, 1:].sum(axis=1) > 0), "empty spatial LA profile")
    i, r = np.divmod(np.arange(b.shape[1]), overlap.phases)
    coarse = np.zeros_like(a)
    for source, target in zip(b, coarse, strict=True):
        np.add.at(target, i, source*(1.-r/overlap.phases))
        between = r > 0
        np.add.at(target, i[between]+1, source[between]*(r[between]/overlap.phases))
    l1 = float(np.max(abs(a-coarse).sum(axis=1)/a.sum(axis=1)))
    old = a@np.arange(a.shape[1])
    new = b@(np.arange(b.shape[1])/overlap.phases)
    moment = float(np.max(abs(old-new)/old))
    require(l1 <= LIMITS["nested_weight_L1"] and moment <= LIMITS["moment_relative"],
            f"nested covariance or first energy moment: {l1}, {moment}")
    return dict(max_cell_weight_L1=l1, max_cell_moment_relative=moment)


def exchange(k, lines, axes, rule, own=None):
    """Одни L и P для обоих операторов. Встречные потоки собирает Analysis."""
    r = acoustic_exchange(k, *lines, axes, rule)
    up, down = r["up"], r["down"]
    gross = float(up.sum()+down.sum())
    require(gross > 0 and np.min(up) >= 0 and np.min(down) >= 0 and np.min(r["onsite"]) >= 0, "LA pair sign")
    thermal = float(abs(up-down.T).sum()/gross)
    require(thermal <= LIMITS["pair_relative"], f"Z5 phase pair balance {thermal}")
    require((r["cross"] > 0) == isinstance(k, OverlapKernel), "missing or spurious interphase exchange")
    out = dict(gross_A_cm2=gross, cross_A_cm2=float(r["cross"]), onsite_A_cm2=float(r["onsite"].sum()),
               balance_relative=thermal, net_phase_L1_A_cm2=float(abs(r["incoming"]).sum()),
               power_W_cm2=float(r["power"]), power_up_W_cm2=float(r["power_up"]),
               power_down_W_cm2=float(r["power_down"]))
    if own is not None:
        measured = rule[1]*np.array([row["collisions"]["acoustic"] for row in own["rows"]])
        dI = float(np.max(abs(r["incoming"]-measured)))
        dP = abs(out["power_W_cm2"]-own["energy"]["powers"]["acoustic"])
        require(dI <= LIMITS["collision_A_cm2"] and dP <= LIMITS["power_W_cm2"],
                f"LA incoming rate or power differs from Z5: {dI}, {dP}")
        out.update(solver_gap_A_cm2=dI, solver_gap_W_cm2=dP)
    return out


def compare(first, second):
    data = {tag: load(folder, tag) for tag, folder in zip(RULES, (first, second), strict=True)}
    a, b = data.values()
    other = compatible(a, b)
    axes, rule = a["z"]["axes"], a["rule"]
    terms = {tag: d["terms"]["acoustic"] for tag, d in data.items()}
    kernels = {tag: kernel(k, axes, rule) for tag, k in terms.items()}
    check = nested(*terms.values())
    flows = {}
    for name, d in data.items():
        flows[name] = {}
        for tag, k in terms.items():
            try:
                own = d["z"]["checks"][-1] if name == tag else None
                flows[name][tag] = exchange(k, d["lines"], axes, rule, own)
            except ValueError as error:
                raise ValueError(f"Z5 {name}, LA {tag}: {error}") from error
        for key in ("Z", "Zr"):
            require(_digest(d["batch"]/key/"summary.toml") == d["origin"][key], "changed summary "+key)
    return dict(model=a["meta"]["model"], app=a["meta"]["app"], versions=a["z"]["versions"],
                bitwise_equal={k: identical(a["z"][k], b["z"][k]) for k in ("axes", "passport")},
                measure=dict(temperature_K=140, lo_steps=a["z"]["passport"]["lo_steps"], offgrid=3,
                             nodes=rule[0].tolist(), weights=rule[1].tolist(), wk=axes["wk"]),
                sources={tag: d["origin"] for tag, d in data.items()}, other_relative=other,
                kernels=kernels, before_Bose=check, Z5_input_then_operator=flows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("aligned", "overlap", "output"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    report = dict(schema="qcl-la-pair/v1", diagnostic_only=True, physical_validation="pending",
                  limits=LIMITS, verified=False, violations=[])
    try:
        report.update(compare(args.aligned, args.overlap))
        report["verified"] = True
        payload = json.dumps(report, sort_keys=True, allow_nan=False)
    except (ValueError, KeyError, TypeError, IndexError, OSError, ArithmeticError) as error:
        report = dict(schema="qcl-la-pair/v1", diagnostic_only=True, physical_validation="pending",
                      limits=LIMITS, verified=False, violations=[str(error)])
        payload = json.dumps(report, sort_keys=True, allow_nan=False)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x", encoding="utf-8") as file:
        file.write(payload+"\n")
    return 0 if report["verified"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
