"""Выборочное независимое обращение конечной координатной цепи БДД."""
from __future__ import annotations

import numpy as np

from .equilibrium import _EPS, _measure, _require, _same, _unit, _values
from .equilibrium_matsubara import _bdd

_LIMIT = 1e-8


def _selection(t, files, samples):
    a = t["axes"]
    ne, nk = a["ne"], a["nk"]
    if samples is None:
        # Один узел с заметными швами и один у химического потенциала.
        face = files["face_current"]
        peak, best = None, -1.
        for k in range(nk):
            amp = abs(face[0, :, k])+abs(face[-1, :, k])
            i = int(amp.argmax())
            if amp[i] > best:
                peak, best = (i, k), amp[i]
        near = int(abs(np.asarray(a["en"])-t["mu"]).argmin()), 0
        samples = [peak] if near == peak else [peak, near]
    _require(isinstance(samples, (list, tuple)) and 1 <= len(samples) <= 8, "modular Green sample count")
    points = []
    for pair in samples:
        _require(isinstance(pair, (list, tuple)) and len(pair) == 2, "modular Green sample")
        _require(all(type(i) is int or isinstance(i, np.integer) for i in pair), "modular Green indices")
        e, k = map(int, pair)
        _require(0 <= e < ne and 0 <= k < nk and (e, k) not in points, "modular Green indices")
        points.append((e, k))
    return points


