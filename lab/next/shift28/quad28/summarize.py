"""Сверить короткие квитанции и выписать таблицы этапа II без двоичных массивов."""
from pathlib import Path
import argparse
import json
import tomllib

if __package__:
    from . import validate as audit
else:
    import validate as audit


def checked(folder):
    digest = audit.read.digest
    manifest = audit.receipt(folder/"receipt")
    audit.require((folder/"outcome").read_text().strip() == "0", "выход процесса")
    audit.require({"launch.sha256", "controls", "tests.log", "before.log", "run.time"} <= manifest.keys(),
                  "неполная квитанция")
    for item, signature in manifest.items():
        path = folder/item
        audit.require(path.resolve().is_relative_to(folder.resolve()) and digest(path) == signature,
                      "неверная подпись "+item)
    return manifest


def observations(receipts, source):
    files = checked(source)
    launch = audit.receipt(source/"launch.sha256")
    tag, model, *arms = (source/"controls").read_text().split()
    audit.require((tag, model) in (("s2", "S3"), ("m2", "M6")) and arms == ["H", "C"], "источник +38")
    for arm in arms:
        output = "result/p38-"+arm+"/result.toml"
        report = "result/"+arm+".json"
        audit.require({output, report} <= files.keys(), "нет полного возврата")
        record = audit.validate(receipts/("pubn"+tag), receipts/("pubna"+tag), source/output)
        audit.require(record["model"] == model and record["stage"] == "p38-"+arm
                      and record == json.loads((source/report).read_text()), "изменена проверка")
        result = tomllib.loads((source/output).read_text())
        for part in ("problem", "quadrature", "rules", "sigma"):
            name = "modular_fixed_"+part+".jl"
            audit.require(result["code"][name] == launch["src/numerics/linked/"+name],
                          "файл прототипа "+name)
        yield model+" "+arm, result


def check_errors(value, result):
    limits = {"number": 1.e-10, "profile": 1.e-10, "mass": 1.e-10, "mean": 1.e-7, "faces": 1.e-7}
    for label in ("mean_products", "phase_products"):
        for field in ("field_plus_used", "energy_continuity", "continuity_L1", "seam_L1"):
            limits[label+"."+field] = 1.e-7 if field.endswith("_L1") else 1.e-9
    for name, row in value["additional"].items():
        trial = result["trials"][name]
        audit.require(set(row) == set(limits) | set(audit.POWERS)
                      and value["calls"][name] == len(trial["weights"]), "неполный независимый ответ")
        for key, err in row.items():
            audit.require(audit.scalar(err) and err >= 0, "ошибка независимого ответа")
            limit = limits[key] if key in limits else 1.e-9*(1+abs(trial[key])+err)
            audit.require(err <= limit, name+" — "+key)
    for name, row in value["higher"].items():
        count = 2*int(name[2:])
        audit.require(len(row["weights"]) == len(row["offsets"]) == value["calls"][name] == count
                      and all(audit.scalar(w) and w > 0 for w in row["weights"])
                      and abs(sum(row["weights"])-1) <= 1.e-14
                      and all(audit.scalar(x) and -.5 < x < .5 for x in row["offsets"])
                      and len(row["mass"]) == 4, name+" — правило")
        d = row["previous"]
        metrics = [*row["mass"], d["number"], d["profile_L1"], d["faces_max"],
                   d["phase_products"]["field_plus_fresh"]]
        audit.require(all(audit.scalar(x) and x >= 0 for x in metrics)
                      and audit.scalar(row["phase_products"]["field_plus_fresh"]), name+" — сравнение")


