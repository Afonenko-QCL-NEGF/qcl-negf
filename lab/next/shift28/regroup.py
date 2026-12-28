"""Перегруппировка сохранённых Z₅ на одинаковых 15 энергиях. Только для слота.

Входы 9926, 9927, 9929, 9930. Для каждого входа сохраняются L, P, n, p,
узлы, общие веса и токи. Меняется только ширина блока усреднения.
"""
from pathlib import Path
import hashlib
import json
import math
import sys
import tomllib

import numpy as np


REVISION = "63b2998db02d1107082a6f09892c96da59152ab1"
DEVICE = "b38eead7c664ac861e483fa300512caa7a71f4028478cb0f1b5614a24a629725"
FACES = np.array([0., 4.4, 10.65, 11.74, 18.39, 20.67, 29.15, 30.06, 36.16])


def require(ok, label):
    if not ok:
        raise ValueError(label)


def checked(path, expected):
    require(path.is_file() and not path.is_symlink(), str(path))
    with path.open("rb") as f:
        require(hashlib.file_digest(f, "sha256").hexdigest() == expected, str(path))
    return path


def close(x, y, label, atol=1e-10):
    require(np.allclose(x, y, rtol=2e-10, atol=atol), label)


def grouped(energy, weights, lines, width):
    """Мощности в Вт/см². Ток и непрерывность в А/см². Здесь поле равно нулю."""
    size = energy.size
    require(width > 0 and size % width == 0 and weights.ndim == 1, "invalid blocking")
    bins = size//width
    def average(x):
        return x.reshape(x.shape[0], bins, width, -1).mean(axis=2)
    def rate(x):
        return np.einsum("zek,k->e", x, weights)

    center = energy.reshape(bins, width).mean(axis=1)
    left, right = lines["face_current"][[0, -1]]
    delta_j = (right-left) @ weights
    boundary = delta_j.reshape(bins, width).sum(axis=1)
    L, P = lines["L"], lines["P"]
    lm, pm = average(L), average(P)
    report = {}
    for kind in ("used", "fresh"):
        n, p = lines[kind+"_n"], lines[kind+"_p"]
        product = n*P-p*L
        before = rate(product)
        after = average(n)*pm-average(p)*lm
        mean = width*rate(after)
        cov = width*(average(product)-after)
        dc = rate(cov)
        close(dc, before.reshape(bins, width).sum(axis=1)-mean, "covariance", 1e-7)
        phase_power = float(energy @ before)
        mean_power = float(center @ mean)
        ring = -np.einsum("zek,e,k->k", cov, center, weights)
        offset = float((energy-np.repeat(center, width)) @ before)
        close(mean_power-phase_power, ring.sum()-offset, "first moment identity", 2e-9)
        report[kind] = dict(B0=mean_power, Bphi=phase_power, offset=offset,
                            minus_cov=float(ring.sum()), by_ring=ring.tolist())
        if kind == "used":
            # Обратное неравенство треугольника, сумма по энергиям без
            # компенсации знака. Величина phase_L1 не зависит от блоков.
            resolved = float(np.abs(delta_j-before).sum())
            projected = float(np.abs(boundary-mean).sum())
            missing = float(np.abs(dc).sum())
            require(abs(projected-missing) <= resolved+2e-7, "continuity bound")
            report.update(phase_L1=resolved, mean_L1=projected, cov_L1=missing)
    return report


