"""Поле +1. Для каждого сохранённого входа F/C0 сравниваем два ядра LA на одних L,P."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import math
import tomllib

import numpy as np

from la_pair import LIMITS, RULES, compatible, require, same_measure
from qcl_negf_results.equilibrium_bdd_checkpoint import identical, source_identity
from qcl_negf_results.equilibrium_bdd_measurement import _array
from qcl_negf_results.modular import _base_inputs
from qcl_negf_results.modular_phase_exchange import acoustic_exchange
from qcl_negf_results.modular_phase_run import (
    OverlapKernel, _digest, _exchange_witness, _kernels, _phase_card, _rule,
)


def _receipt(batch, meta):
    """Связать локальную опись с выданной сервером квитанцией, проверить каждый файл."""
    suite = batch.parent/"suite.toml"
    record = tomllib.loads(suite.read_text())
    receipt = batch/"receipt.sha256"
    stamp = _digest(receipt)
    require((batch.parent/"tests.log").read_text().split() == [_digest(suite), "suite.toml"]
            and stamp == record["receipt"] and record["app"] == meta["app"]
            and identical(record["versions"], meta["versions"])
            and record["controls"].split() == [meta["model"], meta["la"], "starts", "both", meta["seed"]["source"]],
            "field suite identity")
    seen = set()
    for line in receipt.read_text().splitlines():
        h, name = line.split("  ", 1)
        p = Path(name)
        require(not p.is_absolute() and ".." not in p.parts and name not in seen and _digest(batch/p) == h,
                "field receipt "+name)
        seen.add(name)
    require({"metrics.toml", "F/summary.toml", "Fr/summary.toml", "C0/summary.toml"} <= seen, "incomplete field receipt")
    return stamp


def _measure_matches(field, zero):
    """В полевом паспорте 140.0 K, в JSON проверки ядер целое 140 K."""
    for data in (field, zero):
        if type(data.get("temperature_K")) not in (int, float) or data["temperature_K"] != 140:
            return False
    return same_measure(dict(field, temperature_K=140), dict(zero, temperature_K=140))


def _load(batch, name, report):
    model = report["model"]
    source = report["sources"][name]
    meta = tomllib.loads((batch/"metrics.toml").read_text())
    require(meta["schema"] == "qcl-drift29/v1" and meta["process"] == "completed" and meta["model"] == model
            and meta["la"] == name and meta["app"] == report["app"] and meta["mode"] == "starts"
            and meta["arm"] == "both" and meta["seed"]["stage"] == "Z" and meta["seed"]["sha256"] == source["Z"]
            and set(meta["stages"]) == {"F", "Fr", "C0"}, name+" field lineage")
    receipt = _receipt(batch, meta)
    versions = dict(meta["versions"])
    require(versions.pop("tree_method", "git") == source["tree_method"] and versions["tree_verified"]
            and identical(versions, {k: v for k, v in report["versions"].items() if k != "tree_method"}),
            name+" different Solver or Runner")
    cards = batch/"cards"/model/"examples"/"v843-spectrum"
    index = tomllib.loads((cards/"index.toml").read_text())
    require(index["model"] == model and index["base_sha256"] == source["base"]
            and _digest(cards/"Z.toml") == index["cards"]["Z"]["sha256"] == source["card"],
            name+" different zero card")
    records, hashes = {}, {}
    for key in ("F", "Fr", "C0"):
        ref = meta["stages"][key]
        path = batch/key
        card = cards/("p01-"+key+".toml")
        spec = index["cards"][card.stem]
        summary = path/"summary.toml"
        t = records[key] = tomllib.loads(summary.read_text())
        hashes[key] = _digest(summary)
        replay = key == "Fr"
        parent = "" if key == "F" else "F"
        require(ref["parent"] == parent and ref["repeat"] is replay and ref["card"] == card.name
                and hashes[key] == ref["sha256"] and _digest(card) == ref["input"] == t["input_sha256"] == spec["sha256"]
                and spec["index"] == 1 and spec["mV"] == .5734375 and spec["repeat"] is replay
                and spec["parent"] == ("Z" if not parent else "p01-F")
                and t["base_sha256"] == source["base"] and identical(t["request"], tomllib.loads(card.read_text()))
                and t["request"]["base"] == "expanded.toml" and t["request"]["phase_rule"]["phase_la"] == name
                and t["model"]["id"] == model and identical(t["versions"], meta["versions"])
                and t["schema"] == ("qcl-modular-phase-replay/v1" if replay else "qcl-modular-phases/v1")
                and t["previous_sha256"] == (hashes[parent] if parent else source["Z"])
                and t["restart_mode"] == ("used" if parent else "fresh") and t["mode_endian"] == "little"
                and t["mu"] == source["mu"] and t["process"] == "completed" and t["physical_validation"] == "pending"
                and not t.get("preparation") and t["iteration"]["prepare"] == "none"
                and len(t["checks"]) == t["iteration"]["free"] == 1 and t["checks"][0]["i"] == 1
                and ("exchange" in t) == (key == "C0"), name+" input "+key)
        _phase_card(t)
        _base_inputs(card, t, t["request"])
        source_identity(t)
        terms = _kernels(path, t)
        if key == "F":
            kernels = {ch: replace(k, emission=t["kernel_witness"][ch]["emission"],
                                   absorption=t["kernel_witness"][ch]["absorption"]) for ch, k in terms.items()}
        else:
            for field in ("operator", "model", "configuration", "axes", "passport", "kernel_witness",
                          "source_identity", "versions", "base_sha256", "measure", "units", "mu", "shift", "voltage"):
                require(identical(t[field], records["F"][field]), name+" "+key+" changed "+field)
    f, fr, c = records.values()
    def stage_request(key):
        req = dict(f["request"])
        if "series_stage" in req:
            require(req["series_stage"] == "p01-F", "wrong field stage")
            req["series_stage"] = "p01-"+key
        return req
    require(fr["replay"] == [dict(summary_sha256=hashes["F"], step=1)]
            and identical(fr["checks"], f["checks"]) and identical(fr["request"], stage_request("Fr"))
            and c["exchange"]["fraction"] == .01
            and identical(c["request"], dict(stage_request("C0"), phase_rule=dict(f["request"]["phase_rule"], exchange=.01)))
            and c["checks"][0]["files"]["used_U"] == f["checks"][0]["files"]["used_U"], name+" Fr or C0")
    rule = _rule(f)
    axes, p = f["axes"], f["passport"]
    n, m = {"S3": (192, 12), "M6": (256, 9)}[model]
    measure = dict(temperature_K=p["lattice_K"], lo_steps=p["lo_steps"], offgrid=f["request"]["offgrid"],
                   nodes=rule[0].tolist(), weights=rule[1].tolist(), wk=axes["wk"])
    require(_measure_matches(measure, report["measure"]) and p["lattice_K"] == p["lo_K"] == 140
            and p["lo_steps"] == n and len(rule[0]) == m and f["shift"] == 3*(n//64)
            and abs(f["voltage"]*axes["energy_scale_eV"]*1.e3-.5734375) < 1.e-12
            and p["error_nm"] <= p["tolerance_nm"] and f["request"]["la_sampling"] == "resolved"
            and f["operator"]["rule"]["gamma_degree"] == 7 and f["operator"]["rule"]["transfer"] == "resolved"
            and f["kernel_witness"]["acoustic"]["covariance"]["sha256"] == source["covariance"],
            name+" field measure or zero kernel")
    return dict(batch=batch, meta=meta, z=f, rule=rule, terms=kernels, records=records,
                origin=dict(Z=source["Z"], mu=source["mu"], receipt=receipt,
                            covariance=source["covariance"], **hashes))


def _lines(data):
    axes, weights = data["z"]["axes"], data["rule"][1]
    shape = axes["nz"], axes["ne"], axes["nk"], len(weights)
    values = {}
    for key in ("F", "C0"):
        row = data["records"][key]["checks"][0]
        v = values[key] = {k: _array(data["batch"]/key/"step_1", k, row["files"][k], "little")
                           for k in ("L", "P", "used_n", "used_p")}
        require(all(x.shape == shape and x.dtype == np.dtype("<f8") and x.min() >= 0. for x in v.values()),
                key+" field kinetics")
    _exchange_witness(data["records"]["C0"]["exchange"], values["F"], axes, weights, values["C0"])
    return {key: (v["L"], v["P"]) for key, v in values.items()}


def _flow(kernel, lines, axes, rule, own=None):
    """Полевые потоки допускают перевес одной стрелки. Проверяем общую сумму и момент."""
    flow = acoustic_exchange(kernel, *lines, axes, rule)
    up, down, onsite = (float(np.sum(flow[k])) for k in ("up", "down", "onsite"))
    gross = up+down
    cross = float(flow["cross"])
    net = flow["incoming"]
    require(all(np.min(flow[k]) >= 0 for k in ("up", "down", "onsite"))
            and math.isfinite(gross+onsite) and gross > 0 and 0 <= cross <= gross*(1.+1.e-13)
            and (cross > 0) == isinstance(kernel, OverlapKernel)
            and abs(math.fsum(net)) <= LIMITS["collision_A_cm2"] and math.isfinite(flow["power"]),
            "field pair sign, support or total charge")
    result = dict(up_A_cm2=up, down_A_cm2=down, gross_A_cm2=gross, cross_A_cm2=cross, onsite_A_cm2=onsite,
                  cross_fraction=cross/gross, cross_fraction_with_onsite=cross/(gross+onsite),
                  net_by_phase_A_cm2=net.tolist(), net_phase_L1_A_cm2=float(abs(net).sum()),
                  total_A_cm2=math.fsum(net), power_W_cm2=float(flow["power"]),
                  power_up_W_cm2=float(flow["power_up"]), power_down_W_cm2=float(flow["power_down"]))
    if own is not None:
        require(len(own["rows"]) == len(rule[1]) and all(row["phase"] == x and row["weight"] == w
                for row, x, w in zip(own["rows"], *rule[:2], strict=True)), "field phase order")
        measured = rule[1]*np.array([row["collisions"]["acoustic"] for row in own["rows"]])
        dI = float(np.max(abs(measured-net)))
        dP = abs(result["power_W_cm2"]-own["energy"]["powers"]["acoustic"])
        require(dI <= LIMITS["collision_A_cm2"] and dP <= LIMITS["power_W_cm2"],
                f"field LA phase flow or power mismatch: {dI}, {dP}")
        result.update(solver_gap_A_cm2=dI, solver_gap_W_cm2=dP)
    return result


def compare(aligned_batch: Path, overlap_batch: Path, kernel_report: dict) -> dict:
    """Результаты индексируются по происхождению входа, стадии F/C0, затем оператору."""
    require(kernel_report["schema"] == "qcl-la-pair/v1" and kernel_report["verified"] is True
            and not kernel_report["violations"] and kernel_report["diagnostic_only"] is True,
            "unverified LA pair")
    data = {tag: _load(batch, tag, kernel_report) for tag, batch in
            zip(RULES, (aligned_batch, overlap_batch), strict=True)}
    other = compatible(*data.values())
    results = {}
    for name, d in data.items():
        results[name] = {}
        for stage, lines in _lines(d).items():
            row = d["records"][stage]["checks"][0]
            values = results[name][stage] = {}
            for tag, op in data.items():
                try:
                    values[tag] = _flow(op["terms"]["acoustic"], lines, d["z"]["axes"], d["rule"],
                                        row if tag == name else None)
                except ValueError as exc:
                    raise ValueError(f"{name} {stage}, LA {tag}: {exc}") from exc
        for key in ("F", "Fr", "C0"):
            require(_digest(d["batch"]/key/"summary.toml") == d["origin"][key], "changed field summary "+key)
        require(_digest(d["batch"]/"receipt.sha256") == d["origin"]["receipt"], "changed field receipt")
    return dict(schema="qcl-field-exchange/v1", model=kernel_report["model"], app=kernel_report["app"],
                versions=kernel_report["versions"], measure=kernel_report["measure"], mV=.5734375,
                limits={k: LIMITS[k] for k in ("collision_A_cm2", "power_W_cm2", "other_kernel_relative")},
                sources={name: d["origin"] for name, d in data.items()}, other_relative=other,
                input_stage_operator=results, verified=True, accepted=False, diagnostic_only=True,
                physical_validation="pending")
