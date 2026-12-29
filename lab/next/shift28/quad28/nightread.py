"""Ночная проверка V843 на одном сохранённом полевом входе через Analysis.

В слоте с PYTHONPATH исходного Analysis после проверки поставки и манифеста.
Прямые сравнения с point проверяет вызывающая сторона. Уточнения запускаются
только для перечисленных порядков или одной адаптивной сетки Solver.
Код 75 означает исчерпание времени или запаса для начала следующего порядка.
"""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import re
import signal
import sys
import tempfile
import time
import tomllib

import numpy as np

from qcl_negf_results.equilibrium_bdd_checkpoint import identical
from qcl_negf_results.modular import _base_inputs
from qcl_negf_results.modular_phase_refinement import _mass, _panels, _quadrature
from qcl_negf_results.modular_phase_run import (
    _arrays, _digest, _kernels, _phase_card, _preparation, _rule,
)
from qcl_negf_results.modular_phase_tail import phase_tail_bound


ORDERS = (4, 8, 12, 16, 24, 32, 48, 64)
FACES_NM = (0., 4.4, 7.525, 10.65, 11.74, 18.39, 20.67, 24.91, 29.15, 30.06, 33.11, 36.16)


def require(ok, label):
    if not ok:
        raise ValueError(label)


def load(root, stage, step):
    batch = root / "result/batch"
    folder = batch / stage
    summary = folder / "summary.toml"
    signature = _digest(summary)
    t = tomllib.loads(summary.read_text())
    a, req, op = t["axes"], t["request"], t["operator"]
    p, model, mu = t["passport"], t["model"]["id"], t["mu"]
    h = int(stage[1:-2]) * (-1 if stage.startswith("m") else 1)
    require(not folder.is_symlink() and t["schema"] == "qcl-modular-phases/v1"
            and t["process"] == "completed" and t["diagnostic_only"] is True
            and t["physical_validation"] == "pending" and t["full_mass_verified"] is False
            and t["mode_endian"] == "little" and t["restart_mode"] == "used"
            and op["quadrature"] == "fixed_phases", "статус полевого возврата")
    require(model in ("S3", "M6", "M8", "S3IIArea", "S3IIPairs") and req["model"] == model
            and req["base"] == "expanded.toml" and req["prepare"] == "transfer"
            and req["la_sampling"] == "resolved" and req["phase_rule"]["phase_la"] == "aligned"
            and op["rule"]["gamma_degree"] == 7 and op["rule"]["transfer"] == "resolved",
            "модель или вариант фазового оператора")
    card = batch / "cards" / model / "examples/v843-spectrum" / (stage+".toml")
    require(_digest(card) == t["input_sha256"] and identical(req, tomllib.loads(card.read_text())),
            "исходная карточка")
    _base_inputs(card, t, req)
    _phase_card(t)
    _preparation(t)
    rule = _rule(t)
    meta = tomllib.loads((batch / "metrics.toml").read_text())
    require(model == meta["model"] and h in meta["indices"]
            and meta["midpoints"] == len(rule[0]) in (2, 3, 4)
            and meta["phase_la"] == "aligned", "мера или поле партии")
    require(p["lattice_K"] == p["lo_K"] == 140 and p["lo_meV"] == 36.7 and p["spin"] == 2
            and p["sheet_cm2"] == 3.25e10 and p["lo_steps"] == 64 and req["shift"] == h
            and math.isclose(t["voltage"]*a["energy_scale_eV"]*1.e3, h*.5734375, rel_tol=1.e-12)
            and p["device_sha256"] == "b38eead7c664ac861e483fa300512caa7a71f4028478cb0f1b5614a24a629725"
            and a["nz"] == 11 and np.allclose(a["faces_nm"], FACES_NM, rtol=0.,
                                             atol=16*math.ulp(1.)*FACES_NM[-1]),
            "геометрия, температура или шкала V843")
    # У всех свободных шагов одна μ. Источник H — F, источник C — C0.
    parent = batch / (stage[:-1]+("F" if stage.endswith("H") else "C0")) / "summary.toml"
    require(_digest(parent) == t["previous_sha256"], "подпись родителя")
    old = tomllib.loads(parent.read_text())
    require(type(mu) is float and math.isfinite(mu)
            and all(identical(t[k], old[k]) for k in (
                "mu", "shift", "axes", "operator", "model", "passport", "kernel_witness")),
            "μ или оператор родителя")
    rows = t["checks"]
    require(len(rows) == req["free"] == t["iteration"]["free"] == 8
            and [r["i"] for r in rows] == list(range(1, 9)), "порядок свободных шагов")
    for i, record in enumerate(rows):
        require(len(record["rows"]) == len(rule[0]) and all(
            r["phase"] == x and r["weight"] == w
            for r, x, w in zip(record["rows"], *rule[:2], strict=True)), "мера шага")
        if i:
            require(all(identical(record["files"]["used_"+k], rows[i-1]["files"]["fresh_"+k])
                        for k in ("n", "p", "U")), "разрыв цепочки состояний")
    terms = _kernels(folder, t)
    require({"LO", "acoustic"} <= terms.keys(), "неполные фононные ядра")
    shape = (a["nz"], a["ne"], a["nk"], len(rule[0]))
    values = _arrays(folder / f"step_{step}", rows[step-1], shape)
    return t, values, rule, terms, summary, signature