def analyze(folder, key, spec):
    root = folder/("d1"+key)
    require(not root.is_symlink(), "unexpected path")
    def path(name):
        return root/("result/"+name).replace("/", chr(92))
    suite = tomllib.loads(checked(path("suite.toml"), spec["suite"]).read_text())
    require(suite["receipt"] == spec["receipt"] and suite["revision"] == REVISION,
            "wrong archive revision")
    rec = checked(path("batch/receipt.sha256"), spec["receipt"])
    require(spec["summary"]+"  Z/summary.toml" in rec.read_text().splitlines(), "unsigned stage")
    summary = checked(path("batch/Z/summary.toml"), spec["summary"])
    t = tomllib.loads(summary.read_text())
    cfg, a, passport = t["configuration"], t["axes"], t["passport"]
    rule = t["operator"]["rule"]
    count = int(key[-1])
    sub = int(key[-2])
    require(t["process"] == "completed" and t["diagnostic_only"] and not t["shift"]
            and t["versions"]["core_revision"] == REVISION and t["mode_endian"] == "little"
            and passport["device_sha256"] == DEVICE and passport["lattice_K"] == 140
            and t["model"]["id"] == spec["id"] and cfg["lo_steps"] == 64
            and a["nz"] == 11 and a["nk"] == 4 and a["spin"] == 2
            and count*sub == 15 and len(t["checks"]) == 5, "unexpected physical input")
    for x, y in ((np.asarray(a["faces_nm"])[np.cumsum([0]+cfg["cells"])], FACES),
                 (passport["interfaces_nm"], FACES[:-1]), (passport["required_faces_nm"], FACES)):
        require(np.max(np.abs(x-y)) <= passport["tolerance_nm"], "material interface")
    close(rule["nodes"], (np.arange(count)+.5)/count-.5, "midpoints", 1e-15)
    close(rule["weights"], np.full(count, 1/count), "equal weights", 1e-15)
    en = np.asarray(a["en"])[:, None] + np.asarray(rule["nodes"])*a["step"]
    spacing = a["step"]/count
    energy = en.ravel()*a["energy_scale_eV"]
    centers = np.asarray(passport["energy_meV"])*1e-3
    expected = centers[:, None]+((np.arange(15)+.5)/15-.5)*.0367/64
    require(np.max(np.abs(energy-expected.ravel())) < 1e-13, "shifted energy axis")
    weight = np.asarray(a["wk"])*a["spin"]*spacing*a["current_scale"]/(2*np.pi)
    rows = t["checks"][-1]
    require(rows["i"] == 5 and a["ne"] == sub*len(centers), "stage index")
    lines = {}
    for name in ("L", "P", "used_n", "used_p", "fresh_n", "fresh_p", "face_current"):
        desc = rows["files"][name]
        f = checked(path("batch/Z/step_5/"+name+".bin"), desc["sha256"])
        shape = [11+int(name == "face_current"), a["ne"], 4, count]
        require(desc["shape"] == shape and desc["element"] == "Float64"
                and f.stat().st_size == math.prod(shape)*8, "wrong array")
        x = np.memmap(f, mode="r", dtype="<f8", shape=tuple(shape), order="F")
        require(np.isfinite(x).all(), "nonfinite")
        lines[name] = x.transpose(0, 1, 3, 2).reshape(shape[0], -1, 4)
    profile = np.einsum("zek,k->z", lines["L"], weight)/a["current_scale"]/a["target_dimless"]
    close(profile, rows["profile"], "density", 1e-11)
    close(np.einsum("zek,k->z", lines["face_current"], weight), rows["current"], "faces", 1e-7)
    result = {str(n): grouped(energy, weight, lines, n) for n in (1, 3, 5, 15)}
    native = result[str(count)]
    close(native["mean_L1"], rows["metrics"]["continuity_L1"], "native continuity", 1e-7)
    close(native["phase_L1"], rows["energy"]["balance"]["continuity_L1"], "phase continuity", 1e-7)
    for k in ("used", "fresh"):
        close(native[k]["B0"], rows["metrics"]["field_plus_"+k], "native power", 2e-9)
        close(native[k]["Bphi"], rows["energy"]["balance"]["field_plus_"+k], "phase power", 2e-9)
    checked(summary, spec["summary"])
    return energy, weight, dict(source=spec, groups=result, sheet=float(profile.sum()))


def effects(a, b):
    """A=(3×5), B=(5×3). Две последовательности замен и среднее вкладов."""
    values = {}
    for metric in ("used", "fresh", "mean_L1"):
        def get(run, width):
            row = run["groups"][str(width)]
            return row[metric] if metric == "mean_L1" else row[metric]["B0"]
        a5, a3 = get(a, 5), get(a, 3)
        b5, b3 = get(b, 5), get(b, 3)
        group = ((a3-a5)+(b3-b5))/2
        state = ((b5-a5)+(b3-a3))/2
        close(group+state, b3-a5, "paired attribution", 1e-14)
        values[metric] = dict(total=b3-a5, group_A=a3-a5, group_B=b3-b5,
                              state_5=b5-a5, state_3=b3-a3, group=group, state=state,
                              interaction=(b3-b5)-(a3-a5))
    return values


def main():
    book = json.loads(Path(sys.argv[1]).read_text())
    folder = Path(sys.argv[2])
    output = dict(diagnostic_only=True, accepted=False, records={}, effects={})
    for model in ("s3", "m6"):
        a, b = model+"35", model+"53"
        en, w, left = analyze(folder, a, book[a])
        other, v, right = analyze(folder, b, book[b])
        require(np.max(abs(en-other)) < 1e-13, "unequal energies")
        close(w, v, "different measure")
        output["records"].update({a: left, b: right})
        output["effects"][model] = effects(left, right)
    with Path(sys.argv[3]).open("x") as f:
        json.dump(output, f, allow_nan=False, indent=2)


if __name__ == "__main__":
    main()
