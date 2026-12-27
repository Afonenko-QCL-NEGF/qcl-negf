"""Связность, заряд и встречные потоки последнего шага по фактическим ядрам."""
import math

import numpy as np

from .equilibrium import _CHANNELS, _require
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_energy_groups import _components
from .equilibrium_bdd_replay import _CURRENT, _NUMBER, _POWER, _gap
from .modular_scatter import _charge, _diagonal

_NUMBER_KEYS = {"I", "charge", "charge_energy_eV"}
_POWER_KEYS = {"power", "used", "fresh", "field", "field_plus_used", "field_plus_fresh", "pair_power"}


def _check(saved, measured, label):
    """Поэлементная сверка с допусками измерения шага в соответствующих единицах."""
    for key, value in measured.items():
        limit = _POWER if key in _POWER_KEYS else _NUMBER if key in _NUMBER_KEYS else _CURRENT
        _gap(saved[key], value, "modular groups "+label+" "+key, limit)


def _graph(ne, stride, shifts, active):
    offsets = {m for m, on in zip(shifts, active, strict=True) if on and 0 < m < ne}
    if stride:
        offsets.add(abs(stride))
    period = min(offsets, default=ne)
    labels, groups = _components(ne, offsets)
    graph = dict(n=ne, stride=stride, shifts=shifts, active=active, offsets=sorted(offsets), period=period,
                 labels=labels[:period], groups=groups)
    return graph, np.array(labels)-1


def _walk(n, neighbors):
    """Обход в порядке первого появления узла. Рёбра генерируются при посещении."""
    labels = [-1]*n
    count = 0
    for start in range(n):
        if labels[start] >= 0:
            continue
        labels[start] = count
        stack = [start]
        while stack:
            for other in neighbors(stack.pop()):
                if labels[other] == -1:
                    labels[other] = count
                    stack.append(other)
        count += 1
    return labels, count


def _rings(ne, nk, stride, links, groups):
    # Упругая связность одинакова на каждой энергии. Сначала объединим
    # такие кольца, чтобы не хранить все рёбра решётки (E,k).
    elastic = [set() for _ in range(nk)]
    for i, j in links.get(0, ()):
        elastic[i].add(j)
    index, count = _walk(nk, elastic.__getitem__)
    if count == 1:
        return None, groups
    arrows = [set() for _ in range(count)]
    for m, pairs in links.items():
        if m:
            for i, j in pairs:
                arrows[index[i]].add((m, index[j]))
                arrows[index[j]].add((-m, index[i]))
    if stride:
        for i in range(count):
            arrows[i].update({(stride, i), (-stride, i)})

    def neighbors(x):
        e, k = divmod(x, count)
        for m, j in arrows[k]:
            if 0 <= e+m < ne:
                yield (e+m)*count+j

    labels, total = _walk(ne*count, neighbors)
    return (np.array(labels).reshape(ne, count)[:, index] if total != groups else None), total


def _traces(kernel, r):
    c, probes = kernel.covariance[:, :, r], kernel.probes
    if probes is not None:
        values = c[0, 0]*np.sum(np.sum(probes**2, axis=1)**2)
    else:
        values = c[:, 0].sum(axis=0) if c.shape[1] == 1 else np.trace(c, axis1=0, axis2=1)
    _require(np.all(np.isfinite(values)) and np.all(values >= 0), "modular groups covariance trace")
    return values


