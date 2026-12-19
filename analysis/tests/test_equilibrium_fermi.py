"""Весовые коэффициенты проверяются независимо на всей оси, без файлов Runner."""
from fractions import Fraction as Q
from math import factorial

import numpy as np
import pytest
from qcl_negf_results import equilibrium_fermi as f

_SCALE, _DEGREE = 2**200, 38


def _exponential(x):
    # e^(-x/64) между соседними суммами знакочередующегося ряда, затем шесть квадратов.
    s = _SCALE
    assert 0 < x <= 64
    y = -x/64
    low = sum(y**i/factorial(i) for i in range(56))
    a, b = int(low*s), int((low+y**56/factorial(56))*s)+1
    for _ in range(6):
        a, b = a*a//s, -(-b*b//s)
    return a, b


def _panel(x, r, omega, coeff):
    # Ряд по t на x+rt, |t|≤1. Мнимая пара даёт ux/(u²+x²) в действительной части.
    s, n = _SCALE, _DEGREE
    poly = [0]*(n+1)
    for u, c in zip(omega, coeff, strict=True):
        d = x*x+u*u
        assert 64*r*r < d and abs(c) <= 1
        a, b = (s*c*u*x)//d, (-s*c*u*u)//d
        p, q = (-s*r*x)//d, (s*r*u)//d
        for j in range(n+1):
            poly[j] -= a
            a, b = (p*a-q*b)//s, (p*b+q*a)//s
    poly[0] += s//2
    # Коэффициенты сжимаются не менее чем в 8 раз. Запас покрывает округление
    # комплексного множителя и произведения, затем хвост геометрического ряда.
    err = Q((n+1)*128*len(coeff), s)+sum(map(abs, coeff))*Q(1, 8)**(n+1)*Q(8, 7)
    if x-r >= 48:
        return Q(sum(map(abs, poly)), s)+err+Q(2, 10**21)
    a, b = _exponential(x)
    assert r <= 8
    exp = [(a*(-r)**j)//factorial(j) for j in range(n+1)]
    tail = Q(b, s)*r**(n+1)/factorial(n+1)/(1-r/(n+2))
    exp_err = tail+Q(n+1+3000*(b-a), s)
    # Числитель R+(R−1)e^(-x-rt) с общим знаменателем ≥1.
    z = [0]*(2*n+1)
    for j, v in enumerate(poly):
        z[j] += v*s
        for k, t in enumerate(exp):
            z[j+k] += (v-(s if j == 0 else 0))*t
    return Q(sum(map(abs, z)), s*s)+err+(1+Q(sum(map(abs, poly)), s))*exp_err


def test_standard_whole_axis():
    omega, coeff = f._rule()

    def tail(x):
        return Q(51, 100)*np.prod([x*x/(x*x+omega[j]**2) for j in f._TAIL], dtype=object)

    assert sum(Q(48**i, factorial(i)) for i in range(100)) > 5*10**20
    # R(−x)=1−R(x), W монотонна на положительной полуоси.
    for a, b in [(Q(0), Q(1))]+[(Q(2**j), Q(2**(j+1))) for j in range(30)]:
        for i in range(4):
            left, r = a+i*(b-a)/4, (b-a)/8
            assert _panel(left+r, r, omega, coeff) <= Q(31, 10**19)+tail(left)
    x = Q(2**30)
    assert Q(1, 2)+sum(u*abs(c) for u, c in zip(omega, coeff, strict=True))/x < tail(x)


@pytest.mark.parametrize("kt", [2.**-50, .031, 3.7, 2.**40])
def test_one_pole(kt):
    ref, _ = f._rule()
    # Заведомо изменённое округление частот.
    omega = np.nextafter(np.array(list(map(float, ref)))*kt, np.inf)
    x = np.array([[-8., -.5, .25, 3.], [7., 2., 0., -1.]])
    wk = np.array([.2, 1.3])
    g = 1/(1j*omega[None, :, None]-kt*x[:, None, :])
    missing = f.thermal_measure("standard", kt, omega, g, wk)
    assert missing == {"status": "unavailable", "reason": "missing_moment_radius"}
    q = f.thermal_measure("standard", kt, omega, g, wk, moment_radius=2e-15)
    exact = wk[:, None]/(1+np.exp(x))
    assert q["status"] == "conditional" and q["frequency_bound_L1"] > 0
    assert abs(q["by_ring"]-exact).sum() < q["bound_L1"] < 1e-12
    assert q["number"] == pytest.approx(exact.sum(), abs=1e-13)
    # Перестановка двух координат сохраняет лист, но обнаруживается по профилю.
    wrong = f.thermal_measure("standard", kt, omega, g[:, :, ::-1], wk, moment_radius=2e-15)
    assert wrong["number"] == q["number"] and abs(wrong["by_ring"]-exact).sum() > .1


def test_unsupported_and_corrupt(monkeypatch):
    omega = np.array([float(v) for v in f._rule()[0]])
    g = -1j/omega[None, :, None]
    for name, grid in (("refined", omega), ("standard", omega[1:]), ("standard", omega*1.0001)):
        assert f.thermal_measure(name, 1, grid, g, [1])["status"] == "unavailable"
    with pytest.raises(ValueError, match="weights"):
        f.thermal_measure("standard", 1, omega, g, [-1])
    wrong = f.thermal_measure("standard", 1, omega, 1.01*g, [1], moment_radius=2e-15)
    assert wrong["status"] == "inconsistent" and wrong["tail_violations"] == 1
    monkeypatch.setattr(f, "_SHA", "0"*64)
    with pytest.raises(ValueError, match="SHA-256"):
        f.thermal_measure("standard", 1, omega, g, [1])
