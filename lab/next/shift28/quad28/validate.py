"""V843 +38, шаг 8. Сверка коротких сводок одного старта, без чтения матриц."""
import argparse
import json
import math
from pathlib import Path
import re
import sys
import tomllib

if __package__ and "." in __package__:
    from .. import read, routes
else:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import read
    import routes

require = read.require
APP = "bc5323abd7d25c694d2ed5efe409e9051ab1beab"
CORE = "cacf444802ec12aedd0c25dd65e458530f77dbf9"
TREE = "d4f2fb8ce63ea0d22ce50201188beb6b1a61948e"
FACES_NM = [0., 4.4, 7.525, 10.65, 11.74, 18.39, 20.67, 24.91, 29.15, 30.06, 33.11, 36.16]
ORDERS = {"direct": 1, "shifted": 2, "gl2": -2}
POWERS = ("B0", "Bphi", "LO0", "LOphi", "LA0", "LAphi")


def receipt(path):
    entries = {}
    for line in path.read_text().splitlines():
        m = re.fullmatch(r"([0-9a-f]{64}) [ *](?:\./)?([\w./-]+)", line)
        require(m and m[2] not in entries, f"{path} — неверная или повторная запись")
        entries[m[2]] = m[1]
    return entries


def references(root, audit, checked):
    """Два манифеста связывают проверку Analysis и файлы исходного Solver."""
    def check(folder, name, entries=None):
        path = folder / name
        signature = read.digest(path)
        if entries is not None:
            require(signature == entries[name], f"SHA-256 {path}")
        checked[path] = signature
        return path

    solver = receipt(check(root, "receipt"))
    reader = receipt(check(audit, "receipt"))
    for name, revision in (("app.rev", APP), ("core.rev", CORE), ("tree.rev", TREE)):
        require(check(root, name, solver).read_text().strip() == revision
                and reader[name] == solver[name], name)
    for path in (check(root, "solver.exit", solver), check(root, "outcome"), check(audit, "outcome")):
        require(path.read_text().strip() == "0", f"код завершения {path}")
    batch = receipt(check(root, "result/batch/receipt.sha256", solver))
    manifest = check(root/"result/batch", "summaries.sha256", batch)
    signatures = read.signatures(manifest)
    source = check(audit, "result/point38.json", reader)
    point = json.loads(source.read_text())
    report = json.loads(check(audit, "result/audit.json", reader).read_text())
    control = json.loads(check(audit, "result/control38.json", reader).read_text())
    read.collect([source])  # Схема, порядок шагов, диагностический фильтр H/C.
    for data in (report, point, control):
        require(data["accepted"] is False and data["diagnostic_only"] is True, "статус диагностики")
    row = report["points"]["38"]
    require(report["complete"] is True and report["process"] == "completed"
            and report["batch"] == solver["result/batch/receipt.sha256"]
            and (report["app"], report["solver"]) == (APP, CORE)
            and row["verified"] is True and row["diagnostic"] == point["diagnostic"], "audit.json")
    require(control["schema"] == "qcl-v843-route-check/v1" and point["h"] == control["h"] == 38
            and control["point_sha256"] == checked[source] and control["identity"] == point["identity"]
            and point["manifest_sha256"] == checked[manifest], "происхождение контроля +38")
    for key, *_ in read.stages(38):
        require(signatures[key] == batch[key+"/summary.toml"] == point["summaries"][key],
                f"сводка {key}")
    identity = point["identity"]
    model, versions = identity["model"], identity["versions"]
    cards = f"cards/{model}/examples/v843-spectrum/"
    require(model in ("S3", "M6") and identity["variant"] == model
            and batch[cards+"index.toml"] == point["index_sha256"]
            and batch[cards+"expanded.toml"] == identity["base_sha256"]
            and versions["tree_verified"] is True and versions["core_revision"] == CORE
            and versions["core_git_tree_sha1"] == TREE and versions["julia"] == "1.13.4",
            "версия возврата или карточка")
    return point, control


def scalar(value):
    return type(value) in (float, int) and math.isfinite(value)


