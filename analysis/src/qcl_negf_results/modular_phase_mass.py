"""Спектр последнего свободного шага V843, dE/(2π), без суммы по спину и k.

В поле класс имеет 1793 рабочих периода и 8 наружных. За торцами
наблюдаемых периодов нет. Полная неподвижная опора 9 периодов отдельно.
"""
import json
import time
import tomllib
from pathlib import Path

import numpy as np
from numpy.polynomial.legendre import leggauss

from .modular_green import _geometry
from .modular_phase_continuous import degree_of
from .modular_phase_run import _arrays, _digest, _rule

ORDERS = (16, 32)
TAU = 2*np.pi


def _arc(a, b, order, panels=1):
    # Две половины верхней полуокружности со сгущением у вещественной оси.
    u, w = leggauss(order)
    x = ((np.arange(panels)[:, None]+(1+u)/2)/panels).ravel()
    w = np.tile(w, panels)/panels
    theta = np.pi/2*x**4
    h = (b-a)/2
    dz = h*np.pi*w*x**3*(np.sin(theta)+1j*np.cos(theta))
    offset = h*(2*np.sin(theta/2)**2+1j*np.sin(theta))
    return np.r_[a+offset, b-offset.conj()], np.r_[dz, dz.conj()]


def _density(g):
    return 1j*(g-g.conj().swapaxes(-2, -1))


def _blocks(bare, links, ends, first, stop):
    """Исключение от общих стенок. Индексы bare = узел дуги, период, z."""
    hop, left, right = ends
    _, periods, nz = bare.shape
    bare[:, 0, 0] -= left
    bare[:, -1, -1] -= right
    out = bare[:, first:stop, :].copy()
    for order, direction, site in ((range(stop-1), 1, 0),
                                   (range(periods-1, first, -1), -1, -1)):
        bonds = np.r_[hop, links[::direction]]**2
        g = 0.
        for j in order:
            for i, bond in zip(range(nz)[::direction], bonds):
                g = 1./(bare[:, j, i]-bond*g)
            dest = j+direction-first
            if 0 <= dest < stop-first:
                out[:, dest, site] -= hop**2*g
    off = -np.diag(links, 1)-np.diag(links, -1)
    ids = np.arange(nz)
    for start in range(0, stop-first, 96):
        d = out[:, start:start+96]
        m = np.broadcast_to(off, d.shape+(nz,)).astype(complex)
        m[:, :, ids, ids] = d
        yield start, np.linalg.inv(m)


