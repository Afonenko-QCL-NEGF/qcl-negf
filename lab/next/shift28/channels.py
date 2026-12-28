"""Сравнить подписанные point27.json и point35.json в двух семействах V843.

Применяется к малым возвратам после сверки родительских suite и app.rev.
Использует только пары 28 декабря с проверенными карточками. Вспомогательные
точки при других напряжениях не влияют на вывод.
"""
import argparse
import json
from pathlib import Path

if __package__:
    from . import diagnose, read
else:
    import diagnose, read

# У двух опубликованных версий совпали 216 входов для каждого правила LA
# на общих моделях, в том числе карточки +27 и +35. Дополнительные модели
# доступны только во второй версии. Сохраняем исходную ревизию каждой точки.
FIRST = "8f8db9f453908031b3e0833de7234c7b23fc11e0"
NEXT = "c3c945c02c9e0682acaa300475b492ac143ed452"
SOLVER = "2b7c2ae2b7e6bab07a5eb4a435c6b4fcc5029c84"
TREE = "2d4b902a8aafb0b146649667ff51326c94d31220"
BASE = "f4b6197ca04282abd7f54f3b2074ef36cae8226d7f1ad21705c36a8dd590eedb"
PROFILE = "37cdc8fdd85137b7646a504c5b82fd792da44b74dda040e9ebdd7544f075cc1b"
FAMILIES = {"S": ("S3", "S4", "S5"), "M": ("M6", "M7", "M8")}
RULES = ("aligned", "overlap")
FIELDS = (27, 35)
DV = (FIELDS[1]-FIELDS[0])*read.UNIT_MV


def protocol(data, source):
    """Проверить меру и состав рассеяния. Сравнить общий вход без имени модели."""
    settings = diagnose.settings(data, source["app"])
    identity = settings["identity"]
    model = identity.pop("model")
    family = model[0]
    read.require(family in FAMILIES and model in FAMILIES[family], "unknown model")
    allowed = (FIRST, NEXT) if model in ("S3", "M6", "M8") else (NEXT,)
    read.require(settings.pop("app") in allowed, "incompatible app revision")
    versions = identity["versions"]
    read.require(versions["core_revision"] == SOLVER and versions["core_git_tree_sha1"] == TREE,
              "different Solver")
    # На QC для того же проверенного дерева допускается штатный обход
    # Windows. Оставляем способ проверки рядом с источником каждой точки.
    identity["versions"] = {**versions, "runner": {
        k: v for k, v in versions["runner"].items() if k != "commit"}}
    method = identity["versions"].pop("tree_method", "Pkg.GitTools.tree_hash")
    read.require(method in ("windows-regular-files", "Pkg.GitTools.tree_hash"),
                 "unknown tree verification")
    source["tree_method"] = method
    la = identity["phase_rule"]["phase_la"]
    variant = model if la == "aligned" else model+"+LA-overlap-v1"
    read.require(la in RULES and identity.pop("variant") == variant, "different LA variant")
    read.require(identity["base_sha256"] == BASE and identity["profile_sha256"] == PROFILE
              and identity["lo_steps"] == 64, "different V843 input")
    field = dict(nodes=[-.25, .25], weights=[.5, .5], phase_la=la, gamma_degree=7,
                 transfer="resolved", real_history=True, reduce_la=True,
                 grouped_free_la=True, regularize=True)
    read.require(identity["field_rule"] == field and
              identity["phase_rule"] == dict(field, regularize=False, flux_steps=0),
              "different phase measure or preparation")
    policy = settings["policy"]
    read.require(policy["Z"] == dict(prepare="thermal", history=10, blend=.5, requested=224)
              and policy["field"] == dict(prepare="transfer", history=16 if family == "S" else 20,
                                           blend=.5, requested=1040), "different preparation")
    rank = FAMILIES[family].index(model)
    channels = {"LO", "acoustic", "impurity", *("alloy", "IFR")[:rank]}
    for k, count in dict(Z=5, F=1, D2=2, C0=1, H=8, C=8).items():
        stage = data["stages"][k]
        if k not in diagnose.ARMS:
            read.require(stage["flux_steps"] == 0, "unexpected flux on "+k)
        if k in ("F", "D2", "C0"):
            read.require((stage["prepare"], stage["history"], stage["blend"], stage["requested"])
                         == ("none", 10, .5, 0), "unexpected preparation on "+k)
        steps = stage["steps"]
        read.require(len(steps) == count, "wrong step count on "+k)
        read.require(all(set(step["channels"]) == channels for step in steps),
                     "wrong scattering channels on "+k)
    return (family, la), model, settings


def value(interval, by_start, flags):
    lo, hi = interval
    sign = "unknown" if flags or lo <= 0 <= hi else "positive" if lo > 0 else "negative"
    return dict(interval=interval, by_start=by_start, flags=flags, sign=sign)


def difference(after, before, scale=1., extra=()):
    if after is None or before is None:
        return None
    a, b = after["interval"], before["interval"]
    bounds = [(a[0]-b[1])/scale, (a[1]-b[0])/scale]
    arms = {k: (after["by_start"][k]-before["by_start"][k])/scale for k in diagnose.ARMS}
    return value(bounds, arms, sorted(set(after["flags"]+before["flags"]+list(extra))))


def measurement(model, row):
    diag = row["diagnostic"]
    flags = [f'{model}@{row["h"]}:{key}' for key in diag["failed"]]
    return value(row["J_range"], {k: row["arms"][k]["J"] for k in diagnose.ARMS}, flags)


