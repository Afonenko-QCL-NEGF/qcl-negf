"""Проверка заранее заданных сравнений. Формат и граница вывода в docs/grid-check.md."""

import argparse
import hashlib
import json
import math
import re
import sys
import tomllib
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PROFILE = ROOT / "examples/v843-spectrum/phases-140K.toml"
REFERENCE = ROOT / "lab/next/iv29/spectrum/reference.toml"
REFERENCE_SHA256 = "e26704691c4a7df3e7425fe02f23f7aed0a7e8c22ed4a78225f2001afdc5d7d2"
EXAMPLE_VERSIONS = dict(app="a"*40, solver="b"*40, tree="c"*40)
EXAMPLE_NOTE = "Только пример формата. Не запускать. Нужны постановка, допуски, версии и смета.\n".encode()
WINDOW_LIMIT = 1.e-3
STEP_LIMIT = dict(number=1.e-10, rP=1.e-9, spread=.05, wn=1.e-8, wp=1.e-8, power=5.e-5)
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
IV_CHANNELS = {
    "S3": (), "S4": ("alloy",), "S5": ("alloy", "IFR"),
    "M6": (), "M7": ("alloy",), "M8": ("alloy", "IFR"),
}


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


def family(model):
    return "S3" if model.startswith("S") else "M6"


def source_hashes():
    data = read(ROOT, dict(path=REFERENCE.relative_to(ROOT), sha256=REFERENCE_SHA256))
    return {Path(k): v for k, v in tomllib.loads(data.decode())["input_sha256"].items()}


def profile():
    path = PROFILE.relative_to(ROOT)
    return tomllib.loads(read(ROOT, dict(path=path, sha256=source_hashes()[path])).decode())


def standard(p, a):
    ref = profile()
    model = ref[family(p["model"])]
    require(p["temperature_K"] == 140 and p["quadrature"] == "fixed_phases"
            and p["model"] not in ("M9", "M10") and p["representation"] == "bdd_coordinates",
            "V843 требует фазовый профиль БДД 140 К. Для иной меры используйте --diagnostic")
    require(type(p["gamma_degree"]) is int and p["gamma_degree"] == ref["gamma_degree"],
            "V843 требует gamma_degree=7")
    require(a["energy_lo_min"][0] <= ref["energy_lo_min"] and
            a["energy_lo_max"][0] >= ref["energy_lo_max"], "V843 требует окно не уже −8…+36 LO")
    require(a["subcentres"] == [ref["offgrid"], 5], "V843 с разрешённой LA требует 3 → 5 подцентров")
    require(a["lo_steps"][0] >= model["lo_steps"] and a["fixed_phase_nodes"][0] >= model["midpoints"],
            f"Недостаточна мера {family(p['model'])} по шагу LO или числу фаз")
    # 576/1152 относится к проверке спектра, не к размеру плотной матрицы транспорта.
    require(a["coordinates"][0] > 11, "11 ячеек V843 остаются диагностикой")
    limits = dict(rings=(16, 32), kmax_nm_inv=(.6, .8),
                  bdd_periods=(9, 13), la_angles=(64, 128), la_order=(16, 32))
    if "angles" in a:
        limits["angles"] = (64, 128)
    if p["model"].endswith(("Area", "Pairs")):
        limits["impurity_order"] = (24, 48)
    if p["model"].endswith("Angle"):
        limits["impurity_order"] = (64, 128)
    for key, (base, control) in limits.items():
        require(a[key][0] >= base and a[key][1] >= control, f"Неполное сравнение V843 {key}")


