"""Независимая подстановка на последовательности сохранённых входов БДД."""
from __future__ import annotations

import hashlib
import tomllib

import numpy as np

from .commits import safe_path
from .equilibrium import _read_modes, _require, _same
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_history import last_free_step
from .equilibrium_bdd_replay import _CURRENT, _MATRIX, _NUMBER, _POWER, _RATE, _replay
from .equilibrium_matsubara import _relative
from .resolution import _number

_V1, _V2, _V3 = "qcl-bdd-free/v1", "qcl-bdd-free/v2", "qcl-bdd-free/v3"
_FULL = (_V2, _V3)
_STATE = "rnphU"
_GREEN = "GYLP"
CHAIN_RESIDUALS = ("r_green", "r_l", "r_u")
_LABELS = {*_GREEN, *(kind+"_"+k for kind in ("used", "fresh") for k in _STATE)}


def _green_name(schema, step, key):
    """В v3 физические имена p и P различаются и без учёта регистра."""
    _require(schema in _FULL and key in _GREEN, "BDD free Green name")
    prefix = "green_" if schema == _V3 else ""
    return f"bdd_free_{step}_{prefix}{key}"


def _index(root, t, summary_sha256, steps):
    raw = safe_path(root, "index.toml").read_bytes()
    index = tomllib.loads(raw.decode())
    schema = index["schema"]
    _require(schema in (_V1, *_FULL), "BDD free schema")
    _require(set(index) == {"schema", "summary_sha256", "input_sha256", "steps", "files"}
             and index["summary_sha256"] == summary_sha256
             and index["input_sha256"] == t["input_sha256"], "BDD free source")
    _require(steps and identical(index["steps"], steps), f"BDD free steps, expected {steps}")
    names = []
    for i in steps:
        if i != steps[-1]:
            names.extend(f"bdd_free_{i}_{key}" for key in _STATE)
            if schema in _FULL:
                names.extend(f"bdd_free_{i}_fresh_{key}" for key in _STATE)
        if schema in _FULL:
            names.extend(_green_name(schema, i, key) for key in _GREEN)
    present = {p.stem for p in root.glob("*.bin")}
    for name in names:
        _require(name in index["files"] and name in present, "BDD free files missing "+name)
        meta = index["files"][name]
        template = t["mode_files"]["bdd_used_"+("n" if name[-1] in _GREEN else name[-1])]
        _require(set(meta) == {"element", "shape", "sha256"}
                 and all(identical(meta[k], template[k]) for k in ("shape", "element")),
                 "BDD free metadata "+name)
    _require(index["files"].keys() == present == set(names), "BDD free files unexpected")
    return dict(schema=index["schema"], mode_endian=t["mode_endian"], mode_files=index["files"]), hashlib.sha256(raw).hexdigest()


def _block_error(left, right, label):
    """Фробениус/(максимум норм и 1) для каждого блока. Координаты в файле с нуля."""
    peak = dict(error=0., ring=0, energy=0)
    for k in range(left.shape[3]):
        values = _relative(left[..., k], right[..., k])
        bad = np.flatnonzero(~np.isfinite(values) | (values > _MATRIX))
        if len(bad):
            j = bad[0]
            raise ValueError(f"{label} ring={k} energy={j} error={values[j]:.6g} limit={_MATRIX}")
        j = int(np.argmax(values))
        if values[j] > peak["error"]:
            peak = dict(error=float(values[j]), ring=k, energy=j)
    return peak


def _green(root, index, step, previous):
    errors = {}
    for key in _GREEN:
        name = _green_name(index["schema"], step, key)
        actual = previous[key].transpose(2, 3, 1, 0)
        data = _read_modes(root, index, name, actual.shape)
        errors[key] = _block_error(data, actual, "BDD free "+name)
    return errors


def _link(step, last, t, index):
    # Обе стороны имеют один тип и форму. _read_modes проверяет байты,
    # в том числе у последнего used из основного каталога.
    for key in _STATE:
        a = index["mode_files"][f"bdd_free_{step}_fresh_{key}"]
        b = (t["mode_files"]["bdd_used_"+key] if step+1 == last else
             index["mode_files"][f"bdd_free_{step+1}_{key}"])
        _require(a["sha256"] == b["sha256"], f"BDD free link {step} -> {step+1} {key}")