def independent(folder, parents):
    """Связать независимые измерения с точными квитанциями обоих стартов."""
    manifest = checked(folder)
    verified = {}
    for row in (folder/"controls").read_text().splitlines():
        tag, job, signature, *arms = row.split()
        audit.require(signature in parents, "другая исходная квитанция")
        src = parents[signature]
        audit.require((src/"controls").read_text().split()[0] == tag, "другая модель")
        for arm in arms:
            path = "result/"+job+"-"+arm+".json"
            audit.require(path in manifest, "пропущен независимый контроль")
            value = json.loads((folder/path).read_text())
            expected = json.loads((src/"result"/(arm+".json")).read_text())
            label = expected["model"]+" "+arm
            audit.require(value["basic"] == expected and not value["remaining_internal"]
                          and label not in verified and value["diagnostic_only"] is True
                          and value["coverage_verified"] is False and value["accepted"] is False,
                          "статус независимого контроля")
            audit.require(set(value["additional"]) == set(expected["internal_only"])
                          and set(value["higher"]) == ({"gl8", "gl12"} if arm == "H" else set()),
                          "набор независимых проверок")
            check_errors(value, tomllib.loads((src/"result"/expected["stage"]/"result.toml").read_text()))
            verified[label] = value
    return verified


def line(*values):
    def fmt(x):
        return f"{x:.6g}" if isinstance(x, float) else str(x)
    return "| "+" | ".join(map(fmt, values))+" |"


def table(columns, rows):
    yield line(*columns)
    yield line(*(["---"]*len(columns)))
    for row in rows:
        yield line(*row)
    yield ""


def tables(data):
    def measures():
        for label, obs in data.items():
            for key in ("direct", "shifted", "whole4", "gl2", "gl4", "adaptive"):
                trial = obs["trials"][key]
                d = trial["direct"]
                yield (label, key, d["number"], d["profile_L1"], d["mean"], d["faces_max"],
                       max(trial["mass"]), 1.e3*trial["B0"], 1.e3*trial["Bphi"])

    def injections():
        for label, obs in data.items():
            for key, name in (("direct", "от середин"), ("previous", "от gl4")):
                d = obs["trials"]["adaptive"][key]
                yield (label, name, d["n"], d["p"], d["L"], d["P"], d["fresh_n"], d["fresh_p"])

    def products():
        for label, obs in data.items():
            trial = obs["trials"]["adaptive"]
            avg, phase = trial["mean_products"], trial["phase_products"]
            yield (label, 1.e3*phase["field_plus_used"], 1.e3*phase["field_plus_fresh"],
                   1.e3*(trial["B0"]-trial["Bphi"]), 1.e3*(trial["LO0"]-trial["LOphi"]),
                   1.e3*(trial["LA0"]-trial["LAphi"]), avg["continuity_L1"], phase["continuity_L1"])

    yield "### Наблюдаемые"
    yield ""
    yield "Δ взяты от direct того же старта. N и норма L¹ изменения профиля — в долях N₀,"
    yield "ток и максимум изменения по граням — в А/см². D — максимум по кольцам"
    yield "нормы Фробениуса отклонения оконной массы от I, делённой на √11."
    yield "Оба баланса свежей пары даны в мВт/см²."
    yield ""
    yield from table(("Старт", "Правило", "ΔN", "Профиль", "ΔJ", "Грани", "D", "B₀", "Bφ"), measures())
    yield "### Инжекции и кинетики"
    yield ""
    yield "Величины после адаптации в сравнении с исходными серединами и с gl4."
    yield "Относительная норма разности средних в каждой энергетической ячейке"
    yield "берётся по всем z,E,k с весами колец. Знаменатель — большая из двух норм."
    yield "Первые два столбца чисел относятся к измерению прежней пары, последние"
    yield "два — к результату рассеяния до проекции."
    yield ""
    yield from table(("Старт", "Отсчёт", "n", "p", "L", "P", "n′", "p′"), injections())
    yield "### Произведения на адаптивной мере"
    yield ""
    yield "Первые два значения — Bφ с использованной и свежей парой. Далее B₀−Bφ"
    yield "для свежей пары и в том числе разности по LO и LA, всё в мВт/см²."
    yield "Две невязки непрерывности рассчитаны с использованной парой, А/см²."
    yield ""
    yield from table(("Старт", "Bφ исп.", "Bφ свеж.", "Разность", "LO", "LA", "L¹₀", "L¹φ"), products())


