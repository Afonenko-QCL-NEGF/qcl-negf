"""Проверка заранее заданных сравнений. Формат и граница вывода в docs/grid-check.md."""

import argparse
import hashlib
import json
import math
import re
import sys
import tomllib
from pathlib import Path


PLAN = "qcl-grid-plan/v1"
CHECK = "qcl-grid-check/v1"
EDGES = [0., 4.4, 10.65, 11.74, 18.39, 20.67, 29.15, 30.06, 36.16]
MAIN = {"coordinates", "rings", "kmax_nm_inv", "lo_steps", "energy_lo_min",
        "energy_lo_max", "bdd_periods", "subcentres", "la_angles", "la_order"}
WANNIER = {"wannier_modes", "bloch_phases", "tails"}
AXES = MAIN | WANNIER | {"fixed_phase_nodes", "impurity_order", "angles"}
UNITS = {"current": "A/cm^2", "spread": "A/cm^2", "number": "1", "rP": "1",
         "wn": "1", "wp": "1", "power": "W/cm^2"}
CONTROLS = {"spectrum", "physical_sources", "spatial_covariance", "radial_groups",
            "la_transfer", "energy_quadrature", "peaks_and_mass", "channels",
            "independent_restart", "error_budget"}
V843 = {"bdd_576_1152", "wannier_5_8_11_14_17", "rings_4_8_16_32", "cutoff_06_08",
        "la_16_32_64_128", "la_order_16_32", "aligned_overlap", "energy_64_128_192_256",
        "window_edges", "periods_9_13_17", "phase_nodes", "source_mesh"}


def cases(axes):
    runs = {k: {k} for k in axes}
    runs.update(base=set(), joint=set(axes), e_k={"lo_steps", "rings"},
                k_la={"rings", "la_angles"})
    if "wannier_modes" in axes:
        runs["z_rank"] = {"coordinates", "wannier_modes"}
    return runs


def require(ok, label):
    if not ok:
        raise ValueError(label)


def fields(obj, keys, label):
    require(type(obj) is dict and obj.keys() == set(keys), f"Неполный или лишний набор полей {label}")


def number(n):
    return type(n) in (float, int) and math.isfinite(n)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def valid_hash(value, length=64):
    require(isinstance(value, str) and re.fullmatch(f"[0-9a-f]{{{length}}}", value),
            f"Нужен полный хеш длины {length}")


def unique(items):
    result = {}
    for key, value in items:
        require(key not in result, f"Повторный ключ {key}")
        result[key] = value
    return result


def finite_tree(value):
    if type(value) is float:
        require(math.isfinite(value), "Нечисловое или бесконечное значение")
    elif isinstance(value, (list, dict)):
        for v in value.values() if isinstance(value, dict) else value:
            finite_tree(v)
    return value


def load(data):
    return finite_tree(json.loads(data.decode("utf-8"), object_pairs_hook=unique))


def read(root, ref):
    fields(ref, ("path", "sha256"), "ссылки")
    valid_hash(ref["sha256"])
    path = Path(ref["path"])
    require(not path.is_absolute() and ".." not in path.parts, f"Недопустимый путь {path}")
    full = root
    for part in path.parts:
        full /= part
        require(not full.is_symlink(), f"Ссылка вместо файла {path}")
    require(full.is_file(), f"Отсутствует {path}")
    data = full.read_bytes()
    require(digest(data) == ref["sha256"], f"Изменён {path}")
    return data


def required(p):
    model = p["model"]
    axes, controls = MAIN.copy(), CONTROLS.copy()
    if p["device"] == "dupont-v843":
        controls.update(V843)
        if model not in ("S0", "S1", "M5"):
            controls.add("impurity_node_gl64_area24_48_pairs")
    if model != "S0":
        axes.add("angles")
    if p["representation"] == "wannier":
        axes.update(WANNIER)
    if p["quadrature"] == "fixed_phases":
        axes.add("fixed_phase_nodes")
    if "II" in model:
        axes.add("impurity_order")
    if model not in ("S0", "S1", "M5"):
        controls.add("impurity_rule")
    return axes, controls


