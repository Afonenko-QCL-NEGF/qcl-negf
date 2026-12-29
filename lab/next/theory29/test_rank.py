"""Малые контрольные матрицы из research/archive/theory29/rank.md.

Запуск файла как программы требует локальных сводок. В pytest без архива
выполняются только автономные примеры. Уравнения Solver здесь не решаются.
"""

import json
import math
import unittest
from hashlib import sha256
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3] / ".build/next/drift29"
HASHES = {
    "flow/cross2es/result/point.json": "2c0754f533929420ba16d852d4f6adf915bb9d317807eb2017ed8f6338ff5d9d",
    "flow/cross2em/result/point.json": "3b4238e38db3a478b6d23d1f7f1bc64d329d7d1e13fe1b9bce3b79b19b12841f",
    "first/laf1ks/result/kernel.json": "e01129d12dacf0b21a9c4916bad1b68c8f68486333d9aa5da7267e0c72957fc6",
    "first/laf1km/result/kernel.json": "8ff72d29475ad95c8ab5a10e3e59def030490afa2f554666e7c272597586a89a",
    "m6first/drl1ma/result/point.json": "e76716da645a0317075c3d7117eb32ec78c2204434e0f4b173ab4b2d19549b50",
}


def _perron(matrix):
    eig, vec = np.linalg.eig(matrix)
    j = np.argmax(eig.real)
    assert abs(eig[j].imag) < 1e-12
    x = vec[:, j].real
    x = x / x.sum()
    assert x.min() > 0
    return eig[j].real, x


def _gap(weight, mass):
    lap = np.diag(weight.sum(axis=1)) - weight
    return np.linalg.eigvalsh(lap / np.sqrt(np.outer(mass, mass)))[1]