def _plan(t, files, samples, max_bytes, max_work):
    a, shift, op = t["axes"], t["shift"], t["operator"]
    nz, ne, nk = a["nz"], a["ne"], a["nk"]
    periods = op["periods"]
    _require(t["model"]["representation"] == "bdd_coordinates" and op["tails"] == 0
             and op["dispersion"] in ("causal", "truncated") and op["quadrature"] == "centres"
             and type(periods) is int and periods == t["configuration"]["bdd_periods"]
             and periods >= 3 and periods % 2 == 1, "modular Green coordinate operator")
    _require(type(shift) is int and abs(shift) < ne and t["voltage"] == shift*a["step"]
             and len(a["en"]) == ne and nz >= 3 and nk >= 2, "modular Green axes")
    _require(all(files[name].shape == (nz, nz, ne, nk) for name in ("G", "L", "P", "used_n", "used_p"))
             and files["face_current"].shape == (nz+1, ne, nk) and files["used_U"].shape == (nz,),
             "modular Green file dimensions")
    h, stride = periods//2, abs(shift) or ne
    pad = h*abs(shift) if op["dispersion"] == "causal" else 0
    _require("plan" not in t or t["plan"]["pad"] == pad, "modular Green dispersion pad")
    _require(type(max_bytes) is int and max_bytes >= 64*(ne+nz*nz)
             and type(max_work) is int and max_work > 0, "modular Green budget")
    points = _selection(t, files, samples)
    classes = {}
    for e, k in points:
        # В одном классе сдвиг на период всегда добавляет shift, включая отрицательное поле.
        r = e % stride
        count = 1+(ne-1-r)//stride
        first = r if shift >= 0 else r+(count-1)*stride
        origin = first+(count//2)*shift
        position = h+((e-first)//shift if shift else 0)
        classes.setdefault((k, origin, count), {})[position] = e
    blocks = sum(max(cuts)+count+2*h-1-min(cuts)+len(cuts) for (_, _, count), cuts in classes.items())
    longest = max(c+2*h for _, _, c in classes)
    # Для свёртки нужны разные лаги от -(ne+pad-1) до ne+pad-1.
    size = 1 << (2*(ne+pad)-2).bit_length()
    transforms = len(classes)*(1+nz*(nz+1))
    work = blocks*nz**3+transforms*size*(size.bit_length()-1)
    _require(work <= max_work, "modular Green work budget")
    fixed = 16*((longest+24)*nz**2+8*size+12*longest+4*nz*nk)
    column = 16*(5*size+4*ne+8*longest)
    batch = min(64, nz*(nz+1)//2, (max_bytes-fixed)//column)
    _require(batch >= 1, "modular Green memory budget")
    return points, classes, pad, size, batch, blocks, fixed+batch*column, work


def _sigma(n, p, rows, pad, size, batch):
    """Интеграл Коши от постоянной на ячейках ширины. Обрабатываем часть пар координат."""
    nz, _, ne = n.shape
    out = np.zeros((len(rows), nz, nz), complex)
    active = np.flatnonzero((-pad <= rows) & (rows < ne+pad))
    energies = rows[active]
    inside = (0 <= energies) & (energies < ne)
    # log |(d+1/2)/(d−1/2)| / (2π) = atanh(1/(2d)) / π при d ≠ 0.
    lag = np.arange(1, ne+pad)
    kernel = np.zeros(size)
    kernel[lag] = np.arctanh(.5/lag)/np.pi
    kernel[-lag] = -kernel[lag]
    spectrum = np.fft.fft(kernel)
    left, right = np.triu_indices(nz)
    for start in range(0, len(left), batch):
        i, j = left[start:start+batch], right[start:start+batch]
        width = .5*((n[i, j]+p[i, j])+(n[j, i]+p[j, i]).conj())
        transformed = np.fft.fft(width, n=size, axis=1)
        transformed *= spectrum
        # Отрицательный индекс читает лаг от правого конца дополненной полосы.
        h = np.fft.ifft(transformed, axis=1)[:, energies].T
        h[:, i == j] = h[:, i == j].real
        jump = np.zeros_like(h)
        jump[inside] = .5j*width[:, energies[inside]].T
        out[active[:, None], i, j] = h-jump
        out[active[:, None], j, i] = (h+jump).conj()
    _require(np.all(np.isfinite(out)), "modular Green causal self-energy")
    return out


def _surfaces(block, rates, hop, cuts, length, nz, left):
    """Исключение от одного торца. На шве остаются один элемент G и две независимые кинетики."""
    contact, outer = (0, -1) if left else (-1, 0)
    last = max(cuts) if left else min(cuts)
    order = range(last+1) if left else range(length-1, last-1, -1)
    basis = np.zeros(nz)
    basis[outer] = 1.
    g, n, p = 0j, 0., 0.
    result = {}
    for j in order:
        if j in cuts:
            result[j] = g, n, p
        if j == last:
            break
        b = block(j)
        b[contact, contact] -= hop**2*g
        # Нужна строка обращения, поэтому решаем с обычным транспонированием.
        row = np.linalg.solve(b.T, basis)
        g = row[outer]
        transfer = abs(hop*row[contact])**2
        n, p = (transfer*v+(row@source@row.conj()).real for v, source in zip((n, p), rates(j), strict=True))
    return result


def _centre(b, rates, hop, left, right):
    for i, environment in ((0, left), (-1, right)):
        b[i, i] -= hop**2*environment[0]
    G = np.linalg.solve(b, np.eye(len(b)))
    populations = []
    for index, source in enumerate(rates, 1):
        outside = source.copy()
        outside[0, 0] += hop**2*left[index]
        outside[-1, -1] += hop**2*right[index]
        populations.append(G@outside@G.conj().T)
    L, P = populations

    def seam(i, environment):
        g, occupied, _ = environment
        adjacent = hop*(G[i, i]*occupied+L[i, i]*g.conjugate())
        return float(2*(hop*adjacent.imag))

    return dict(G=G, L=L, P=P, left=-seam(0, left), right=seam(-1, right))


def _compare(files, e, k, measured):
    face = files["face_current"]
    saved = dict(left=face[0, e, k], right=face[-1, e, k])
    saved.update({key: files[key][:, :, e, k] for key in ("G", "L", "P")})
    errors = {}
    for key, actual in measured.items():
        scale = max(1., np.linalg.norm(actual))
        errors[key] = float(np.linalg.norm(saved[key]-actual)/scale)
        _require(errors[key] <= _LIMIT, f"modular Green {key} at e={e}, k={k}")
    return dict(e=e, k=k, errors=errors, left=measured["left"], right=measured["right"])


def _geometry(t, files):
    p, a = t["passport"], t["axes"]
    measure = _measure(t["configuration"], p, planned=True)
    _, diagonal, links, ends = _bdd(p, measure)
    _same(a["links"], links, "modular Green links", rtol=16*a["nz"]*_EPS)
    faces = measure[0]
    z0 = _unit(p["resolved_physics"]["physical"]["position_origin"], "m")
    x = (.5*(faces[1:]+faces[:-1])-1e9*z0)/faces[-1]
    u = _values(files["used_U"], (a["nz"],))+t["voltage"]*(.5-x)
    return diagonal+u[:, None], links, ends


def verify_green(t, files, samples=None, *, max_bytes=128*2**20, max_work=2**30):
    """Проверить выбранные (e,k) с нуля на уже прочитанной точке БДД.

    Не более восьми срезов. Бюджет учитывает рабочие массивы без отображённых
    файлов. Для max_work считаем n³ на блочное решение и m log₂(m) на БПФ.
    """
    points, classes, pad, size, batch, blocks, estimate, work = _plan(t, files, samples, max_bytes, max_work)
    a, shift, voltage = t["axes"], t["shift"], t["voltage"]
    nz, ne, h = a["nz"], a["ne"], t["operator"]["periods"]//2
    diagonal, links, (hop, wall_l, wall_r) = _geometry(t, files)
    hopping = np.diag(links, 1)+np.diag(links, -1)
    zero = np.zeros((nz, nz), complex)
    checked = {}
    for (k, origin, count), cuts in classes.items():
        offsets = np.arange(count+2*h)-count//2-h
        rows = origin+offsets*shift
        n, p = (files[name][:, :, :, k] for name in ("used_n", "used_p"))
        sigma = _sigma(n, p, rows, pad, size, batch)

        def block(j):
            d = diagonal[:, k]-offsets[j]*voltage
            if j == 0:
                d[0] += wall_l
            if j == len(rows)-1:
                d[-1] += wall_r
            return np.diag(a["en"][origin]-d)-hopping-sigma[j]

        def rates(j):
            e = rows[j]
            return (n[:, :, e], p[:, :, e]) if 0 <= e < ne else (zero, zero)

        first, last = (_surfaces(block, rates, hop, cuts, len(rows), nz, side) for side in (True, False))
        for j, e in cuts.items():
            measured = _centre(block(j), rates(j), hop, first[j], last[j])
            checked[e, k] = dict(_compare(files, e, k, measured), origin=origin, periods=len(rows),
                                 offset=int(offsets[j]), energy_E0=a["en"][e])
        del sigma
    return dict(status="checked", index_base=0, limit=_LIMIT, samples=[checked[pair] for pair in points],
                max_error=max(max(row["errors"].values()) for row in checked.values()),
                blocks_solved=blocks, estimated_bytes=estimate, estimated_work=work,
                dispersion=t["operator"]["dispersion"])