def difference(a, b, limit, label):
    require(len(a) == len(b) and all(map(scalar, a)) and all(map(scalar, b)), label)
    delta = max(abs(x-y) for x, y in zip(a, b))
    require(delta <= limit, f"{label} — расхождение {delta:.6g} > {limit:.6g}")
    return delta


def fixed_input(data, point):
    identity, stage = point["identity"], data["stage"]
    rule = identity["field_rule"]
    require(data["schema"] == "quad28/v1" and data["accepted"] is False
            and data["diagnostic_only"] is True and stage in ("p38-H", "p38-C")
            and data["step"] == 8 and data["summary_sha256"] == point["summaries"][stage]
            and (data["app"], data["core"], data["tree"], data["model"]) == (APP, CORE, TREE, identity["model"])
            and scalar(data["mu"]) and 0 < data["required"] <= data["max_bytes"],
            "версия, этап или SHA-256 исходного состояния")
    require(identity["temperature_K"] == 140 and identity["lo_steps"] == 64 and identity["offgrid"] == 3
            and rule["phase_la"] == "aligned" and rule["transfer"] == "resolved"
            and rule["gamma_degree"] == data["degree"] == 7
            and rule["nodes"] == data["storage_nodes"] == [-.25, .25]
            and rule["weights"] == data["storage_weights"] == [.5, .5], "мера хранения или Γ")
    difference(identity["faces_nm"], FACES_NM, 16*sys.float_info.epsilon*FACES_NM[-1], "грани, нм")
    return point["stages"][stage[-1]]


def check_trial(name, trial):
    offsets, weights = trial["offsets"], trial["weights"]
    require(len(offsets) == len(weights) > 0 and len(set(offsets)) == len(offsets)
            and all(scalar(x) and -.5 < x < .5 for x in offsets)
            and all(scalar(w) and w > 0 for w in weights)
            and abs(math.fsum(weights)-1.) <= 1e-14, name+" — узлы и нормировка")
    if name in ("gl4", "whole4"):
        # Точность на полиномах проверяем отдельно с обеих сторон стыка.
        intervals = [(-.5, 0.), (0., .5)] if name == "gl4" else [(-.5, .5)]
        require(len(offsets) == 4*len(intervals), name+" — число узлов")
        for a, b in intervals:
            panel = [(x, w) for x, w in zip(offsets, weights) if a < x < b]
            require(len(panel) == 4, name+" — разбиение")
            for k in range(8):
                got = math.fsum(w*x**k for x, w in panel)
                expected = (b**(k+1)-a**(k+1))/(k+1)
                require(abs(got-expected) <= 1e-14, f"{name} — момент {k}")
    for key in ("number", "mean", *POWERS, "min_pair", "min_kinetic", "min_fresh",
                "dyson", "linear_n", "linear_p"):
        require(scalar(trial[key]), f"{name} — {key}")
    for key, size in (("profile", 11), ("faces", 12), ("mass", 4)):
        require(len(trial[key]) == size and all(map(scalar, trial[key])), f"{name} — {key}")
    # Доступен знак диагоналей L,P. Полный спектр матриц здесь не проверяется.
    limited = trial["limited"]
    require(scalar(limited) and limited == int(limited) >= 0, name+" — число срабатываний")
    for key in ("min_pair", "min_kinetic", "min_fresh", "profile", "mass"):
        value = trial[key] if scalar(trial[key]) else min(trial[key])
        require(value >= 0, f"{name} — отрицательное {key} {value}")
    for key, limit in (("dyson", 1e-8), ("linear_n", 1e-10), ("linear_p", 1e-10)):
        require(0 <= trial[key] <= limit, f"{name} — {key} {trial[key]} вне [0, {limit}]")
    difference([trial["number"]], [math.fsum(trial["profile"])], 1e-10, name+" — сумма профиля")
    faces = trial["faces"]
    mean = math.fsum((b-a)*(x+y) for a, b, x, y in zip(
        FACES_NM[:-1], FACES_NM[1:], faces[:-1], faces[1:], strict=True))/(2*FACES_NM[-1])
    difference([trial["mean"]], [mean], 1e-7, name+" — ток по граням")