def validate(p, *, diagnostic=False):
    keys = {"schema", "device", "model", "representation", "quadrature", "versions",
            "conditions_sha256", "axes", "excluded", "criteria", "inputs", "controls"}
    v843 = p.get("device") == "dupont-v843"
    if v843 and (not diagnostic or {"temperature_K", "gamma_degree"} & p.keys()):
        require("temperature_K" in p and "gamma_degree" in p,
                "Нужны temperature_K и gamma_degree. Для архивного плана используйте --diagnostic")
        keys.update(("temperature_K", "gamma_degree"))
    fields(p, keys, PLAN)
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
        require(v843, "Проверьте идентификатор V843")
        if not diagnostic:
            standard(p, a)
    fields(p["criteria"], UNITS, "наблюдаемых")
    for key, row in p["criteria"].items():
        fields(row, ("unit", "atol", "rtol"), key)
        x, y = row["atol"], row["rtol"]
        require(row["unit"] == UNITS[key] and number(x) and number(y)
                and x >= 0 and 0 <= y < 1 and (x or y), f"Допуск {key}")
    fields(p["inputs"], cases(axes), "карточек")
    identities = set()
    for name, pair in p["inputs"].items():
        keys = {"input_sha256", "base_sha256"}
        if v843 and (not diagnostic or "card" in pair):
            require(isinstance(pair.get("card"), str) and pair["card"], f"Не указан путь card в {name}")
            keys.add("card")
        fields(pair, keys, name)
        for key in ("input_sha256", "base_sha256"):
            valid_hash(pair[key])
        identity = (pair["input_sha256"], pair["base_sha256"])
        require(identity not in identities, f"Повторный вход {name}")
        identities.add(identity)


def setting(plan, name):
    changed = cases(plan["axes"])[name]
    return {k: pair[int(k in changed)] for k, pair in plan["axes"].items()}


def midpoints(rule, count):
    """Та же равномерная мера, которую допускает Solver для непрерывной Γ."""
    nodes, weights = rule["nodes"], rule["weights"]
    eps = 0. if rule.get("phase_la") in ("overlap", "overlap_v1") else 4 * sys.float_info.epsilon
    require(len(nodes) == len(weights) == count and
            all(type(x) is float and abs(x - ((i+.5)/count-.5)) <= eps
                for i, x in enumerate(nodes)) and
            all(type(w) is float and abs(w - 1/count) <= eps/count for w in weights),
            "V843 требует равномерные середины и веса fixed_phase_nodes")


def phase_input(p, name, req, c):
    """Сверить подписанную пару с осями до запуска, в том числе joint."""
    v = setting(p, name)
    m = p["model"]
    require(req["schema"] == "qcl-modular-phase-input/v1" and req["model"] == m
            and req.get("representation", "bdd_coordinates") == "bdd_coordinates"
            and not (m.startswith("M") and "representation" in req)
            and not {"series_stage", "quadrature"} & req.keys()
            and req.get("backend", "band") == "band" and req.get("dispersion", "causal") == "causal"
            and req.get("accelerator", "diagonal") == "diagonal"
            and req.get("check_pairs", True) is True and req["save_free"] is True
            and req["la_sampling"] == "resolved" and type(req["shift"]) is int,
            "Нужна отдельная фазовая карточка V843 с разрешённой LA")
    rule = req["phase_rule"]
    require(type(rule["gamma_degree"]) is int and rule["gamma_degree"] == p["gamma_degree"]
            and rule["transfer"] == "resolved" and rule["phase_la"] in ("aligned", "overlap"),
            "Неверная интерполяция Γ или передача фаз")
    require(all(type(rule.get(k)) is bool for k in ("real_history", "regularize", "reduce_la", "grouped_free_la"))
            and type(rule.get("flux_steps")) is int and rule["flux_steps"] >= 0,
            "Неполная фазовая карточка")
    steps, free, history = req["steps"], req["free"], req.get("history", 0)
    field = req["shift"] != 0
    require(type(steps) is type(free) is type(history) is int and steps >= 0 and steps + free <= 1050
            and abs(req["shift"]) <= v["lo_steps"]*(v["energy_lo_max"]-v["energy_lo_min"])
            and (history == 0 or 2 <= history <= 24)
            and number(req.get("blend", .5)) and 0 < req.get("blend", .5) <= 1
            and number(req.get("seed_factor", 1.)) and req.get("seed_factor", 1.) > 0
            and free >= (8 if field else 5) and (steps == 0) == (req["prepare"] == "none")
            and req["prepare"] in (("none", "transfer", "damped") if field else ("none", "thermal"))
            and (not rule["flux_steps"] or m not in ("S0", "S2") and req["prepare"] == "transfer" and
                 0 < req["shift"] <= c["lo_steps"] and rule["flux_steps"] < steps),
            "Подготовка или число свободных шагов V843")
    midpoints(rule, v["fixed_phase_nodes"])
    require(c["schema"] == "qcl-negf-equilibrium/v1" and c["bdd_coordinates"] is True
            and "bdd_refinement" not in c and c["eta_meV"] == c["phase"] == 0
            and c["study"] == "zero-140K.yaml" and c["donor_center_nm"] == 2.2
            and c["bdd_interface"] == "local_product" and c["lo_longitudinal"] == "continuum"
            and c["roughness"] == "exponential" and c.get("impurity_radial", "node") == "node"
            and c["la_cutoff_meV"] == 19 and c["la_vertex"] == "cell" and 0 < c["la_phase_limit"] <= 8
            and c["acoustic_model"] == "inelastic" and c["la_algorithm"] == "direct" and len(c["cells"]) == 8
            and all(type(n) is int and n > 0 for n in c["cells"])
            and c["rank"] == sum(c["cells"]), "Базовая карточка V843")
    actual = dict(c, coordinates=sum(c["cells"]), subcentres=req["offgrid"],
                  la_angles=c["la_nangle"], fixed_phase_nodes=len(rule["nodes"]))
    key = "impurity_angular_order" if m.endswith("Angle") else "impurity_pair_order"
    present = {"impurity_angular_order", "impurity_pair_order"} & req.keys()
    require(present <= ({key} if "impurity_order" in v else set()), "Порядок примеси вне профиля")
    if "impurity_order" in v:
        actual["impurity_order"] = req.get(key, 64 if m.endswith("Angle") else 24)
    for axis, value in v.items():
        require(number(actual[axis]) and actual[axis] == value
                and (axis == "kmax_nm_inv" or type(actual[axis]) is int),
                f"Карточка не соответствует оси {axis}")
    orders, edges = c["gauss_orders"], c["gauss_edges"]
    require(all(type(x) is int and x > 0 for x in orders) and sum(orders) == c["rings"]
            and len(edges) == len(orders)+1 and edges[0] == 0 and edges[-1] == 1
            and all(number(x) and number(y) and x < y for x, y in zip(edges, edges[1:])),
            "Радиальные панели V843")
    if m.startswith("M"):
        require(any(sum(orders[:i]) == c["rings"]//2 and
                    math.isclose(math.sqrt(x)*c["kmax_nm_inv"], .3, rel_tol=2e-13)
                    for i, x in enumerate(edges)), "Граница групп LO")


