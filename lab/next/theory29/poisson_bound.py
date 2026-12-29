"""Рациональная проверка нижней границы по измеренным в 10509 данным Пуассона."""

import math
import tomllib
from fractions import Fraction as F

import numpy as np
from horizon import BASE, sha


def upper_norm(row):
    """Завышение евклидовой нормы на величину не более 10⁻³⁰."""
    sq = sum(x * x for x in row)
    n = 10**30
    return F(math.isqrt(sq.numerator * n * n // sq.denominator) + 1, n)


def check():
    root = BASE / "theory29/first"
    path = root / "result/batch/metrics.toml"
    assert (
        sha(path) == "e46656241c298adbbf843fd96e069f1552708867ae7bb21dfd7830e900228bf1"
    )
    assert (root / "result/batch/receipt.sha256").read_text() == sha(
        path
    ) + "  metrics.toml\n"
    assert (
        sha(path) + "  result/batch/metrics.toml"
        in (root / "receipt").read_text().splitlines()
    )
    doc = tomllib.loads(path.read_text())
    a, b = [doc[k]["result"] for k in "HC"]
    for k in ("w", "N", "sheet", "lambda", "B"):
        assert a[k] == b[k]
    # Матрица-свидетель на Float64. Ни точность SVD, ни точная нуль-мода
    # от вычислительной библиотеки далее не предполагаются.
    w, B = np.asarray(a["w"]), np.asarray(a["B"])
    scale = a["sheet"] * a["lambda"]
    pi = np.eye(len(w)) - np.outer(np.ones(len(w)), w / w.sum())
    t = pi @ np.linalg.pinv(w[:, None] * B / scale)
    t -= (t @ w**2 / (w @ w))[:, None]
    T = np.vectorize(F, otypes=[object])(t)
    W = np.array([F(x) for x in w], dtype=object)
    B = np.vectorize(F, otypes=[object])(B)
    S, alpha = F(a["sheet"]), F(a["lambda"])
    M = W[:, None] * B / (alpha * S)
    U, V = [np.array([F(x) for x in d["U"]], dtype=object) for d in (a, b)]
    n = np.array([F(x) for x in a["N"]], dtype=object)
    idx = np.array(
        [[F(int(i == j)) for j in range(len(w))] for i in range(len(w))], dtype=object
    )
    proj = idx - W / W.sum()
    e = T @ M - proj
    rho = max(abs(e).sum(axis=1))
    assert rho < F("1e-12")
    q, r, tiny = F("1e-10"), F("1e-9"), F("1e-14")
    assert min(W) > 0 and min(n) >= 0 and S > 0 and alpha > 0
    target_gap = sum(abs(M @ (U - V)))
    radii = [
        r / (1 - r) * (upper_norm(B @ u) / alpha + tiny) * upper_norm(W) / S
        for u in (U, V)
    ]
    lower = target_gap - sum(radii)
    assert lower > F("5.2542e-6")
    # Профиль p неотрицателен. Максимум выпуклой нормы на симплексе
    # достигается на одной из вершин, включая пустую.
    upper = max(upper_norm(n), *(upper_norm(S * (1 + q) * row / W - n) for row in idx))
    limits = [
        q * max(abs(row)) + 2 * r * (upper + tiny) * upper_norm(row * W) / S
        for row in T
    ]
    # Любая пара удовлетворяет |mean(U−V)| ≤ 2q, включая калибровочный люфт.
    centered_bound = (max(limits) + 2 * q * rho) / (1 - rho)
    old = max(abs(proj @ (U - V)))
    assert old / centered_bound > 164 and centered_bound < F("2.156e-10")
    assert old - centered_bound > F("3.522e-8")
    return {
        "defect": float(rho),
        "target_gap": float(target_gap),
        "fixed_lower": float(lower),
        "old_centered": float(old),
        "limit_centered": float(centered_bound),
        "ratio": float(old / centered_bound),
        "move": float(old - centered_bound),
    }


if __name__ == "__main__":
    print(check())
