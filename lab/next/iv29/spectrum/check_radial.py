"""Независимый интеграл Ферми по площади одного диска с конечной отсечкой."""
import copy
import hashlib
import json
import math
from pathlib import Path
import sys
import tomllib

HERE = Path(__file__).resolve().parent
REFERENCE = tomllib.loads((HERE/"reference.toml").read_text())


def require(test, name):
    if not test:
        raise ValueError(name)


def same(x, y, name, rel=3.e-12):
    require(math.isfinite(x) and math.isfinite(y) and math.isclose(x, y, rel_tol=rel), name)


def check(data):
    require(data["schema"] == "iv29-radial/v1" and all(data[k] == REFERENCE[k]
            for k in ("application", "solver", "tree")), "software")
    for key, name in (("base", "modular-140K.toml"), ("profile", "phases-140K.toml")):
        require(data[key] == REFERENCE["input_sha256"]["examples/v843-spectrum/"+name], key)
    require(data["mass_ratio"] == .067 and data["spin"] == 2 and data["temperature_K"] == 140
            and data["cutoff_nm_inv"] == .6 and not data["active_channels"], "problem")
    edges = [(i/6)**2 for i in (0, 1, 3, 5, 6)]
    require(data["edges"] == edges, "panels")
    # Те же значения СИ, что в domain/constants.jl. Энергия в мэВ.
    e = 1.602176634e-19
    kT = 1.380649e-23*140/e*1e3
    maximum = (1.054571817e-34*.6e9)**2/(2*.067*9.1093837139e-31)/e*1e3
    area = .6**2/(4*math.pi)
    rows = []
    for order, entry in zip((1, 2, 4, 8, 16), data["rows"], strict=True):
        k, weights = entry["k_nm_inv"], entry["weights_nm_inv2"]
        require(entry["order"] == order and len(k) == len(weights) == 4*order, "size")
        same(entry["tolerance_nm"], 16*sys.float_info.epsilon*36.16, "geometry tolerance", rel=1.e-14)
        for key, values in [("faces_nm", (0, 4.4, 7.525, 10.65, 11.74, 18.39, 20.67, 24.91, 29.15, 30.06, 33.11, 36.16)),
                            ("interfaces_nm", (0, 4.4, 10.65, 11.74, 18.39, 20.67, 29.15, 30.06))]:
            require(all(abs(a-b) <= entry["tolerance_nm"] for a, b in zip(entry[key], values, strict=True)), key)
        same(entry["kT_meV"], kT, "temperature")
        u = [(v/.6)**2 for v in k]
        require(all(a < b for a,b in zip([0.]+k, k+[.6])) and min(weights) > 0, "positive measure")
        for panel, (a,b) in enumerate(zip(edges, edges[1:])):
            ids = range(order*panel, order*(panel+1))
            require(all(a < u[i] < b for i in ids), "interior")
            for p in range(2*order):
                estimate = math.fsum(weights[i]*((u[i]-a)/(b-a))**p for i in ids)
                same(estimate, area*(b-a)/(p+1), "panel moments")
        for v, energy in zip(u, entry["energy_meV"], strict=True):
            same(energy, maximum*v, "dispersion")
        for offset, sample in zip((-20., -2., 0., 2.), entry["samples"], strict=True):
            same(sample["mu_meV"], offset*kT, "fixed chemical potential")
            for v, val in zip(u, sample["occupations"], strict=True):
                same(val, 1/(math.exp(maximum*v/kT-offset)+1), "occupation")
            sheet = 2.e14*math.fsum(w*f for w, f in zip(weights, sample["occupations"], strict=True))
            same(sheet, sample["sheet_cm2"], "sheet")
            factor = 2.e14*area*kT/maximum
            infinite = factor*math.log1p(math.exp(offset))
            reference = infinite-factor*math.log1p(math.exp(offset-maximum/kT))
            rows.append(dict(order=order, rings=4*order, offset=offset, mu_meV=offset*kT,
                             sheet_cm2=sheet, finite_cm2=reference, ratio=sheet/reference,
                             relative_error=sheet/reference-1, omitted_fraction=1-reference/infinite))
    return dict(rows=rows, kT_meV=kT, cutoff_meV=maximum, diagnostic_only=True, transport=False)


def main(path):
    raw = path.read_bytes()
    data = tomllib.loads(raw.decode())
    result = check(data)
    for key in ("weights_nm_inv2", "k_nm_inv", "mu_meV", "sheet_cm2"):
        changed = copy.deepcopy(data)
        row = changed["rows"][0]
        if key in row:
            row[key][0] *= 1.01
        else:
            row["samples"][0][key] *= 1.01
        try:
            check(changed)
        except ValueError:
            continue
        raise AssertionError(key)
    require(path.read_bytes() == raw, "changed return")
    print(json.dumps(dict(result, sha256=hashlib.sha256(raw).hexdigest(),
                          mutations_rejected=4), indent=2, allow_nan=False))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