def test_common_rays_and_phase_bounds():
    """Две блоковые меры, разные кольца и нерегулярная сетка."""
    q = np.array([0.3, 0.3, 0.7, 0.7] * 2)
    en = np.array([0.0, 1.0, 0.0, 1.0, 0.5, 1.5, 0.5, 1.5])
    phase = np.arange(8) // 4
    t = np.kron(np.eye(4), [[1.1, 0.28], [0.28, 0.74]])
    sep = np.abs(np.subtract.outer(en, en))
    paired = (1 + sep) / (q * np.exp(en))[:, None]
    for eps in (1, 0.001):
        k = paired * np.where(phase[:, None] == phase[None, :], 1, eps)
        rho, n = _perron(k @ t)
        k = k / rho
        adj = k.T * q[None, :] / q[:, None]
        a, b = k @ t, adj @ t
        r, p = _perron(b)
        np.testing.assert_allclose(r, 1)
        np.testing.assert_allclose(
            np.sort_complex(np.linalg.eigvals(a)),
            np.sort_complex(np.linalg.eigvals(b)),
            atol=1e-13,
        )
        assert ((k - adj) @ t @ n)[np.argmin(en)] > 0
        h = np.vstack([a - np.eye(8), np.eye(8) - b])
        assert np.linalg.matrix_rank(h) == 8
        rhs = np.r_[np.zeros(8), (np.eye(8) - b) @ (n + p)]
        np.testing.assert_allclose(
            np.linalg.lstsq(h, rhs, rcond=None)[0], n, atol=1e-12
        )

        left, right = t @ n, t @ p
        split = np.eye(2)[phase]
        s = split.T @ (q * n * right)
        np.testing.assert_allclose(s, split.T @ (q * p * left))
        c = split.T @ ((q * right)[:, None] * k * left[None, :]) @ split
        np.testing.assert_allclose(c.sum(axis=0), c.sum(axis=1))
        outer = _gap((c + c.T) / 2, s)
        for matrix, x, dual, expected in ((a, n, right, c), (b, p, left, c.T)):
            markov = matrix * x[None, :] / x[:, None]
            pi = q * x * dual
            np.testing.assert_allclose(markov.sum(axis=1), 1)
            np.testing.assert_allclose(pi @ markov, pi)
            flow = pi[:, None] * markov
            np.testing.assert_allclose(split.T @ flow @ split, expected)
            w = (flow + flow.T) / 2
            inner = min(
                _gap(w[np.ix_(phase == j, phase == j)], pi[phase == j]) for j in (0, 1)
            )
            lower = 1.0 / (1.0 / inner + (1.0 + 2.0 / inner) / outer)
            assert lower - 1e-12 <= _gap(w, pi) <= outer + 1e-12

    # Вдали от корня обе части производной тождества (1) существенны.
    split = np.eye(2)[phase]
    cross = np.where(phase[:, None] == phase[None, :], 0, paired)
    frac = 0.15
    k = paired - (1 - frac) * cross
    adj = k.T * q[None, :] / q[:, None]
    n, p = np.linspace(0.1, 0.9, 8), np.linspace(0.7, 0.05, 8)
    dn, dp = np.sin(np.arange(8)), np.cos(np.arange(8))
    dt = np.diag(np.linspace(-0.5, 0.3, 8))
    l, h = t @ n, t @ p
    dl, dh = t @ dn + dt @ n, t @ dp + dt @ p
    rn, rp = k @ l - n, adj @ h - p
    drn, drp = k @ dl - dn, adj @ dh - dp

    def net(u, v):
        table = split.T @ ((q * u)[:, None] * cross * v[None, :]) @ split
        return table.sum(1) - table.sum(0)

    np.testing.assert_allclose(
        split.T @ (q * (h * rn - l * rp)), frac * net(h, l), atol=1e-14
    )
    extra = split.T @ (q * (dh * rn - dl * rp))
    assert np.linalg.norm(extra) > 0.1
    np.testing.assert_allclose(
        split.T @ (q * (h * drn - l * drp)) + extra,
        frac * (net(dh, l) + net(h, dl)),
        atol=1e-14,
    )
    dual = t @ (adj @ dn - k @ dp) - dn + dp
    np.testing.assert_allclose(
        np.dot(q * dual, n),
        np.dot(q * dn, rn) + np.dot(q * dp, n - adj @ l),
        atol=1e-14,
    )


def test_identical_rays():
    # Даже строго положительный симметричный оператор может иметь общий луч.
    a = np.array([[0.7, 0.3], [0.3, 0.7]])
    assert np.linalg.matrix_rank(np.vstack([a - np.eye(2), np.eye(2) - a])) == 1


def test_cut_and_repeat():
    # Один внешний узел с полюсом, пять внутренних с поглощением.
    off = np.diag(np.ones(5), 1)
    mat = off + off.T + np.diag([0] + [1j] * 5)
    t = abs(np.linalg.inv(mat)[1:, 1:]) ** 2
    np.testing.assert_allclose(t[0], 0, atol=1e-15)
    assert np.min(t[1:, 1:]) > 0
    # Центральный блок наблюдения при периодическом повторе трёх источников.
    diagonal = np.tile([0.2 + 0.22j, 0.7 + 0.3j, 1 + 0.1j], 3)
    off = np.diag(np.tile([0.3, 0.5, 0.4], 3)[:-1], 1)
    inv = np.linalg.inv(np.diag(diagonal) + off + off.T)
    t = np.sum((abs(inv[3:6]) ** 2).reshape(3, 3, 3), axis=1)
    assert abs(t[0, 1] - t[1, 0]) > 0.23


