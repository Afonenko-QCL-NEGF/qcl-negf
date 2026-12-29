"""Двойственная оценка для малых сводок 10509, 10512. Никакой свёртки."""

import math
import tomllib
from fractions import Fraction as F

import numpy as np
from horizon import BASE, sha


def upper_sqrt(s):
    k = 10**50
    assert s >= 0
    return F(math.isqrt(s.numerator * k * k // s.denominator) + 1, k)


def products(G, B):
    """Точное исключение с проверкой положительной определённости."""
    assert (G == G.T).all()
    result = np.zeros((B.shape[1], B.shape[1]), dtype=object)
    for _ in range(len(G)):
        p = G[0, 0]
        assert p > 0
        result += np.outer(B[0], B[0]) / p
        B = B[1:] - np.outer(G[1:, 0], B[0]) / p
        G = G[1:, 1:] - np.outer(G[1:, 0], G[0, 1:]) / p
    return result


def support(a, z, band=F("1e-11")):
    # D отрицателен, достаточно верхней оценки максимально достижимого D.
    D, Q = (F(a["base"][k]) for k in ("D", "Q"))
    assert D < 0
    cv = np.vectorize(F, otypes=[object])
    G = cv(a["G"])
    b, d, g = cv(a["b"]), cv(a["d"]), cv(z["g"])
    H = products(G, np.column_stack([b, d, g]))
    bb, bd, bg = H[0]
    dd, dg, gg = H[1, 1], H[1, 2], H[2, 2]
    # Ближайшая к касанию опорная плоскость. Для оценки достаточно
    # любого множителя, его оптимальность не требуется.
    K = (bd - Q) / dd
    r2 = bb - K * K * dd
    t2 = gg - dg * dg / dd
    assert r2 > 0 and t2 > 0
    y = dg / dd - K * upper_sqrt(t2 / r2)

    def bound(multiplier):
        h2 = gg - 2 * multiplier * dg + multiplier**2 * dd
        return (
            D
            + abs(multiplier) * band
            - multiplier * Q
            - bg
            + multiplier * bd
            + upper_sqrt(bb * h2)
        )

    # Сверка на всех фактически вычисленных точках в эллипсоиде.
    cert = min(bound(y), bound(F(0)))
    for trial in (a["number"], a["spatial"], a["optimal"], z["bounded"], z["exact"]):
        if "c" not in trial:
            continue
        c = cv(trial["c"])
        if abs(Q + d @ c) <= band and c @ G @ c + 2 * b @ c <= 0:
            assert D + g @ c <= cert
    assert abs(float(upper_sqrt(r2 * t2)) - z["fit"]["reach"]) < 1e-18
    gap = -cert - F("1e-11")
    return {
        "multiplier": float(y),
        "upper_D": float(cert),
        "upper_unrestricted_Q": float(bound(F(0))),
        "required_error": float(gap),
        "relative": float(gap / abs(D)),
    }


def read(name):
    root = BASE / "theory29" / name
    path = root / "result/batch/metrics.toml"
    assert (
        sha(path) + "  result/batch/metrics.toml"
        in (root / "receipt").read_text().splitlines()
    )
    return tomllib.loads(path.read_text())


if __name__ == "__main__":
    first, price = read("first"), read("price")
    for tag in "HC":
        assert first[tag]["summary"] == price[tag]["summary"]
        print(tag, support(first[tag]["result"], price[tag]["result"]))
