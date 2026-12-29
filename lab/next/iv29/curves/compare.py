"""Сопоставление памяти H/C между двумя независимо построенными картами LA."""
import math

if __package__:
    from . import build
else:
    import build

require = build.require
canonical = build.diagnose.canonical
METRICS = ("n", "p", "U", "phases_L1", "profile_L1", "face_max", "J_span")


def sample(part, model, la, h):
    """Только одна цепочка на поле, со своим нулём и повтором."""
    require(part["settings"] == build.settings(model, True, la), "different grid or budget")
    points = [p for p in part["points"] if p["h"] == h]
    require(len(points) == 1 and len(points[0]["reports"]) == 1, f"{la} {h:+d} missing or ambiguous")
    p = points[0]
    row = p["reports"][0]
    require(row["h"] == h and row["mV"] == p["mV"] == h*build.read.UNIT_MV, "wrong field")
    require(not row["accepted"] and row["identity"]["model"] == model, "model or acceptance")
    require(row["identity"]["phase_rule"]["phase_la"] == la, "LA at zero")
    if h:
        require(row["identity"]["field_rule"]["phase_la"] == la, "LA in field")
        origin = sample(part, model, la, 0)
        require(all(origin["summaries"][k] == row["summaries"][k] for k in ("Z", "Zr"))
                and origin["index_sha256"] == row["index_sha256"], "other zero or replay")
    return row


def setting(row):
    """Разрешённые различия — вариант модели и оператор LA в двух режимах."""
    ident = row["identity"]
    return canonical(dict({k: v for k, v in ident.items() if k not in ("variant", "phase_rule", "field_rule")},
                          **{k: {a: b for a, b in ident[k].items() if a != "phase_la"}
                             for k in ("phase_rule", "field_rule")}))


def measure(row):
    last = row["memory"]["last"]
    lo, hi = row["J_range"]
    values = {k: last[k] for k in METRICS if k != "J_span"}
    values["J_span"] = hi-lo
    require(all(math.isfinite(v) and v >= 0 for v in values.values()), "invalid separation")
    return dict(last=values, first=row["memory"]["first"], N_gap=last["number"],
                drift={k: row["arms"][k]["drift"] for k in ("H", "C")},
                J_range=[lo, hi], filters=row["diagnostic"]["failed"], violations=row["violations"],
                prepared={k: u["preparation_steps"] for k, u in row["method_usage"].items()
                          if k.endswith(("-H", "-C"))}, source=row["source"])


def compare(aligned, overlap):
    variants = {"aligned": aligned, "overlap": overlap}
    for la, obj in variants.items():
        require(obj["schema"] == "qcl-iv29-map/v1" and obj["phase_la"] == la and obj["preview"] is True
                and obj["diagnostic_only"] and not obj["accepted"] and obj["temperature_K"] == 140
                and obj["app"] == build.bind.APP and obj["core"] == build.bind.CORE
                and obj["tree"] == build.bind.TREE, "different problem or software")
    pairs = []
    for model in build.MODELS:
        for h in build.FIELDS:
            if not h:
                continue
            entry = dict(model=model, h=h, mV=h*build.read.UNIT_MV)
            try:
                a, b = [sample(obj["models"][model], model, la, h) for la, obj in variants.items()]
                require(setting(a) == setting(b), "different measure")
                require(all(a["summaries"][k] != b["summaries"][k] for k in ("Z", "Zr")),
                        "shared LA zero")
                x, y = measure(a), measure(b)
                ratios = {k: y["last"][k]/v if v else None for k, v in x["last"].items()}
                smaller = [k for k in METRICS if y["last"][k] < x["last"][k]]
                entry.update(available=True, aligned=x, overlap=y, ratios=ratios, smaller=smaller,
                             jointly_smaller=all(k in smaller for k in ("n", "p", "U", "phases_L1", "J_span")))
            except build.BAD_DATA as error:
                entry.update(available=False, reason=str(error))
            pairs.append(entry)
    return dict(diagnostic_only=True, accepted=False, comparison="overlap/aligned", pairs=pairs)


def markdown(result):
    fields = ("n", "p", "U", "phases_L1", "profile_L1", "face_max", "J_span")
    lines = ["# V843 · память H/C при 140 К", "",
             "Отношение различий H/C при overlap к различиям при aligned. "
             "Меньше единицы означает уменьшение. Прочерк означает нулевой знаменатель. "
             "Для размаха J учтены все грани и шаги, для остальных столбцов взят восьмой шаг.", "",
             "| Модель | Индекс | n | p | U | Фазы L₁ | Профиль L₁ | max ΔJ на грани | Размах J |",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for row in result["pairs"]:
        prefix = f"| {row['model']} | {row['h']:+d} | "
        if row["available"]:
            fmt = lambda x: "—" if x is None else f"{x:.5g}"
            lines.append(prefix+" | ".join(fmt(row["ratios"][k]) for k in fields)+" |")
        else:
            lines.append(prefix+row["reason"].replace("|", "/")+" |"+" — |"*6)
    lines += ["", "В compare.json сохранены дрейф N, нарушения, длина подготовки и первые ошибки. "
              "Отношения не определяют время релаксации. Строгих точек нет.", ""]
    return "\n".join(lines)
