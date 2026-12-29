"""Независимая сверка двух знаков переноса на исходной паре +1 через Analysis."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import sys
import tomllib

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent/"curves"))
import bind
from qcl_negf_results.equilibrium import _require, _same
from qcl_negf_results.equilibrium_bdd_checkpoint import identical
from qcl_negf_results.equilibrium_bdd_measurement import _array
from qcl_negf_results.modular_phase_exchange import acoustic_exchange
from qcl_negf_results.modular_phase_response import phase_response
from qcl_negf_results.modular_phase_run import _digest, _kernels, _rule


TRANSFER = dict(base=0., plus=1e-4, minus=-1e-4, halfplus=5e-5, halfminus=-5e-5)
FLOW = 1e-6  # А/см², сверка независимых направленных пар
NUMBER = 1e-10  # доля N_D
LA = ("aligned", "overlap")
LINES = ("used_n", "used_p", "used_U", "L", "P")


def read(path):
    return tomllib.loads(path.read_text(encoding="utf-8"))


def support(t, area, detail):
    """Сверить мощности ядер на реальных шагах и постоянство остальных каналов."""
    common = {k: v for k, v in t["operator"]["rule"].items()
              if k not in ("phase_la", "phase_la_plan", "variant_id")}
    operators = dict(aligned=common, overlap=dict(common, phase_la="overlap_v1",
                     variant_id=t["model"]["id"]+"+LA-overlap-v1", phase_la_plan=detail["overlap_plan"]))
    source = t["execution_route"]["phase_la"]
    _require(identical(t["kernel_witness"], detail[source+"_witness"])
             and identical(t["operator"]["rule"], operators[source]), "source LA")
    terms = {}
    for la in LA:
        descriptor = dict(t, kernel_witness=detail[la+"_witness"],
                          operator=dict(t["operator"], rule=operators[la]))
        terms[la] = _kernels(area/la, descriptor)
    for channel in ("LO", "impurity"):
        a, b = (terms[la][channel] for la in LA)
        _require(a.group == b.group and a.shifts == b.shifts and np.array_equal(a.covariance, b.covariance)
                 and np.array_equal(a.emission, b.emission) and np.array_equal(a.absorption, b.absorption),
                 "other channel "+channel)
    return {la: terms[la]["acoustic"] for la in LA}


def lines(folder, files, shape, trial, sigma_sha):
    values = {}
    for key in LINES:
        a = _array(folder, key, files[key], "little")
        _require(a.shape == ((shape[0],) if key == "used_U" else shape)
                 and a.dtype == np.dtype("<f8") and (key == "used_U" or a.min() >= 0),
                 "signed array "+key)
        values[key] = a
    expected = dict({k: files[k]["sha256"] for k in LINES}, sigma=sigma_sha)
    _require(all(trial[la]["hashes"] == expected for la in LA), "different inputs, Sigma, L or P")
    return values


def signed_input(values, before, amount, dI, middle):
    """На каждом узле проверяем заданное изменение, включая нулевые инжекции."""
    n, p = (before[k] for k in ("used_n", "used_p"))
    _require(np.array_equal(before["used_U"], values["used_U"])
             and np.array_equal(n+p, values["used_n"]+values["used_p"]), "changed U or Gamma")
    _require(dI.shape == (n.shape[-1],) and np.isfinite(dI).all() and dI.min() > 0, "direction")
    factor = np.where(np.arange(len(dI)) < middle, amount/dI[:middle].sum(), -amount/dI[middle:].sum())
    _require(np.max(abs(factor)) < .01, "transfer too large")
    # Только контроль входа. Амплитуды нормированы по отклику заряда Solver.
    for j, scale in enumerate(factor):
        a, b = n[..., j], p[..., j]
        shift = scale*a*np.divide(b, a+b, out=np.zeros_like(b), where=(a+b) > 0)
        _same(values["used_n"][..., j]-a, shift, "signed filling", atol=8*np.spacing(a+b), rtol=0.)


def direct(t, values, rule, sigma):
    response = phase_response(t, values, rule)
    gaps = {}
    for key, raw in (("L", values["L"]), ("P", values["P"]), ("sigma", sigma)):
        norm = float(np.linalg.norm(raw))
        gap = float(np.linalg.norm(response[key]-raw))
        _require(gap <= 2e-8*max(norm, 1e-6), "direct "+key)
        gaps[key] = gap/max(norm, 1e-30)
    return gaps


def measure(t, rule, kernels, values, trial, m):
    axes = t["axes"]
    w = rule[1]
    left, right = values["L"], values["P"]
    scale = axes["spin"]*axes["step"]/(2*np.pi*axes["target_dimless"])
    numbers = scale*w*np.einsum("zeka,k->a", left, axes["wk"])
    flows = {}
    for la in LA:
        record = trial[la]
        _same(numbers, record["numbers"], "phase number", atol=NUMBER)
        _same(float(numbers.sum()), record["I"], "total number", atol=NUMBER)
        exchange = acoustic_exchange(kernels[la], left, right, axes, rule)
        net = exchange["incoming"]
        _require(abs(math.fsum(net)) <= FLOW and (exchange["cross"] > 0) == (la == "overlap")
                 and all(exchange[k].min() >= 0 for k in ("up", "down", "onsite")), "pair flows")
        incoming = record["incoming_A_cm2"]
        _require(set(incoming) == bind.CHANNELS, "channel list")
        for key in bind.CHANNELS:
            _same(net if key == "acoustic" else np.zeros_like(net),
                  incoming[key], "phase flow "+key, atol=FLOW, rtol=0.)
        flows[la] = dict(A_A_cm2=math.fsum(net[:m]), B_A_cm2=math.fsum(net[m:]),
                         phases_A_cm2=net.tolist(), failures=record["failures"])
    return dict(A_ND=math.fsum(numbers[:m]), B_ND=math.fsum(numbers[m:]), flows=flows)


def contrast(rows, middle):
    """Отклик относительно собственного фона каждого ядра на тех же входах."""
    _require(set(rows) == set(TRANSFER), "incomplete signed trial")
    for tag, amount in TRANSFER.items():
        a = rows[tag]["A_ND"]-rows["base"]["A_ND"]
        b = rows[tag]["B_ND"]-rows["base"]["B_ND"]
        _require(max(abs(a-amount), abs(b+amount), abs(a+b)) <= NUMBER, "nonconserving transfer")
    limit = middle*FLOW
    result = {}
    for la in LA:
        net = {k: row["flows"][la]["A_A_cm2"] for k, row in rows.items()}
        response = {k: x-net["base"] for k, x in net.items() if k != "base"}
        odd = (net["plus"]-net["minus"])/2
        half = (net["halfplus"]-net["halfminus"])/2
        _require(abs(odd-2*half) <= 3*limit, "nonlinear odd response "+la)
        if max(map(abs, response.values())) <= 2*limit:
            status = "unresolved"
        elif all(math.copysign(1., TRANSFER[k])*x < -2*limit for k, x in response.items()):
            status = "restoring"
        elif all(math.copysign(1., TRANSFER[k])*x > 2*limit for k, x in response.items()):
            status = "amplifying"
        else:
            status = "mixed"
        result[la] = dict(base_A_cm2=net["base"], changes_A_cm2=response,
                          odd_A_cm2=odd, odd_half_A_cm2=half,
                          slope_A_cm2_per_ND=odd/TRANSFER["plus"],
                          slope_half_A_cm2_per_ND=half/TRANSFER["halfplus"], status=status)
    return result


def arm_report(batch, folder, data, report, arm):
    detail = report["arms"][arm]
    stage, area = "p01-"+arm, folder/arm
    sha = data["summaries"][stage]
    _require(detail["stage"] == stage and detail["parent_sha256"] == sha
             and detail["used_step"] == 8 and set(detail["trials"]) == set(TRANSFER), "arm "+arm)
    t = bind.load(batch/stage/"summary.toml", sha)
    rule = _rule(t)
    m = len(rule[1])//2
    _require(detail["first_group"] == m and m > 0, "phase groups")
    kernels = support(t, area, detail)
    shape = tuple(t["axes"][k] for k in ("nz", "ne", "nk"))+(len(rule[0]),)
    base_path, files = batch/stage/"step_8", t["checks"][-1]["files"]
    sigma = _array(base_path, "sigma", files["sigma"], "little")
    baseline = lines(base_path, files, shape, detail["trials"]["base"], files["sigma"]["sha256"])
    rows = {}
    for key, amount in TRANSFER.items():
        trial = detail["trials"][key]
        _require(trial["transfer_ND"] == amount, "transfer sign")
        values = baseline
        if key != "base":
            values = lines(area/key, read(area/key/"files.toml"), shape, trial, files["sigma"]["sha256"])
            signed_input(values, baseline, amount, np.asarray(detail["dI"]), m)
        gaps = direct(t, values, rule, sigma)
        row = rows[key] = measure(t, rule, kernels, values, trial, m)
        row["direct_relative"] = gaps
    status = contrast(rows, m)
    _require(_digest(batch/stage/"summary.toml") == sha, "changed signed parent")
    return dict(parent_sha256=sha, first_group=m, phases=len(rule[1]), trials=rows, response=status)


def check(batch, point, folder, summary_sha, app_file):
    report = bind.load(folder/"summary.toml", summary_sha)
    _require(report["schema"] == "qcl-iv29-signed-la/v1" and report["process"] == "completed"
             and report["diagnostic_only"] is True and report["physical_validation"] == "pending"
             and report["app"] == bind.APP and report["script_sha256"] == _digest(HERE/"probe.jl")
             and set(report["arms"]) == {"H", "C"} and report["model"] in ("S3", "M6"), "signed report")
    _require(_digest(point) == report["point_sha256"] and _digest(batch/"receipt.sha256") == report["receipt_sha256"],
             "signed source")
    model = report["model"]
    data = bind.bind(batch/"cards"/model/"examples"/"v843-spectrum", batch, point, app_file)
    s = report["settings"]
    mode = report["mode"]
    _require(data["h"] == 1 and identical(data["identity"]["versions"], report["versions"])
             and data["identity"]["model"] == model and identical(data["execution"]["settings"], s)
             and mode in ("pilot", "preview", "fine") and report["preview"] is (mode != "fine")
             and report["preview"] is data["execution"]["preview"]
             and s["transfer_steps"] == (17 if mode == "pilot" else 1040)
             and s["phase_la"] in LA and s["charge_method"] == "legacy" and s["balance_flux"] is True,
             "wrong signed series")
    arms = {arm: arm_report(batch, folder, data, report, arm) for arm in ("H", "C")}
    _require(_digest(folder/"summary.toml") == summary_sha and _digest(point) == report["point_sha256"],
             "changed signed sources")
    return dict(schema="qcl-iv29-signed-check/v1", diagnostic_only=True, physical_validation="pending",
                verified=True, accepted=False, summary_sha256=summary_sha, app=bind.APP,
                versions=report["versions"], model=model, mode=mode, settings=s, mV=data["mV"],
                limits=dict(flow_A_cm2=FLOW, sheet_ND=NUMBER, direct_relative=2e-8), arms=arms)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("batch", "point", "folder"):
        parser.add_argument(name, type=Path)
    parser.add_argument("summary_sha")
    parser.add_argument("--app", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = check(args.batch, args.point, args.folder, args.summary_sha, args.app)
    with args.output.open("x", encoding="utf-8") as file:
        json.dump(result, file, sort_keys=True, allow_nan=False)
        file.write("\n")


if __name__ == "__main__":
    main()
