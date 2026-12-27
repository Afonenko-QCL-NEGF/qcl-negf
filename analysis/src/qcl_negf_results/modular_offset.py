"""Проверка сдвига обоих краёв окна на четверть шага по сохранённому входу БДД."""
import math

import numpy as np

from .equilibrium import _require, _same, _values
from .equilibrium_bdd_chain import _moments
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_replay import _CURRENT, _MATRIX, _NUMBER, _POWER
from .modular_offset_chain import carry, diagonals, move, plan, response, scatter, thermal

_WATT = {"field", "used", "fresh", "field_plus_used", "field_plus_fresh", "energy_continuity", "seam_power"}
_AMP = {"current", "current_mean", "dcurrent", "dcurrent_mean", "collision_used", "collision_fresh", "spread",
        "continuity_L1", "seam_L1"}
_CHARGE = {"I", "dI", "profile", "dprofile"}
_AXES = {"offset", "delta_energy", "lower", "upper", "first", "last", "missing_weight"}


def _compare(saved, values, path, differences, maxima):
    """Повреждённая таблица запрещает сверку. Для численной разницы оставляем оба результата."""
    _require(isinstance(saved, dict) and saved.keys() == values.keys(), "modular offset fields "+path)
    for key, expected in values.items():
        name = path+"."+key
        actual = saved[key]
        if isinstance(expected, dict):
            _compare(actual, expected, name, differences, maxima)
        elif type(expected) in (bool, int):
            _require(identical(actual, expected), "modular offset "+name)
        elif key in _AXES:
            _same(actual, expected, "modular offset "+name)
        else:
            if key in _WATT:
                unit, limit = "W_cm2", _POWER
            elif key in _AMP:
                unit, limit = "A_cm2", _CURRENT
            elif key in _CHARGE:
                unit, limit = "N0", _NUMBER
            else:
                unit, limit = "matrix", _MATRIX
            target = _values(expected)
            source = _values(actual, target.shape)
            _require(source.dtype.kind in "fiu", "modular offset real "+name)
            errors = abs(source-target)
            gap = float(errors.max())
            maxima[unit] = max(maxima.get(unit, 0.), gap)
            if gap > limit:
                i = int(errors.argmax())
                differences.append(dict(path=name, error=gap, limit=limit, unit=unit,
                                        index=i+1 if errors.ndim else None,
                                        saved=float(source.flat[i]), replay=float(target.flat[i])))


def _mean(currents, widths):
    return ((currents[..., :-1]+currents[..., 1:])@widths)/(2*widths.sum())


def _observation(data, widths):
    profile, current = (v.sum(axis=(0, 1)) for v in data)
    return dict(I=float(profile.sum()), current_mean=float(_mean(current, widths)), profile=profile, current=current)


def _measurements(t, en, pair, fresh, pop, face):
    a = t["axes"]
    wk = a["spin"]*a["step"]*np.array(a["wk"])/(2*np.pi)
    amps = wk*a["current_scale"]
    profile = (wk/a["target_dimless"])[:, None]*pop[0]
    flow = amps[:, None]*face
    charge = flow.sum(axis=1)
    collision = np.column_stack([np.einsum("ekz,k->e", n*pop[1]-p*pop[0], amps) for n, p in (pair, fresh)])
    energy = (en-t["voltage"]/2)*a["energy_scale_eV"]
    balance = _moments(charge, charge.sum(axis=0), collision, energy, t["shift"],
                       t["voltage"]*a["energy_scale_eV"])["balance"]
    return (profile, flow), balance


def _distance(pair, reference, wk, part=slice(None)):
    """Распределение квадрата каждой нормы по парам (E,k), со своим знаменателем области."""
    out, weights = {}, {}
    for key, x, y in (("wn", pair[0], reference[0]), ("wp", pair[1], reference[1]),
                      ("width", pair.sum(axis=0), reference.sum(axis=0))):
        x, y = x[part], y[part]
        d, a, b = (np.einsum("ekz,ekz,k->ek", v, v, wk) for v in (x-y, x, y))
        scale = max(a.sum(), b.sum(), np.finfo(float).tiny)
        out[key] = math.sqrt(float(d.sum()/scale))
        weights[key] = d/scale
    return out, weights


def _difference(now, reference):
    return {"d"+key: value-reference[key] for key, value in now.items()}


def _kms(pair, occupation):
    width = pair.sum(axis=0)
    numerator = np.linalg.norm(pair-occupation[:, :, None, None]*width, axis=-1)
    return float((numerator/np.maximum(1., np.linalg.norm(width, axis=-1))).max())


