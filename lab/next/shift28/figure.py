"""Два среза тёмной ВАХ и память старта. Вход — сводка diagnose.py."""
import argparse
import json
import math
from pathlib import Path

COLORS = {"S3": "#007d75", "M6": "#3356bf", "M8": "#bd4e17"}
INK = "#19324a"


def select(doc):
    if (doc["schema"] != "qcl-shift28-diagnosis/v1" or doc["accepted"] is not False
            or not doc["diagnostic_only"] or doc["units"]["J"] != "A/cm²"
            or doc["units"]["voltage"] != "mV/period"):
        raise ValueError("unexpected report")
    rows = {}
    versions = set()
    for series in doc["series"]:
        settings = series["settings"]
        i = settings["identity"]
        model, rule = i["model"], i["phase_rule"]
        if model not in COLORS or not settings["policy"]["balance_flux"]:
            continue
        if (i["temperature_K"], i["lo_steps"], i["offgrid"], rule["nodes"]) != (140, 64, 3, [-.25,.25]):
            continue
        versions.add((settings["app"], i["versions"]["core_revision"], i["base_sha256"], i["profile_sha256"]))
        for p in series["points"]:
            key = model, rule["phase_la"], p["h"]
            if key in rows or not math.isclose(p["mV"], p["h"]*.5734375, abs_tol=1e-12):
                raise ValueError(f"duplicate or inconsistent point {key}")
            rows[key] = p
    if len(versions) != 1:
        raise ValueError("expected one revision and one measure")
    for model in COLORS:
        for h in (-1, 1, 27, 35):
            if (model, "aligned", h) not in rows:
                raise ValueError("missing field")
        if (model, "overlap", 27) not in rows:
            raise ValueError("missing comparison")
    return rows, versions.pop()


def draw(doc, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D

    rows, (app, core, _, _) = select(doc)
    plt.rcParams.update({"font.family":"DejaVu Sans", "font.size":11, "text.color":INK,
                         "axes.labelcolor":INK, "xtick.color":INK, "ytick.color":INK})
    fig = plt.figure(figsize=(13, 7.5), facecolor="#f5f8fc")
    main = fig.add_axes([.08, .235, .485, .56])
    slope = fig.add_axes([.66, .545, .30, .25])
    memory = fig.add_axes([.66, .235, .30, .18])
    fig.text(.05,.927,"V843    /    Тёмный ток при 140 К", weight="bold", fontsize=23)
    fig.text(.05,.877,"Диагностика на сетке 64 × 3 × 2     •     36,16 нм за период     •     Строгая приёмка не присвоена", fontsize=12)
    for ax in (main, slope, memory):
        for spine in ax.spines.values():
            spine.set_visible(False)
        ax.tick_params(length=0, pad=6)
        ax.grid(axis="both" if ax == main else "x", color="#dce4ef", lw=.9)
        ax.set_axisbelow(True)
    main.set_title("Исходный LA     /     J, А/см²", loc="left", fontsize=13, pad=10, weight="bold")
    main.set_xlabel("Падение напряжения за период, мВ", labelpad=8)
    main.axhline(0, color="#a6baca", lw=1.1)
    main.axvline(0, color="#a6baca", lw=1.1)
    slope.set_title("Рост от 15,48 до 20,07 мВ, А/см²", loc="left", fontsize=12, pad=10, weight="bold")
    memory.set_title("Память старта при 15,48 мВ", loc="left", fontsize=12, pad=10, weight="bold")
    memory.set_xscale("log")
    for idx, (model, color) in enumerate(COLORS.items()):
        y = 2-idx
        def at(h, la="aligned"):
            return rows[model, la, h]
        for (m, la, _), p in rows.items():
            if m != model or la != "aligned":
                continue
            d = p["diagnostic"]
            x = p["mV"]
            main.plot([x,x], p["J_range"], color=color, lw=2)
            for a in ("H", "C"):
                main.scatter(x, d["J_"+a], marker="o" if d["stable"] else "x",
                             s=49, lw=1.7, color=color, zorder=4)
        a,b = at(27),at(35)
        if not (a["diagnostic"]["stable"] and b["diagnostic"]["stable"]
                and a["zero_sha256"] == b["zero_sha256"] and a["flux"]==b["flux"]):
            raise ValueError("unmatched reference interval")
        dj = b["diagnostic"]["J_H"]-a["diagnostic"]["J_H"]
        slope.barh(y,dj,color=color,height=.41)
        slope.text(dj+1.6,y, f"{dj:.2f}".replace(".",","), va="center", weight="bold", color=color)
        for la,marker in (("aligned","o"),("overlap","s")):
            val = at(27,la)["memory"]["last"]["n"]
            if val <= 0:
                raise ValueError("cannot plot zero on a log scale")
            memory.scatter(val, y, marker=marker, s=56, edgecolor=color, lw=1.8,
                           facecolor=color if la=="aligned" else "white")
    for ax in (slope,memory):
        ax.set_yticks([2,1,0], COLORS.keys())
        ax.set_ylim(-.5,2.5)
    slope.set_xlim(0,1.23*max(t.get_width() for t in slope.patches))
    memory.set_xlim(1e-11,1e-4)
    memory.set_xticks([1e-10,1e-8,1e-6,1e-4])
    memory.set_xlabel("Относительное различие инжекций H₈ и C₈")
    main.margins(x=.07,y=.10)
    main.legend(handles=[Line2D([],[],marker="o",color=color,lw=0,label=m) for m,color in COLORS.items()],
                loc="upper left", frameon=False, ncol=3, handletextpad=.1, columnspacing=1.1)
    fig.text(.05,.078,"●  Мягкий фильтр пройден     ×  Отказ     │  Размах по стартам, шагам и граням.    Справа внизу   ●  исходный LA    □  с перекрытием.",fontsize=10)
    fig.text(.05,.036,f"Линии между полями не проведены. Точки H и C могут совпадать.    Solver {core[:10]}     Runner {app[:10]}",fontsize=10,color="#50677d")
    with path.open("xb") as f:
        fig.savefig(f, format="png", dpi=165)
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    draw(json.loads(args.source.read_text()), args.output)
