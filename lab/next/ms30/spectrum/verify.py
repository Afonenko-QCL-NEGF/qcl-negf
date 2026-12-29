"""Независимый выбор пары и сверка среднего квадрата матричного элемента LO."""

import hashlib
import itertools
import json
import math
import re
import sys
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT / "lab/next/iv29/spectrum"))
from check import REFERENCE_SHA, compare, passport, read, reference, require, vector
from check_wannier import compare_scan, pair

MODES = (5, 8, 11, 14, 17)
NAMES = ("BDD", *(f"W{m}" for m in MODES))
AT = (52, 54, 70)
FILES = ("lab/next/iv29/spectrum/edges.jl", "lab/next/iv29/spectrum/wannier.jl",
         "lab/next/ms30/spectrum/scan.jl", "runner/Project.toml", "runner/Manifest.toml")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def software(app):
    require(re.fullmatch("[0-9a-f]{40}", app), "ревизия приложения")
    manifest = tomllib.loads((ROOT / "runner/Manifest.toml").read_text())
    project = tomllib.loads((ROOT / "runner/Project.toml").read_text())
    core, = manifest["deps"]["QCLNEGF"]
    src = project["sources"]["QCLNEGF"]
    require(src["rev"] == core["repo-rev"] and src["url"] == core["repo-url"], "привязка Pkg")
    return dict(application=app, solver=src["rev"], tree=core["git-tree-sha1"])


def check_origin(data, app, spec):
    sw = software(app)
    v = data["versions"]
    require(data["schema"] == "ms30-spectrum/v1" and data["application"] == app and
            data["active_channels"] == [] and data["U_meV"] == 0 and
            data["offsets"] == list(range(-4, 5)), "операция")
    require(v["core_revision"] == sw["solver"] and v["core_git_tree_sha1"] == sw["tree"] and
            v["tree_verified"] is True and v["runner"].get("commit", app) == app, "Solver, Runner")
    require(data["reference_sha256"] == REFERENCE_SHA and data["input_sha256"] == spec["input_sha256"]
            and all(digest(ROOT / p) == s for p, s in spec["input_sha256"].items()), "паспорт")
    require(data["files_sha256"] == {p: digest(ROOT / p) for p in FILES}, "источники")
    root = ROOT / "runner/src"
    entries = sorted(f"{p.relative_to(root).as_posix()} {digest(p)}\n"
                     for p in root.rglob("*") if p.is_file())
    require(data["runner_src_sha256"] == hashlib.sha256("".join(entries).encode()).hexdigest(),
            "Runner src")
    return sw


def axes(row, cells, order, spec):
    # Проверка граней, швов, материалов и единиц из прежнего контроля.
    # Там обрабатываются только четыре радиуса. Здесь дополнительно
    # проверяем всю ось и моменты Гаусса каждой панели.
    k = vector(row["k_nm_inv"], 4*order, "ось k")
    weights = vector(row["radial_weights"], 4*order, "веса k")
    error = passport(dict(row, k_nm_inv=k[::order]), cells, spec)
    require(row["E0_eV"] == .1 and row["L0_m"] == 1.e-8 and min(weights) > 0 and
            all(a < b for a, b in itertools.pairwise(k)), "единицы и мера")
    edges = [(x/6)**2 for x in (0, 1, 3, 5, 6)]
    for j, (a, b) in enumerate(itertools.pairwise(edges)):
        ids = range(j*order, (j+1)*order)
        x = [((k[i]/.6)**2 - a)/(b-a) for i in ids]
        require(all(0 < t < 1 for t in x), "выход за панель")
        for n in range(2*order):
            estimate = math.fsum(weights[i]*t**n for i, t in zip(ids, x, strict=True))
            expected = 6**2*(b-a)/(4*math.pi*(n+1))
            require(math.isclose(estimate, expected, rel_tol=5.e-13), "момент панели")
    return error


def covariance(source, p, spec):
    src = source["passport"]
    axes(src, spec["v1_cells"], 1, spec)
    require(all(any(abs(z-t) <= p["tolerance_nm"] for t in p["faces_nm"]) for z in src["faces_nm"]),
            "потеря грани источника")
    require(source["probe"] == "LO" and source["q_nm_inv"] == .1 and
            source["solver_unit"] == "E0^2 L0^2" and source["half_indices"] == list(AT) and
            math.isclose(source["screening_nm_inv"], .032326819927913905, rel_tol=1.e-12),
            "параметры LO")
    rate = math.hypot(source["q_nm_inv"], source["screening_nm_inv"])
    # Корреляция до множителей Бозе, без усреднения по q. Проверка
    # нормировки по константам паспорта в СИ, длина затухания в нм.
    e, eps = 1.602176634e-19, 8.8541878128e-12
    c0 = e**2*(.0367*e)*(1/10.9-1/12.9)/(4*eps*(rate*1e9)*(.1*e*1.e-8)**2)
    require(math.isclose(source["diagonal"], c0, rel_tol=1.e-12), "нормировка LO")
    x = src["centres_nm"]
    return [[c0*math.exp(-rate*abs(a-b)) for b in x] for a in x]


