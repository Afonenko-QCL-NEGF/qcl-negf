"""Пять опор V843 140 К из малых подписанных отчётов bind.py.

Формирует две архивные карты или шесть карт IV6. Пробелы в цепочке, разные нули и
несовместимые настройки исключают сравнение. Строгая приёмка требует
других свидетельств, которых нет в qcl-shift28-point/v1.
"""
import argparse
import json
import math
from pathlib import Path
import re
import sys
from xml.etree import ElementTree as ET

if __package__:
    from . import bind
else:
    # В слоте python -I не включает каталог основного сценария в sys.path.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import bind

read, diagnose, require = bind.read, bind.diagnose, bind.require
MODELS = ("S3", "M6")
FIELDS = (0, -1, 1, 27, 35)
PROFILE = "37cdc8fdd85137b7646a504c5b82fd792da44b74dda040e9ebdd7544f075cc1b"
BASE = {
    64: "f4b6197ca04282abd7f54f3b2074ef36cae8226d7f1ad21705c36a8dd590eedb",
    192: "8f24f35b315da089c8a61824ab35ba2b0859e5bb1637288af309315cdc49d39b",
    256: "7a289f69bc0baf7ad5d0334a7c20961063904de8a84c003d153c9f0445a5ddca",
}
FACES = (0., 4.4, 7.525, 10.65, 11.74, 18.39, 20.67, 24.91, 29.15, 30.06, 33.11, 36.16)
PENDING = ("full_mass", "peaks", "refinement", "grid_convergence")
BAD_DATA = (ValueError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError, OSError)


def settings(model, preview, la):
    require(model in bind.IV6 and la in ("aligned", "overlap"), "model or LA")
    n, m = (64, 2) if preview else (192, 12) if model.startswith("S") else (256, 9)
    return dict(phase_la=la, charge_method="legacy", balance_flux=True, positive_flux_steps=16,
                transfer_steps=1040, thermal_history=10, thermal_steps=256 if n == 256 else 224,
                field_history=16 if model.startswith("S") else 20, midpoints=m, lo_steps=n)


def phase_rule(spec, role, h):
    m = spec["midpoints"]
    transfer = role in ("H", "C")
    prepared = transfer or role == "Z"
    rule = dict(nodes=[(j+.5)/m-.5 for j in range(m)], weights=[1./m]*m, transfer="resolved",
                phase_la=spec["phase_la"], gamma_degree=7, real_history=prepared, regularize=transfer,
                flux_steps=spec["positive_flux_steps"] if transfer and 0 < h <= 64 else 0,
                reduce_la=prepared, grouped_free_la=True)
    if transfer:
        rule["charge_method"] = spec["charge_method"]
    if role == "C0":
        rule["exchange"] = .01
    return rule