def _support(t, kernels):
    a, stride = t["axes"], t["shift"]
    ne, nk, wk = a["ne"], a["nk"], a["wk"]
    links, support, planned = {}, [], set()
    for name in _CHANNELS:
        if name not in kernels:
            continue
        kernel = kernels[name]
        for r, m in enumerate(kernel.shifts):
            em, ab = kernel.emission[r], kernel.absorption[r]
            _require(type(m) is int and m >= 0 and all(math.isfinite(x) and x >= 0 for x in (em, ab)),
                     "modular groups shifts or factors")
            if kernel.covariance[:, :, r].any():
                planned.add(m)
            trace = _traces(kernel, r)
            pairs = [(i, j) for i in range(nk) for j in range(nk) if trace[kernel.pair(i, j)] > 0]
            weight = math.fsum(wk[i]*wk[j]*trace[kernel.pair(i, j)] for i, j in pairs)
            active = bool(pairs and m < ne and (m == 0 or em > 0 or ab > 0))
            if active:
                links.setdefault(m, set()).update(pairs)
            row = dict(channel=name, shift=m, within_window=m < ne, active=active,
                       mutual=bool(active and (m == 0 or (em > 0 and ab > 0))), ring_pairs=len(pairs) if active else 0,
                       covariance_weight=weight, absorption_weight=weight*ab if active and m else 0.,
                       emission_weight=weight*em if active and m else 0.,
                       thermal_error=abs(ab-em*math.exp(-m*a["step"]/a["kT"])) if m else 0.)
            support.append((row, kernel, r, pairs if active else []))
    shifts = sorted({row["shift"] for row, *_ in support})
    graph, labels = _graph(ne, stride, shifts, [m in links for m in shifts])
    plan, _ = _graph(ne, stride, sorted(planned) or [0], [True]*max(len(planned), 1))
    matches = planned == set(links) and plan["offsets"] == graph["offsets"]
    graph.update(gcd_offset=math.gcd(*graph["offsets"]), planned_groups=plan["groups"], plan_matches=matches)
    rings, count = _rings(ne, nk, stride, links, graph["groups"])
    graph["rings"] = dict(groups=count, split=rings is not None,
                          labels=[] if rings is None else (rings.ravel()+1).tolist())
    return graph, plan, labels, rings, support


def _bins(labels, values, shift, energy, voltage):
    charge, u, f, left, right = values
    j = np.arange(len(energy))+shift
    ok = (j >= 0) & (j < len(energy))
    seam = right.copy()
    seam[ok] -= left[j[ok]]
    seam = abs(seam)
    origin = np.arange(len(energy))-shift
    missing = (origin < 0) | (origin >= len(energy))
    seam[missing] += abs(left[missing])
    en = energy if labels.ndim == 1 else energy[:, None]
    quantities = dict(charge=charge, charge_energy_eV=charge*en, collision_used=u, collision_fresh=f,
                      used=(en-voltage/2)*u, fresh=(en-voltage/2)*f, field=voltage*left,
                      seam_L1=seam, continuity_L1=abs(right-left-u))
    return dict(sizes=np.bincount(labels.ravel()),
                **{key: np.bincount(labels.ravel(), v.ravel()) for key, v in quantities.items()})


def _direct(t, files, labels, rings):
    a, shift = t["axes"], t["shift"]
    ne, nk = a["ne"], a["nk"]
    energy = np.asarray(a["en"])*a["energy_scale_eV"]
    voltage = t["voltage"]*a["energy_scale_eV"]
    rows = np.zeros((5, ne))
    moments = np.zeros((2, ne))
    detailed = None if rings is None else np.zeros((5, ne, nk))

    def dot(key, x, ring):
        y = files[key][..., ring]
        return np.einsum("ije,ije->e", y.real, x.real)+np.einsum("ije,ije->e", y.imag, x.imag)

    for k, wk in enumerate(a["wk"]):
        weight = a["spin"]*wk*a["step"]/(2*np.pi)
        current = weight*a["current_scale"]
        moment = a["spin"]*wk*a["step"]*a["current_scale"]/(2*np.pi)
        L, P = files["L"][..., k], files["P"][..., k]

        values = np.empty_like(rows)
        values[0] = weight*np.trace(L, axis1=0, axis2=1).real/a["target_dimless"]
        for i, key in enumerate(("used", "fresh")):
            net = dot(key+"_n", P, k)-dot(key+"_p", L, k)
            values[i+1] = current*net
            moments[i] += moment*net
        values[3:] = current*files["face_current"][[0, -1], :, k]
        rows += values
        if detailed is not None:
            detailed[:, :, k] = values
    bins = _bins(labels, rows, shift, energy, voltage)
    by_ring = _bins(rings, detailed, shift, energy, voltage) if detailed is not None else None
    return bins, by_ring, rows[1:3], moments