def replay_free(root, t, cfg, measure, files, summary_sha256):
    """От проверенной контрольной точки через все free до обычного used/fresh."""
    f = t["matsubara"]["continuation"]
    rows = [r for r in f["history"] if r["mode"] == "free"]
    steps = [r["step"] for r in rows]
    index, digest = _index(root, t, summary_sha256, steps)
    full = index["schema"] in _FULL
    _require(f["checkpoint"] and steps[0] > 1 and steps == list(range(steps[0], len(f["history"])+1)),
             "BDD free sequence")

    def state(step, kind):
        if step == steps[-1]:
            return {k: files[f"bdd_{kind}_{k}"] for k in _STATE}
        prefix = f"bdd_free_{step}_" + ("fresh_" if kind == "fresh" else "")
        return {k: _read_modes(root, index, prefix+k, files["bdd_used_"+k].shape, real=k == "U") for k in _STATE}

    # Первое звено начинается в prepared, что исключает подстановку чужой траектории.
    previous, measured = {}, []
    used = {k: files["bdd_prepared_"+k] for k in _STATE}
    for row in [f["history"][steps[0]-2], *rows]:
        i = row["step"]
        final = i == steps[-1]
        free = row["mode"] == "free"
        if free and full:
            used = state(i, "used")
            if not final:
                _link(i, steps[-1], t, index)
        fresh = state(i, "fresh") if final or (free and full) else state(i+1, "used")
        frame = files | {"bdd_used_"+k: v for k, v in used.items()} | {"bdd_fresh_"+k: v for k, v in fresh.items()}
        try:
            replay = _replay(t, cfg, measure, frame, row=None if final else row, previous=previous)
        except (ValueError, ArithmeticError, np.linalg.LinAlgError) as error:
            raise ValueError(f"BDD free step {i}: {error}") from error
        if free:
            _require(last_free_step(row, replay)["agrees"], f"BDD free decision step {i}")
            item = dict(step=i, **{k: v for k, v in replay.items() if k != "vertex"})
            if full:
                item["green_errors"] = _green(root, index, i, previous)
            measured.append(item)
        used = fresh
    chain = dict(index_sha256=digest, summary_sha256=summary_sha256, input_sha256=t["input_sha256"],
                 rings=cfg["rings"], rank=cfg["rank"], target=cfg["free_steps"], rows=measured)
    if full:
        from .equilibrium_bdd_decision import first_free_failure

        chain.update(schema=index["schema"], checked_links=len(steps)-1, matrix_limit=_MATRIX,
                     first_failure=first_free_failure(chain))
    return replay, chain


def _pair_files(root, folder, chain):
    raw = safe_path(root, "summary.toml").read_bytes()
    _require(hashlib.sha256(raw).hexdigest() == chain["summary_sha256"], "BDD free changed summary")
    t = tomllib.loads(raw.decode())
    steps = [r["step"] for r in chain["rows"]]
    index, digest = _index(folder, t, chain["summary_sha256"], steps)
    _require(digest == chain["index_sha256"] and index["schema"] == chain["schema"], "BDD free changed index")
    for step in steps:
        prefix = f"bdd_free_{step}_"
        files = {k: (folder, index, _green_name(index["schema"], step, k)) for k in _GREEN}
        for kind in ("used", "fresh"):
            for key in _STATE:
                label = kind+"_"+key
                files[label] = ((root, t, "bdd_"+label) if step == steps[-1] else
                                (folder, index, prefix+(key if kind == "used" else label)))
        yield step, files


def _compare_files(left, right, label):
    def meta(item):
        _, t, name = item
        return t["mode_files"][name]

    a, b = meta(left), meta(right)
    _require(identical(a["shape"], b["shape"]) and a["element"] == b["element"], label+" shape")
    if a["sha256"] == b["sha256"] and left[1]["mode_endian"] == right[1]["mode_endian"]:
        return None
    x, y = (_read_modes(*item, a["shape"], real=a["element"] == "Float64") for item in (left, right))
    if x.ndim == 1:
        delta = float(np.max(abs(x-y)))
        _require(delta <= _MATRIX, label+" potential")
        return delta
    return _block_error(x, y, label)["error"]