def compare(name, trial, values):
    result = {}
    for key, expected in values.items():
        # Шкалы независимого чтения modular_phase_run.py и routes.py.
        limit = {"number": 1e-10, "mean": 1e-7}.get(key, 1e-9+1e-9*abs(expected))
        result[key] = difference([trial[key]], [expected], limit, f"{name} — {key}")
    return result


def check_details(trials):
    """Проверить суммы по каналам и разности без пересчёта матриц."""
    first = previous = trials["direct"]
    for key in ("direct", "shifted", "whole4", "gl2", "gl4", "adaptive"):
        trial = trials[key]
        for name, limit in (("gap", 32*sys.float_info.epsilon),
                            ("pair_error", 1.e-9), ("channel_gap", 1.e-9)):
            require(scalar(trial[name]) and 0 <= trial[name] <= limit, key+" — "+name)
        for label, channels, suffix in (("mean_products", "channels0", "0"),
                                         ("phase_products", "channels_phi", "phi")):
            row, parts = trial[label], trial[channels]
            require(all(map(scalar, row.values())) and all(map(scalar, parts.values()))
                    and row["continuity_L1"] >= 0 and row["seam_L1"] >= 0, key+" — "+label)
            compare(key, trial, {"B"+suffix: row["field_plus_fresh"], "LO"+suffix: parts["LO"],
                                 "LA"+suffix: parts["acoustic"]})
            difference([row["fresh"], row["field_plus_fresh"], row["field_plus_used"]],
                       [math.fsum(parts.values()), row["field"]+row["fresh"], row["field"]+row["used"]],
                       1.e-9, key+" — "+label)
        for label, ref in (("direct", first), ("previous", previous)):
            delta = trial[label]
            for name in ("number", "mean", "B0", "Bphi"):
                difference([delta[name]], [trial[name]-ref[name]], 1.e-14, name)
            for field, norm, name in (("profile", math.fsum, "profile_L1"), ("faces", max, "faces_max")):
                value = norm(abs(a-b) for a, b in zip(trial[field], ref[field], strict=True))
                difference([delta[name]], [value], 1.e-14, name)
            for name in ("L", "P", "n", "p", "fresh_n", "fresh_p"):
                require(scalar(delta[name]) and 0 <= delta[name] <= 1., key+" — "+name)
            require(len(delta["mass"]) == 4, "число колец")
            for a, b, d in zip(trial["mass"], ref["mass"], delta["mass"], strict=True):
                require(scalar(d) and max(0., abs(a-b)-1.e-14) <= d <= a+b+1.e-14,
                        "неравенство треугольника для оконной массы")
        previous = trial


def check_selection(data):
    """Цена адаптации учитывает повторы, прямой отклик и разбиение."""
    plan = data["selection"]
    edges = plan["bounds"]
    require(data["coverage_verified"] is False and plan["coverage_verified"] is False
            and all(map(scalar, edges)) and edges[0] == -.5 and edges[-1] == .5 and 0. in edges
            and all(x < y for x, y in zip(edges, edges[1:])), "стыки адаптивной сетки")
    trials = data["trials"]
    refined = trials["adaptive"]
    require(len(refined["weights"]) == 4*(len(edges)-1), "лишняя точка на стыке")
    require(plan["rule"]["nodes"] == refined["offsets"]
            and plan["rule"]["weights"] == refined["weights"], "изменилась итоговая мера")
    for l, r in zip(edges, edges[1:]):
        nodes = [(x, w) for x, w in zip(refined["offsets"], refined["weights"]) if l < x < r]
        require(len(nodes) == 4, "число узлов панели")
        for k in range(8):
            integral = math.fsum(w*x**k for x, w in nodes)
            exact = (r**(k+1)-l**(k+1))/(k+1)
            require(abs(integral-exact) < 1e-14, f"момент панели {k}")
    history = plan["history"]
    require(len(history) == len(edges)-2 and all(scalar(v) and v >= 0 for v in history)
            and all(v > 1 for v in history[:-1]) and plan["calls"] == 12*len(history)
            and plan["reason"] == ("budget" if history[-1] > 1 else "agreement"),
            "неверная причина остановки")
    fixed = sum(len(v["weights"]) for key, v in trials.items() if key != "adaptive")
    probes = plan["calls"]-12  # Первые GL2 и GL4 уже вычислены.
    require(data["reused"] is (len(edges) == 3)
            and data["calls"] == fixed+probes+(0 if data["reused"] else len(refined["offsets"]))
            and data["sweeps"] == data["calls"]*len(data["storage_nodes"])
            and data["distinct"] == fixed+probes, "счётчик обращений")
    require(set(data["checks"]) == {"L", "P", "sigma", "fresh_n", "fresh_p", "face_current", "mass"}
            and all(scalar(x) and 0 <= x <= 2e-8 for x in data["checks"].values()),
            "нет прямой сверки архивных массивов")