def test_positive_generator_and_degeneracy():
    """Кусочно-билинейный пример. Пары положительны, узлы внутри фаз различны."""
    l = np.array([[0.15, 0.12], [0.1, 0.32], [0.09, 0.11]])
    p = np.array([[0.18, 0.24], [0.14, 0.21], [0.08, 0.35]])
    base, cap = l.sum(1), (l + p).sum(1)
    assert base.sum() < 1 < cap.sum()
    k = (1 + np.arange(36).reshape(3, 3, 2, 2) % 7) / 10
    k[np.arange(3), np.arange(3)] = 0
    lo, hi = l / base[:, None], p / (cap - base)[:, None]

    def flow(z, right=None):
        direction = np.where((z >= base if right is None else right)[:, None], hi, lo)
        occupied = l + (z - base)[:, None] * direction
        empty = l + p - occupied

        def table(a, b):
            return np.einsum("ai,abij,bj->ab", a, k, b)

        c = table(empty, occupied)
        g = table(empty, direction) + table(direction, occupied).T
        return c.sum(1) - c.sum(0), g - np.diag(g.sum(0))

    bounds = np.stack(
        [
            flow(z, side)[1]
            for z in (0 * cap, base, cap)
            for side in (base > 0, base < 0)
        ]
    )
    off = ~np.eye(3, dtype=bool)
    m = bounds[:, off].min()
    d = (bounds.max(0) * off).sum(0).max()
    assert 0 < m <= d
    eta = 0.5 / d
    factor = 1 - 3 * eta * m
    for g in bounds:
        np.testing.assert_allclose(g.sum(0), 0, atol=1e-14)
        assert np.linalg.matrix_rank(np.vstack([g[:2], np.ones(3)])) == 3
    for j in range(3):
        z = base.copy()
        z[j] = 0
        assert flow(z)[0][j] > 0
        z[j] = cap[j]
        assert flow(z)[0][j] < 0
        for sign in (-1, 1):
            delta = np.eye(3)[j] * (1e-4 * sign)
            jac = flow(base, np.full(3, sign > 0))[1]
            np.testing.assert_allclose(
                flow(base + delta)[0] - flow(base)[0], jac @ delta, atol=1e-15, rtol=0
            )

    # Две точки на срезе. Одна из них пересекает излом по пути к другой.
    x, y = np.array([0.1, 0.72, 0.18]), np.array([0.52, 0.11, 0.37])
    for _ in range(80):
        new_x, new_y = x + eta * flow(x)[0], y + eta * flow(y)[0]
        for z in (new_x, new_y):
            assert (z > 0).all() and (z < cap).all()
            np.testing.assert_allclose(z.sum(), 1, atol=1e-14, rtol=0)
        assert (
            np.linalg.norm(new_x - new_y, 1)
            <= factor * np.linalg.norm(x - y, 1) + 1e-15
        )
        x, y = new_x, new_y
    assert np.linalg.norm(flow(x)[0], 1) < 1e-12
    # Недостаточная суммарная ёмкость, пропавшее направление и распад графа.
    assert (0.4 * cap).sum() < 1
    assert (
        np.linalg.matrix_rank(np.vstack([bounds[0], np.ones(3)]) @ np.diag([1, 0, 1]))
        == 2
    )
    k[2, :] = k[:, 2] = 0
    assert np.linalg.matrix_rank(np.vstack([flow(base)[1], np.ones(3)])) == 2


def _two_flows(net, gross):
    n = len(net)
    j = net - math.fsum(net) / n
    cut = min(
        range(1, 1 << (n - 1)),
        key=lambda mask: abs(math.fsum(x for k, x in enumerate(j) if mask & (1 << k))),
    )
    side = (cut & (1 << np.arange(n))) != 0
    other = ~side
    p, q = int(side.sum()), int(other.sum())
    d = math.fsum(j[side])
    dense = gross / (n * (n - 1)) + np.subtract.outer(j, j) / (2 * n)
    np.fill_diagonal(dense, 0)
    weak = np.zeros_like(dense)
    base = (gross - 2 * abs(d)) / (p * (p - 1) + q * (q - 1))
    for group in (side, other):
        weak[np.ix_(group, group)] = base + np.subtract.outer(j[group], j[group]) / (
            2 * group.sum()
        )
    np.fill_diagonal(weak, 0)
    weak[np.ix_(side, other)] = (abs(d) + d / 2) / (p * q)
    weak[np.ix_(other, side)] = (abs(d) - d / 2) / (p * q)
    fast, slow = gross / (n - 1), n * abs(d) / (p * q)
    for c, gap in ((dense, fast), (weak, slow)):
        assert c[~np.eye(n, dtype=bool)].min() > 0
        np.testing.assert_allclose(c.sum(), gross, rtol=2e-15)
        np.testing.assert_allclose(c.sum(1) - c.sum(0), net, atol=1e-13, rtol=0)
        np.testing.assert_allclose(
            _gap((c + c.T) / 2, np.ones(n)), gap, atol=2e-13, rtol=1e-13
        )
    return hex(cut), abs(d), fast, slow