def inputs(root, p, diagnostic):
    """Пути относительно плана. В старом формате есть только хеши."""
    result = {}
    checked = set()
    for name, pair in p["inputs"].items():
        if "card" not in pair:
            continue
        try:
            def read_toml(path, key):
                data = read(root, {"path": str(path), "sha256": pair[key]})
                return finite_tree(tomllib.loads(data.decode()))

            card = Path(pair["card"])
            req = read_toml(card, "input_sha256")
            base = card.parent / req["base"]
            c = read_toml(base, "base_sha256")
            if not diagnostic:
                phase_input(p, name, req, c)
                if base.parent not in checked:
                    require(len(base.parent.parts) >= 2, "Каталог должен вмещать обе ссылки из devices.yaml")
                    for path, sha in source_hashes().items():
                        if path.suffix == ".yaml":
                            folder = base.parent if path.parts[0] == "examples" else base.parent.parent.parent / path.parent
                            read(root, dict(path=folder/path.name, sha256=sha))
                    checked.add(base.parent)
            result[name] = req, c
        except (ValueError, KeyError) as err:
            raise ValueError(f"{name} {err}") from err
    if result and not diagnostic:
        req, cfg = result["base"]
        common = stable_inputs(req, cfg)
        for name, (r, c) in result.items():
            require(r["shift"]*cfg["lo_steps"] == req["shift"]*c["lo_steps"]
                    and stable_inputs(r, c) == common, f"{name} изменяет поле или другие параметры")
            # Равных сумм узлов недостаточно. Держим разбиение слоёв и панелей.
            z = result["coordinates"][1] if c["rank"] != cfg["rank"] else cfg
            k = result["kmax_nm_inv"][1] if c["kmax_nm_inv"] != cfg["kmax_nm_inv"] else cfg
            require(c["cells"] == z["cells"] and c["gauss_edges"] == k["gauss_edges"]
                    and (name == "joint" or c["gauss_orders"] ==
                         (result["rings"][1] if c["rings"] != cfg["rings"] else k)["gauss_orders"]),
                    f"{name} изменяет фиксированное разбиение по z или k")
    return result