def validate(p):
    fields(p, ("schema", "device", "model", "representation", "quadrature", "versions",
               "conditions_sha256", "axes", "excluded", "criteria", "inputs", "controls"), PLAN)
    require(p["schema"] == PLAN and isinstance(p["device"], str) and p["device"].strip(),
            "Укажите прибор и схему плана")
    require(re.fullmatch(r"(?:M(?:[5-9]|10)|S[0-5]|(?:S3|M6)II(?:Angle|Area|Pairs))", p["model"]),
            "Нужен транспортный профиль M или S")
    require(p["representation"] == "bdd_coordinates" or
            (p["representation"] == "wannier" and p["model"] in ("S0", "S1", "S2", "S3")
             and p["quadrature"] == "centres"), "Несовместимые базис и профиль")
    require(p["quadrature"] in ("centres", "fixed_phases"), "Неизвестная квадратура")
    fields(p["versions"], ("app", "solver", "tree"), "версий")
    for sha in p["versions"].values():
        valid_hash(sha, 40)
    valid_hash(p["conditions_sha256"])
    axes, controls = required(p)
    fields(p["axes"], axes, "осей")
    fields(p["excluded"], AXES - axes, "исключений")
    for name, why in p["excluded"].items():
        require(isinstance(why, str) and len(why.strip()) >= 12, f"Обоснуйте исключение {name}")
    require(type(p["controls"]) is list and sorted(p["controls"]) == sorted(controls), "Контроли MS29")
    for name, pair in p["axes"].items():
        require(type(pair) is list and len(pair) == 2 and all(number(v) for v in pair)
                and (name == "kmax_nm_inv" or all(type(v) is int for v in pair)), name)
        a, b = pair
        if name == "energy_lo_min":
            require(b < a, name)
        else:
            require(b > a and (a > 0 or name == "tails" and a == 0), name)
        if name in {"bdd_periods", "bloch_phases", "subcentres"}:
            require(a % 2 == b % 2 == 1, name)
    a = p["axes"]
    lo, hi = a["energy_lo_min"][0], a["energy_lo_max"][0]
    require(lo < 0 < hi and hi-lo > 2, "Энергетическое окно")
    require(p["quadrature"] != "fixed_phases" or p["model"] not in ("M9", "M10"),
            "Фазы требуют диагонального профиля")
    require(a.get("angles", [4])[0] >= 4 and 2 <= a["la_order"][0] and a["la_order"][1] <= 128,
            "Углы или квадратура LA")
    if "impurity_order" in axes:
        minimum = 2 if p["model"].endswith("Angle") else 16
        require(minimum <= a["impurity_order"][0] and a["impurity_order"][1] <= 128, "Квадратура II")
    require(a["coordinates"][0] >= 3 and a["rings"][0] >= 2, "Недостаточно узлов")
    require(a["bdd_periods"][0] >= 3 and a["subcentres"][1] <= 15, "Длина цепи или подцентры")
    if "wannier_modes" in axes:
        require(set(a["wannier_modes"]) <= {5, 8, 11, 14, 17}
                and a["wannier_modes"][1] <= a["coordinates"][0]
                and 2*a["tails"][1] < min(a["bloch_phases"][0], a["bdd_periods"][0]),
                "Ранг или хвосты не помещаются на стандартной сетке")
    if "v843" in p["device"].lower():
        require(p["device"] == "dupont-v843" and a["coordinates"][0] > 11 and a["rings"][0] > 4,
                "V843 на 11 ячейках или четырёх кольцах остаётся диагностикой")
        limits = dict(rings=(16, 32), kmax_nm_inv=(.6, .8), lo_steps=(64, 256),
                      bdd_periods=(9, 13), la_angles=(64, 128), la_order=(16, 32))
        if p["model"].endswith(("Area", "Pairs")):
            limits["impurity_order"] = (24, 48)
        for key, (base, control) in limits.items():
            require(a[key][0] >= base and a[key][1] >= control, f"Неполное сравнение V843 {key}")
    fields(p["criteria"], UNITS, "наблюдаемых")
    for key, row in p["criteria"].items():
        fields(row, ("unit", "atol", "rtol"), key)
        x, y = row["atol"], row["rtol"]
        require(row["unit"] == UNITS[key] and number(x) and number(y)
                and x >= 0 and 0 <= y < 1 and (x or y), f"Допуск {key}")
    fields(p["inputs"], cases(axes), "карточек")
    identities = set()
    for name, pair in p["inputs"].items():
        fields(pair, ("input_sha256", "base_sha256"), name)
        for value in pair.values():
            valid_hash(value)
        identity = (pair["input_sha256"], pair["base_sha256"])
        require(identity not in identities, f"Повторный вход {name}")
        identities.add(identity)