def validate(root, audit, path):
    root, audit, path = map(Path, (root, audit, path))
    checked = {path: read.digest(path)}
    data = tomllib.loads(path.read_text())
    point, control = references(root, audit, checked)
    arm = fixed_input(data, point)
    stage, trials = data["stage"], data["trials"]
    require(set(trials) == {*ORDERS, "gl4", "whole4", "adaptive"}, "набор квадратур")
    for name, trial in trials.items():
        check_trial(name, trial)
    check_details(trials)
    check_selection(data)
    rows = control["controls"][stage+"/8"]
    require([r["order"] for r in rows] == list(ORDERS.values()), "порядки контроля")
    errors = {}
    for name, ref in zip(ORDERS, rows, strict=True):
        trial = trials[name]
        for key in ("offsets", "weights"):
            difference(trial[key], ref[key], 1e-14, f"{name} — {key}")
        require(trial["limited"] == ref["limited"], name+" — ограничитель")
        a, b = ref["mean_products"], ref["phase_products"]
        errors[name] = compare(name, trial, dict(
            number=ref["number"], mean=ref["mean"], B0=a["field_plus_fresh"], Bphi=b["field_plus_fresh"],
            LO0=a["channel_LO"], LOphi=b["channel_LO"], LA0=a["channel_acoustic"], LAphi=b["channel_acoustic"]))

    step = arm["steps"][-1]
    routes.verify_split(step)
    channels, direct = step["channels"], trials["direct"]
    errors["point"] = compare("point", direct, dict(
        number=step["N"], mean=step["J"], B0=step["B0"], Bphi=step["Bphi"],
        LO0=channels["LO"][0], LOphi=channels["LO"][1], LA0=channels["acoustic"][0], LAphi=channels["acoustic"][1]))
    for key, ref, limit in (("faces", "faces", 1e-7), ("profile", "profile", 1e-10), ("mass", "window", 1e-10)):
        errors["point"][key] = difference(direct[key], step[ref], limit, "point — "+key)
    require(all(read.digest(f) == h for f, h in checked.items()), "файлы изменились при чтении")
    return dict(verified=True, accepted=False, diagnostic_only=True, model=data["model"], stage=stage,
                solver_receipt_sha256=checked[root/"receipt"], audit_receipt_sha256=checked[audit/"receipt"],
                summary_sha256=data["summary_sha256"], result_sha256=checked[path],
                first_failure=arm["first_failure"], failures=step["failures"], absolute_errors=errors,
                internal_only=["gl4", "whole4", "adaptive"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("root", "audit", "path"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    try:
        report = validate(args.root, args.audit, args.path)
    except (OSError, KeyError, TypeError, ValueError, IndexError, ArithmeticError) as error:
        print(json.dumps(dict(verified=False, accepted=False, diagnostic_only=True, reason=str(error)),
                         ensure_ascii=False))
        sys.exit(1)
    print(json.dumps(report, ensure_ascii=False, allow_nan=False, sort_keys=True))
