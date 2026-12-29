"""Доказательства по неизменным данным Solver, без повторной сборки БДД."""

import hashlib
import itertools
import json
import math
import sys
import tomllib
from pathlib import Path


HERE = Path(__file__).resolve().parent
REFERENCE_SHA = "e26704691c4a7df3e7425fe02f23f7aed0a7e8c22ed4a78225f2001afdc5d7d2"


def require(ok, name):
    if not ok:
        raise ValueError(name)


def read(path):
    data = path.read_bytes()
    return tomllib.loads(data.decode()), hashlib.sha256(data).hexdigest()


def reference():
    doc, digest = read(HERE / "reference.toml")
    require(digest == REFERENCE_SHA, "reference.toml")
    return doc


def provenance(report, spec):
    fields = ("schema", "application", "solver", "tree", "runner_src_sha256", "solver_src_sha256",
              "input_sha256", "archive_sha256", "tolerance_meV", "crosscheck_meV")
    for field in fields:
        require(report[field] == spec[field], field)
    require(report["reference_sha256"] == REFERENCE_SHA, "reference_sha256")
    script = hashlib.sha256((HERE / "edges.jl").read_bytes()).hexdigest()
    require(report["script_sha256"] == script, "script_sha256")
    require(report["active_channels"] == [] and report["U_meV"] == report["k_nm_inv"] == 0,
            "изменены каналы, U или k")


def vector(values, size, name):
    require(len(values) == size and all(type(x) in (float, int) and math.isfinite(x)
                                        for x in values), name)
    return values


def compare(values, expected, tolerance, name):
    vector(values, len(expected), name)
    delta = max(abs(a - b) for a, b in zip(values, expected, strict=True))
    require(delta <= tolerance, f"{name}, отклонение {delta} > {tolerance}")
    return delta


def passport(row, cells, spec, endpoint=False):
    require(row["cells"] == cells, "разбиение слоёв")
    require(row["lattice_K"] == row["lo_K"] == 140 and row["lo_meV"] == 36.7, "T или LO")
    require(row["sheet_cm2"] == 3.25e10 and row["spin"] == 2, "лист или спин")
    require(row["voltage_per_period_V"] == row["Eref_eV"] == 0, "исходный потенциал")
    hashes = spec["input_sha256"]
    for field, name in (("device", "dupont-v843.yaml"), ("study", "zero-140K.yaml")):
        require(row[f"{field}_sha256"] == hashes[f"examples/v843-spectrum/{name}"], name)
    layers = spec["layers_nm"]
    edges = list(itertools.accumulate(layers, initial=0.0))
    tol = 16 * sys.float_info.epsilon * edges[-1]
    require(math.isclose(row["tolerance_nm"], tol, rel_tol=1e-14)
            and 0 <= row["error_nm"] <= row["tolerance_nm"], "допуск геометрии")
    compare([row["donor_center_nm"], row["donor_centroid_nm"]], [2.2, 2.2], tol, "центр Si")
    compare(row["interfaces_nm"], edges[:-1], tol, "шов и гетерограницы")
    compare(row["required_faces_nm"], edges, tol, "слои")
    faces = [edges[i] + j * layers[i] / n for i, n in enumerate(cells)
             for j in range(n)] + [edges[-1]]
    error = compare(row["faces_nm"], faces, tol, "грани сетки")
    n = sum(cells)
    centres = vector(row["centres_nm"], n, "центры")
    widths = vector(row["widths_nm"], n, "ширины")
    for offset, sign in ((0, -1), (1, 1)):
        actual = [x + sign * w / 2 for x, w in zip(centres, widths, strict=True)]
        error = max(error, compare(actual, faces[offset:offset+n], tol, "восстановленные грани"))
    for name, barrier, well in (("mass_z", 0.08775, 0.067), ("mass_parallel", 0.08775, 0.067),
                                ("band_meV", 217.5, 0.0)):
        expected = [well if i % 2 else barrier for i, m in enumerate(cells) for _ in range(m)]
        compare(row[name], expected, 16 * sys.float_info.epsilon * barrier, name)
    method = "annular" if endpoint else "gauss_k_squared"
    require(row["radial_method"] == method and len(row["k_nm_inv"]) == 4 and
            (row["k_nm_inv"][0] == 0) == endpoint, "радиальная ось")
    return error


def eigensystem(row, nz, tolerance):
    energies = vector(row["edges_meV"], 4, "края")
    require(all(b > a for a, b in itertools.pairwise(energies)), "порядок краёв")
    d = vector(row["diagonal_meV"], nz, "диагональ")
    t = vector(row["links_meV"], nz, "связи")
    require(max(t) < 0, "знак связи")
    vectors = row["vectors"]
    require(len(vectors) == 4, "число векторов")
    worst = 0.0
    for j, (e, v) in enumerate(zip(energies, vectors, strict=True)):
        vector(v, nz, "собственный вектор")
        for k, u in enumerate(vectors[:j+1]):
            dot = math.fsum(a * b for a, b in zip(u, v, strict=True))
            require(abs(dot - int(j == k)) < 1e-10, "ортонормировка")
        # Действие возвращённой матрицы, включая связь последней ячейки с первой.
        residual = math.hypot(*((d[i]-e) * v[i] + t[i-1] * v[i-1] + t[i] * v[(i+1) % nz]
                                for i in range(nz)))
        require(residual <= tolerance, f"невязка пары {j+1}, {residual} мэВ")
        worst = max(worst, residual)
    return energies, worst


def check(report):
    spec = reference()
    provenance(report, spec)
    require(report["operation"] == "build_bdd_hamiltonian/periodic" and report["phase_rad"] == 0,
            "оператор или фаза")
    grids = [spec["v1_cells"]] + [[m * n for m in spec["fine_cells"]] for n in spec["factors"]]
    result = []
    tol, cross = spec["tolerance_meV"], spec["crosscheck_meV"]
    for row, cells in zip(report["rows"], grids, strict=True):
        nz = sum(cells)
        geometry = passport(row, cells, spec)
        e, residual = eigensystem(row, nz, cross)
        gaps = [e[j] - e[0] for j in (1, 3)]
        if nz == 11:
            require(gaps[0] < 8.34 and gaps[1] < 41.10, "вариационные границы 11")
            archived = None
        else:
            archived = compare(e, spec["reference_meV"][str(nz)], cross, "эталон той же сетки")
        errors = [a-b for a, b in zip(e, spec["continuum_meV"], strict=True)]
        step = None if not result else max(abs(a-b) for a, b in
                                            zip(e, result[-1]["edges_meV"], strict=True))
        result.append(dict(nz=nz, edges_meV=e, gaps_21_41_meV=gaps, errors_meV=errors,
                           residual_meV=residual, archive_error_meV=archived, faces_error_nm=geometry,
                           change_meV=step, continuum_pass=max(map(abs, errors)) <= tol,
                           refinement_pass=step is not None and step <= tol))
    return dict(tolerance_meV=tol, rows=result, scope="V843, periodic BDD, k=U=θ=0, no scattering")


if __name__ == "__main__":
    path, = sys.argv[1:]
    report, sha = read(Path(path))
    print(json.dumps(dict(sha256=sha, **check(report)), allow_nan=False, indent=2))
