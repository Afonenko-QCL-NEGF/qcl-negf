"""Две оценки по 11 столбцам. Данные и рисунок остаются за пределами Git."""

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from dual import read
from horizon import BASE
from matplotlib.lines import Line2D
from matplotlib.ticker import FuncFormatter


def main():
    first = read("first")
    price = read("price")
    ink, gray = "#14273b", "#435870"
    plt.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.spines.left": False,
            "axes.spines.bottom": False,
            "xtick.color": gray,
            "ytick.color": gray,
            "axes.labelcolor": ink,
            "text.color": ink,
        }
    )
    fig, axes = plt.subplots(1, 2, figsize=(12, 6.45), sharey=True)
    fig.subplots_adjust(left=0.085, right=0.97, top=0.75, bottom=0.245, wspace=0.115)
    fig.text(
        0.05,
        0.926,
        "S3   /   +0,5734375 мВ за период   /   140 К   /   LA aligned",
        size=10,
        color=gray,
    )
    fig.text(
        0.05,
        0.854,
        "Как меняется полная невязка при подавлении дрейфа",
        size=19,
        weight="bold",
    )
    marks = [
        ("base", "Вход", "o", ink),
        ("number", "Только число", "s", "#7968ac"),
        ("spatial", "Профиль Пуассона", "^", "#bd6823"),
        ("optimal", "Минимум нормы", "D", "#357bac"),
        ("bounded", "Шаг с защитой", "P", "#147a5a"),
        ("exact", "Цель D = 0", "X", "#b23846"),
    ]
    for ax, tag in zip(axes, "HC"):
        a = first[tag]["result"]
        z = price[tag]["result"]
        fit, base = z["fit"], a["base"]
        q = abs(base["D"])
        x = np.linspace(0, 1.21, 200)
        y = (
            np.hypot(a["optimal"]["wr"], (-q * x - fit["Dmin"]) / fit["tau"])
            / base["W"]
        )
        ax.set_title(f"Старт {tag}", loc="left", weight="bold", size=13, pad=12)
        ax.axhline(1, ls="--", lw=1, c=gray)
        cap = 1e-11 / q
        ax.fill_between([0, cap], 0.81, 1, facecolor="#bbe2ce")
        ax.plot(x, y, c="#327baa", lw=2.1, zorder=2)
        for key, _, m, c in marks:
            d = a.get(key, z.get(key))
            ax.scatter(
                -d["D"] / q,
                d["W"] / base["W"],
                s=228 if key == "base" else 60 if key == "number" else 78,
                marker=m,
                c=c,
                edgecolor="white",
                linewidth=0.75,
                zorder=3,
            )
        cost = z["exact"]["W"] / base["W"]
        ax.text(
            0.04,
            cost + 0.035,
            f"×{cost:.3f}".replace(".", ","),
            weight="bold",
            color="#9d2735",
        )
        ax.annotate(
            "Допуск D",
            xy=(cap, 0.918),
            xytext=(0.15, 0.85),
            fontsize=9,
            color="#106548",
            arrowprops={"arrowstyle": "->", "lw": 0.9, "color": "#106548"},
        )
        ax.grid(axis="y", color="#e6eaed", lw=1, zorder=0)
        ax.set_xlim(-0.044, 1.225)
        ax.set_ylim(0.81, 2.01)
        ax.set_xticks(np.arange(0, 1.21, 0.2))
        ax.set_yticks([1, 1.2, 1.4, 1.6, 1.8, 2])
        ax.tick_params(length=0, pad=6)
        for axis in (ax.xaxis, ax.yaxis):
            axis.set_major_formatter(
                FuncFormatter(lambda t, _: f"{t:.1f}".replace(".", ","))
            )
        ax.set_xlabel("Доля оставшегося дрейфа  |D| / |D₀|", labelpad=9)
    axes[0].set_ylabel("Отношение норм невязки  ‖Wr‖ / ‖Wr₀‖", labelpad=10)
    legend = [
        Line2D([0], [0], marker=m, linestyle="", color=c, label=label, markersize=7)
        for _, label, m, c in marks
    ]
    fig.legend(
        handles=legend,
        loc="lower center",
        bbox_to_anchor=(0.5, 0.085),
        ncol=6,
        frameon=False,
        fontsize=9.5,
        handletextpad=0.2,
        columnspacing=1.5,
    )
    fig.text(
        0.05,
        0.061,
        "Линия показывает минимум нормы при Q = 0 в линейной модели D. Символы показывают прямые отклики Solver.",
        size=9.5,
        color=gray,
    )
    fig.text(
        0.05,
        0.029,
        "10509 и 10512  •  после 960 итераций  •  11 поправок заполнения  •  Γ и U фиксированы  •  физическая приёмка отдельно",
        size=9.5,
        color=gray,
    )
    fig.savefig(BASE / "theory29/frontier.png", dpi=150)
    plt.close(fig)


if __name__ == "__main__":
    main()