def free_pair(original, restart, free, restart_free, readings):
    """Сравнимы номера с начала free. Номера шагов истории после загрузки другие."""
    names = ("original", "restart")
    chains = {r["role"]: r["free_chain"] for r in readings if r["role"] in names and "free_chain" in r}
    if not any(c.get("schema") in _FULL for c in chains.values()):
        return None
    missing = [k for k in names if k not in chains]
    if missing:
        return dict(status="incomplete", missing=missing)
    _require(all(c.get("schema") in _FULL for c in chains.values()), "BDD free pair schema")
    a, b = chains["original"], chains["restart"]
    _require(len(a["rows"]) <= len(b["rows"]), "BDD free pair shortened restart")
    rows = []
    for (i, left), (j, right) in zip(_pair_files(original, free, a), _pair_files(restart, restart_free, b)):
        errors = {}
        for key in left:
            delta = _compare_files(left[key], right[key], f"BDD free pair primary={i} replay={j} {key}")
            if delta is not None:
                errors[key] = delta
        rows.append(dict(original=i, restart=j, different_bytes=errors))
    return dict(status="compared", rows=rows, extra_restart_steps=len(b["rows"])-len(rows),
                matrix_limit=_MATRIX, files_per_step=len(_LABELS))


def _within(value, bound):
    return type(value) in (float, int) and 0 <= value <= bound


def verify_free_metrics(chain, first):
    """Ошибки v2 и v3 должны укладываться в допуски прямого чтения."""
    rows = chain["rows"]
    if "schema" not in chain:
        _require(not {"matrix_limit", "checked_links", "first_failure"}.intersection(chain)
                 and not any("green_errors" in r for r in rows), "BDD free missing schema")
        return
    _require(chain["schema"] in _FULL and identical(chain["checked_links"], len(rows)-1)
             and identical(chain["matrix_limit"], _MATRIX)
             and identical(first, chain["first_failure"]), "BDD free replay evidence")
    rings, blocks = chain["rings"], rows[0]["checked_blocks"]
    voltage = _number(rows[0]["voltage_mV"], False)
    _require(type(chain["rank"]) is int and chain["rank"] > 0
             and type(rings) is int and rings > 0 and type(blocks) is int
             and blocks > 0 and not blocks % rings and voltage != 0., "BDD free axes")
    limits = dict(fresh_error=dict.fromkeys(_STATE, _MATRIX), rate_error=dict.fromkeys("np", _RATE),
                  errors=dict(charge=_NUMBER, current_A_cm2=_CURRENT, power_W_cm2=_POWER, residual=_MATRIX))
    for row in rows:
        step = row["step"]
        _require(identical(row["checked_blocks"], blocks) and identical(row["voltage_mV"], voltage),
                 f"BDD free axes step {step}")
        for label, bounds in limits.items():
            saved = row[label]
            _require(saved.keys() == bounds.keys()
                     and all(_within(saved[k], limit) for k, limit in bounds.items()),
                     f"BDD free {label} step {step}")
        _require(set(row["green_errors"]) == set(_GREEN), "BDD free Green functions")
        for key, entry in row["green_errors"].items():
            _require(set(entry) == {"error", "energy", "ring"} and _within(entry["error"], _MATRIX)
                     and type(entry["energy"]) is int and 0 <= entry["energy"] < blocks//rings
                     and type(entry["ring"]) is int and 0 <= entry["ring"] < rings,
                     f"BDD free Green error {key} step {step}")


def _free_steps(reading, *, restart, summary=None):
    """Свободная последовательность непрерывна. Счётчик при drift сброшен."""
    chain = reading["free_chain"]
    rows, target = chain["rows"], chain["target"]
    steps = [r["step"] for r in rows]
    status = reading["status"]
    count, balanced = reading["numerical_free_count"], reading["free_count"]
    _require(status in ("stationary", "unbalanced", "budget", "drift")
             and type(count) is int and type(balanced) is int and 0 <= balanced <= count
             and count == (0 if status == "drift" else len(steps))
             and (count == target) == (status in ("stationary", "unbalanced"))
             and (balanced == target) == (status == "stationary"), "BDD free step counts")
    if restart:
        _require(steps[0] == 2, "BDD free restart offset")
    if summary is not None:
        from .equilibrium import _measure
        from .equilibrium_bdd_field import _reference
        from .equilibrium_contour import _grid

        f, cfg = summary["matsubara"]["continuation"], summary["configuration"]
        measure = _measure(cfg, summary["passport"])
        n, stride, mu, _ = _grid(summary, measure)
        _reference(summary, f, stride*cfg["field_stride"], mu, len(measure[1]))
        _require(steps == [r["step"] for r in f["history"] if r["mode"] == "free"]
                 and status == f["status"] and chain["rank"] == cfg["rank"]
                 and chain["rings"] == cfg["rings"] and target == cfg["free_steps"]
                 and rows[0]["checked_blocks"] == n*cfg["rings"]
                 and rows[0]["voltage_mV"] == f["shift"]*f["rule"]["step"]*(summary["passport"]["E0_eV"]*1e3),
                 "BDD free summary axes or steps")
    return steps