def vertex(v, selected, cov):
    require(v["levels"] == selected["levels"], "вершина на другой паре")
    n = len(cov)
    amplitudes = [complex(x, y) for x, y in zip(vector(v["real"], n*9, "Re β"),
                                                vector(v["imag"], n*9, "Im β"), strict=True)]
    require(abs(sum(amplitudes)) <= 1.e-10 and math.fsum(map(abs, amplitudes)) <= 1 + 1.e-10,
            "нормировка или ортогональность состояний")
    diagonal = cov[0][0]*math.fsum(abs(z)**2 for z in amplitudes)
    full = math.fsum((amplitudes[m+i].conjugate()*cov[i][j]*amplitudes[m+j]).real
                     for m in range(0, 9*n, n) for i in range(n) for j in range(n))
    for key, value in (("full", full), ("diagonal", diagonal)):
        require(v[key] >= 0 and math.isclose(v[key], value, rel_tol=2.e-11, abs_tol=1.e-24), key)
    return dict(full=full, diagonal=diagonal)


def check_frames(frames, nz, phases, tails):
    for i, (frame, modes) in enumerate(zip(frames, MODES, strict=True)):
        require(frame["modes"] == modes and frame["rank"] == 9*modes and
                frame["tails"] == tails and frame["phases"] == phases and
                frame["nested"] == (5 if i else 0), "рама")
        require(0 < frame["required_bytes"] <= frame["max_bytes"] == 2*1024**3, "бюджет")
        gaps = vector(frame["gaps_meV"], 2 if i else 1, "щели")
        require(min(gaps) > 0 and 0 < frame["overlap"] <= 1+1e-10 and
                0 < frame["singular"] <= 1+1e-10 and 0 <= frame["lost"] <= 1 and
                0 <= frame["orthogonality"] <= 128*sys.float_info.epsilon*nz*9, "ранг")
        require(0 <= frame["W5_loss"] <= 1.e-9 and
                0 <= frame["previous_loss"] <= math.sqrt(9*modes) and
                (i >= 2 or frame["previous_loss"] == frame["W5_loss"]), "вложенность")


def verify(data, app, nz, phases, tails, panel=0):
    spec = reference()
    sw = check_origin(data, app, spec)
    require(nz in (576, 1152) and phases in (19, 39) and tails in (1, 4, 8) and
            panel in range(5) and data["panel"] == panel, "параметры задания")
    p = data["passport"]
    error = axes(p, [n*(nz//144) for n in spec["fine_cells"]], 4 if panel else 1, spec)
    C = covariance(data["source"], p, spec)
    check_frames(data["frames"], nz, phases, tails)
    first = max(0, panel - 1)*4 + 1
    results = []
    for ring, i in zip(data["rings"], range(first, first+4), strict=True):
        require(ring["index"] == i, "другой радиус")
        k = p["k_nm_inv"][i-1]
        e0 = (1.054571817e-34*k*1.e9)**2/(2*9.1093837139e-31*1.602176634e-19)*1e3
        compare(ring["kinetic_meV"], [e0/m for m in p["mass_parallel"]], 1.e-7, "H(k)−H(0)")
        rows = []
        for sample, h in zip(ring["scan"], range(44, 77), strict=True):
            mv = h*.5734375/2
            require(sample["half_index"] == h and sample["voltage_mV"] == mv, "поле")
            compare([sample["scaled_voltage"]*p["E0_eV"]*1.e3], [mv], 1.e-12, "единицы")
            a, b = vector(sample["centroid_periods"], 2, "локализация")
            require(0 < a < 1 < b < 2, "периоды")
            row = dict(mV=mv)
            for name, count in zip(NAMES, (36, *(9*m for m in MODES)), strict=True):
                row[name] = pair(sample[name], count)
                require(("vertex" in sample[name]) == (h in AT), "опора LO")
                if h in AT:
                    row[name]["vertex"] = vertex(sample[name]["vertex"], row[name], C)
            rows.append(row)
        summary = {k: compare_scan(rows, k, spec["tolerance_meV"]) for k in NAMES}
        results.append(dict(index=i, k_nm_inv=k, weight=p["radial_weights"][i-1],
                            summary=summary, rows=rows))
    return dict(schema="ms30-spectrum-verified/v1", **sw, nz=nz, phases=phases, tails=tails,
                panel=panel, faces_error_nm=error, frames=data["frames"], rings=results,
                sequential_nested=all(f["previous_loss"] <= 1.e-9 for f in data["frames"]),
                tolerance_meV=spec["tolerance_meV"], diagnostic_only=True, transport=False)


if __name__ == "__main__":
    application, path, *args = sys.argv[1:]
    report, sha = read(Path(path))
    verified = verify(report, application, *map(int, args))
    print(json.dumps(dict(sha256=sha, **verified), allow_nan=False, separators=(",", ":")))