def checks(data):
    yield "### Контроль более высоких порядков"
    yield ""
    yield "Независимый Analysis на H. Разности по модулю от предыдущего правила"
    yield "в последовательности adaptive → GL8 → GL12. Профиль здесь сравнивается"
    yield "до суммирования по кольцам. Единицы те же, что в первой таблице."
    yield ""
    rows = []
    for label, item in data.items():
        for key in ("gl8", "gl12"):
            if key not in item["higher"]:
                continue
            high = item["higher"][key]
            d = high["previous"]
            rows.append((label, key, item["calls"][key], d["number"], d["profile_L1"],
                         d["faces_max"], max(high["mass"]), 1.e3*high["phase_products"]["field_plus_fresh"],
                         1.e3*d["phase_products"]["field_plus_fresh"]))
    yield from table(("Старт", "Правило", "Проб", "δN", "Профиль", "Грани", "D", "Bφ", "δBφ"), rows)


def equal_cost(folder, analysis, data, verified):
    """Сравнение с GL12 в одном читателе. Обе меры требуют ровно 16 проб."""
    if __package__:
        from .symmetric import panels
    else:
        from symmetric import panels
    files = checked(folder)
    audit.require("measure.toml" in files, "нет подписанной меры")
    rule = tomllib.loads((folder/"measure.toml").read_text())
    parents = [s.split() for s in (analysis/"controls").read_text().splitlines()]
    rows = []
    seen = set()
    for row in (folder/"controls").read_text().splitlines():
        tag, job, parent, arm = row.split()
        name = "result/"+job+"-"+arm+".json"
        audit.require(name in files and [tag, job, parent, "H", "C"] in parents,
                      "исходная квитанция сравнения")
        result = json.loads((folder/name).read_text())
        basic = result["basic"]
        label = basic["model"]+" "+arm
        ref = verified[label]
        audit.require(result["calls"] == ref["calls"]["gl8"] == 16
                      and label not in seen and arm == "H" and basic == ref["basic"]
                      and result["accepted"] is False and result["diagnostic_only"] is True
                      and result["coverage_verified"] is False and result["measure_sha256"] == files["measure.toml"]
                      and result["guard_sha256"] == audit.read.digest(analysis/name),
                      "источник симметричной проверки")
        seen.add(label)
        x, w = panels(rule, data[label]["trials"]["adaptive"])
        audit.require(x == result["offsets"] and w == result["weights"], "другая мера")
        high = ref["higher"]["gl12"]
        for key, trial in (("4 × GL4", result), ("2 × GL8", ref["higher"]["gl8"])):
            power = "field_plus_fresh"
            diffs = [abs(trial[k]-high[k]) for k in ("number", "mean")]
            diffs += [abs(trial[k][power]-high[k][power]) for k in ("mean_products", "phase_products")]
            audit.require(len(trial["mass"]) == 4 and all(audit.scalar(v) and v >= 0
                          for v in diffs+trial["mass"]), "разность или норма массы")
            rows.append((label, key, *diffs, max(trial["mass"])))
    audit.require(seen == {k for k in verified if k.endswith(" H")}, "пропущен старт H")
    yield "### Равная цена двух правил"
    yield ""
    yield "Analysis, по 16 узлов на правило. Модули разностей с GL12 по половинам."
    yield "N в долях N₀, J в А/см², обе мощности в Вт/см². D — само отклонение"
    yield "оконной массы от I в прежней нормировке."
    yield ""
    yield from table(("Старт", "Панели × порядок", "δN", "δJ", "δB₀", "δBφ", "D"), rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipts", type=Path)
    parser.add_argument("sources", nargs="+", type=Path)
    parser.add_argument("--analysis", type=Path)
    parser.add_argument("--symmetric", type=Path)
    args = parser.parse_args()
    if args.symmetric and not args.analysis:
        parser.error("--symmetric требует --analysis")
    rows = {}
    for folder in args.sources:
        for label, value in observations(args.receipts, folder):
            audit.require(label not in rows, "дубликат "+label)
            rows[label] = value
    report = list(tables(rows))
    if args.analysis:
        parents = {audit.read.digest(p/"receipt"): p for p in args.sources}
        verified = independent(args.analysis, parents)
        audit.require(verified.keys() == rows.keys(), "сверены не все старты")
        report.extend(checks(verified))
        if args.symmetric:
            report.extend(equal_cost(args.symmetric, args.analysis, rows, verified))
    print("\n".join(report).rstrip())