class Ring:
    def __init__(self, t, geom, v, rule, k):
        a = t["axes"]
        self.d = geom[0][:, k]
        self.bonds = geom[1:]
        self.node = v["mass"][:, :, k]
        self.n = a["ne"]
        self.s = t["shift"]
        self.h = t["operator"]["periods"]//2
        self.step = a["step"]
        self.lo = a["en"][0]-self.step/2
        self.hi = self.lo+self.n*self.step
        self.x, self.w, edges = rule
        if degree_of(t["operator"]["rule"], self.x, self.w, self.n):
            raise ValueError("constant-cell mass requires constant Gamma")
        self.b = edges+.5
        self.gamma = (v["used_n"][:, :, k, :]+v["used_p"][:, :, k, :]).transpose(1, 2, 0)
        if not (np.isfinite(self.gamma).all() and self.gamma.min() >= 0):
            raise ValueError("Gamma")
        self.pi = np.eye(len(self.d))
        self.norm = lambda x: float(np.linalg.norm(x)/np.sqrt(len(self.d)))

    def fixed(self):
        # x в единицах шага, отсчёт от левого края. Фиксированные стенки.
        offsets = np.arange(-self.h, self.h+1)*self.s
        links, (hop, l, r) = self.bonds
        d = (self.d-offsets[:, None]*self.step).ravel()
        d[[0, -1]] += [l, r]
        t = np.abs(np.tile(np.r_[links, hop], len(offsets))[:-1])
        radius = (abs(d)+np.r_[0, t]+np.r_[t, 0]).max()
        bath = max(abs(self.lo), abs(self.hi))+self.h*self.s*self.step
        strength = np.einsum("efz,f->z", self.gamma, np.diff(self.b)).max()
        R = 2*(max(radius, bath)+np.sqrt(strength*self.step/TAU))
        spans = [(0., self.n), ((-R-self.lo)/self.step, 0.), (self.n, (R-self.lo)/self.step)]
        edges = (np.arange(self.n)[:, None]+self.b[1:]).ravel()
        widths = np.tile(np.diff(self.b), self.n)
        rates = self.gamma.reshape(len(edges), -1)
        def integrate(a, b, q):
            x, w = _arc(a, b, q, panels=2)
            z = x[:, None]+offsets
            # Интеграл Коши по всем подынтервалам, в том числе за окном.
            y = z if self.s else z[:, :1]
            sigma = np.empty((y.size, len(self.d)), complex)
            for i in range(0, y.size, 96):
                coeff = np.log1p(widths/(y.reshape(-1, 1)[i:i+96]-edges))/TAU
                sigma[i:i+96] = coeff@rates
            sigma = sigma.reshape(*y.shape, len(self.d))
            bare = (self.lo+self.step*z)[:, :, None]-self.d-sigma
            _, g = next(_blocks(bare, *self.bonds, self.h, self.h+1))
            return _density(np.einsum("t,tij->ij", w*self.step/TAU, g[:, 0]))
        values = np.array([[integrate(a, b, q) for a, b in spans] for q in ORDERS])
        inner, left, right = values[1]
        change = list(map(self.norm, values[1]-values[0]))
        info = {"periods": len(offsets), "bound_E0": float(R),
                    "inner_change": change[0], "left_change": change[1], "right_change": change[2],
                    "left": self.norm(left), "right": self.norm(right), "window": self.norm(inner-self.pi),
                    "closure": self.norm(inner+left+right-self.pi),
                    "closure_plus_change": self.norm(inner+left+right-self.pi)+sum(change)}
        if not self.s:
            diff = self.norm(self.node+left+right-self.pi)
            info.update(node_inner=self.norm(self.node-inner), node_full=diff,
                        node_full_plus_change=diff+sum(change[1:]))
        return info, inner

    def fft_sigma(self, indices):
        lag = np.arange(indices[0]-self.n+1, indices[-1]+1)
        size = 1 << (len(lag)-1).bit_length()
        fft = np.fft.fft(self.gamma, n=size, axis=0)
        def sigma(x):
            out = np.empty((len(x), len(indices), len(self.d)), complex)
            for i in range(0, len(x), 8):
                y = x[i:i+8, None]+lag
                kernel = np.zeros((len(y), size, len(self.w)), complex)
                for f, (b, width) in enumerate(zip(self.b[1:], np.diff(self.b))):
                    u = y.real-b
                    # Предел сверху также для вещественных узлов.
                    kernel[:, lag, f] = (np.log(np.hypot(u+width, y.imag)/np.hypot(u, y.imag))
                        -1j*np.arctan2(width*np.abs(y.imag), u*(u+width)+y.imag**2))/TAU
                prod = np.einsum("tef,efz->tez", np.fft.fft(kernel, axis=1), fft)
                out[i:i+8] = np.fft.ifft(prod, axis=1)[:, indices]
            # Исключить шум БПФ в скачке на вещественной оси.
            for j in np.flatnonzero(x.imag == 0):
                k = int(np.floor(x[j].real))
                a = np.searchsorted(self.b, x[j].real-k)-1
                rows = indices+k
                inside = (0 <= rows) & (rows < self.n)
                out[j].imag = 0.
                out[j, inside] -= .5j*self.gamma[rows[inside], a]
            return out
        return sigma

    def zero_cells(self):
        # При V = 0 все ячейки имеют одну и ту же короткую цепь.
        indices = np.arange(self.n)
        sigma = self.fft_sigma(indices)
        periods = 2*self.h+1
        def cells(x, weights):
            result = np.zeros((self.n, len(self.d), len(self.d)), complex)
            for u, w in zip(x, weights):
                z = self.lo+self.step*(indices+u)
                base = z[:, None]-self.d-sigma(np.array([u]))[0]
                bare = np.repeat(base[:, None, :], periods, axis=1)
                _, g = next(_blocks(bare, *self.bonds, self.h, self.h+1))
                result += w*g[:, 0]
            return _density(result*self.step/TAU)
        node = cells(self.x+.5, self.w)
        first, second = [cells(*_arc(0., 1., q)) for q in ORDERS]
        def l1(p):
            return float(np.linalg.norm(p, axis=(1, 2)).sum()/np.sqrt(len(self.d)))
        err = np.linalg.norm(node-second, axis=(1, 2))/np.sqrt(len(self.d))
        return {"node_check": self.norm(node.sum(0)-self.node), "node_inner_piece_sum": l1(node-second),
                    "peak_cell": int(err.argmax()+1), "peak_error": float(err.max()),
                    "order_change_piece_sum": l1(second-first)}, second.sum(0)

    def moving(self, reference_inner):
        # Одна полоса остатков [0,s), n кратно s. Все выходы той же цепи.
        count = self.n//self.s
        indices = np.arange(-self.h, count+self.h)*self.s
        sigma = self.fft_sigma(indices)
        # Вещественное правило для той же суммы и два порядка дуги.
        real = (np.arange(self.s)[:, None]+self.x+.5).ravel()
        rules = [(real, np.tile(self.w, self.s))]+[_arc(0., self.s, q) for q in ORDERS]
        x = np.concatenate([u for u, _ in rules])
        z = self.lo+self.step*(x[:, None]+indices)
        bare = z[:, :, None]-self.d-sigma(x)
        pieces = np.empty((3, len(indices), len(self.d), len(self.d)), complex)
        for start, g in _blocks(bare, *self.bonds, 0, len(indices)):
            i = 0
            for j, (_, w) in enumerate(rules):
                mass = np.einsum("t,tmij->mij", w*self.step/TAU, g[i:i+len(w)])
                pieces[j, start:start+len(mass)] = _density(mass)
                i += len(w)
        def totals(p):
            return np.array([p[self.h:-self.h].sum(0), p[:self.h].sum(0), p[-self.h:].sum(0)])
        def l1(p):
            return float(np.linalg.norm(p, axis=(1, 2)).sum()/np.sqrt(len(self.d)))
        node = totals(pieces[0])[0]
        inner, left, right = totals(pieces[2])
        changes = list(map(self.norm, totals(pieces[2]-pieces[1])))
        return {"periods": len(indices), "near_cells_each": self.h*self.s,
                    "node_check": self.norm(node-self.node), "node_inner": self.norm(self.node-inner),
                    "node_inner_piece_sum": l1((pieces[0]-pieces[2])[self.h:-self.h]),
                    "inner_change": changes[0], "left_change": changes[1], "right_change": changes[2],
                    "order_change_piece_sum": l1(pieces[2]-pieces[1]),
                    "window": self.norm(inner-self.pi), "near_left": self.norm(left), "near_right": self.norm(right),
                    "extended_window": self.norm(inner+left+right-self.pi),
                    "node_extended_window": self.norm(self.node+left+right-self.pi),
                    "fixed_inner_difference": self.norm(inner-reference_inner)}