def _regions(t, en, delta, *, reference=None, observed=None):
    """Три непересекающихся окна до пяти узлов по L¹ до суммирования по кольцам."""
    ne = len(en)
    energy = 1.e3*t["axes"]["energy_scale_eV"]*en
    radius = t["passport"]["k_nm_inv"]
    magnitude = abs(delta).sum(axis=1)
    total = float(magnitude.sum())
    report = dict(sum=float(delta.sum()), L1=total, positive=float(np.maximum(delta, 0.).sum()),
                  negative=float(np.minimum(delta, 0.).sum()), windows=[], half_L1=None,
                  positive_peak=None, negative_peak=None)
    if not total:
        return report

    def point(e, k):
        x = dict(e=int(e)+1, k=int(k)+1, energy_meV=float(energy[e]),
                 k_nm_inv=float(radius[k]), value=float(delta[e, k]))
        if reference is not None:
            x.update(reference=float(reference[e, k]), observed=float(observed[e, k]))
        return x

    if report["positive"] > 0.:
        report["positive_peak"] = point(*np.unravel_index(delta.argmax(), delta.shape))
    if report["negative"] < 0.:
        report["negative_peak"] = point(*np.unravel_index(delta.argmin(), delta.shape))

    def region(start, stop):
        x = delta[start:stop]
        e, k = map(int, np.unravel_index(abs(x).argmax(), x.shape))
        return dict(first=start+1, last=stop, sum=float(x.sum()), fraction_L1=float(abs(x).sum()/total),
                    first_meV=float(energy[start]), last_meV=float(energy[stop-1]),
                    peak=point(start+e, k))

    # Минимальная длина непрерывного участка, содержащего половину суммы модулей.
    prefix = np.r_[0., np.cumsum(magnitude)]
    half = max(.5*prefix[-1], np.finfo(float).smallest_subnormal)
    ends = np.searchsorted(prefix, prefix[:-1]+half)
    candidates = np.flatnonzero(ends <= ne)
    first = int(candidates[(ends[candidates]-candidates).argmin()])
    report["half_L1"] = region(first, int(ends[first]))
    size = min(ne, 5)
    scores = np.convolve(magnitude, np.ones(size), mode="valid")
    for _ in range(3):
        i = int(scores.argmax())
        if not scores[i]:
            break
        report["windows"].append(region(i, i+size))
        scores[max(0, i-size+1):i+size] = 0.
    return report


def _side(t, files, kernels, budget, offset, original, baseline, pair, fresh, widths):
    a = t["axes"]
    ne, step, wk = a["ne"], a["step"], np.asarray(a["wk"])
    en = np.asarray(a["en"])+offset*step
    _require(np.all(np.diff(en) > 0) and np.all(en != a["en"]), "modular offset representable grid")
    occupation = thermal(t, en)
    used = move(pair, offset, occupation)
    carried = move(fresh, offset, occupation)
    pop, face, jump, kms = response(t, files, en, used, occupation, budget)
    computed = scatter(t, kernels, pop)
    new, balance = _measurements(t, en, used, computed, pop, face)
    moved = tuple(carry(x, offset) for x in baseline)
    obs = _observation(new, widths)
    err, weights = _distance(computed, carried, wk)
    shifted, _ = _distance(computed, used, wk)
    if occupation is None:
        check = dict(checked=False)
    else:
        check = dict(checked=True, original=t["metrics"]["kms"],
                     value=max(kms, _kms(computed, occupation), _kms(used, occupation)))
    e, lost, first, last = (ne, 1, 1, ne-1) if offset > 0 else (1, ne, 2, ne)

    def section(part):
        now = _observation([x[part] for x in new], widths)
        ref = _observation([x[part] for x in moved], widths)
        norms, _ = _distance(computed, carried, wk, part)
        return dict(now, **norms, **_difference(now, ref))

    removed = _observation([abs(offset)*x[lost-1:lost] for x in baseline], widths)
    edge = dict(section(slice(e-1, e)), index=e, removed_index=lost, missing_weight=abs(offset),
                missing_index=e+(1 if offset > 0 else -1), removed=removed)
    interior = dict(section(slice(first-1, last)), first_index=first, last_index=last)
    window = dict(first=en[0], last=en[-1], lower=en[0]-.5*step, upper=en[-1]+.5*step)
    result = dict(obs, **_difference(obs, original), **err, offset=offset, delta_energy=offset*step, window=window,
                  shifted_residual=shifted, jump=jump, kms=check, balance=balance, edge=edge, interior=interior)
    # dI и dJ сравнивают одинаковые индексы. Отдельно локализуем
    # расхождение с переносом, принятым для edge и interior в Solver.
    def changes(values, reference):
        return _regions(t, en, values-reference, reference=reference, observed=values)

    number, current = new[0].sum(axis=2), _mean(new[1], widths)
    regions = dict(dI=changes(number, baseline[0].sum(axis=2)),
                   dcurrent_mean=changes(current, _mean(baseline[1], widths)),
                   current_mean=_regions(t, en, current),
                   I_vs_carried=changes(number, moved[0].sum(axis=2)),
                   current_vs_carried=changes(current, _mean(moved[1], widths)),
                   wn_squared=_regions(t, en, weights["wn"]), wp_squared=_regions(t, en, weights["wp"]))
    return result, regions