def plans(orders, report):
    if orders.startswith("@"):
        path = Path(orders[1:])
        require(path.is_absolute(), "ожидается абсолютный путь к результату Solver")
        digest = _digest(path)
        doc = tomllib.loads(path.read_text())
        require(_digest(path) == digest and doc["diagnostic_only"] is True and doc["accepted"] is False
                and all(identical(doc[k], report[k]) for k in (
                    "stage", "step", "summary_sha256", "model", "mu", "degree",
                    "storage_nodes", "storage_weights")), "вход адаптации")
        trial = doc["trials"]["adaptive"]
        nodes, weights = (np.asarray(trial[k], dtype=float) for k in ("offsets", "weights"))
        require(doc["reused"] is False and identical(doc["selection"]["rule"]["nodes"], trial["offsets"])
                and identical(doc["selection"]["rule"]["weights"], trial["weights"]),
                "нет отдельной адаптивной сетки")
        report["result_sha256"] = digest
        return {"adaptive": (nodes, weights)}
    ns = [int(x) for x in orders.split(",")]
    require(ns and all(m in ORDERS for m in ns) and len(ns) == len(set(ns)),
            "неверные или повторные порядки")
    return {"gl"+str(m): _panels(-m) for m in ns}


def trial(t, values, rule, terms, nodes, weights):
    start, cpu = time.monotonic(), time.process_time()
    require(nodes.ndim == weights.ndim == 1 and len(nodes) == len(weights) > 0
            and np.all(np.diff(nodes) > 0) and np.all(abs(nodes) < .5) and np.all(nodes != 0)
            and np.all(weights > 0) and abs(math.fsum(weights)-1.) <= 1.e-14,
            "нормировка квадратуры")
    for sign in (-1, 1):
        side = nodes*sign > 0
        require(abs(math.fsum(weights[side])-.5) <= 1.e-14, "веса по сторонам стыка")
    x = _quadrature(t, values, rule, terms, nodes, weights, blocked_pair=True)
    a, b = x["mean_products"], x["phase_products"]
    profile = x["profile"].sum(axis=1)
    require(min(profile) >= 0 and abs(math.fsum(profile)-x["number"]) <= 1.e-10,
            "нормировка профиля")
    return dict(number=x["number"], mean=x["mean"], B0=a["field_plus_fresh"],
                Bphi=b["field_plus_fresh"], LO0=a["channel_LO"], LOphi=b["channel_LO"],
                LA0=a["channel_acoustic"], LAphi=b["channel_acoustic"],
                profile=profile.tolist(), faces=x["faces"].tolist(),
                mass=_mass(x["mass"]-np.eye(t["axes"]["nz"])[:, :, None]),
                limited=x["limited"], mean_products=a, phase_products=b, offsets=x["offsets"],
                weights=x["weights"], calls=len(nodes), seconds=time.monotonic()-start,
                cpu_seconds=time.process_time()-cpu)


def save(path, data):
    text = json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False,
                      default=lambda x: x.item())+"\n"
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def run(root, stage, step, orders, dest):
    require(re.fullmatch(r"(?:p38|p64|m01|p01)-[HC]", stage) and 1 <= step <= 8,
            "неверный этап или шаг")
    stop = int(os.environ["QUAD_STOP"]) if "QUAD_STOP" in os.environ else None
    margin = int(os.environ.get("QUAD_MARGIN", "0"))
    require(margin >= 0, "отрицательный запас")
    path = dest / f"{stage}_{step}.json"
    require(not path.exists() and not path.is_symlink(), "результат уже существует")
    dest.mkdir(parents=True, exist_ok=True)
    start = time.monotonic()

    def expired(*_):
        raise TimeoutError("QUAD_STOP")

    def ready():
        if stop is not None and time.time()+margin >= stop:
            raise TimeoutError("QUAD_MARGIN")

    report = None
    try:
        ready()
        if stop is not None:
            signal.signal(signal.SIGALRM, expired)
            signal.setitimer(signal.ITIMER_REAL, max(1.e-6, stop-time.time()))
        t, values, rule, terms, summary, signature = load(root, stage, step)
        report = dict(schema="quad28-night/v1", stage=stage, step=step, model=t["model"]["id"],
                      summary_sha256=signature, mu=t["mu"], degree=7, diagnostic_only=True,
                      accepted=False, coverage_verified=False, storage_nodes=rule[0].tolist(),
                      storage_weights=rule[1].tolist(), trials={}, complete=False, reason="running")
        methods = plans(orders, report)
        report["orders"] = list(methods)
        try:
            report["external_bound"] = phase_tail_bound(t, values, rule)
        except (ValueError, np.linalg.LinAlgError) as exc:
            report["external_bound"] = dict(available=False, number_limit=None, reason=str(exc))
        for key, (nodes, weights) in methods.items():
            ready()
            print(time.time(), stage, step, key, flush=True)
            result = trial(t, values, rule, terms, nodes, weights)
            require(_digest(summary) == signature, "сводка изменилась во время чтения")
            report["trials"][key] = result
            report["seconds"] = time.monotonic()-start
            if len(report["trials"]) == len(methods):
                report.update(complete=True, reason="completed")
            save(path, report)
        return 0
    except TimeoutError as exc:
        if report is not None and _digest(summary) == signature:
            report.update(complete=False, reason=str(exc), seconds=time.monotonic()-start)
            save(path, report)
        print(str(exc), file=sys.stderr)
        return 75
    finally:
        if stop is not None:
            signal.setitimer(signal.ITIMER_REAL, 0.)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("stage")
    parser.add_argument("step", type=int)
    parser.add_argument("orders", help="порядки через запятую либо @/абсолютный/путь/result.toml")
    parser.add_argument("dest", type=Path)
    sys.exit(run(**vars(parser.parse_args())))
