"""Спектр равновесного нуля из входной ширины и обеих контактных инжекций."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _EPS, _require, _same
from .equilibrium_bdd_chain import _adj, _central, _minimum, _occupied, _ring

_TINY = np.finfo(float).tiny
_LIMITS = {"replay": 1e-10, "reciprocity": 1e-10, "identity": 1e-8}
_RAW = ("jump", "width")


def optical_rule(f):
    new = "optical_rule" in f
    if new:
        _require(f["optical_rule"] == "optical-zero-v1" and "zero_rule" in f, "BDD optical rule")
    if "bridge" in f:
        _require(("optical" in f["bridge"]) == new, "BDD optical availability")
    return new


def optical_failures(o):
    failed = ["optical_"+k for k, tol in _LIMITS.items() if o[k] > tol]
    if max(o[k]["residual"] for k in _RAW) > 1e-8:
        failed.append("optical_jump")
    if max(o[k]["backward"] for k in _RAW) > 1e-10:
        failed.append("optical_backward")
    return failed


def check_optical(o):
    def number(x):
        return type(x) in (float, int) and math.isfinite(x) and x >= 0

    _require(isinstance(o, dict) and set(o) == {"passed", *_LIMITS, *_RAW}
             and all(number(o[k]) and o[k] <= 2+1e-12 for k in _LIMITS), "BDD optical keys or residuals")
    for k in _RAW:
        a = o[k]
        _require(isinstance(a, dict) and set(a) == {"residual", "backward", "relative", "rcond"}
                 and all(map(number, a.values())), "BDD optical "+k)
        # δ/max(1,m) ≤ δ/m. На каждом блоке m ≥ ‖A‖ и ‖J‖ ≤ 2‖Z‖.
        rel, cond, back = a["relative"], a["rcond"], a["backward"]
        _require(a["residual"] <= rel+128*_EPS <= 2+1e-12
                 and cond <= 1+back+1e-12 and rel*cond <= back+128*_EPS
                 and back <= rel*(1+back)+128*_EPS,
                 "BDD optical norms "+k)
    _require(o["passed"] is (not optical_failures(o)), "BDD optical verdict")


def compare_optical(saved, measured):
    """Сырые относительные ошибки могут различаться на неразрешимом скачке."""
    for k in _LIMITS:
        _same(saved[k], measured[k], "BDD optical "+k, atol=1e-10)
    comparable = {}
    for k in _RAW:
        a, b = saved[k], measured[k]
        for key in ("residual", "backward", "rcond"):
            _same(a[key], b[key], "BDD optical "+k+" "+key, atol=1e-10)
        error = abs(a["relative"]-b["relative"])
        comparable[k] = error <= 1e-10
        _require(error*min(a["rcond"], b["rcond"]) <= 1e-10, "BDD optical "+k+" relative")
    return comparable


def _norm(a):
    # Норма Фробениуса без потери квадратов на почти пустых хвостах.
    scale = np.maximum(abs(a).max(axis=(-2, -1)), _TINY)
    return scale*np.linalg.norm(a/scale[..., None, None], axis=(-2, -1))


def _relative(a, b):
    return float(np.max(_norm(a-b)/np.maximum(_TINY, np.maximum(_norm(a), _norm(b)))))


def _jump_error(out, z, a):
    j = 1j*(z-_adj(z))
    delta, size = _norm(j-a), _norm(a)
    m = np.maximum(_TINY, np.maximum(size, _norm(j)))
    t = np.maximum(_TINY, 2*_norm(z))
    out["rcond"] = min(out.get("rcond", math.inf), float(np.min(size/t)))
    for k, ratio in (("relative", delta/m), ("residual", delta/np.maximum(1., m)), ("backward", delta/t)):
        out[k] = max(out.get(k, 0.), float(np.max(ratio)))


def optical_anchor(b, files, used, green):
    """Повторное обращение на той же сетке. Внешняя полоса без инжекции при V=0."""
    f = b["continuation"]
    _require(f["shift"] == 0, "BDD optical voltage")
    q, links = files["bdd_frame"], files["bdd_links"]
    rule = f["rule"]
    first, pad, n, h = (rule[k] for k in ("first", "pad", "length", "step"))
    z = ((np.arange(first-pad, first+n+pad)+rule["phase"])*h).astype(complex)
    ends, radius = (b["hop"], b["left"], b["right"]), b["periods"]//2
    shape = used["r"].shape
    a = np.zeros_like(green["G"])
    o = dict(replay=0., reciprocity=0., identity=0., jump={}, width={})
    minimum = 1.
    for k in range(shape[-1]):
        state = _ring(used, k, shape)
        # Ширина берётся до сложения с r. Вычитание Σ−Σ† уже может её потерять.
        gamma = state["n"]+state["p"]
        sigma = state["r"]-.5j*gamma
        _jump_error(o["width"], sigma, gamma)
        o["reciprocity"] = max(o["reciprocity"], _relative(gamma, gamma.swapaxes(-1, -2)))
        minimum = min(minimum, _minimum(gamma))
        h0 = np.diag(files["bdd_diagonal"][:, k]+used["U"])+np.diag(links, 1)+np.diag(links, -1)
        for sl, g, feeds, _ in _central(z, h0, q, sigma, ends, radius, 0, h, (gamma, state["p"])):
            i, j = max(sl.start, pad), min(sl.stop, pad+n)
            if i >= j:
                continue
            local, source, full = slice(i-sl.start, j-sl.start), slice(i-pad, j-pad), slice(i, j)
            projected = q.T @ g[local]
            repeat = projected @ q
            contacts = projected[:, :, [0, -1]]
            lift = _occupied(repeat, contacts, gamma[source], feeds[0, local])
            holes = _occupied(repeat, contacts, state["p"][source], feeds[1, local])
            a[k, full] = lift
            ret, l, p = (green[key][k, full] for key in ("G", "L", "P"))
            o["replay"] = max(o["replay"], _relative(repeat, ret), _relative(holes, p))
            o["identity"] = max(o["identity"], _relative(lift, l+p))
            o["reciprocity"] = max(o["reciprocity"], _relative(lift, lift.swapaxes(-1, -2)))
            _jump_error(o["jump"], ret, lift)
    o["passed"] = not optical_failures(o)
    check_optical(o)
    return o, (a, minimum)