def geometry(t, v843):
    p = t["passport"]
    faces, layers, interfaces = (p[k] for k in ("faces_nm", "required_faces_nm", "interfaces_nm"))
    cells = p["cells"]
    require(all(type(x) is int and x > 0 for x in cells) and sum(cells)+1 == len(faces)
            and faces == t["axes"]["faces_nm"] and len(layers) == len(cells)+1
            and all(number(x) for x in faces + layers + interfaces)
            and all(a < b for a, b in zip(faces, faces[1:])), "Геометрия")
    tol = 16 * sys.float_info.epsilon * faces[-1]
    require(number(p["error_nm"]) and number(p["tolerance_nm"])
            and 0 <= p["error_nm"] <= p["tolerance_nm"] <= tol*(1+1e-14)
            and abs(faces[0]) <= tol, "Допуск граней")
    expected = EDGES if v843 else layers
    stops = [sum(cells[:i]) for i in range(len(cells)+1)]
    actual = [faces[i] for i in stops]
    widths = [b-a for a, b in zip(actual, actual[1:])]
    require(t["discretization"]["layers"] == dict(face_indices_zero_based=stops, faces_nm=actual,
            widths_nm=widths, tolerance_nm=p["tolerance_nm"]), "Паспорт ширин слоёв")
    require(len(layers) == len(expected) and all(abs(x-y) <= tol for x, y in zip(expected, layers))
            and all(abs(faces[sum(cells[:i])]-x) <= tol for i, x in enumerate(expected))
            and all(any(abs(x-y) <= tol for y in layers) for x in interfaces), "Грани слоёв")
    if len(layers) == len(EDGES) and all(abs(x-y) <= tol for x, y in zip(layers, EDGES)):
        require(v843, "Проверьте идентификатор V843")
    if v843:
        require(len(interfaces) == 8 and all(abs(x-y) <= tol for x, y in zip(interfaces, EDGES)),
                "Гетерограницы V843")


def observe(t, a, phase):
    require(a["diagnostic_only"] is True and a["physical_validation"] == "pending"
            and t["checks"] and all(r["failures"] == [] for r in t["checks"]), "Отказы Runner")
    if phase:
        require(len(a["steps"]) == len(t["checks"]) and
                all(r["failures"] == [] and r["direct_checks"]["failed"] == []
                    and r["direct_checks"]["disagreements"] == {} for r in a["steps"]),
                "Отказы фазового Analysis")
        m = a["steps"][-1]
        return {k: m["Bphi" if k == "power" else k] for k in UNITS}
    h = a["history"]
    require(a["kind"] == "modular_point" and a["process"] == "completed"
            and all(a[k] == t[k] for k in ("input_sha256", "base_sha256", "versions", "model"))
            and a["author_chain"]["status"] == "checked" and a["diagnostic_failures"] == []
            and h["status"] == "checked" and h["matrix_steps_checked"] == len(t["checks"])
            and len(h.get("earlier_free", [])) == len(t["checks"])-1
            and all(row["diagnostic_failures"] == [] for row in h.get("earlier_free", [])),
            "Неполное чтение или отказы Analysis")
    m = a["metrics"]
    return dict(current=a["mean_current_A_cm2"], number=m["I"], spread=m["spread"],
                wn=m["wn"], wp=m["wp"], rP=m["rP"], power=m["field_plus_fresh"])


