"""Изменения диагональной кинетики на непрерывном участке свободных шагов."""
from __future__ import annotations

from pathlib import Path
import tomllib

import numpy as np

from .equilibrium_bdd_checkpoint import identical
from .modular_phase_response import phase_response
from .modular_phase_run import _arrays, _digest, _exchange_witness, _rule


def _relative(old, new, wk, weights):
    """Относительная норма разности до усреднения по фазам и кольцам."""
    if old.shape != new.shape or old.ndim != 4 or old.shape[2:] != (len(wk), len(weights)):
        raise ValueError("invalid phase state shape")

    def norm2(x):
        return np.einsum("zeka,zeka,k->a", abs(x), abs(x), wk)

    a, b, d = norm2(old), norm2(new), norm2(new-old)
    if not (np.isfinite(a+b+d).all() and np.all(wk > 0) and np.all(weights > 0)):
        raise ValueError("invalid phase norm")
    scale = np.maximum(np.maximum(a, b), np.finfo(float).tiny)
    j = int(np.argmax(d/scale))
    total = max(a@weights, b@weights, np.finfo(float).tiny)
    return dict(relative=float(np.sqrt(d@weights/total)), worst=float(np.sqrt(d[j]/scale[j])), phase=j+1)


def _change(v, response, wk, weights):
    for name in ("n", "p", "U"):
        if not np.array_equal(v["fresh_"+name], response["used_"+name]):
            raise ValueError("discontinuous free response "+name)
    items = {name: _relative(v[name], response[name], wk, weights) for name in ("L", "P", "sigma")}
    for name in ("n", "p"):
        items[name] = _relative(v["used_"+name], v["fresh_"+name], wk, weights)
    u, fresh = v["used_U"], v["fresh_U"]
    scale = max(np.linalg.norm(u), np.linalg.norm(fresh), np.finfo(float).tiny)
    change = float(np.linalg.norm(fresh-u)/scale)
    if not np.isfinite(change):
        raise ValueError("invalid potential change")
    return dict(lines=items, potential=change, maximum=max(change, *(x["worst"] for x in items.values())))


def phase_evolution(stages, *, reuse_pairs=False):
    """Проверить передачу n,p,U и норму изменений L,P,Σᴿ для каждого шага.

    Передаются пары (каталог, уже проверенная сводка) одного расчёта или
    цепочки с рестартами из fresh. Ссылочные повторы не являются шагами.
    Для последнего шага дополнительное линейное обращение на его fresh
    даёт изменение состояния, но не добавляет свободный шаг к серии.
    """
    if not stages:
        raise ValueError("empty phase trajectory")
    _, first = stages[0]
    rule = _rule(first)
    a = first["axes"]
    wk, weights = np.asarray(a["wk"]), np.asarray(rule[1])
    shape = (a["nz"], a["ne"], a["nk"], len(weights))
    previous, signature, result = None, None, []
    for path, t in stages:
        if ("replay" in t or "exchange" in t or not t["checks"] or t["process"] != "completed"
                or any(t[k] != first[k] for k in ("versions", "model", "operator", "axes", "mu", "shift",
                                                    "passport", "kernel_witness", "configuration"))):
            raise ValueError("incompatible free trajectory")
        if previous is not None and (t.get("previous_sha256") != signature or t.get("restart_mode") != "fresh"
                                     or t.get("preparation") or t["iteration"]["prepare"] != "none"):
            raise ValueError("expected fresh phase restart")
        source = path/"summary.toml"
        signature = _digest(source)
        if tomllib.loads(source.read_text()) != t:
            raise ValueError("unbound phase trajectory")
        for i, row in enumerate(t["checks"], 1):
            values = _arrays(path/f"step_{i}", row, shape)
            if previous is not None:
                result.append(_change(previous, values, wk, weights))
            previous = values
        if _digest(source) != signature:
            raise ValueError("changed phase trajectory")
    end = {f"used_{k}": previous["fresh_"+k] for k in ("n", "p", "U")}
    response = phase_response(first, end, rule, reuse_pairs=reuse_pairs)
    response["used_U"] = end["used_U"]
    result.append(_change(previous, response, wk, weights))
    return result