def _read(name):
    raw = (ROOT / name).read_bytes()
    assert sha256(raw).hexdigest() == HASHES[name]
    data = json.loads(raw)
    assert data["diagnostic_only"] and data["verified"]
    if not name.startswith("m6first/"):
        assert data["app"].startswith("286a61a") and data["versions"][
            "core_revision"
        ].startswith("cacf444")
        assert data["versions"]["tree_verified"]
    return data


def _mass():
    d = _read("m6first/drl1ma/result/point.json")
    assert d["identity"][:3] == ["M6", "aligned", "baseline"] and not d["accepted"]

    def field(arm, key):
        steps = d["arms"][arm]["transitions"]
        return np.array([[v[key] for v in x["phases"]] for x in steps])

    for arm in "HC":
        mass = field(arm, "cu_products") / 18
        err = field(arm, "cu") / 9
        assert mass.shape == (7, 9) and mass.min() > 0
        assert np.max(abs(err) / mass) < 1e-14
        print(arm, f"{mass.min():.11g} {mass.max():.11g} {abs(err).max():.7g}")
    delta = np.vstack(
        [
            (field("C", "before") - field("H", "before"))[:1],
            field("C", "after") - field("H", "after"),
        ]
    )
    np.testing.assert_allclose(
        delta[-1], d["start_difference"]["phases"], atol=3e-16, rtol=0
    )
    for row in delta[[0, -1]]:
        print("C-H", f"{row.mean():.7g} {row.std():.9g}")


def _archive():
    _mass()
    for key, na, end in (("s", 12, 299), ("m", 9, 398)):
        kernels = _read(f"first/laf1k{key}/result/kernel.json")
        data = _read(f"flow/cross2e{key}/result/point.json")
        assert data["measure"] == kernels["measure"] and not data["accepted"]
        for src, start, stop, ncomp in (
            ("aligned", 0, end, na),
            ("overlap", 4, 3579, 1),
        ):
            k = kernels["kernels"][src]
            assert (
                k["first_active_lag"],
                k["last_active_lag"],
                k["phase_components"],
                k["active_lags"],
            ) == (start, stop, ncomp, stop - start + 1)
            stages = data["input_stage_operator"][src]
            a, b = [
                np.array(stages[s]["overlap"]["net_by_phase_A_cm2"])
                for s in ("F", "C0")
            ]
            assert len(a) == len(b) == na
            g = stages["F"]["overlap"]["cross_A_cm2"]
            cut, d, fast, slow = _two_flows(a, g)
            change = np.linalg.norm(a - b, 1) / np.linalg.norm(a, 1)
            cosine = np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b))
            print(
                data["model"],
                src,
                f"{change:.7g} {cosine:.9f} {g:.9f}",
                cut,
                f"{d:.7g} {fast:.7g} {slow:.7g}",
            )


@unittest.skipUnless(
    all((ROOT / name).is_file() for name in HASHES), "нужны 10463/66, 10484/85 и 10498"
)
def test_archive():
    _archive()


if __name__ == "__main__":
    test_common_rays_and_phase_bounds()
    test_identical_rays()
    test_cut_and_repeat()
    test_positive_generator_and_degeneracy()
    _archive()