def verify_free_field(field):
    """Привязываем последовательности v2 и v3 к полевому результату."""
    chain = field["free_chain"]
    if chain.get("schema") not in _FULL:
        return
    _free_steps(field, restart=field["resume"])
    _same(chain["rows"][0]["voltage_mV"], field["voltage_mV"], "BDD free field voltage")
    last = {k: v for k, v in chain["rows"][-1].items() if k not in ("step", "green_errors")}
    _require(identical(last, field["replay"]), "BDD free final replay")


def verify_free_record(field, record):
    """Сверяем знак и величину сдвига, исходные файлы и роль контрольной точки."""
    chain = field.get("free_chain", {})
    if chain.get("schema") not in _FULL:
        return
    cfg, rule = record["cfg"], record["axes"]["rule"]
    _require(all(identical(chain[k], record[k]) for k in ("input_sha256", "summary_sha256"))
             and all(identical(field[k], record[k]) for k in ("status", "steps", "checkpoint_sha256"))
             and identical(field.get("restart_sha256"), record["restart_sha256"])
             and field["resume"] is (record["restart_sha256"] is not None), "BDD free record source")
    _require(chain["target"] == cfg["free_steps"] and chain["rank"] == cfg["rank"]
             and chain["rings"] == cfg["rings"] and identical(field["stride"], cfg["field_stride"])
             and type(field["shift"]) is int and field["shift"]*cfg["lo_steps"] == field["stride"]*rule["pad"]
             and chain["rows"][0]["checked_blocks"] == cfg["rings"]*rule["length"]
             and identical(field["voltage_mV"], record["voltage_mV"]), "BDD free record axes")


def verify_free_pair(report, summaries):
    """Проверяем привязку архивного сравнения к обоим перечням шагов, без чтения матриц."""
    for row in report["readings"]:
        if row["role"] == "control" and "free_chain" in row:
            _free_steps(row, restart=False)
    roles = ("original", "restart")
    readings = {r["role"]: r for r in report["readings"] if r["role"] in roles}
    _require(all(("free_chain" in r) == ("free_chain_sha256" in r) for r in readings.values()),
             "BDD free chain or digest missing")
    chains = {role: r["free_chain"] for role, r in readings.items() if "free_chain" in r}
    # Эти три разности доступны только при воспроизведении соседних G.
    metrics = report["physical_decision"].get("metrics", {})
    _require("original" in chains or not set(CHAIN_RESIDUALS).intersection(metrics),
             "BDD free missing primary sequence")
    if not any(c.get("schema") in _FULL for c in chains.values()):
        _require("free_pair" not in report, "BDD free pair without v2 or v3")
        return
    _require(all(c.get("schema") in _FULL for c in chains.values()), "BDD free pair schema")
    steps = {k: _free_steps(readings[k], restart=k == "restart", summary=summaries.get(c["summary_sha256"]))
             for k, c in chains.items()}
    pair = report.get("free_pair")
    missing = [k for k in roles if k not in chains]
    if missing:
        _require(identical(pair, dict(status="incomplete", missing=missing)), "BDD free pair missing role")
        return
    a, b = chains["original"], chains["restart"]
    i, j = steps["original"], steps["restart"]
    _require(a["summary_sha256"] != b["summary_sha256"]
             and all(identical(a[k], b[k]) for k in ("input_sha256", "target", "rank", "rings"))
             and all(identical(a["rows"][0][k], b["rows"][0][k]) for k in ("checked_blocks", "voltage_mV")),
             "BDD free pair inputs or axes")
    _require(isinstance(pair, dict) and len(j) >= len(i)
             and pair.get("status") == "compared" and identical(pair["matrix_limit"], _MATRIX)
             and identical(pair["files_per_step"], len(_LABELS))
             and identical(pair["extra_restart_steps"], len(j)-len(i))
             and len(pair["rows"]) == len(i), "BDD free pair coverage")
    for row, left, right in zip(pair["rows"], i, j[:len(i)], strict=True):
        diff = row["different_bytes"]
        _require(identical(row["original"], left) and identical(row["restart"], right)
                 and diff.keys() <= _LABELS and all(_within(x, _MATRIX) for x in diff.values()),
                 f"BDD free pair primary={left} replay={right}")