def phase_start_difference(first, second, axes, weights):
    """Покомпонентная разность двух откликов на одних осях.

    Аргументы first и second содержат полные проверенные массивы одного
    шага каждой траектории. Направление разности — второй минус первый.
    Для обоих стартов нужна одна задача. Сходство отдельных наблюдаемых
    не заменяет проверки неподвижности каждой траектории.
    """
    wk = np.asarray(axes["wk"])
    w = np.asarray(weights)
    nz, ne, nk = (axes[k] for k in ("nz", "ne", "nk"))
    shape = (nz, ne, nk, len(w))
    physical = ("n", "p", "U")
    variables = [s+"_"+k for k in physical for s in ("used", "fresh")]
    for state in (first, second):
        for k in ["L", "P", "sigma", "face_current", *variables]:
            dims = (nz+1, *shape[1:]) if k == "face_current" else (nz,) if k.endswith("_U") else shape
            if state[k].shape != dims or not np.isfinite(state[k]).all():
                raise ValueError("invalid state in comparison "+k)
    if w.ndim != 1 or abs(w.sum()-1.) > 2.e-13 or wk.shape != (nk,):
        raise ValueError("invalid phase comparison measure")
    lines = {k: _relative(first[k], second[k], wk, w) for k in ("L", "P", "sigma")}
    for tag in ("used", "fresh"):
        for k in ("n", "p"):
            key = tag+"_"+k
            lines[key] = _relative(first[key], second[key], wk, w)
        def gamma(v):
            return v[tag+"_n"]+v[tag+"_p"]
        lines[tag+"_width"] = _relative(gamma(first), gamma(second), wk, w)
    du = {tag: float(abs(second[tag+"_U"]-first[tag+"_U"]).max()) for tag in ("used", "fresh")}
    residual = {}
    for k in physical:
        def diff(v):
            return v["fresh_"+k]-v["used_"+k]
        x, y = diff(first), diff(second)
        def norm(v):
            if k == "U":
                return float(np.linalg.norm(v))
            return float(np.sqrt(np.einsum("zeka,zeka,k,a->", v, v, wk, w)))
        residual[k] = dict(first=norm(x), second=norm(y), difference=norm(y-x))
    scale = axes["spin"]*axes["step"]/(2*np.pi)
    charge = scale/axes["target_dimless"]
    dj = scale*axes["current_scale"]*np.einsum(
        "zeka,k,a->z", second["face_current"]-first["face_current"], wk, w)
    dl = second["L"]-first["L"]
    profile = charge*np.einsum("zeka,k,a->zk", dl, wk, w)
    phases = charge*np.einsum("zeka,k->a", dl, wk)
    return dict(lines=lines, potential_max=du, residual=residual, faces=dj.tolist(),
                face_max=float(abs(dj).max()), profile_L1=float(abs(profile).sum()),
                phases=phases.tolist(), number=float(profile.sum()),
                occupied_L1=float(charge*np.einsum("zeka,k,a->", abs(dl), wk, w)))


