"""Моменты фаз и разность двух мер на общих узлах до суммирования по E и k."""
import math

import numpy as np

from .equilibrium import _require


def _moments(nodes, weights, order, centres, depths):
    """Проверяем непосредственно исходные моменты без решения задачи выбора меры."""
    _require(type(order) is int and 1 <= order <= 32 and len(centres) == len(depths)
             and all(type(d) is int and 1 <= d <= 8 for d in depths)
             and 1+2*(order+sum(depths)) <= len(nodes), "adaptive zero energy order")
    widths = np.diff(np.r_[nodes, 1+nodes[0]])
    ratio = weights / ((widths+np.roll(widths, 1))/2)
    _require(ratio.min() > .25 and ratio.max() <= 2.5, "adaptive zero weight margin")
    for h in range(1, order+1):
        err = weights @ np.exp(2j*math.pi*h*nodes)
        _require(max(abs(err.real), abs(err.imag)) <= 1e-11, "adaptive zero harmonic moment")
    for c, depth in zip(centres, depths, strict=True):
        x, y = c["real"], c["imag"]
        _require(type(x) is float and type(y) is float and math.isfinite(x) and math.isfinite(y) and y < 0,
                 "adaptive zero resonance")
        rad = math.exp(2*math.pi*y)
        _require(0 < rad < 1, "adaptive zero resonance radius")
        root = np.sqrt(1-rad*np.exp(2j*math.pi*(nodes-(x % 1))))
        for i in range(depth):
            err = weights @ (root**(2*i+1)-1)
            _require(max(abs(err.real), abs(err.imag)) <= 1e-11, "adaptive zero resonance moment")


def moments(plan):
    nodes = np.asarray(plan["nodes"])
    _moments(nodes, np.asarray(plan["weights"]), plan["order"], plan["centres"], plan["depths"])
    # Из плана v1 известны только веса второго порядка. Проверяем
    # исключение узла и гарантированно присутствующую первую гармонику.
    extras = np.flatnonzero(~np.isin(nodes, np.arange(8)/8))
    if not extras.size:
        extras = np.arange(len(nodes))
    widths = np.diff(np.r_[nodes, 1.])
    omit = extras[np.argmin((widths+np.roll(widths, 1))[extras])]
    w = np.asarray(plan["coarse"])
    _require(w[omit] == 0., "adaptive zero nested phase exclusion")
    _moments(np.delete(nodes, omit), np.delete(w, omit), 1, [], [])


def nested(measure, frame, arrays, row, role):
    """Сначала вычитаем меры в каждом j,k, лишь затем берём модули и нормы."""
    r, e = measure["rank"], measure["length"]
    k_weights = row["axes"][role]["wk"]
    plan = row["energy"]
    scale = measure["step"]/(2*math.pi)
    expected = row["diagnostics"][role]["comparison"]
    values = dict(spectral=[])
    number, profile = 0., 0.
    for k, wk in enumerate(k_weights):
        defect = 0.
        for start in range(0, e, 128):
            t = np.s_[:, :, start:start+128, k]
            shape = (r, r, min(128, e-start))
            g, l = np.zeros(shape, complex), np.zeros(shape, complex)
            for phase, high, low in zip(plan["nodes"], plan["weights"], plan["coarse"], strict=True):
                ret, occ = arrays[phase]
                g += (high-low)*ret[t]
                l += (high-low)*occ[t]
            defect += float(np.linalg.norm(g-g.conj().swapaxes(0, 1), axis=(0, 1)).sum())
            w = wk*scale*measure["spin"]/measure["sheet_L0"]
            number += w*float(abs(np.trace(l, axis1=0, axis2=1).real).sum())
            if frame is not None:
                profile += w*float(abs(np.einsum("zi,ijm,zj->zm", frame, l, frame).real).sum())
        values["spectral"].append(defect*scale/math.sqrt(r))
    if r == measure["cells"]:
        values["number"] = number
        if frame is not None:
            values["profile"] = profile
    for key, value in values.items():
        _require(np.allclose(value, expected[key], rtol=2e-11, atol=2e-12), "adaptive zero nested "+key)
    return values