def check_stage(data, spec, key, parent, mode, count, repeat, *, iv6=None):
    hashes = data["summaries"]
    record = data["execution"]["stages"][key]
    route, usage = record["execution_route"], record["method_usage"]
    role = key.split("-")[-1]
    model = data["identity"]["model"]
    h = 0 if role in ("Z", "Zr") else data["h"]
    transfer = role in ("H", "C")
    flux = 16 if transfer and h > 0 else 0
    requested = spec["transfer_steps"] if transfer else spec["thermal_steps"] if role == "Z" else 0
    history = spec["field_history"] if transfer else spec["thermal_history"]
    prepare = "transfer" if transfer else "thermal" if role == "Z" else "none"
    require(record["series_stage"] == key and record["summary_sha256"] == hashes[key]
            and record["previous_sha256"] == hashes.get(parent), key+" wrong parent or stage")
    expected = dict(start=mode or "seed", origin_seed_factor=1., model=model,
                    representation="bdd_coordinates", la="inelastic_paired", periods=9,
                    groups="one_per_channel" if model.startswith("S") else "two_lo_one_elsewhere",
                    shift=h*(spec["lo_steps"]//64)*3, prepare=prepare, steps=requested, free=count,
                    history=history if requested else 0, check_pairs=True, accelerator="diagonal",
                    phase_la=spec["phase_la"], free_transfer="resolved", flux_steps=flux)
    if iv6:
        expected["discretization_version"] = 1
    if role == "Z":
        expected["seed_meV"] = .5
    if transfer:
        expected["charge_method"] = "legacy"
    if role == "C0":
        expected["exchange_fraction"] = .01
    require(diagnose.canonical(route) == diagnose.canonical(expected), key+" execution_route")
    prepared = usage["preparation_steps"]
    require(usage["requested_steps"] == requested and usage["free_steps"] == count
            and usage["inherited"] == 0 and usage["flux_steps"] == flux
            and (flux < prepared <= requested if requested else prepared == 0)
            and usage["phase"]["operator_counts"] == ("recorded" if prepared else "no_preparation"),
            key+" method_usage")
    require(usage["history_depth"] == history and usage["linear_steps"] == 0
            and usage["history_steps"] == usage["blend_steps"] == prepared-flux
            and 0 <= usage["combined_steps"] <= prepared-flux, key+" history or blending")
    if prepared:
        # На одном общем канале LA overlap вызывает свёртку один раз,
        # aligned отдельно по каждому внутреннему узлу, как в Analysis.
        calls = 1 if spec["phase_la"] == "overlap" else spec["midpoints"]
        counts = usage["phase"]
        require(counts["common_la_calls"] == calls*prepared
                and counts["blocked_la_calls"] == counts["reused_pairs"] == 0,
                key+" measured LA calls or reuse")
    if repeat:
        return
    stage = data["stages"][role]
    require((stage["prepare"], stage["requested"], stage["prepared"], stage["history"],
             stage["flux_steps"], stage["blend"]) == (prepare, requested, prepared, history, flux, .5)
            and stage["la_check"] in ("direct", "convolution") and stage["transfers"] == 3*(count-1)
            and [r["i"] for r in stage["steps"]] == list(range(1, count+1)), key+" schedule")
    require(all(set(s["channels"]) == bind.channels(model) and len(s["faces"]) == len(FACES)
                for s in stage["steps"]), key+" channels or faces")
    for step in stage["steps"]:
        if iv6:
            require(len(step["window"]) == 4 and all(type(w) in (float, int) and 0 <= w <= .001
                    for w in step["window"]), key+" spectral window")
            if role == "Z":
                require(max(map(abs, step["faces"])) <= .05, key+" zero face current")
        different = sorted(step["independent"]["disagreements"])
        require(not different, f"{key} step {step['i']} Solver/Analysis "+", ".join(different))


def describe(data, source, preview, la, *, iv6=None):
    identity, execution = data["identity"], data["execution"]
    bind.check_point(data, execution["app"], iv6)
    if iv6:
        require(not preview and la == "overlap" and execution.get("iv6_sha256") == iv6["sha256"],
                "different IV6 plan or operator")
    h, model = data["h"], identity["model"]
    diagnose.settings(data, execution["app"])
    spec = settings(model, preview, la)
    n, m = spec["lo_steps"], spec["midpoints"]
    budget = execution["settings"]["transfer_steps"]
    require(budget == spec["transfer_steps"], f"лимит подготовки {budget} вместо {spec['transfer_steps']}")
    require(execution["preview"] is preview and identity["lo_steps"] == n, "другая мера preview или ось")
    require(diagnose.canonical(execution["settings"]) == diagnose.canonical(spec),
            "другие настройки index.settings")
    require(identity["base_sha256"] == BASE[n] and identity["profile_sha256"] == PROFILE
            and identity["variant"] == (model if la == "aligned" else model+"+LA-overlap-v1")
            and all(abs(x-y) <= 16*math.ulp(1.)*FACES[-1]
                    for x, y in zip(identity["faces_nm"], FACES, strict=True)), "другой профиль или грани")
    require(identity["phase_rule"] == phase_rule(spec, "Z", 0) and set(PENDING) <= set(data["pending"]),
            "zero rule or scope")
    if h:
        require(identity["field_rule"] == phase_rule(spec, "H", h), "field rule")
    require(set(execution["stages"]) == set(data["summaries"]), "incomplete execution")
    for args in read.stages(h):
        check_stage(data, spec, *args, iv6=iv6)
    row = diagnose.describe(data, source)
    row["identity"] = identity
    row["summaries"] = data["summaries"]
    row["index_sha256"] = data["index_sha256"]
    row["method_usage"] = {k: v["method_usage"] for k, v in execution["stages"].items()}
    row["violations"] = {}
    for k, v in data["stages"].items():
        arm = diagnose.arm(v)
        row["violations"][k] = dict(first=arm["first"], solver=arm["failed"],
                                    analysis=arm["independent_failed"], disagreements=arm["disagreements"])
    row["unchecked"] = sorted({k for v in data["stages"].values() for step in v["steps"]
                               for k in step["independent"]["unchecked"]})
    row["accepted"] = False
    return row


def entries(receipt):
    stamp = read.digest(receipt)
    paths = {}
    for line in receipt.read_text(encoding="utf-8").splitlines():
        match = re.fullmatch(r"([0-9a-f]{64}) [ *](?:\./)?(point(-?\d+)\.json)", line)
        require(match or not re.search(r"point-?\d+\.json", line), "invalid point signature")
        if match:
            h = int(match[3])
            require(h not in paths, "duplicate receipt entry")
            paths[h] = (receipt.parent/match[2], match[1])
    require(paths and stamp == read.digest(receipt), "missing reports or changed receipt")
    return paths


def collect(receipts, *, preview=False, la="aligned", iv6=None):
    require(not iv6 or (not preview and la == "overlap"), "IV6 requires overlap and no preview")
    grouped, exclusions = {}, []
    for receipt in receipts:
        try:
            paths = entries(receipt)
        except BAD_DATA as error:
            exclusions.append(dict(receipt=str(receipt), reason=str(error)))
            continue
        for h, (path, sig) in paths.items():
            if h not in FIELDS:
                continue
            source = dict(receipt=str(receipt), path=str(path), sha256=sig)
            try:
                require(read.digest(path) == sig, "changed report")
                data = json.loads(path.read_text(encoding="utf-8"))
                diagnose.canonical(data)  # Запрет NaN и Inf во всём отчёте
                require(read.digest(path) == sig and data["h"] == h, "changed report or field")
                source["model"] = data["identity"]["model"]
                row = describe(data, source, preview, la, iv6=iv6)
                # У общего Z может быть несколько описей разных подборок полей.
                # Лишь совпадение сводок и самих измерений позволяет убрать копию.
                measurement = {k: v for k, v in row.items() if k not in ("source", "index_sha256")}
                grouped.setdefault((source["model"], h), {})[diagnose.canonical(measurement)] = row
            except BAD_DATA as error:
                exclusions.append(dict(source, h=h, reason=str(error)))
    maps = {}
    for model in (bind.IV6 if iv6 else MODELS):
        points, valid = [], {}
        for h in FIELDS:
            rows = list(grouped.get((model, h), {}).values())
            issues = [e["reason"] for e in exclusions if e.get("model") == model and e["h"] == h]
            if len(rows) == 1:
                row = valid[h] = rows[0]
                status = "zero" if not h else "screen_pass" if row["diagnostic"]["stable"] else "screen_fail"
            else:
                status = "ambiguous" if rows else "excluded" if issues else "missing"
            points.append(dict(h=h, mV=h*read.UNIT_MV, status=status, reports=rows, excluded=issues))

        def pair(a, b, calculate):
            if not {0, a, b} <= valid.keys():
                return dict(available=False, reason="missing or ambiguous point")
            if len({(valid[i]["summaries"]["Z"], valid[i]["summaries"]["Zr"]) for i in (0, a, b)}) != 1:
                return dict(available=False, reason="different zero or replay")
            return dict(available=True, **calculate(valid[a], valid[b]))

        maps[model] = dict(settings=settings(model, preview, la), points=points,
                           weak=pair(-1, 1, diagnose.weak), J35_minus_J27=pair(27, 35, diagnose.secant))
    versions = (dict(app=iv6["app"], core=iv6["solver"], tree=iv6["tree"], iv6_sha256=iv6["sha256"])
                if iv6 else dict(app=bind.APP, core=bind.CORE, tree=bind.TREE))
    return dict(schema="qcl-iv29-map/v1", **versions,
                temperature_K=140, preview=preview, phase_la=la, accepted=False, diagnostic_only=True,
                units=dict(mV="mV/period", J="A/cm²", power="W/cm²", slope="A/(cm² mV)"),
                models=maps, exclusions=exclusions)


STATUS = {"zero": "опора Z", "screen_pass": "фильтр пройден", "screen_fail": "фильтр нарушен",
          "missing": "нет отчёта", "ambiguous": "несколько возвратов", "excluded": "вход исключён"}


def markdown(report, model):
    part = report["models"][model]
    s = part["settings"]
    mode = "Обзорная" if report["preview"] else "Уточнённая"
    lines = [f"# V843 · {model} · 140 К · LA {s['phase_la']}", "",
             f"{mode} мера {s['lo_steps']} × 3 × {s['midpoints']}. БДД на 11 ячейках.",
             "Диагностика, строгих точек нет. Ток дан в А/см². Для нуля показан последний шаг Z, "
             "для поля — последние шаги H и C. Размах включает все прямые шаги и грани.", "",
             f"![Диагностические опоры {model}]({model}.svg)", "",
             "| Индекс | мВ за период | Статус | Z или H | C | Размах J | Нарушения |",
             "|---:|---:|---|---:|---:|---|---|"]
    for point in part["points"]:
        h = point["h"]
        label = f"{h:+d}" if h else "0"
        left = f"| {label} | {point['mV']:.7f} | {STATUS[point['status']]} |"
        if not point["reports"]:
            issues = " · ".join(point["excluded"]) or "—"
            lines.append(f"{left} — | — | — | {issues} |")
        for row in point["reports"]:
            diag = row.get("diagnostic")
            bounds = row["J_range"] if h else row["Z"]["J_range"]
            values = f"{diag['J_H']:.8g} | {diag['J_C']:.8g}" if h else f"{row['Z']['J']:.8g} | —"
            problems = list(diag["failed"]) if diag else []
            for role in (("Z", "H", "C") if h else ("Z",)):
                v = row["violations"][role]
                names = sorted(set(v["solver"]+v["analysis"]))
                if names:
                    first = v["first"]
                    label = f"{role} шаг {first[0]} ({first[1]})" if first else role
                    problems.append(label+" — "+", ".join(names))
            lines.append(f"{left} {values} | {diagnose.interval(bounds)} | {' · '.join(problems) or '—'} |")
    delta = part["J35_minus_J27"]
    lines.append("")
    if delta["available"]:
        values = delta["delta_by_start"]
        lines.append(f"Разность J₃₅ − J₂₇ равна {values['H']:.8g} на H и {values['C']:.8g} А/см² на C. "
                     f"Диапазон по шагам и граням {diagnose.interval(delta['delta_J'])} А/см². "
                     "Погрешность сетки неизвестна.")
        if delta["delta_J"][0] <= 0 <= delta["delta_J"][1]:
            lines.append("Диапазон включает нуль. Знак перепада не установлен.")
        if delta["flags"]:
            lines.append("Сравнение ограничено нарушениями фильтра.")
    else:
        lines.append("Разность J₃₅ − J₂₇ недоступна. Требуются однозначные 0, +27 и +35 с общим нулём и повтором.")
    weak = part["weak"]
    if weak["available"]:
        lines.extend(["", "Для +1 и −1 разность токов по шагам и граням попадает в диапазон "
                      +diagnose.interval(weak["delta_J"])+" А/см². "
                      "Балансировка потоков включена только при положительном напряжении."])
    lines.extend(["", "Сведения о проверках F, C0, D2, Z, H и C, ссылки на отчёты и исключения приведены "
                  "в [map.json](map.json). [Строгий результат](strict.json) хранится отдельно.", ""])
    return "\n".join(lines)


def plot(part, model):
    """Линейная ось в мВ. Пропущенным полям не присваиваем даже условного тока."""
    spec, points = part["settings"], part["points"]
    rows = {p["h"]: p["reports"][0] for p in points if len(p["reports"]) == 1}
    navy, gray, teal, red = "#16334a", "#526779", "#006e5b", "#af421f"
    root = ET.Element("svg", xmlns="http://www.w3.org/2000/svg", width="1080", height="764",
                      viewBox="0 0 1080 764", fill=navy,
                      **{"font-family": "DejaVu Sans, sans-serif", "font-size": "15"})
    add = ET.SubElement

    def text(x, y, label, size=15, color=navy, align="start", bold=False):
        opts = {"font-size": str(size), "text-anchor": align, "font-weight": "bold" if bold else "normal"}
        add(root, "text", x=str(x), y=str(y), fill=color, **opts).text = label

    def path(d, color, width=1, **opts):
        add(root, "path", d=d, fill="none", stroke=color, **{"stroke-width": str(width)}, **opts)

    def marker(x, y, role):
        if role == "H":
            add(root, "circle", cx=str(x), cy=str(y), r="4.3", fill=teal)
        elif role == "C":
            path(f"M{x} {y-8}l8 8 -8 8 -8 -8Z", red, 2)
        else:
            path(f"M{x-5} {y-5}h10v10h-10Z", navy, 2)

    def bounds(h):
        return rows[h]["J_range"] if h else rows[h]["Z"]["J_range"]

    add(root, "rect", width="1080", height="764", fill="white")
    text(32, 38, f"V843   /   {model}   ·   140 К   ·   LA {spec['phase_la']}", 24, bold=True)
    text(1044, 37, "Диагностика   /   строгих точек нет", 16, gray, "end")
    text(32, 68, f"БДД на 11 ячейках    ·    {spec['lo_steps']} × 3 × {spec['midpoints']}    ·    "
         f"лимит подготовки поля {spec['transfer_steps']}", color=gray)
    for x, role in ((674, "Z"), (732, "H"), (790, "C")):
        marker(x, 62, role)
        text(x+13, 68, role)
    path("M852 52v20", navy, 2)
    text(864, 68, "Шаги и грани", color=gray)
    path("M32 88H1048", "#cedce6")
    text(32, 116, "J, А/см²", bold=True)
    text(1044, 116, "Индекс поля", 13, gray, "end")
    if rows:
        # Один и тот же масштаб напряжения при полном и неполном наборе.
        x = lambda v: 106+900*(v+1)/22
        currents = [j for h in rows for j in bounds(h)]
        low, high = min([0., *currents]), max([0., *currents])
        step = max(.01, (high-low)/5)
        unit = 10.**math.floor(math.log10(step))
        step = next(m*unit for m in (1, 2, 2.5, 5, 10) if m*unit >= step)
        a, b = math.floor(low/step), math.ceil(high/step)
        if a == b:
            a, b = -1, 1
        y = lambda j: 370-205*(j/step-a)/(b-a)
        for i in range(a, b+1):
            yp = y(i*step)
            path(f"M96 {yp}H1026", "#9aaebd" if not i else "#e2eaf0")
            text(82, yp+5, f"{i*step:g}", 14, gray, "end")
        for v in range(0, 21, 5):
            text(x(v), 401, str(v), 14, gray, "middle")
        for p in points:
            h, xp = p["h"], x(p["mV"])
            text(xp, 143, f"{h:+d}" if h else "0", 12, navy if h in rows else gray, "middle", h in rows)
            if h not in rows:
                path(f"M{xp} 153V379", "#bfcdd8", **{"stroke-dasharray": "4 5"})
                continue
            bottom, top = map(y, bounds(h))
            path(f"M{xp-4} {bottom}h8m-4 0V{top}m-4 0h8", navy, 2)
            for role, arm in (rows[h]["arms"] if h else {"Z": rows[h]["Z"]}).items():
                marker(xp, y(arm["J"]), role)
        text(555, 424, "Падение за период, мВ", 15, gray, "middle")
    else:
        text(540, 245, "Для этой карты пока нет сопоставимых данных", 21, gray, "middle", True)
        text(540, 278, "Причины пропусков приведены в таблице", 16, gray, "middle")

    add(root, "rect", x="32", y="442", width="1016", height="34", fill="#edf3f7")
    for xp, label in ((52, "Поле"), (230, "мВ за период"), (384, "Z или H"), (524, "C"),
                      (748, "Размах J"), (770, "Статус")):
        text(xp, 465, label, 14, gray, "end" if xp not in (52, 770) else "start", True)
    for i, p in enumerate(sorted(points, key=lambda p: p["h"])):
        h, yp = p["h"], 501+37*i
        text(52, yp, f"{h:+d}" if h else "0", bold=True)
        text(230, yp, f"{p['mV']:.7f}", align="end")
        label, color = STATUS[p["status"]], gray
        if h in rows:
            row = rows[h]
            if h:
                currents = [row["arms"][k]["J"] for k in ("H", "C")]
                color = teal if row["diagnostic"]["stable"] else red
                label = "мягкий "+label
            else:
                currents = [row["Z"]["J"], None]
                if row["Z"]["first"]:
                    label, color = "отказ Z · "+row["Z"]["first"][1], red
            values = [f"{j:.7g}" if j is not None else "—" for j in currents]
            values.append(" … ".join(f"{j:.6g}" for j in bounds(h)))
        else:
            values = ["—"]*3
            if p["status"] == "excluded":
                label, color = p["excluded"][0], red
        for xp, value in zip((384, 524, 748), values, strict=True):
            text(xp, yp, value, 14, align="end")
        text(770, yp, label if len(label) <= 32 else label[:31]+"…", 14, color)
        path(f"M32 {yp+12}H1048", "#e2eaf0")
    delta = part["J35_minus_J27"]
    note = ("J₃₅ − J₂₇   "+diagnose.interval(delta["delta_J"])+" А/см²" if delta["available"]
            else "J₃₅ − J₂₇ недоступна без пары полей и общей опоры Z с повтором")
    text(32, 704, note, 16, bold=True)
    text(32, 734, f"Размах не учитывает погрешность сетки. Первые отказы и нарушения приведены в {model}.md.",
         14, gray)
    return ET.tostring(root, encoding="unicode")


def save(output, report):
    output.mkdir()
    read.write(output/"map.json", diagnose.canonical(report)+"\n")
    strict = dict(schema="qcl-iv29-strict/v1", map_sha256=read.digest(output/"map.json"),
                  points=[], pending=PENDING, reason="diagnostic reports only")
    read.write(output/"strict.json", diagnose.canonical(strict)+"\n")
    for model, part in report["models"].items():
        read.write(output/(model+".md"), markdown(report, model))
        read.write(output/(model+".svg"), plot(part, model))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("output", type=Path)
    parser.add_argument("--receipt", action="append", type=Path, default=[])
    parser.add_argument("--iv6", nargs=2, metavar=("PLAN", "SHA256"))
    parser.add_argument("--preview", action="count", default=0,
                        help="общая мера 64 × 3 × 2, без флага действует уточнённая мера")
    parser.add_argument("--la", choices=("aligned", "overlap"), action="append", default=[],
                        help="оператор LA, по умолчанию aligned")
    args = parser.parse_args(argv)
    if args.preview > 1 or len(args.la) > 1:
        parser.error("Режим сетки и оператор LA задаются однократно")
    if args.iv6 and (args.preview or args.la):
        parser.error("В IV6 мера и overlap уже определены")
    la = "overlap" if args.iv6 else args.la[0] if args.la else "aligned"
    report = collect(args.receipt, preview=bool(args.preview), la=la, iv6=bind.iv6_plan(args.iv6))
    save(args.output, report)
    for exclusion in report["exclusions"]:
        print(diagnose.canonical(exclusion))
    return 2 if report["exclusions"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
