"""Подписанные таблицы переходов на двух фиксированных входах. Только в слоте."""

import json
import time
from pathlib import Path

import numpy as np
from cross_read import RELEASE, point
from dependency import batch, digest, folder
from field_exchange import _lines, _load, acoustic_exchange
from qcl_negf_results.modular_phase_drift import _moments
from qcl_negf_results.modular_phase_run import _arrays

SHA = {
    "s": "2c0754f533929420ba16d852d4f6adf915bb9d317807eb2017ed8f6338ff5d9d",
    "m": "3b4238e38db3a478b6d23d1f7f1bc64d329d7d1e13fe1b9bce3b79b19b12841f",
}


def moments(x, _):
    return {
        "L": x["L"],
        "P": x["P"],
        "Pn": x["P"] * x["used_n"],
        "Lp": x["L"] * x["used_p"],
    }


def measure(stage, lines, data, witness):
    axes = data["z"]["axes"]
    w = data["rule"][1]
    row = data["records"][stage]["checks"][0]
    x = _arrays(data["batch"] / stage / "step_1", row, lines[0].shape)
    m = _moments(x, x, axes, w, moments, profiles=("L", "P"))
    del x
    assert abs(m["total"]["L"] - row["metrics"]["I"]) < 1e-11
    k = data["terms"]["acoustic"]
    tables = {}
    for pair in ("LP", "LL", "PL", "PP", "test"):
        assert time.time() < 1798546500
        print(stage, pair, time.time(), flush=True)
        a, b = lines
        if pair == "test":
            mask = (np.arange(len(w)) % 2).astype(float)
            z = mask * b * 0.01 - (1 - mask) * a * 0.01
            a, b = a + z, b - z
        else:
            a, b = [lines[int(i == "P")] for i in pair]
        f = acoustic_exchange(k, a, b, axes, data["rule"])
        assert min(f["up"].min(), f["down"].min(), f["onsite"].min()) >= 0
        tables[pair] = {key: f[key].tolist() for key in ("up", "down", "onsite")}
        if pair == "LP":
            np.testing.assert_allclose(
                f["incoming"],
                witness["overlap"]["net_by_phase_A_cm2"],
                rtol=0,
                atol=1e-9,
            )
            assert witness["aligned"]["net_phase_L1_A_cm2"] == 0
        if pair == "test":

            def flow(tag):
                return np.asarray(tables[tag]["up"]) + np.asarray(tables[tag]["down"])

            left, right = 1 - 0.01 * (1 - mask), 0.01 * mask
            pred = sum(
                np.outer(u, v) * flow(i + j)
                for i, u in zip("LP", (left, right))
                for j, v in zip("LP", (1 - left, 1 - right))
            )
            np.testing.assert_allclose(pred, flow("test"), atol=1e-9, rtol=0)
        Path("result", stage + "-" + pair + ".json").write_text(
            json.dumps(tables[pair], allow_nan=False)
        )
    return {
        "weights": w.tolist(),
        "moments": m,
        "tables": tables,
        "original": witness,
        "summary": data["origin"][stage],
    }


def main(label):
    src = "cross2e" + label
    assert digest(folder(src) / "result/point.json") == SHA[label]
    old = point(src)
    assert (old["app"], old["versions"]["core_revision"]) == RELEASE
    assert old["versions"]["tree_verified"] and old["mV"] == 0.5734375
    k = point("laf1k" + label, "kernel")
    data = _load(batch("laf1r" + label + "ox"), "overlap", k)
    assert data["origin"] == old["sources"]["overlap"]
    result = {
        "accepted": False,
        "diagnostic_only": True,
        "app": old["app"],
        "versions": old["versions"],
        "model": old["model"],
        "source": SHA[label],
        "origin": data["origin"],
        "stages": {},
    }
    for stage, lines in _lines(data).items():
        witness = old["input_stage_operator"]["overlap"][stage]
        result["stages"][stage] = measure(stage, lines, data, witness)
    assert digest(data["batch"] / "receipt.sha256") == data["origin"]["receipt"]
    result["verified"] = True
    Path("result/point.json").write_text(
        json.dumps(result, sort_keys=True, allow_nan=False)
    )


if __name__ == "__main__":
    main(Path("controls").read_text().strip())
