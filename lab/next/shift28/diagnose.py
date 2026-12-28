"""Сравнить малые отчёты point*.json из read.py после серверного аудита.

Для каждой серии нужна подтверждённая ревизия приложения в app.rev рядом
с отчётом или через --app. По умолчанию сверяются verified.sha256 либо
receipt в том же каталоге. При переносе уже проверенной выборки без
описи укажите --verified-inputs. Матрицы и сводки Solver здесь не читаются.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re

if __package__:
    from . import read
else:
    import read

require = read.require
ARMS = ("H", "C")


def canonical(data):
    return json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False)


def checked(path, app, verified_inputs):
    sig = read.digest(path)
    local = path.parent/"app.rev"
    if local.exists():
        revision = local.read_text().strip()
        require(app is None or revision == app, "different app.rev")
        app = revision
    require(app and re.fullmatch("[0-9a-f]{40}", app), "need full app revision")
    manifest = next((path.parent/k for k in ("verified.sha256", "receipt")
                     if (path.parent/k).exists()), None)
    if manifest:
        entries = [row.split("  ", 1) for row in manifest.read_text().splitlines()]
        require([row[0] for row in entries if row[1:] == [path.name]] == [sig],
                "missing or changed point "+str(path))
    else:
        require(verified_inputs, "missing receipt for "+str(path))
    data = json.loads(path.read_text())
    require(read.digest(path) == sig and data["schema"] == read.SCHEMA and
            data["diagnostic_only"] is True and data["verified"] is True and
            data["accepted"] is False, "expected verified diagnostic point")
    canonical(data)  # Запрет NaN и бесконечных значений даже вне фильтра.
    return data, dict(path=str(path), sha256=sig, app=app,
                      receipt=str(manifest) if manifest else None)


def settings(data, app, *, no_flux=False):
    h, identity = data["h"], dict(data["identity"])
    require(type(h) is int and -1 <= h <= 136 and data["mV"] == h*read.UNIT_MV,
            "wrong voltage scale")
    v = identity["versions"]
    require(v.get("runner", {}).get("commit", app) == app, "different Runner commit")
    require(v["tree_verified"] is True and re.fullmatch("[0-9a-f]{40}", v["core_revision"])
            and re.fullmatch("[0-9a-f]{40}", v["core_git_tree_sha1"])
            and identity["temperature_K"] == 140 and identity["offgrid"] == 3
            and identity["lo_steps"] > 0 and identity["lo_steps"] % 64 == 0
            and len(identity["faces_nm"]) == 12, "invalid V843 measure or version")
    require(all(re.fullmatch("[0-9a-f]{64}", identity[k]) for k in
                ("base_sha256", "profile_sha256")), "missing input digest")
    for key, *_ in read.stages(h):
        require(re.fullmatch("[0-9a-f]{64}", data["summaries"][key]), "missing "+key)
    # Сравнение по обе стороны нуля требует разного числа шагов балансировки.
    # Выносим только это поле и проверяем заранее зафиксированное правило.
    if h:
        rule = dict(identity["field_rule"])
        flux = rule.pop("flux_steps")
        require(flux == (16 if 0 < h <= 64 and not no_flux else 0), "unexpected flux preparation")
        identity["field_rule"] = rule
        require(all(data["stages"][k]["flux_steps"] == flux for k in ARMS),
                "different flux on H and C")
    def schedule(key):
        return {k: data["stages"][key][k] for k in ("prepare", "history", "blend", "requested")}
    policy = dict(Z=schedule("Z"), balance_flux=not no_flux)
    if h:
        require(schedule("H") == schedule("C"), "different H/C preparation")
        policy["field"] = schedule("H")
    return dict(identity=identity, policy=policy, app=app)


def arm(stage):
    steps = stage["steps"]
    first = next(([r["i"], r["failures"][0]] for r in steps if r["failures"]), None)
    require(stage["first_failure"] == first, "changed first failure")
    currents = [j for s in steps for j in [s["J"], *s["faces"]]]
    return dict(J=steps[-1]["J"], J_range=[min(currents), max(currents)],
                sheet=max(abs(s[k]-1) for s in steps for k in ("N", "reported_N")),
                drift=steps[-1]["N"]-steps[0]["N"],
                B0=max(s["B0_max"] for s in steps), Bphi=max(s["Bphi_max"] for s in steps),
                continuity=max(abs(s["continuity"]) for s in steps),
                phase_continuity=max(abs(s["phase_continuity"]) for s in steps),
                first=first, failed=sorted({k for s in steps for k in s["failures"]}),
                independent_failed=sorted({k for s in steps for k in s["independent"]["failed"]}),
                disagreements=sorted({k for s in steps for k in s["independent"]["disagreements"]}))


def memory(data):
    comp, identity = data["comparison"], data["identity"]
    h = data["h"]
    prefix = ("m" if h < 0 else "p")+f"{abs(h):02}-"
    require(comp["diagnostic_only"] is True and len(comp["free"]) == 8 and
            comp["shift"] == h*(identity["lo_steps"]//64)*identity["offgrid"] and
            comp["exchange"]["fraction"] == .01 and comp["sources"] ==
            [data["summaries"][prefix+k] for k in ("F", "C0", "H", "C")],
            "comparison not bound to starts")
    weights = identity["phase_rule"]["weights"]
    require(all(w > 0 for w in weights) and math.isclose(math.fsum(weights), 1., abs_tol=2e-13,
                                                        rel_tol=0), "phase weights")
    def sample(row):
        # ΔN может быть мало из-за компенсации фаз. Нужна сумма модулей до усреднения.
        parts = [w*d for w, d in zip(weights, row["phases"], strict=True)]
        require(math.isclose(math.fsum(parts), row["number"], abs_tol=1e-10),
                "phase charge differs from total")
        return dict(n=row["lines"]["used_n"]["relative"], p=row["lines"]["used_p"]["relative"],
                    width=row["lines"]["used_width"]["relative"], U=row["potential_max"]["used"],
                    phases_L1=math.fsum(map(abs, parts)), profile_L1=row["profile_L1"],
                    occupied_L1=row["occupied_L1"], number=row["number"], face_max=row["face_max"])
    initial = sample(comp["initial"])
    free = [sample(s) for s in comp["free"]]
    keys = ("n", "p", "phases_L1", "occupied_L1")
    def ratio(denom):
        return {k: free[-1][k]/denom[k] if denom[k] else None for k in keys}
    return dict(initial=initial, first=free[0], last=free[-1], last_over_first=ratio(free[0]),
                last_over_initial=ratio(initial))


def describe(data, source):
    stages, h = data["stages"], data["h"]
    require([s["i"] for s in stages["Z"]["steps"]] == list(range(1, 6)), "incomplete Z")
    row = dict(h=h, mV=data["mV"], source=source, Z=arm(stages["Z"]),
               zero_sha256=data["summaries"]["Z"], pending=data["pending"])
    if h:
        diag = read.screen({k: stages[k]["steps"] for k in ARMS}, h)
        require(diag == data["diagnostic"], "inconsistent H/C screen")
        row.update(arms={k: arm(stages[k]) for k in ARMS}, memory=memory(data),
                   flux=stages["H"]["flux_steps"], diagnostic=diag,
                   delta_J=diag["J_C"]-diag["J_H"], J_range=[diag["J_min"], diag["J_max"]])
    elif data["diagnostic"] is not None:
        raise ValueError("unexpected screen for zero")
    return row


def secant(a, b):
    """Фактор интервала задаёт полный размах H/C, граней и восьми шагов."""
    dv = b["mV"]-a["mV"]
    require(dv > 0, "points out of order")
    lo = b["J_range"][0]-a["J_range"][1]
    hi = b["J_range"][1]-a["J_range"][0]
    flags = []
    if not all(row["diagnostic"]["stable"] for row in (a, b)):
        flags.append("screen")
    if a["zero_sha256"] != b["zero_sha256"]:
        flags.append("zero")
    if a["flux"] != b["flux"]:
        flags.append("flux")
    delta = {k: b["arms"][k]["J"]-a["arms"][k]["J"] for k in ARMS}
    return dict(h=[a["h"], b["h"]], delta_J=[lo, hi], delta_by_start=delta, slope=[lo/dv, hi/dv],
                slopes={k: v/dv for k, v in delta.items()}, flags=flags)


def weak(a, b):
    pair = secant(a, b)
    if "zero" not in pair["flags"]:
        # Чётное отклонение от измеренного теплового тока, без предположения J(0)=0.
        pair["even"] = {k: .5*(a["arms"][k]["J"]+b["arms"][k]["J"])-a["Z"]["J"]
                        for k in ARMS}
        pair["even_range"] = [.5*(a["J_range"][i]+b["J_range"][i])-a["Z"]["J_range"][1-i]
                              for i in (0, 1)]
    return pair


def features(edges):
    """Экстремум требует смены знака. Плечо требует возврата к более быстрому росту."""
    candidates = []
    for i, b in enumerate(edges[1:], 1):
        a = edges[i-1]
        if a["h"][1] != b["h"][0] or a["flags"] or b["flags"]:
            continue
        x, y = a["slope"], b["slope"]
        if x[0] > 0 > y[1]:
            candidates.append(dict(kind="maximum", h=[b["h"][0]]))
        elif x[1] < 0 < y[0]:
            candidates.append(dict(kind="minimum", h=[b["h"][0]]))
        elif x[0] > y[1] and y[0] > 0 and i+1 < len(edges):
            c = edges[i+1]
            if not c["flags"] and b["h"][1] == c["h"][0] and c["slope"][0] > y[1]:
                candidates.append(dict(kind="shoulder", h=b["h"]))
    return candidates


def summarize(rows):
    by_h = {}
    for row in rows:
        by_h.setdefault(row["h"], []).append(row)
    same = {h: r[0] for h, r in by_h.items() if len(r) == 1}
    plus = sorted(h for h in by_h if h > 0)
    # Не перескакиваем через два различных результата при одном напряжении.
    edges = [secant(same[i], same[j]) for i, j in zip(plus, plus[1:]) if i in same and j in same]
    return dict(points=sorted(rows, key=lambda x: (x["h"], x["source"]["sha256"])),
                duplicates=sorted(by_h.keys()-same.keys()),
                weak=weak(same[-1], same[1]) if {-1, 1} <= same.keys() else None,
                reference=secant(same[27], same[35]) if {27, 35} <= same.keys() else None,
                intervals=edges, candidates=features(edges))


def diagnose(paths, *, app=None, verified_inputs=False, no_flux=False):
    groups, zeros, seen = {}, [], set()
    for path in sorted(paths):
        data, source = checked(path, app, verified_inputs)
        key = canonical(settings(data, source["app"], no_flux=no_flux))
        stamp = (key, source["sha256"])
        if stamp in seen:
            continue
        seen.add(stamp)
        row = describe(data, source)
        if row["h"]:
            groups.setdefault(key, []).append(row)
        else:
            zeros.append(dict(settings=json.loads(key), point=row))
    require(groups or zeros, "no input")
    return dict(schema="qcl-shift28-diagnosis/v1", diagnostic_only=True, accepted=False,
                units=dict(J="A/cm²", voltage="mV/period", slope="A/(cm² mV)",
                           power="W/cm²", sheet="N₀", continuity="A/cm²"),
                zeros=zeros, series=[dict(settings=json.loads(k), **summarize(groups[k]))
                                     for k in sorted(groups)])


def interval(bounds):
    return f"[{bounds[0]:.7g}, {bounds[1]:.7g}]"


def table(report):
    lines = ["# V843 · 140 К · диагностика H/C",
             "", "Физическая приёмка не присваивается. Интервалы показывают разброс по двум "
             "стартам, восьми шагам и граням. Внешняя ошибка сетки не оценена.",
             "", "Напряжение дано в мВ за период, ток и невязка непрерывности в А/см², "
             "дефекты мощности в Вт/см², лист в долях N₀. Наклон дан в А/(см²·мВ). "
             "Флаги screen, zero, flux означают отказ мягкого фильтра, разные нули и "
             "смену начальной балансировки. Любой флаг исключает интервал из поиска экстремумов. "
             "Кандидат на плечо требует трёх положительных наклонов, причём верхняя граница "
             "среднего должна быть ниже обеих нижних границ соседних наклонов.",
             "", "Δn — относительная разность входной инжекции. ΔNφ — сумма модулей "
             "фазовых разностей заселённости с весами квадратуры. Обе даны на шагах 1 и 8."]
    for item in report["zeros"]:
        row = item["point"]
        fail = row["Z"]["first"]
        first = " · ".join(map(str, fail)) if fail else "не зарегистрирован"
        lines.append(f'\nНуль {item["settings"]["identity"]["variant"]} '
                     f'({row["zero_sha256"][:12]}) даёт J₅ = {row["Z"]["J"]:.6g}. '
                     f'Первый отказ Solver — {first}.')
    for section in report["series"]:
        settings_ = section["settings"]
        v = settings_["identity"]
        label = f'{v["variant"]} · {v["lo_steps"]}×{v["offgrid"]}×{len(v["phase_rule"]["nodes"])}'
        tag = hashlib.sha256(canonical(settings_).encode()).hexdigest()[:10]
        lines.extend(["", f'## {label} · Solver {v["versions"]["core_revision"][:10]} · '
                      f'приложение {settings_["app"][:10]} · серия {tag}', "",
                      "| k | мВ | J(H₈) | J(C₈) | C₈ − H₈ | Δn | ΔNφ | Мягкий фильтр |",
                      "|---:|---:|---:|---:|---:|---:|---:|---|"])
        for r in section["points"]:
            m = r["memory"]
            def change(key):
                return f'{m["first"][key]:.4g} → {m["last"][key]:.4g}'
            flags = ", ".join(r["diagnostic"]["failed"]) or "пройден"
            lines.append(f'| {r["h"]} | {r["mV"]:.10g} | {r["arms"]["H"]["J"]:.9g} | '
                         f'{r["arms"]["C"]["J"]:.9g} | {r["delta_J"]:.4g} | {change("n")} | '
                         f'{change("phases_L1")} | {flags} |')
        lines.extend(["", "Максимальные модули нарушений за восемь шагов для каждого старта.", "",
                      "| k | Старт | Лист | B₀ | Bφ | Непрерывность | Первый отказ Solver |",
                      "|---:|---|---:|---:|---:|---:|---|"])
        for r in section["points"]:
            for name, a in r["arms"].items():
                fail = " · ".join(map(str, a["first"])) if a["first"] else "не зарегистрирован"
                lines.append(f'| {r["h"]} | {name} | {a["sheet"]:.4g} | {a["B0"]:.4g} | '
                             f'{a["Bphi"]:.4g} | {a["continuity"]:.4g} | {fail} |')
        if section["duplicates"]:
            lines.append(f'\nИсключены из наклонов неоднозначные k {section["duplicates"]}.')
        pair = section["weak"]
        if pair:
            lines.append(f'\nНаклон по ±1 {interval(pair["slope"])}. '
                         f'Для H получено {pair["slopes"]["H"]:.7g}, '
                         f'для C {pair["slopes"]["C"]:.7g}.')
            if pair["flags"]:
                lines.append(f'Отметки проверки — {", ".join(pair["flags"])}.')
            if "even_range" in pair:
                lines.append(f'Чётная часть за вычетом J(0) {interval(pair["even_range"])}.')
        ref = section["reference"]
        if ref:
            lines.append(f'\nJ(35) − J(27) лежит в {interval(ref["delta_J"])}. '
                         f'Для H получено {ref["delta_by_start"]["H"]:.7g}, '
                         f'для C {ref["delta_by_start"]["C"]:.7g}.')
            if ref["flags"]:
                lines.append(f'Отметки проверки — {", ".join(ref["flags"])}.')
        if section["intervals"]:
            lines.extend(["", "| k | ΔJ | Наклон | Флаги |", "|---|---:|---:|---|"])
        for e in section["intervals"]:
            lines.append(f'| {e["h"][0]} → {e["h"][1]} | {interval(e["delta_J"])} | '
                         f'{interval(e["slope"])} | {", ".join(e["flags"]) or "нет"} |')
        names = {"maximum": "максимум", "minimum": "минимум", "shoulder": "плечо"}
        for candidate in section["candidates"]:
            lines.append(f'\nКандидат на {names[candidate["kind"]]} при k {candidate["h"]}. '
                         'Нужна проверка при сгущении.')
    return "\n".join(lines)+"\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--app", help="проверенная полная ревизия приложения")
    parser.add_argument("--no-flux", action="store_true", help="контроль без начальной балансировки во всей серии")
    parser.add_argument("--verified-inputs", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--markdown", type=Path)
    args = parser.parse_args()
    result = diagnose(args.files, app=args.app, no_flux=args.no_flux, verified_inputs=args.verified_inputs)
    read.write(args.output, canonical(result)+"\n")
    if args.markdown:
        read.write(args.markdown, table(result))


if __name__ == "__main__":
    main()