def v843_phase_mass(directory, *, digest):
    """Пересчитать последнюю фазовую массу после проверки сводки V843.

    В поле оценка по ближним ячейкам не задаёт полный спектр.
    Порядки 16 и 32 дают эмпирический индикатор ошибки интеграла.
    """
    path = Path(directory)
    start = time.monotonic()
    key = _digest(path/"summary.toml")
    if key != digest:
        raise ValueError("phase mass summary SHA-256")
    t = tomllib.loads((path/"summary.toml").read_text())
    shift = t["shift"]
    if shift not in (0, 3) or t["passport"]["device_sha256"] != "b38eead7c664ac861e483fa300512caa7a71f4028478cb0f1b5614a24a629725":
        raise ValueError("phase mass device or shift")
    a, op = t["axes"], t["operator"]
    rule = _rule(t)
    shape = a["nz"], a["ne"], a["nk"], len(rule[0])
    if not (t["schema"] == "qcl-modular-phases/v1" and t["process"] == "completed"
            and shape[:3] == (11, 5379, 4) and shape[3] in (2, 3) and t["shift"] == shift
            and op["periods"] == 9 and op["dispersion"] == "causal" and op["tails"] == 0
            and op["rule"]["transfer"] == "resolved" and t["model"]["covariance"] == "D"):
        raise ValueError("phase mass input")
    i = len(t["checks"])
    v = _arrays(path/f"step_{i}", t["checks"][-1], shape)
    geom = _geometry(t, v)
    rings = []
    for k in range(a["nk"]):
        ring = Ring(t, geom, v, rule, k)
        fixed, inner = ring.fixed()
        row = {"k": k+1, "node_window": ring.norm(ring.node-ring.pi), "fixed": fixed}
        if shift:
            row["moving"] = ring.moving(inner)
        else:
            cells, total = ring.zero_cells()
            row["cells"] = dict(cells, contour_difference=ring.norm(total-inner))
        rings.append(row)
    if _digest(path/"summary.toml") != key:
        raise ValueError("phase summary changed")
    result = {"sha256": key, "step": i, "orders": list(ORDERS), "rings": rings, "seconds": time.monotonic()-start,
                  "full_sum_rule": not shift, "diagnostic_only": True,
                  "scope": "moving_near_and_separate_fixed_reference" if shift else "fixed_full"}
    json.dumps(result, allow_nan=False)
    return result