def _rate(L, P, c, probes):
    """По одной паре колец. В хвосте произведение L и P округляется до умножения на C."""
    if probes is not None:
        return sum(c[0, 0]*_charge(q, L)*_charge(q, P) for q in probes)
    if c.shape[1] == 1:
        return np.einsum("i,ie->e", c[:, 0], (_diagonal(L)*_diagonal(P)).real)
    out = np.empty(L.shape[-1])
    block = max(1, 2**16//c.size)
    for start in range(0, len(out), block):
        sl = slice(start, start+block)
        product = (L[:, :, sl]*P[:, :, sl].swapaxes(0, 1)).real
        out[sl] = np.einsum("ij,ije->e", c, product)
    return out


def _transfers(t, files, labels, support):
    a, refs = t["axes"], t["channels"]
    wk, ne, ng = a["wk"], a["ne"], int(labels.max()+1)
    scale = a["current_scale"]*a["spin"]*a["step"]/(2*np.pi)
    energy = (np.array(a["en"])-t["voltage"]/2)*a["energy_scale_eV"]
    L, P = files["L"], files["P"]
    channels, transfers, total, exchange = {}, [], np.zeros(ne), np.zeros(ng)
    for name in _CHANNELS:
        if name not in refs:
            continue
        ref = refs[name]
        events = np.zeros(ne)
        part = dict(elastic=np.zeros(ng), absorption=np.zeros(ng), emission=np.zeros(ng))
        for row, kernel, r, pairs in support:
            if name != row["channel"]:
                continue
            m = row["shift"]
            n = max(0, ne-m)
            up, down = np.zeros(n), np.zeros(n)
            for i, j in pairs:
                c = kernel.covariance[:, :, r, kernel.pair(i, j)]
                factor = scale*wk[i]*wk[j]
                rate = _rate(L[:, :, :n, i], P[:, :, m:, j], c, kernel.probes)
                up += (factor*kernel.absorption[r] if m else factor)*rate
                if m:
                    reverse = _rate(L[:, :, m:, j], P[:, :, :n, i], c, kernel.probes)
                    down += (factor*kernel.emission[r])*reverse
            elastic, absorption, emission, net = 0., 0., 0., 0.
            if m:
                part["absorption"] += np.bincount(labels[:n], up, minlength=ng)
                part["emission"] += np.bincount(labels[:n], down, minlength=ng)
                events[:n] += down-up
                events[m:] += up-down
                absorption, emission, net = float(up.sum()), float(down.sum()), float(abs(up-down).sum())
            else:
                part["elastic"] += np.bincount(labels, up)
                elastic = float(up.sum())
            transfers.append(dict(row, edges=n if pairs and m else 0,
                                  observed_edges=int(np.count_nonzero((up != 0) | (down != 0))) if m else 0,
                                  elastic=elastic, absorption=absorption, emission=emission, net_L1=net,
                                  power=(absorption-emission)*m*a["step"]*a["energy_scale_eV"]))
        exchange += part["absorption"]+part["emission"]
        gain = sum(x.sum() for x in part.values())
        part.update(collision=np.bincount(labels, events), power=np.bincount(labels, events*energy))
        part["errors"] = dict(gain=gain-ref["gain"], loss=gain-ref["loss"],
                              collision=part["collision"].sum()-ref["collision"],
                              power=part["power"].sum()-ref["power"])
        channels[name] = part
        total += events
    return channels, transfers, exchange, total


def _validate(t, files, kernels):
    a = t["axes"]
    nz, ne, nk = a["nz"], a["ne"], a["nk"]
    _require(type(t["shift"]) is int and abs(t["shift"]) < ne and t["voltage"] == t["shift"]*a["step"]
             and len(a["wk"]) == nk and len(a["en"]) == ne and ne > 1 and nk > 0 and nz > 0,
             "modular groups axes")
    units = [a[k] for k in ("spin", "step", "current_scale", "target_dimless", "energy_scale_eV", "kT")]
    _require(all(type(x) in (float, int) and math.isfinite(x) and x > 0 for x in (*units, *a["wk"])),
             "modular groups measure")
    names = ("L", "P", "used_n", "used_p", "fresh_n", "fresh_p")
    _require(all(files[key].shape == (nz, nz, ne, nk) for key in names)
             and files["face_current"].shape == (nz+1, ne, nk), "modular groups matrix axes")
    _require(kernels and kernels.keys() == t["kernel_witness"].keys() == t["channels"].keys()
             and kernels.keys() <= set(_CHANNELS), "modular groups channels")
    for kernel in kernels.values():
        length = len(kernel.shifts)
        _require(len(kernel.group) == nk and min(kernel.group) > 0
                 and length == len(kernel.emission) == len(kernel.absorption) > 0, "modular groups kernel axes")
        count = max(kernel.group)
        dims = ((nz, 1), (nz, nz)) if kernel.probes is None else ((1, 1),)
        _require(kernel.covariance.shape[:2] in dims and kernel.covariance.shape[2:] == (length, count*(count+1)//2)
                 and (kernel.probes is None or kernel.probes.shape[1:] == (nz,)), "modular groups kernel shape")


def _validate_bins(saved, bins):
    _require(identical(saved["sizes"], bins["sizes"].tolist()), "modular groups sizes")
    _check(saved, {key: value for key, value in bins.items() if key != "sizes"}, "bins")


def _validate_support(saved, row):
    """Сверить активность и меру перехода независимо от наблюдавшегося потока."""
    for key in ("channel", "shift", "within_window", "active", "mutual", "ring_pairs"):
        _require(identical(saved[key], row[key]), "modular groups transfer "+key)
    for key in ("covariance_weight", "absorption_weight", "emission_weight", "thermal_error"):
        x = saved[key]
        floor = 1.e-14 if key == "thermal_error" else 0.
        _require(type(x) in (float, int) and math.isfinite(x) and x >= 0
                 and math.isclose(x, row[key], rel_tol=1.e-11, abs_tol=floor), "modular groups "+key)


def _validate_parts(g, channels, transfers, exchange):
    _require(g["channels"].keys() == channels.keys() and len(g["transfers"]) == len(transfers),
             "modular groups channel set")
    _check(g, dict(exchange=exchange), "channels")
    for name, part in channels.items():
        saved = g["channels"][name]
        _check(saved, {key: value for key, value in part.items() if key != "errors"}, name)
        _check(saved["errors"], part["errors"], name+" errors")
    for saved, row in zip(g["transfers"], transfers, strict=True):
        _require(saved.keys() == row.keys(), "modular groups transfer fields")
        _validate_support(saved, row)
        for key in ("edges", "observed_edges"):
            _require(identical(saved[key], row[key]), "modular groups transfer "+key)
        _check(saved, {key: row[key] for key in ("elastic", "absorption", "emission", "net_L1", "power")},
               row["channel"]+" transfer")


def _difference(delta, labels, saved):
    i = int(abs(delta).argmax())
    norm = float(abs(delta).sum())
    if saved is not None:
        index = saved["energy_index"]
        _require(type(index) is int and 1 <= index <= len(labels)
                 and identical(saved["group"], int(labels[index-1]+1)), "modular groups row index")
        # Индекс максимума малой разности может меняться от порядка суммирования.
        # Проверяем подписанное значение и максимальность на указанной энергии.
        _check(saved, dict(L1=norm, value=delta[index-1]), "row difference")
        _require(0 <= saved["L1"] and abs(abs(saved["value"])-abs(delta[i])) <= _CURRENT
                 and (saved["L1"] != 0 or (index == 1 and saved["value"] == 0)), "modular groups row maximum")
    return dict(L1=norm, value=float(delta[i]), energy_index=i+1, group=int(labels[i]+1))


def _errors(t, bins, channels, rows, moments, events, labels, saved):
    keys = ("collision_used", "collision_fresh", "used", "fresh", "field", "seam_L1", "continuity_L1")
    sums = {key: bins[key].sum() for key in keys}
    sums.update(I=bins["charge"].sum(), field_plus_used=sums["field"]+sums["used"],
                field_plus_fresh=sums["field"]+sums["fresh"])
    errors = {key: x-t["metrics"][key] for key, x in sums.items()}
    errors.update(pair_power=sums["fresh"]-sum(c["power"].sum() for c in channels.values()),
                  pair_collision=sums["collision_fresh"]-events.sum())
    if saved is not None:
        _check(saved, errors, "errors")
    for key, d in (("used_rows", rows[0]-moments[0]), ("fresh_rows", rows[1]-moments[1]),
                   ("pair_rows", rows[1]-events)):
        errors[key] = _difference(d, labels, saved[key] if saved is not None else None)
    return errors


def _extrema(bins):
    out = {}
    for key, values in bins.items():
        if key == "sizes":
            continue
        i = int(abs(values).argmax())
        out[key] = dict(group=i+1, value=float(values[i]))
    return out


def _compact(graph, bins, by_ring, transfers, exchange, errors, full):
    failures = []
    if not graph["plan_matches"]:
        failures.append("group_plan")
    if any(row["active"] and not row["mutual"] for row in transfers):
        failures.append("group_one_way")
    for key, value in errors.items():
        x = value["L1"] if isinstance(value, dict) else abs(value)
        if x > (_POWER if key in _POWER_KEYS else _NUMBER if key == "I" else _CURRENT):
            failures.append("group_"+key)
    charge = bins["charge"]
    indices = np.flatnonzero(charge > 0)
    weak = None
    if len(indices):
        ratio = exchange[indices]/charge[indices]
        i = int(indices[ratio.argmin()])
        weak = dict(group=i+1, charge=float(charge[i]), exchange=float(exchange[i]),
                    exchange_per_charge=float(ratio.min()))
    active = [r for r in transfers if r["edges"]]
    flows = [r for r in active if r["absorption"]+r["emission"] > 0]
    smallest = min(flows, key=lambda r: r["absorption"]+r["emission"], default=None)
    return dict(status="checked" if full else "plan_only", diagnostic_failures=failures,
                unverified=[] if full else ["saved_group_balances"], convergence_assessed=False,
                groups=graph["groups"], ring_groups=graph["rings"]["groups"], split=graph["rings"]["split"],
                gcd_offset=graph["gcd_offset"], plan_matches=graph["plan_matches"],
                charge=float(charge.sum()), exchange=float(exchange.sum()), weak_exchange=weak,
                minimum_transfer=smallest, edges=sum(r["edges"] for r in active),
                observed_edges=sum(r["observed_edges"] for r in active),
                net_exchange_L1=sum(r["net_L1"] for r in active), pair_rows=errors["pair_rows"],
                extrema=_extrema(bins), ring_extrema=_extrema(by_ring) if by_ring is not None else None)


def verify_groups(t, files, kernels):
    """Проверить последний шаг без вывода о сходимости или единственности решения."""
    if kernels is None or "kernel_witness" not in t or "groups" not in t:
        return dict(status="unavailable", diagnostic_failures=[], unverified=["energy_groups"],
                    convergence_assessed=False)
    _validate(t, files, kernels)
    graph, plan, labels, rings, support = _support(t, kernels)
    g = t["groups"]
    _require(isinstance(g, dict), "modular groups record")
    full = g.keys() != plan.keys()
    if full:
        _require({"sizes", "charge", "channels", "transfers", "exchange", "errors", "rings"} <= g.keys(),
                 "modular groups fields")
        for key, value in graph.items():
            if key == "rings":
                _require(all(identical(g["rings"][k], v) for k, v in value.items()), "modular groups rings")
            else:
                _require(identical(g[key], value), "modular groups "+key)
    else:
        _require(identical(g, plan), "modular groups plan")
    bins, by_ring, rows, moments = _direct(t, files, labels, rings)
    channels, transfers, exchange, events = _transfers(t, files, labels, support)
    if full:
        _validate_bins(g, bins)
        if by_ring is not None:
            _validate_bins(g["rings"], by_ring)
        _validate_parts(g, channels, transfers, exchange)
    errors = _errors(t, bins, channels, rows, moments, events, labels, g["errors"] if full else None)
    return _compact(graph, bins, by_ring, transfers, exchange, errors, full)