def section(family, la, rows):
    models = FAMILIES[family]
    points, missing, repeated = {}, [], []
    for model in models:
        for h in FIELDS:
            candidates = rows.get((model, h), [])
            key = f"{model}@{h}"
            if not candidates:
                missing.append(key)
            elif len(candidates) > 1:
                repeated.append(key)
            else:
                points[model, h] = candidates[0]
    currents = {k: measurement(k[0], row) for k, row in points.items()}
    changed_zero = {m for m in models if all((m, h) in points for h in FIELDS)
                    and points[m, 27]["zero_sha256"] != points[m, 35]["zero_sha256"]}

    def pair(line, involved):
        extra = [m+":zero" for m in involved if m in changed_zero]
        return dict(at27=line[0], at35=line[1],
                    change=difference(line[1], line[0], extra=extra),
                    slope=difference(line[1], line[0], scale=DV, extra=extra))

    by_model = {m: pair([currents.get((m, h)) for h in FIELDS], [m]) for m in models}
    base, alloy, both = models
    effects = {}
    # Для суммы берём крайние модели напрямую, чтобы не учитывать дважды
    # неопределённость средней и сохранить результат при её отсутствии.
    for name, old, new in (("alloy", base, alloy), ("IFR", alloy, both), ("both", base, both)):
        line = [difference(currents.get((new, h)), currents.get((old, h))) for h in FIELDS]
        effects[name] = dict(before=old, after=new, **pair(line, [old, new]))
    evidence = {}
    for (model, h), r in points.items():
        evidence[f"{model}@{h}"] = dict(source=r["source"], zero=r["zero_sha256"],
                                         first={k: r["arms"][k]["first"] for k in diagnose.ARMS},
                                         failed=r["diagnostic"]["failed"])
    return dict(family=family, la=la, models=by_model, effects=effects, evidence=evidence,
                missing=missing, ambiguous=repeated)


def compare(paths):
    groups, exclusions, seen = {}, [], set()
    for path in sorted(paths):
        data, source = diagnose.checked(path, None, False)
        if data["h"] not in FIELDS:
            continue
        try:
            key, model, settings = protocol(data, source)
        except (KeyError, ValueError) as error:
            exclusions.append(dict(source=source, reason=str(error)))
            continue
        marker = source["app"], source["sha256"]
        if marker in seen:
            continue
        seen.add(marker)
        row = diagnose.describe(data, source)
        settings_key = diagnose.canonical(settings)
        common, points = groups.setdefault(key, (settings_key, {}))
        read.require(common == settings_key, "inconsistent common input within "+" ".join(key))
        points.setdefault((model, data["h"]), []).append(row)
    result = []
    for family in FAMILIES:
        for la in RULES:
            key = family, la
            common, points = groups.get(key, (None, {}))
            result.append(dict(common=json.loads(common) if common else None,
                               **section(family, la, points)))
    return dict(schema="qcl-shift28-channels/v1", diagnostic_only=True, accepted=False,
                units=dict(current="A/cm²", slope="A/(cm² mV)"), delta_mV=DV,
                series=result, excluded=exclusions)


def cell(v):
    if v is None:
        return "—"
    a = v["by_start"]
    flags = ", ".join(v["flags"])
    lo, hi = v["interval"]
    label = f'{a["H"]:.11g} / {a["C"]:.11g} · [{lo:.11g}, {hi:.11g}]'
    return label+" · "+flags if flags else label


def table(report):
    lines = ["# V843 при 140 К · изменение тока при добавлении рассеяния", "",
             "Точки +27 и +35 соответствуют 15,4828125 и 20,0703125 мВ за период. "
             "В ячейках указаны H₈ / C₈ и интервал по обоим стартам, восьми шагам и граням. "
             "Ток дан в А/см², наклон в А/(см²·мВ). Разности рассчитаны между "
             "полными моделями, включая изменение состояния. Для IFR уже включён сплав. "
             "Последняя колонка делит изменение между полями на 4,5875 мВ.",
             "", "Интервалы не учитывают погрешность сетки. Пустая ячейка означает нехватку "
             "сопоставимых данных. Отказ мягкого фильтра или смена нуля ограничивают "
             "вывод о знаке. Физическая приёмка не присваивается."]
    for s in report["series"]:
        lines += ["", f'## {s["family"]} · LA {s["la"]}', ""]
        if s["missing"]:
            lines.append("Нет данных для "+", ".join(s["missing"])+".")
        if s["ambiguous"]:
            lines.append("Неоднозначные повторы для "+", ".join(s["ambiguous"])+".")
        if not s["evidence"]:
            continue
        lines += ["", "| Модель или добавка | +27 | +35 | Изменение от +27 до +35 | Наклон |",
                  "|---|---|---|---|---|"]
        def line(name, row):
            cells = [cell(row[k]) for k in ("at27", "at35", "change", "slope")]
            lines.append("| "+" | ".join([name, *cells])+" |")
        for model, row in s["models"].items():
            line(model, row)
        for key, name in (("alloy", "Сплав"), ("IFR", "IFR"), ("both", "Обе добавки")):
            row = s["effects"][key]
            line(f'{name} · {row["after"]} − {row["before"]}', row)
        lines.append("")
        for label, src in s["evidence"].items():
            failures = [k+" "+(" · ".join(map(str, v)) if v else "нет")
                        for k, v in src["first"].items()]
            lines.append(f'- {label} · первый отказ Solver · '+", ".join(failures))
    if report["excluded"]:
        lines += ["", "## Исключены из сравнения", ""]
        lines.extend(f'- {r["source"]["path"]} · {r["reason"]}' for r in report["excluded"])
    return "\n".join(lines)+"\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--markdown", type=Path)
    args = parser.parse_args()
    result = compare(args.files)
    read.write(args.output, diagnose.canonical(result)+"\n")
    if args.markdown:
        read.write(args.markdown, table(result))


if __name__ == "__main__":
    main()