def mesh(t):
    p, c, d = (t[k] for k in ("passport", "configuration", "discretization"))
    w, k = p["radial_weights"], p["k_nm_inv"]
    n, cap = c["rings"], c["kmax_nm_inv"]
    require(len(w) == len(k) == n and all(number(x) and x > 0 for x in w)
            and all(number(x) and 0 <= x <= cap*(1 + 64*sys.float_info.epsilon) for x in k) and all(x < y for x, y in zip(k, k[1:]))
            and math.isclose(math.fsum(w), (cap*p["L0_m"]*1e9)**2/(4*math.pi), rel_tol=2e-13),
            "Нормировка радиальной меры")
    if p["device"] == "dupont-v843" and d["model"].startswith(("M5", "M6", "M7", "M8", "M9")):
        edge = cap * math.sqrt(math.fsum(w[:n//2])/math.fsum(w))
        require(math.isclose(edge, .3, rel_tol=2e-13)
                and d["groups"]["LO"] == [1]*(n//2) + [2]*(n-n//2), "Граница групп LO")
    rule = t["operator"].get("rule", {})
    if d["energy_rule"] == "fixed_phases":
        x, weights = rule["nodes"], rule["weights"]
        require(len(x) == len(weights) and all(number(v) and v > 0 for v in weights)
                and abs(math.fsum(weights)-1.) <= 2e-13
                and all(number(v) and -.5 < v < .5 for v in x)
                and all(a < b for a, b in zip(x, x[1:])), "Нормировка фаз")
        requested = t["request"].get("phase_rule")
        require(requested is None or (requested["nodes"] == x and requested["weights"] == weights),
                "Карточка фаз не совпадает с оператором")
        bounds = rule["bounds"]
        require(len(bounds) == len(x)+1 and bounds[0] == -.5 and bounds[-1] == .5
                and all(number(v) for v in bounds)
                and all(bounds[i] < v < bounds[i+1] and abs(bounds[i+1]-bounds[i]-weights[i]) <= 2e-13
                        for i, v in enumerate(x)), "Узел вне фазового интервала или неверные грани")
    return {"coordinates": (p["cells"], p["faces_nm"]),
            "rings": (w, k, c.get("gauss_orders"), d["groups"]),
            "kmax_nm_inv": c.get("gauss_edges"),
            "fixed_phase_nodes": (rule.get("nodes"), rule.get("weights")),
            "lo_steps": p["energy_meV"]}


def point(root, p, name, files):
    fields(files, ("summary", "analysis"), name)
    t = finite_tree(tomllib.loads(read(root, files["summary"]).decode("utf-8")))
    report = load(read(root, files["analysis"]))
    phase = p["quadrature"] == "fixed_phases"
    schema = "qcl-modular-phases/v1" if phase else "qcl-modular/v1"
    versions, passport, cfg = t["versions"], t["passport"], t["configuration"]
    require(t["schema"] == schema and t["process"] == "completed" and t["diagnostic_only"] is True
            and t["physical_validation"] == "pending" and versions["tree_verified"] is True
            and versions["runner"].get("commit", p["versions"]["app"]) == p["versions"]["app"]
            and versions["core_revision"] == p["versions"]["solver"]
            and versions["core_git_tree_sha1"] == p["versions"]["tree"]
            and report["summary_sha256"] == files["summary"]["sha256"]
            and all(t[k] == v for k, v in p["inputs"][name].items())
            and passport["device"] == p["device"] and t["model"]["id"] == p["model"],
            "Версия, прибор, модель или привязка файлов")
    geometry(t, p["device"] == "dupont-v843")
    d = t["discretization"]
    require("bdd_refinement" not in cfg, "Требуются явные числа ячеек каждого слоя")
    require(t["execution_route"]["discretization_version"] == 1
            and type(t["execution_route"]["discretization_version"]) is int
            and d["schema"] == "qcl-modular-discretization/v1" and d["model"] == p["model"]
            and d["energy_rule"] == p["quadrature"] and d["cells"] == passport["cells"]
            and d["coordinates"] == sum(d["cells"]) == t["axes"]["nz"]
            and d["rings"] == t["axes"]["nk"] == cfg["rings"]
            and d["cells"] == cfg["cells"]
            and d["kmax_nm_inv"] == cfg["kmax_nm_inv"]
            and d["bdd_periods"] == cfg["bdd_periods"]
            and d["lo_steps"] == cfg["lo_steps"] == passport["lo_steps"]
            and d["subcentres"] == t["request"].get("offgrid", 1)
            and d["fixed_phase_nodes"] == (len(t["operator"]["rule"]["nodes"]) if phase else 0)
            and d["acoustic"]["angles"] == cfg.get("la_nangle", 32)
            and d["acoustic"]["order"] == cfg.get("la_order", 16)
            and len(passport["energy_meV"]) == 1 + cfg["lo_steps"]*(cfg["energy_lo_max"]-cfg["energy_lo_min"])
            and d["energy_centres"] == t["axes"]["ne"] == d["subcentres"]*len(passport["energy_meV"])
            and d["free_steps"] == len(t["checks"]), "Паспорт дискретизации")
    if p["device"] == "dupont-v843":
        require(cfg["eta_meV"] == 0 and passport["lo_meV"] == 36.7
                and cfg["la_cutoff_meV"] == d["acoustic"]["cutoff_meV"] == 19
                and passport["sheet_cm2"] == 3.25e10 and passport["spin"] == 2
                and passport["donor_center_nm"] == 2.2, "Постановка V843")
    require(t["units"] == dict(energy="E0", voltage="E0/e", current="A/cm^2", power="W/cm^2", profile="N0")
            and t["measure"] == "spin dE/(2pi) k dk/(2pi)" and t["energy_origin"] == "Eref",
            "Единицы, мера или начало отсчёта")
    if "impurity_order" in p["axes"]:
        angle = p["model"].endswith("Angle")
        key = "impurity_angular_order" if angle else "impurity_pair_order"
        order = t["request"].get(key, 64 if angle else 24)
        require(type(order) is int and order == d["impurity"]["order"] == t["model"][key],
                "Порядок примесной квадратуры")
    rep = "wannier_" + str(d["wannier_modes"]) if d["wannier_modes"] else "bdd_coordinates"
    require(d["representation"] == t["model"]["representation"] == rep
            and ("wannier_modes" in p["axes"]) == bool(d["wannier_modes"]), "Представление")
    actual = dict(d, angles=cfg["angles"], energy_lo_min=cfg["energy_lo_min"],
                  energy_lo_max=cfg["energy_lo_max"], la_angles=d["acoustic"]["angles"],
                  la_order=d["acoustic"]["order"], impurity_order=d["impurity"].get("order"))
    changed = cases(p["axes"])[name]
    for axis, pair in p["axes"].items():
        expected = pair[int(axis in changed)]
        require(number(actual[axis]) and actual[axis] == expected, f"Подмена оси {axis}")
    # При изменении шага индекс поля меняется. Физическое напряжение сохраняется.
    bias = t["voltage"] * passport["E0_eV"]
    shift = t["request"]["shift"]
    require(type(shift) is int and type(t["execution_route"]["shift"]) is int
            and t["execution_route"]["shift"] == t["plan"]["shift"] == t["shift"] == shift*d["subcentres"]
            and math.isclose(bias, shift*passport["lo_meV"]/d["lo_steps"]/1000,
                             rel_tol=1e-12, abs_tol=1e-15), "Напряжение за период")
    fixed = {k: passport[k] for k in ("study_sha256", "device_sha256", "resolved_physics",
                                     "lattice_K", "lo_K", "sheet_cm2", "spin", "donor_center_nm",
                                     "required_faces_nm", "interfaces_nm", "lo_meV")}
    for k in ("study_sha256", "device_sha256"):
        valid_hash(fixed[k])
    settings = {k: v for k, v in cfg.items() if k not in {
        "study", "cells", "rank", "rings", "gauss_orders", "gauss_edges", "kmax_nm_inv", "angles",
        "lo_steps", "energy_lo_min", "energy_lo_max", "bdd_periods", "la_nangle", "la_order"}}
    request = {k: v for k, v in t["request"].items() if k not in {
        "base", "shift", "offgrid", "representation", "tails", "phases", "phase_rule",
        "impurity_pair_order", "impurity_angular_order"}}
    rule = {k: v for k, v in t["request"].get("phase_rule", {}).items() if k not in {"nodes", "weights"}}
    applied = {k: v for k, v in t["operator"].get("rule", {}).items()
               if k not in {"nodes", "weights", "bounds", "phase_la_plan"}}
    if phase:
        require(report["variant"] == applied.get("variant_id", p["model"]), "Вариант фазового оператора")
    route = {k: v for k, v in t["execution_route"].items()
             if k not in {"periods", "shift", "representation"}}
    fixed.update(settings=settings, request=request, rule=rule, versions=versions,
                 applied=applied, route=route,
                 identity=t["source_identity"], start=t["execution_route"]["start"],
                 seed=t["execution_route"]["origin_seed_factor"],
                 covariance=d["covariance"], radial=d["radial_method"])
    values = observe(t, report, phase)
    require(all(number(v) for v in values.values()) and number(bias), "Наблюдаемые")
    reported = t["checks"][-1]["metrics"]["current_mean"]
    require(number(reported) and abs(values["current"] - reported) <=
            (1.e-7 + 128*sys.float_info.epsilon*abs(reported) if phase else 1.e-6),
            "Средний ток Runner и Analysis")
    pending = (sorted({key for step in report["steps"] for key in step["direct_checks"]["unchecked"]})
               if phase else report["unverified"])
    require(type(pending) is list and all(isinstance(s, str) for s in pending), "Область чтения")
    return fixed, bias, values, mesh(t), pending


def compare(p, values, residual):
    changes = {}
    for name, row in values.items():
        if name == "base":
            continue
        changes[name] = {}
        for key, criterion in p["criteria"].items():
            ref = values["base"][key]
            delta = abs(row[key]-ref)
            limit = criterion["atol"] + criterion["rtol"]*abs(ref)
            require(number(delta) and number(limit), f"{name} {key} переполнение")
            if key == "current" and p["device"] == "dupont-v843":
                limit = min(10., limit)
            require(delta <= limit, f"{name} {key} отклонение {delta} > {limit} {criterion['unit']}")
            if name == "joint":
                bound = residual[key]
                require(number(bound) and 0 <= bound and delta + bound <= limit,
                        f"Недостаточен запас совместной погрешности {key}")
            changes[name][key] = dict(delta=delta, limit=limit, unit=criterion["unit"])
    return changes


def check(path, expected=None):
    raw = path.read_bytes()
    doc = load(raw)
    if doc["schema"] == PLAN:
        validate(doc)
        require(expected is None or expected == digest(raw), "Подмена закреплённого плана")
        return dict(status="plan_checked", plan_sha256=digest(raw), cases=len(doc["inputs"]))
    fields(doc, ("schema", "plan", "conditions", "runs", "review"), CHECK)
    require(doc["schema"] == CHECK, "Неизвестная схема")
    root = path.parent
    plan = load(read(root, doc["plan"]))
    validate(plan)
    sha = doc["plan"]["sha256"]
    require(expected is None or expected == sha, "Подмена закреплённого плана")
    require(read(root, doc["conditions"]).strip(), "Пустая постановка")
    require(doc["conditions"]["sha256"] == plan["conditions_sha256"], "Подмена постановки")
    fields(doc["runs"], plan["inputs"], "возвратов")
    r = load(read(root, doc["review"]))
    fields(r, ("schema", "plan_sha256", "reviewer", "app", "analyses", "controls", "residual"), "рецензии")
    require(r["schema"] == "qcl-grid-review/v1" and r["plan_sha256"] == sha
            and r["app"] == plan["versions"]["app"] and isinstance(r["reviewer"], str)
            and r["reviewer"].strip(), "Нет рецензента или изменена версия")
    fields(r["residual"], UNITS, "остаточной погрешности")
    fields(r["controls"], plan["controls"], "свидетельств")
    for key, row in r["controls"].items():
        fields(row, ("status", "evidence"), key)
        require(row["status"] == "verified" and read(root, row["evidence"]).strip(),
                f"Не подтверждён контроль {key}")
    results, common, pending = {}, None, {}
    controls = cases(plan["axes"])
    for name in sorted(controls, key=lambda x: x != "base"):
        files = doc["runs"][name]
        try:
            fixed, bias, results[name], grid, pending[name] = point(root, plan, name, files)
            if common is None:
                common, voltage, reference = fixed, bias, grid
            changed = controls[name].copy()
            if "kmax_nm_inv" in changed:
                changed.add("rings")
            if changed & {"energy_lo_min", "energy_lo_max"}:
                changed.add("lo_steps")
            for axis in grid.keys() - changed:
                require(grid[axis] == reference[axis], f"Изменена фиксированная сетка {axis}")
            require(fixed == common and math.isclose(bias, voltage, rel_tol=1e-12, abs_tol=1e-15),
                    "Изменилась постановка или поле")
        except (ValueError, KeyError) as err:
            raise ValueError(f"{name} {err}") from err
    require(r["analyses"] == {k: v["analysis"]["sha256"] for k, v in doc["runs"].items()},
            "Рецензия относится к другим возвратам")
    return dict(status="grid_evidence_checked" if expected is not None else "unanchored_comparison",
                plan_sha256=sha, externally_pinned=expected is not None,
                scope="reported_observables_only", values=results, residual=r["residual"], analysis_unverified=pending,
                comparisons=compare(plan, results, r["residual"]))


def example():
    # Только шаблон проверки плана. Искусственные хеши не привязаны к расчётам.
    axes = dict(coordinates=[576, 1152], rings=[16, 32], kmax_nm_inv=[.6, .8],
                lo_steps=[256, 384], energy_lo_min=[-8, -12], energy_lo_max=[20, 36],
                bdd_periods=[9, 13], subcentres=[3, 5], la_angles=[64, 128], la_order=[16, 32],
                fixed_phase_nodes=[9, 12], impurity_order=[24, 48], angles=[64, 128])
    p = dict(schema=PLAN, device="dupont-v843", model="M6IIArea", representation="bdd_coordinates",
             quadrature="fixed_phases", versions=dict(app="a"*40, solver="b"*40, tree="c"*40),
             conditions_sha256=digest(b"example"), axes=axes,
             excluded={k: "Координатный БДД без проекции Ванье" for k in WANNIER},
             criteria={k: dict(unit=u, atol=10. if k == "current" else 1e-6, rtol=0.)
                       for k, u in UNITS.items()},
             inputs={k: dict(input_sha256=digest(k.encode()), base_sha256=digest(b"base"))
                     for k in sorted(cases(axes))})
    p["controls"] = sorted(required(p)[1])
    return p


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("json", type=Path, nargs="?")
    parser.add_argument("--example", action="store_true")
    parser.add_argument("--plan-sha256")
    args = parser.parse_args()
    if args.example and args.json is None and not args.plan_sha256:
        print(json.dumps(example(), ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    if args.json is None or args.example:
        parser.error("Укажите JSON или --example")
    try:
        result = check(args.json, args.plan_sha256)
    except (ValueError, KeyError, TypeError, IndexError, OSError, ArithmeticError, RecursionError, AttributeError) as err:
        result = dict(status="rejected", reason=str(err))
    print(json.dumps(dict(result, physical_validation="pending"), allow_nan=False, ensure_ascii=False))
    return int(result["status"] in ("rejected", "unanchored_comparison"))


if __name__ == "__main__":
    sys.exit(main())
