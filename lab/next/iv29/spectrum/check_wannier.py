"""Сверка подпространств пары при общем k=U=0 и одинаковых торцах."""

import hashlib
import itertools
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check as edge
from check import compare, require, vector


def pair(data, count):
    energies = vector(data["energy_meV"], count, "спектр окна")
    require(all(b >= a for a, b in itertools.pairwise(energies)), "порядок уровней")
    amplitudes = []
    for r, s in zip(data["real"], data["imag"], strict=True):
        amplitudes.append([complex(a, b) for a, b in zip(vector(r, count, "Re"),
                                                          vector(s, count, "Im"), strict=True)])
    left, right = amplitudes
    require(all(sum(abs(v)**2 for v in column) <= 1+1e-10 for column in amplitudes),
            "проектор не нормирован")
    weights = [abs(a)**2 + abs(b)**2 for a, b in zip(left, right, strict=True)]
    order = sorted(range(count), key=weights.__getitem__, reverse=True)
    i, j = sorted(order[:2])
    a, b = [abs(v[i])**2 + abs(v[j])**2 for v in amplitudes]
    require(min(a, b) > 0, "проба потеряна")
    c = left[i] * right[i].conjugate() + left[j] * right[j].conjugate()
    # Наименьшая собственная величина 2×2 матрицы перекрытия проекторов.
    coverage = (a + b - math.hypot(a-b, 2*abs(c))) / 2
    require(coverage >= -1e-10, "ошибка перекрытия")
    # Разность центров двух проекций в выбранной паре.
    gap = energies[j] - energies[i]
    detuning = gap * (abs(right[j])**2 / b - abs(left[j])**2 / a)
    return dict(levels=[i+1, j+1], energies_meV=[energies[i], energies[j]], gap_meV=gap,
                detuning_meV=detuning, coverage=coverage, runner_up=weights[order[2]],
                isolated=coverage > 0.5 and weights[order[1]] > weights[order[2]] + 1e-10)


def compare_scan(rows, name, tolerance):
    full, selected = [[row[key] for row in rows] for key in ("BDD", name)]
    voltages = [row["mV"] for row in rows]
    index = min(range(len(rows)), key=lambda i: selected[i]["gap_meV"])
    reference = min(range(len(rows)), key=lambda i: full[i]["gap_meV"])

    def crossings(points):
        signs = [p["detuning_meV"] for p in points]
        return [[a, b] for a, b, x, y in zip(voltages[:-1], voltages[1:], signs[:-1], signs[1:],
                                              strict=True) if x*y <= 0]

    errors = {key: max(abs(s[key]-r[key]) for s, r in zip(selected, full, strict=True))
              for key in ("gap_meV", "detuning_meV")}
    unresolved = [v for v, s, r in zip(voltages, selected, full, strict=True)
                  if not s["isolated"] or not r["isolated"]]
    return dict(min_sample_mV=voltages[index], min_gap_meV=selected[index]["gap_meV"],
                crossing_intervals_mV=crossings(selected), max_difference=errors,
                ambiguous_mV=unresolved, min_coverage=min(p["coverage"] for p in selected),
                consistent=not unresolved and index == reference and 0 < index < len(rows)-1 and
                crossings(selected) == crossings(full) and len(crossings(full)) == 1 and
                max(errors.values()) <= tolerance)


def verify(edges, edges_sha, data):
    edge.check(edges)
    spec = edge.reference()
    edge.provenance(data, spec)
    require(data["edges_sha256"] == edges_sha, "иной вход")
    script = edge.HERE / "wannier.jl"
    require(data["wannier_sha256"] == hashlib.sha256(script.read_bytes()).hexdigest(), "wannier.jl")
    require(data["operation"] == "linked_modular_hamiltonian/open" and
            data["offsets"] == list(range(-4, 5)), "границы цепи")
    p = data["passport"]
    nz = sum(p["cells"])
    require(nz in (576, 1152), "сетка z")
    row = next(r for r in edges["rows"] if sum(r["cells"]) == nz)
    edge.passport(p, row["cells"], spec, endpoint=True)
    for key in ("faces_nm", "interfaces_nm", "required_faces_nm", "mass_z", "mass_parallel",
                "band_meV", "E0_eV", "L0_m"):
        require(p[key] == row[key], f"{key} изменён")
    require(0 <= data["nested_error"] <= 1e-9, "вложенность")
    phases = data["frames"][0]["phases"]
    for frame, modes in zip(data["frames"], (5, 8), strict=True):
        require(frame["modes"] == modes and frame["rank"] == 9*modes and
                frame["tails"] == 8 and frame["nested"] == (5 if modes == 8 else 0)
                and frame["phases"] == phases and phases in (19, 39), "план Ванье")
        require(0 < frame["required_bytes"] <= frame["max_bytes"] == 2*1024**3, "бюджет")
        gaps = vector(frame["gaps_meV"], 1 if modes == 5 else 2, "зазоры")
        require(min(gaps) > 0 and frame["overlap"] > 0 and frame["singular"] > 0 and
                0 <= frame["lost"] <= 1 and 0 <= frame["orthogonality"] <= 128*sys.float_info.epsilon*nz*9,
                "потеря ранга")
    rows = []
    for sample, h in zip(data["scan"], range(44, 77), strict=True):
        mv = h * 0.5734375 / 2
        require(sample["half_index"] == h and sample["voltage_mV"] == mv, "напряжение")
        compare([sample["scaled_voltage"] * p["E0_eV"] * 1e3], [mv], 1e-12, "единицы")
        a, b = vector(sample["centroid_periods"], 2, "локализация")
        require(0 < a < 1 < b < 2, "выбраны другие периоды")
        rows.append(dict(mV=mv, centroid_periods=[a, b], BDD=pair(sample["BDD"], 36),
                         W5=pair(sample["W5"], 45), W8=pair(sample["W8"], 72)))
    summary = {k: compare_scan(rows, k, spec["tolerance_meV"]) for k in ("BDD", "W5", "W8")}
    return dict(nz=nz, phases=phases, scope="open chain, probes (0,1) and (+1,2), k=U=0",
                summary=summary, rows=rows)


if __name__ == "__main__":
    edge_path, result_path = map(Path, sys.argv[1:])
    report, sha = edge.read(result_path)
    print(json.dumps(dict(sha256=sha, **verify(*edge.read(edge_path), report)),
                     allow_nan=False, indent=2))