def phase_start_report(field, exchange, first, second):
    """Сравнить F и C₀, затем соответствующие шаги H и C.

    Аргументы — пары (каталог, SHA-256 сводки) из независимого чтения.
    Для first и second передают списки таких пар. Например, восемь шагов
    одной записью или цепочку 1+7. Повтор из used в список не входит.
    Проверка отдельных шагов, их рестартов и оценки интеграла остаётся
    у verify_modular_phases и phase_step_evidence.
    """
    sources = []

    def load(ref):
        path, digest = Path(ref[0]), ref[1]
        f = path/"summary.toml"
        if path.is_symlink() or _digest(f) != digest:
            raise ValueError("unbound source for phase comparison")
        t = tomllib.loads(f.read_text())
        if (t["schema"] != "qcl-modular-phases/v1" or t["process"] != "completed"
                or not t["diagnostic_only"] or not t["shift"] or "replay" in t
                or len(t["checks"]) != t["iteration"]["free"] or not t["checks"]):
            raise ValueError("expected completed field stages")
        sources.append((f, digest))
        return path, t

    fp, f = load(field)
    cp, c = load(exchange)
    keys = ("versions", "model", "configuration", "base_sha256", "operator", "axes", "mu", "shift",
            "passport", "kernel_witness", "source_identity", "units", "measure", "mode_endian")

    def link(t, digest, mode):
        if (t["previous_sha256"] != digest or t["restart_mode"] != mode
                or not identical(t.get("series"), f.get("series"))
                or any(t[k] != f[k] for k in keys)):
            raise ValueError("different problems or broken phase lineage")

    link(c, field[1], "used")
    if ("exchange" in f or "exchange" not in c or any(len(t["checks"]) != 1
            or t["iteration"]["prepare"] != "none" or t.get("preparation") for t in (f, c))):
        raise ValueError("expected one initial exchange and no preparation")
    # В индексированной серии один и тот же план подготовки подписан
    # разными ролями. Перед сравнением проверяем каждую вместе с полем.
    prefix = None
    if "series_stage" in f["request"]:
        n = f["configuration"]["lo_steps"]
        if type(n) is not int or n <= 0 or n % 64:
            raise ValueError("invalid phase comparison axis")
        h, rem = divmod(f["request"]["shift"], n//64)
        if rem or not h or not -1 <= h <= 136:
            raise ValueError("invalid phase comparison field")
        prefix = ("m" if h < 0 else "p") + f"{abs(h):02d}-"

    def request(t, role):
        req = t["request"].copy()
        if req.pop("series_stage", None) != (prefix+role if prefix else None):
            raise ValueError("different phase comparison stage")
        return req

    request(f, "F")
    request(c, "C0")
    rule = _rule(f)
    axes = f["axes"]
    shape = (axes["nz"], axes["ne"], axes["nk"], len(rule[0]))

    # Классические задания задают часть параметров вне карточки.
    # Сверяем также фактический способ подготовки из заголовка.
    policy = ("history_policy", "history_storage", "preparation_scatter",
              "flux_steps", "number_transfer", "number_metric", "preparation_sigma", "history_spacing",
              "charge_method", "charge_origin")

    def chain(trajectory, parent, role):
        steps, plans = [], []
        previous = None
        for ref in trajectory:
            path, t = load(ref)
            link(t, parent, "used" if not steps else "fresh")
            if ("exchange" in t or (steps and (t.get("preparation") or t["iteration"]["prepare"] != "none"))):
                raise ValueError("extra correction in phase start trajectory")
            plans.append(dict(request=request(t, role), iteration=t["iteration"],
                              policy={k: t[k] for k in policy if k in t}))
            for j, row in enumerate(t["checks"], 1):
                if row["i"] != j or (previous is not None and any(
                        row["files"]["used_"+k] != previous["fresh_"+k] for k in ("n", "p", "U"))):
                    raise ValueError("discontinuous phase comparison")
                steps.append((path/f"step_{j}", row))
                previous = row["files"]
            parent = ref[1]
        return steps, plans

    h_steps, h_plan = chain(first, field[1], "H")
    c_steps, c_plan = chain(second, exchange[1], "C")
    if not h_steps or not identical(h_plan, c_plan):
        raise ValueError("different phase preparation or step counts")

    def compare(i, left, right):
        x, y = (_arrays(path, row, shape) for path, row in (left, right))
        if i == 0:
            if not np.array_equal(x["used_U"], y["used_U"]):
                raise ValueError("changed phase exchange potential")
            _exchange_witness(c["exchange"], x, axes, rule[1], y)
        return phase_start_difference(x, y, axes, rule[1])

    initial = compare(0, (fp/"step_1", f["checks"][0]), (cp/"step_1", c["checks"][0]))
    free = [compare(i, h, k) for i, (h, k) in enumerate(zip(h_steps, c_steps, strict=True), 1)]
    if not all(_digest(path) == digest for path, digest in sources):
        raise ValueError("changed phase comparison source")
    return dict(diagnostic_only=True, sources=[d for _, d in sources], shift=f["shift"], mu=f["mu"],
                exchange=c["exchange"], initial=initial, free=free)