def stable_inputs(req, cfg):
    settings = {k: v for k, v in cfg.items() if k not in {
        "study", "cells", "rank", "rings", "gauss_orders", "gauss_edges", "kmax_nm_inv", "angles",
        "lo_steps", "energy_lo_min", "energy_lo_max", "bdd_periods", "la_nangle", "la_order"}}
    request = {k: v for k, v in req.items() if k not in {
        "base", "shift", "offgrid", "representation", "tails", "phases", "phase_rule",
        "impurity_pair_order", "impurity_angular_order"}}
    rule = {k: v for k, v in req.get("phase_rule", {}).items() if k not in {"nodes", "weights"}}
    return settings, request, rule


def energy_mesh(t):
    """Проверить центры и подцентры, включая обе крайние ячейки."""
    c, p, a = t["configuration"], t["passport"], t["axes"]
    n, lo, hi = c["lo_steps"], c["energy_lo_min"], c["energy_lo_max"]
    sub = t["request"]["offgrid"]
    scale = 1000*p["E0_eV"]
    require(scale > 0 and t["operator"]["offgrid"] == sub, "Масштаб энергии и подцентры")
    width = p["lo_meV"]/n
    step = width/(scale*sub)
    eps = sys.float_info.epsilon
    require(math.isclose(p["width_meV"], width, rel_tol=32*eps)
            and math.isclose(a["step"], step, rel_tol=32*eps)
            and t["plan"]["step"] == a["step"], "Шаг энергии")
    tol = 32*eps*p["lo_meV"]*max(abs(lo), hi)
    require(len(p["energy_meV"]) == 1+n*(hi-lo) and len(a["en"]) == a["ne"] == len(p["energy_meV"])*sub,
            "Длина оси центров и подцентров")
    for i, energy in enumerate(p["energy_meV"]):
        require(number(energy) and abs(energy - p["lo_meV"]*(lo+i/n)) <= tol,
                "Энергетическое окно или центры LO")
        for j in range(sub):
            expected = energy/scale + (j-sub//2)*step
            actual = a["en"][i*sub+j]
            require(number(actual) and abs(actual - expected) <= 128*eps*max(1., abs(expected)),
                    "Сдвиг подцентра энергии")


def phase_observations(row, step, i):
    """Сверить опубликованные показатели шага. Для wn/wp в Analysis идёт худшая фаза."""
    m = row["metrics"]
    checks = dict(number=(m["I"], 1.e-10), rP=(m["rP"], 1.e-10), spread=(m["spread"], 1.e-7),
                  power=(row["energy"]["balance"]["field_plus_fresh"], 1.e-9),
                  wn=(max(r["wn"] for r in row["rows"]), 1.e-11),
                  wp=(max(r["wp"] for r in row["rows"]), 1.e-11))
    for k, (x, atol) in checks.items():
        y = step["Bphi" if k == "power" else k]
        target = 1. if k == "number" else 0.
        rtol = 128*sys.float_info.epsilon if k in ("number", "rP") else 1.e-9
        require(number(x) and number(y) and max(abs(x - target), abs(y - target)) <= STEP_LIMIT[k]
                and abs(x-y) <= atol + rtol*abs(x), f"{k} на свободном шаге {i}")


def phase_windows(t, a):
    """Пересчитать максимумы каждого шага без поправок хвостами."""
    nk = t["axes"]["nk"]
    rule = t["operator"]["rule"]
    for i, (row, step) in enumerate(zip(t["checks"], a["steps"], strict=True), 1):
        require([r["phase"] for r in row["rows"]] == rule["nodes"]
                and [r["weight"] for r in row["rows"]] == rule["weights"],
                f"Мера фаз на свободном шаге {i}")
        message = f"window на свободном шаге {i}"
        saved, measured = row["window"]["by_ring"], step["window"]
        require(type(row["i"]) is int and row["i"] == i and "window" not in step["direct_checks"]["unchecked"]
                and len(saved) == len(measured) == nk
                and all(number(v) and 0 <= v <= WINDOW_LIMIT for rings in (saved, measured) for v in rings)
                and all(abs(x-y) <= 1.e-10 for x, y in zip(saved, measured))
                and number(row["metrics"]["window"]) and row["metrics"]["window"] == max(saved),
                message)
        reported = row["metrics"]["current_mean"]
        require(number(reported) and number(step["current"]) and abs(step["current"] - reported) <=
                1.e-7 + 128*sys.float_info.epsilon*abs(reported), f"Ток на свободном шаге {i}")
        phase_observations(row, step, i)
        if t["shift"] == 0:
            current = row["current"]
            require(len(current) == t["axes"]["nz"]+1 and all(number(j) and abs(j) <= .05 for j in current)
                    and abs(reported) <= .05 and abs(step["current"]) <= .05
                    and number(row["metrics"]["maximum_current"])
                    and row["metrics"]["maximum_current"] == max(map(abs, current))
                    and "maximum_current" not in step["direct_checks"]["unchecked"],
                    f"maximum_current на свободном шаге {i}")


def iv_channels(model, t, report):
    """Состав рассеяния в паспорте и двух чтениях мощности каждого шага ВАХ."""
    expected = {"LO", "acoustic", "impurity", *IV_CHANNELS[model]}
    m, d = t["model"], t["discretization"]
    require(m["id"] == model and m["lo"] == "bulk_single_mode" and m["impurity"] is True
            and m["la"] == d["acoustic"]["model"] == "inelastic_paired"
            and m["alloy"] is ("alloy" in expected) and m["ifr"] is ("IFR" in expected)
            and d["roughness"] == ("exponential" if "IFR" in expected else "off"),
            f"Состав рассеяния {model}")
    fields(d["groups"], expected, f"радиальных групп {model}")
    for i, (row, step) in enumerate(zip(t["checks"], report["steps"], strict=True), 1):
        for powers in (row["powers"], row["energy"]["powers"], step["channels"]):
            fields(powers, expected, f"каналов {model} на свободном шаге {i}")


def phase_return(p, name, t, report, pair):
    req, cfg = pair
    cfg = {"fft": False, "dump_modes": False, "poisson_mix": .5, "poisson_tolerance": 1.e-7, **cfg}
    cfg.setdefault("dump_sources", cfg["dump_modes"])
    # В Python 1 == True и 7 == 7.0. В подписанной карточке типы существенны.
    require(json.dumps([req, cfg], sort_keys=True) == json.dumps([t["request"], t["configuration"]], sort_keys=True),
            "Возврат отличается от карточки")
    a, d, op = t["passport"], t["discretization"], t["operator"]
    require(a["lattice_K"] == a["lo_K"] == p["temperature_K"] and a["voltage_per_period_V"] == 0,
            "Температура или исходный сдвиг V843")
    hashes = {path.name: sha for path, sha in source_hashes().items()}
    require(a["study_sha256"] == hashes["zero-140K.yaml"] and a["device_sha256"] == hashes["dupont-v843.yaml"]
            and [(r["name"], r["sha256"]) for r in a["author_inputs"]] ==
            [(k, hashes[k]) for k in ("reference-2019-70k.yaml", "dupont-v843.yaml")],
            "Источники V843")
    require(all(t["plan"][k] == t["axes"][k] for k in ("nz", "nk", "ne"))
            and t["plan"]["periods"] == op["periods"] == d["bdd_periods"]
            and t["axes"]["wk"] == a["radial_weights"] and t["axes"]["spin"] == a["spin"]
            and t["axes"]["energy_scale_eV"] == a["E0_eV"], "План и фактические оси V843")
    r = op["rule"]
    require(op["quadrature"] == "fixed_phases" and op["la_sampling"] == d["acoustic"]["sampling"] == "resolved"
            and type(r["gamma_degree"]) is int and r["gamma_degree"] == p["gamma_degree"]
            and r["gamma_interpolation"] == "positive_bernstein_v1"
            and r["transfer"] == t["execution_route"]["free_transfer"] == "resolved"
            and req["phase_rule"]["phase_la"] == t["execution_route"]["phase_la"]
            == d["acoustic"]["phase"] == ("overlap" if "phase_la" in r else "aligned")
            and ("phase_la" not in r or r["phase_la"] == "overlap_v1"), "Подмена Γ или фазового оператора")
    midpoints(r, setting(p, name)["fixed_phase_nodes"])
    if "phase_la" in r:
        require(r["variant_id"] == p["model"] + "+LA-overlap-v1"
                and r["phase_la_plan"]["count"] == len(r["nodes"]), "Вариант overlap")
    else:
        require("variant_id" not in r and "phase_la_plan" not in r, "Вариант aligned")
    energy_mesh(t)
    for k in ("steps", "free", "prepare"):
        require(type(t["iteration"][k]) is type(t["execution_route"][k]) is type(req[k])
                and t["iteration"][k] == t["execution_route"][k] == req[k], f"Маршрут {k}")
    require(len(t["checks"]) == req["free"] == len(report["steps"]), "Неполный список свободных шагов")
    if p["model"] in IV_CHANNELS:
        iv_channels(p["model"], t, report)
    phase_windows(t, report)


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


def point(root, p, name, files, *, declared=None):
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
            and all(t[k] == p["inputs"][name][k] for k in ("input_sha256", "base_sha256"))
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
    if declared is not None:
        phase_return(p, name, t, report, declared)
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
    settings, request, rule = stable_inputs(t["request"], cfg)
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


def check(path, expected=None, *, diagnostic=False):
    raw = path.read_bytes()
    doc = load(raw)
    if doc["schema"] == PLAN:
        validate(doc, diagnostic=diagnostic)
        require(expected is None or expected == digest(raw), "Подмена закреплённого плана")
        inputs(path.parent, doc, diagnostic)
        return dict(status="diagnostic_plan_checked" if diagnostic else "plan_checked", template=is_template(doc),
                    plan_sha256=digest(raw), cases=len(doc["inputs"]))
    fields(doc, ("schema", "plan", "conditions", "runs", "review"), CHECK)
    require(doc["schema"] == CHECK, "Неизвестная схема")
    root = path.parent
    plan = load(read(root, doc["plan"]))
    validate(plan, diagnostic=diagnostic)
    require(diagnostic or not is_template(plan), "Шаблон требует реальных ревизий и постановки для сравнения возвратов")
    sha = doc["plan"]["sha256"]
    require(expected is None or expected == sha, "Подмена закреплённого плана")
    declared = inputs((root / doc["plan"]["path"]).parent, plan, diagnostic)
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
            fixed, bias, results[name], grid, pending[name] = point(
                root, plan, name, files, declared=None if diagnostic else declared.get(name))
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
    status = "grid_evidence_checked" if expected is not None else "unanchored_comparison"
    return dict(status="diagnostic_comparison" if diagnostic else status,
                plan_sha256=sha, externally_pinned=expected is not None,
                scope="reported_observables_only", values=results, residual=r["residual"], analysis_unverified=pending,
                comparisons=compare(plan, results, r["residual"]))


def flat_toml(values):
    return "".join(f"{k} = {json.dumps(v, allow_nan=False)}\n" for k, v in sorted(values.items())).encode()


def is_template(p):
    return p["device"] == "dupont-v843" and (p["conditions_sha256"] == digest(EXAMPLE_NOTE)
            or any(p["versions"][k] == v for k, v in EXAMPLE_VERSIONS.items()))


def example(model="M6IIArea", directory=None):
    # Хеши карточек действительные. Ревизии в примере условные.
    ref = profile()
    m = ref[family(model)]
    axes = dict(coordinates=[22, 44], rings=[16, 32], kmax_nm_inv=[.6, .8],
                lo_steps=[m["lo_steps"], 2*m["lo_steps"]], energy_lo_min=[ref["energy_lo_min"], -12],
                energy_lo_max=[ref["energy_lo_max"], 44], bdd_periods=[9, 13], subcentres=[ref["offgrid"], 5],
                la_angles=[64, 128], la_order=[16, 32], fixed_phase_nodes=[m["midpoints"], 2*m["midpoints"]],
                angles=[64, 128])
    excluded = {k: "Координатный БДД без проекции Ванье" for k in WANNIER}
    if model.endswith("IIArea"):
        axes["impurity_order"] = [24, 48]
    else:
        excluded["impurity_order"] = "Узловые примеси, порядок задаёт angles"
    p = dict(schema=PLAN, device="dupont-v843", model=model, representation="bdd_coordinates",
             temperature_K=140, gamma_degree=ref["gamma_degree"],
             quadrature="fixed_phases", versions=EXAMPLE_VERSIONS.copy(),
             conditions_sha256=digest(EXAMPLE_NOTE), axes=axes, excluded=excluded,
             criteria={k: dict(unit=u, atol=10. if k == "current" else STEP_LIMIT[k], rtol=0.)
                       for k, u in UNITS.items()}, inputs={})
    p["controls"] = sorted(required(p)[1])
    folder = PROFILE.parent.relative_to(ROOT)
    path = folder / ref["base"]
    cfg = tomllib.loads(read(ROOT, dict(path=path, sha256=source_hashes()[path])).decode())
    if directory is not None:
        directory.mkdir(parents=True, exist_ok=False)
        (directory / "conditions.md").write_bytes(EXAMPLE_NOTE)
        for path in (folder / "zero-140K.yaml", folder / "devices.yaml", folder / "dupont-v843.yaml",
                     Path("runner/examples/config/reference-2019-70k.yaml")):
            (directory / path).parent.mkdir(parents=True, exist_ok=True)
            (directory / path).write_bytes((ROOT / path).read_bytes())
    for name in sorted(cases(axes)):
        v = setting(p, name)
        nz, nk, n = v["coordinates"], v["rings"], v["fixed_phase_nodes"]
        edges = [0, 1, 3, 5, 6] + ([8] if v["kmax_nm_inv"] == .8 else [])
        orders = [nk//4]*4 if len(edges) == 5 else [nk//4]*3 + [nk//8]*2
        base = dict(cfg, rank=nz, cells=[i*(nz//11) for i in cfg["cells"]],
                    la_nangle=v["la_angles"], gauss_edges=[(i/edges[-1])**2 for i in edges],
                    gauss_orders=orders)
        base.update({k: v[k] for k in ("rings", "kmax_nm_inv", "lo_steps", "energy_lo_min", "energy_lo_max",
                                       "bdd_periods", "angles", "la_order")})
        req = dict(schema="qcl-modular-phase-input/v1", model=model, base=f"{name}-base.toml", shift=0,
                   backend="band", dispersion="causal", accelerator="diagonal", offgrid=v["subcentres"],
                   la_sampling="resolved", prepare="thermal", steps=m["thermal_steps"], free=ref["thermal_free"],
                   history=ref["thermal_history"], blend=.5, check_pairs=True, save_free=True)
        if model.startswith("S"):
            req["representation"] = "bdd_coordinates"
        if "impurity_order" in v:
            req["impurity_pair_order"] = v["impurity_order"]
        rule = dict(nodes=[(i+.5)/n-.5 for i in range(n)], weights=[1./n]*n, gamma_degree=p["gamma_degree"],
                    phase_la="overlap", transfer="resolved", regularize=False, reduce_la=False,
                    real_history=False, grouped_free_la=False, flux_steps=0)
        data = flat_toml(req) + b"\n[phase_rule]\n" + flat_toml(rule)
        path = folder / f"{name}.toml"
        p["inputs"][name] = dict(input_sha256=digest(data), base_sha256=digest(flat_toml(base)), card=str(path))
        if directory is not None:
            (directory / path).write_bytes(data)
            (directory / folder / req["base"]).write_bytes(flat_toml(base))
    if directory is not None:
        (directory / "plan.json").write_text(json.dumps(p, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    return p


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("json", type=Path, nargs="?")
    parser.add_argument("--example", nargs="?", const="", metavar="DIR", help="шаблон JSON или новый каталог с TOML")
    parser.add_argument("--model", choices=[*IV_CHANNELS, "M6IIArea", "S3IIArea"])
    parser.add_argument("--plan-sha256")
    parser.add_argument("--diagnostic", action="store_true", help="архивные и слабые меры без строгой сверки")
    args = parser.parse_args()
    if args.example is not None and (args.json is not None or args.plan_sha256 or args.diagnostic):
        parser.error("--example несовместим с проверкой готового плана")
    if args.example is None and (args.json is None or args.model):
        parser.error("Укажите JSON или --example")
    try:
        if args.example is not None:
            directory = Path(args.example) if args.example else None
            plan = example(args.model or "M6IIArea", directory)
            if directory is None:
                print(json.dumps(plan, ensure_ascii=False, indent=2, sort_keys=True))
                return 0
            args.json = directory / "plan.json"
        result = check(args.json, args.plan_sha256, diagnostic=args.diagnostic)
    except (ValueError, KeyError, TypeError, IndexError, OSError, ArithmeticError, RecursionError, AttributeError) as err:
        result = dict(status="rejected", reason=str(err))
    print(json.dumps(dict(result, physical_validation="pending"), allow_nan=False, ensure_ascii=False))
    return int(result["status"] in ("rejected", "unanchored_comparison"))


if __name__ == "__main__":
    sys.exit(main())