def _compact(values, original, regions):
    keys = ("I", "dI", "current_mean", "dcurrent_mean", "wn", "wp", "width")
    def select(row):
        return {key: row[key] for key in keys}

    old, new = original["current_mean"], values["current_mean"]
    flip = None if min(abs(old), abs(new)) <= _CURRENT else (old < 0) != (new < 0)
    edge = values["edge"]
    return dict(select(values), offset=values["offset"], shifted_residual=values["shifted_residual"],
                jump=values["jump"], kms=values["kms"], current_sign_reversed=flip,
                edge=dict(select(edge), removed_I=edge["removed"]["I"],
                          removed_current_mean=edge["removed"]["current_mean"]),
                interior=select(values["interior"]), regions=regions)


def verify_offset(t, files, kernels, *, max_bytes=256*2**20, max_work=2**31):
    """Заново вычислить обе фазы БДД с диагональными источниками после основного replay.

    Индексы от единицы, энергии относительно Eref в мэВ. Расхождение с исходной
    фазой диагностирует чувствительность, с записью той же фазы — невоспроизведение.
    """
    requested = t.get("request", {}).get("offset", "offset" in t)
    _require(type(requested) is bool and requested == ("offset" in t), "modular offset request")
    model = t["model"]
    if (not requested or kernels is None or model["representation"] != "bdd_coordinates"
            or model["covariance"] != "D"):
        reason = "missing_offset" if not requested else "missing_kernels" if kernels is None else "non_diagonal_BDD"
        return dict(status="unavailable", reason=reason, diagnostic_failures=[], unverified=["offset_replay"])
    a, saved = t["axes"], t["offset"]
    _require(type(max_bytes) is int and type(max_work) is int, "modular offset limits")
    _require(kernels and all(k.probes is None and k.covariance.shape[:2] == (a["nz"], 1)
                             for k in kernels.values()), "modular offset kernels")
    interpolation = "linear_pair" if t["shift"] else "linear_width_kms"
    _require(identical(saved["fraction"], .25) and saved["interpolation"] == interpolation
             and type(saved["required_bytes"]) is int and saved["required_bytes"] > 0,
             "modular offset fraction or interpolation")
    budget = plan(t, kernels, max_bytes, max_work)
    widths = np.diff(a["faces_nm"])
    pair, fresh = (diagonals(files, key) for key in ("used", "fresh"))
    pop = np.stack([files[key].diagonal(axis1=0, axis2=1).real for key in ("L", "P")])
    baseline, balance = _measurements(t, np.asarray(a["en"]), pair, fresh, pop,
                                      files["face_current"].transpose(1, 2, 0))
    del pop
    original = _observation(baseline, widths)
    errors, _ = _distance(pair, fresh, np.array(a["wk"]))
    differences, maxima, sides = [], {}, {}
    reference = dict(original, **errors, balance=balance, jump=t["metrics"]["jump"])
    _compare(saved["original"], reference, "original", differences, maxima)
    for label, offset in (("minus", -.25), ("plus", .25)):
        values, regions = _side(t, files, kernels, budget, offset, original, baseline, pair, fresh, widths)
        _compare(saved[label], values, label, differences, maxima)
        sides[label] = _compact(values, original, regions)
    return dict(status="mismatch" if differences else "checked", index_base=1, interpolation=interpolation,
                I=original["I"], current_mean=original["current_mean"], **sides, budget=budget,
                differences=differences, maximum_error=maxima, unverified=[],
                diagnostic_failures=["offset_replay"] if differences else [], quadrature_convergence_assessed=False)
