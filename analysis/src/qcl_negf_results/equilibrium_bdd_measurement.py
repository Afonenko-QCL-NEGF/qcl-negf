"""Независимая сверка измерения Runner с выбранным входом сохранённой БДД."""
from __future__ import annotations

import hashlib
import math
from pathlib import Path
import re

import numpy as np

from .commits import safe_path
from .equilibrium import _measure, _require, verify_equilibrium
from .equilibrium_bdd_chain import field_chain
from .equilibrium_bdd_charge import _document
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_direct import field_fresh
from .equilibrium_bdd_free import _block_error, _index
from .equilibrium_bdd_replay import (
    _AMPS, _CURRENT, _MATRIX, _NUMBER, _POWER, _comparison, _gap, _matrices, _poisson_step,
)
from .equilibrium_contour import _grid, _vertices
from .equilibrium_matsubara_sources import operator_source

_FIELD = ("step", "integrate", "dyson", "poisson")
_TYPES = {"Int64": "i8", "Float64": "f8", "ComplexF64": "c16"}


def _array(root, name, record, endian):
    shape = record["shape"]
    _require(re.fullmatch(r"[a-zA-Z0-9_]+", name) and isinstance(shape, list) and shape
             and all(type(i) is int and i > 0 for i in shape), "BDD measurement axes "+name)
    dtype = np.dtype({"little": "<", "big": ">"}[endian]+_TYPES[record["element"]])
    with safe_path(root, name+".bin").open("rb") as stream:
        _require(stream.seek(0, 2) == dtype.itemsize*math.prod(shape), "BDD measurement length "+name)
        stream.seek(0)
        _require(hashlib.file_digest(stream, "sha256").hexdigest() == record["sha256"],
                 "BDD measurement SHA-256 "+name)
        a = np.memmap(stream, dtype=dtype, shape=tuple(shape), mode="r", order="F")
    flat = a.reshape(-1, order="F")
    for start in range(0, flat.size, 2**18):
        _require(np.isfinite(flat[start:start+2**18]).all(), "BDD measurement nonfinite "+name)
    return a


def _expand(x, data, prefix):
    if isinstance(x, dict):
        if "array" in x:
            _require(x == {"array": prefix} and prefix in data, "BDD measurement reference "+prefix)
            return data.pop(prefix)
        return {k: _expand(v, data, prefix+"_"+k) for k, v in x.items()}
    if isinstance(x, list):
        return [_expand(v, data, prefix+"_"+str(i)) for i, v in enumerate(x, 1)]
    _require(not isinstance(x, float) or math.isfinite(x), "BDD measurement value "+prefix)
    return x


def _state(source, src, digest, op):
    where = op["state"]
    _require(where in ("prepared", "used", "free") and (where == "free") == ("step" in op),
             "BDD measurement state")
    prefix = "bdd_"+where+"_"
    index, directory = src, source
    if where == "free":
        steps = [r["step"] for r in src["matsubara"]["continuation"]["history"] if r["mode"] == "free"]
        step = op["step"]
        folder = source.with_name(source.name+"_free")
        info, _ = _index(folder, src, digest, steps)
        # _index уже сверил версию, опись и точные имена. Во всех трёх
        # версиях вход шага хранится под одним и тем же префиксом.
        _require(type(step) is int and step in steps, "BDD measurement free step")
        prefix = "bdd_used_"
        if step != steps[-1]:
            index, directory, prefix = info, folder, f"bdd_free_{step}_"
    return {key: _array(directory, prefix+key, index["mode_files"][prefix+key], index["mode_endian"])
            for key in "rnphU"}


def _changed_operator(t, src, root, measure, frame):
    name = t["changed"]
    if name == "none":
        _require("replacement" not in t, "BDD unexpected operator")
        return None
    _require(name in ("alloy", "interfaces", "probes", "covariance"), "BDD operator")
    a = _array(root, "replacement_"+name, t["replacement"], t["mode_endian"])
    p, cfg = src["passport"], src["configuration"]
    _require(name != "probes" or p.get("bdd_interface") != "local_product",
             "BDD amplitude replacement with local IFR")
    _, stride, _, kt = _grid(src, measure)
    shifts, rough, alloy = _vertices(p, cfg, measure, frame, kt, stride, source=operator_source(src))
    wk = measure[3]
    nk, nz = len(wk), len(frame)
    count = len(p["acoustic"]["emission"])
    shape = dict(alloy=(nz,), interfaces=(nk, nk), probes=rough[0].shape,
                 covariance=(nz, nz, count+2, nk*(nk+1)//2))
    _require(a.shape == shape[name] and a.dtype.kind == "f", "BDD replacement "+name)
    if name == "alloy":
        alloy = (frame, a, wk[None])
    elif name == "interfaces":
        rough = (rough[0], rough[1], a.T*wk)
    elif name == "probes":
        # В Solver четвёртый корень силы зонда уже включён в амплитуду.
        rough = (a, np.ones(len(a)), rough[2])
    else:
        # Столбцы замены соответствуют LA₀…LAₘ, LO, примесям.
        # В реальном интеграле сначала идут примеси и LO.
        def weighted(group):
            low, high = np.minimum.outer(np.arange(nk), np.arange(nk)), np.maximum.outer(np.arange(nk), np.arange(nk))
            pairs = low+high*(high+1)//2
            return a[:, :, group, pairs].transpose(2, 3, 0, 1)*wk[None, :, None, None]

        shifts = [(d, h, weighted(i)) for (d, h, _), i in zip(shifts[:2], (count+1, count), strict=True)]
        for i in range(count):
            shifts.append((i*stride, math.tanh(i*measure[2]/(2*kt)), weighted(i)))
    return shifts, rough, alloy


def _native_shared(t):
    """Старые измерения без признака общих торцов используют отдельные окна."""
    op = t["replay"]
    if "drive_boundary" not in op and "drive_boundary" not in t:
        return False
    _require(op["mode"] in ("step", "integrate", "dyson")
             and op.get("drive_boundary") == t.get("drive_boundary") == "shared_paired"
             and t["versions"]["tree_verified"] is True
             and type(t["shift"]) is int and 0 < abs(t["shift"]) <= t["rule"]["length"]+2*t["rule"]["pad"]
             and t.get("changed", "none") == "none" and not op.get("controls")
             and "cache_bytes" not in op and not {"cache", "replacement", "resonances"} & t.keys(),
             "BDD native shared boundary")
    return True


def _field(t, src, source, root, data, state, *, shared):
    mode, cfg, p = t["replay"]["mode"], src["configuration"], src["passport"]
    b = src["matsubara"]
    f = b["continuation"]
    measure = _measure(cfg, p)
    shape = (cfg["rank"], cfg["rank"], f["rule"]["length"], cfg["rings"])

    def read(prefix):
        values = {k: data.pop(prefix+k) for k in "rnphU"}
        for k, a in values.items():
            _require(a.shape == ((sum(cfg["cells"]),) if k == "U" else shape)
                     and a.dtype.kind == ("f" if k == "U" else "c"), "BDD state "+prefix+k)
        return values

    used = read("bdd_used_")
    for k in state:
        _require(np.array_equal(used[k], state[k]), "BDD measurement used "+k)
    if mode == "poisson":
        gauss, gap = _poisson_step(p, used["U"], np.asarray(t["U"]), t["profile"], None, t["gauss"])
        return dict(gauss=gauss, potential_error_E0=gap)
    fresh = read("bdd_fresh_") if mode == "step" else used
    names = ("bdd_lower", "bdd_links", "bdd_diagonal", "bdd_frame", "contour_1_used",
             "matsubara_G", "matsubara_moment")
    files = {k: _array(source, k, src["mode_files"][k], src["mode_endian"]) for k in names}
    cell = t.get("changed") == "cell_continuation"
    upper = None
    if cell:
        from .equilibrium_bdd_cell_replay import check_lines, check_state
        check_state(t, fresh)
        upper, meta = check_lines(t, used, fresh, data.pop("bdd_cell_upper"), data.pop("bdd_cell_h"), measure[3])
        shared = t["cell"]["drive_boundary"] == "shared_paired"
    green, report = field_chain(src, cfg, measure, files, lower=files["bdd_lower"],
                                used=used, fresh=fresh, references=mode == "step", cell_upper=upper, shared=shared)
    pad = f["rule"]["pad"]
    errors = {}
    for k in "GLPYS":
        saved = data.pop("bdd_"+k)
        _require(saved.shape == shape and saved.dtype.kind == "c", "BDD measurement "+k)
        if k == "S":
            expected = used["r"]-.5j*(used["n"]+used["p"])
        else:
            expected = green[k][:, pad:-pad].transpose(2, 3, 1, 0)
        errors[k] = _block_error(saved, expected, "measurement "+k)
    result = dict(matrix_errors=errors, inverse=report["inverse"])
    if not cell:
        result["drive_boundary"] = "shared_paired" if shared else "window_paired"
    if cell:
        errors["cell_green"] = _block_error(data.pop("bdd_cell_green"), green["Y"].transpose(2, 3, 1, 0),
                                             "BDD extended upper Green")
        result.update(cell=meta, unverified=["solver_static_input_hash"])
    if mode == "dyson":
        return result
    charge = report["charge"]
    result.update(number=charge["number"], direct_number=charge["direct_number"],
                  charge_error=_comparison(t["charge"], charge, _NUMBER, summed=("profile", "by_ring")))
    if mode == "integrate":
        return result
    _require(t["transfer"]["amount"] == 0., "BDD measurement charge adjustment")
    profile = charge["profile"]
    if cell:
        comp = t["complement"]
        meta["complement_gauss"], meta["complement_error_E0"] = _poisson_step(
            p, used["U"], np.asarray(comp["U"]), profile, None, comp["gauss"])
        profile = report["direct_profile"]
        meta["profile_error"] = _gap(t["profile"], profile, "cell direct profile", _NUMBER, summed=True)
    gauss, gap = _poisson_step(p, used["U"], fresh["U"], profile, None, t["gauss"])
    current, saved = report["currents"], t["currents"]
    amps = {k: current[k] for k in ("current", "direct", "seam", "collision")}
    err_j = _comparison(saved, amps, _CURRENT, summed=("seam", "collision"))
    err_w = _gap(saved["flux"], current["flux"], "flux", _POWER)
    for k, value in current["balance"].items():
        _gap(saved["balance"][k], value, k, _CURRENT if k in _AMPS else _POWER)
    result.update(gauss=gauss, potential_error_E0=gap, current_A_cm2=current["current"][0],
                  current_error_A_cm2=err_j, power_error_W_cm2=err_w, balance=current["balance"])
    vertices = None if cell else _changed_operator(t, src, root, measure, files["bdd_frame"])
    actual = field_fresh(src, cfg, measure, files, **green, vertices=vertices)
    error, rates, residuals, minima = _matrices(used, fresh, actual, measure[3], f, b["kT"])
    if cell:
        _gap(report["check"]["minimum_psd"][2:4], minima, "cell fresh minimum_psd", _MATRIX)
        meta["check_error"] = _comparison(t["check"], report["check"], _MATRIX)
        meta["error"] = _comparison(t["errors"], dict(**residuals, r_green=1., r_l=1., r_u=1.), _MATRIX)
    _gap(t["jump_error"], actual["jump_error"], "jump_error", _MATRIX)
    for key, value in actual["boundary"].items():
        _gap(t["boundary"][key], value, key, _CURRENT if key == "removed_current" else _MATRIX)
    result.update(operator=t["changed"], fresh_error=error, rates=rates, channels=actual["channels"])
    if "resonances" in t:
        from .equilibrium_bdd_resonance import verify_resonances
        result["resonances"] = verify_resonances(t)
        result.setdefault("unverified", []).append("local_resonance_quadratures")
    return result


def _external_input(t):
    """Сверить запрос с фактическим входом. Старые измерения не имели копии запроса."""
    op = t["replay"]
    mode = op["mode"]
    if "profile" in op:
        _require(mode == "poisson" and identical(op["profile"], t["profile"])
                 and isinstance(op["profile"], list) and len(op["profile"]) == t["dimensions"]["cells"]
                 and all(type(x) in (float, int) and math.isfinite(x) for x in op["profile"]),
                 "BDD measurement requested profile")
    if "operator" in op or "replacement_sha256" in op:
        _require(mode == "step" and op.get("operator") in ("alloy", "interfaces", "probes", "covariance")
                 and op["operator"] == t.get("changed") and "replacement" in t
                 and op.get("replacement_sha256") == t["replacement"]["sha256"],
                 "BDD measurement requested replacement")
    if mode == "poisson":
        return "profile" in op
    if "replacement" in t:
        return "replacement_sha256" in op
    return None


def _verify(card, source, root, *, cell_restart=None):
    src, digest = _document(source, "summary.toml")
    t, signature = _document(root, "summary.toml")
    _require(t["schema"] == "qcl-bdd-measurement/v1" and t["process"] == "completed"
             and t["physical_validation"] == "pending" and t["restart_sha256"] == digest,
             "BDD measurement origin")
    for k in ("input_sha256", "identities", "configuration", "channels", "dimensions", "bdd_layout", "passport",
              "bdd_applied", "mode_endian", "source_identity", "execution_options"):
        _require(identical(t[k], src[k]), "BDD measurement "+k)
    f = src["matsubara"]["continuation"]
    role = "replay" if f["resume"] else "primary"
    _require(t["source_role"] == role and t["diagnostic_source"] is (not f["checkpoint"])
             and identical(t["rule"], f["rule"]) and t["mu"] == f["mu"] and t["shift"] == f["shift"],
             "BDD measurement field")
    op = t["replay"]
    mode = op["mode"]
    cell = t.get("changed") == "cell_continuation"
    if cell:
        _require(mode == "step" and "drive_boundary" not in t, "BDD cell selector")
    else:
        _require(cell_restart is None and not {"cell", "cell_seal_sha256"} & t.keys()
                 and "cell_continuation" not in op, "BDD cell selector")
    shared = not cell and _native_shared(t)
    if "method_usage" in t:
        usage = t["method_usage"]["replay"]
        source_kind = ("thermal" if mode in ("feedback", "basis", "tails") else
                       "cell_restart" if cell_restart is not None else op["state"])
        transported = mode in ("dyson", "integrate", "step")
        order = t["configuration"].get("bdd_radial_order", 0) if transported else 0
        _require(usage.get("state_source") == source_kind and identical(usage.get("radial_order"), order),
                 "BDD replay state or radial measure")
        if "drive_boundary" in usage:
            _require(transported and usage["drive_boundary"] == op.get("drive_boundary", "window_paired"),
                     "BDD replay boundary usage")
    _require(mode in (*_FIELD, "joint", "basis", "tails", "feedback"), "BDD measurement mode")
    _require(mode == "step" or not {"changed", "replacement", "resonances", "cache"} & t.keys(),
             "BDD measurement step fields")
    external = _external_input(t)
    _require(bool(op.get("controls", [])) == ("resonances" in t),
             "BDD measurement probe list")
    if "compare_update" in op:
        _require(mode == "step" and op["compare_update"] is True and op.get("controls"),
                 "BDD measurement update comparison")
    free = source.with_name(source.name+"_free") if op["state"] == "free" else None
    original = verify_equilibrium(card, source, free=free)
    table = t.get("mode_files", {})
    expected = set(table)
    if "replacement" in t:
        expected.add("replacement_"+t["changed"])
    _require({file.stem for file in root.glob("*.bin")} == expected, "BDD measurement binary set")
    data = {k: _array(root, k, v, t["mode_endian"]) for k, v in table.items()}
    if mode in _FIELD or mode == "joint":
        state = _state(source, src, digest, op)
        if cell:
            from .equilibrium_bdd_cell_replay import cell_input
            state = cell_input(root, t, src, state, cell_restart, _array)
    else:
        _require(op["state"] == "prepared" and "step" not in op, "BDD thermal selector")
    if mode in _FIELD:
        result = _field(t, src, source, root, data, state, shared=shared)
    elif mode == "feedback":
        from .equilibrium_bdd_charge import _audit
        result, _, _, _ = _audit(source, root/"charge", role, None, single=True)
        _require(result["status"] == t["feedback"]["status"], "BDD feedback status")
    else:
        audit = _expand(t["audit"], data, mode)
        if mode == "joint":
            from .equilibrium_bdd_joint import verify_joint
            result = verify_joint(t, src, audit, expected_u=state["U"])
        else:
            from .equilibrium_bdd_cutoffs import verify_cutoffs
            chain = {k: _array(source, k, src["mode_files"][k], src["mode_endian"])
                     for k in ("bdd_frame", "bdd_diagonal", "bdd_links")}
            result = verify_cutoffs(t, dict(src, _chain_files=chain), audit)
    _require(not data, "BDD unused measurement arrays")
    if external is not None:
        result["external_input_matched"] = external
    _require(_document(source, "summary.toml")[1] == digest and _document(root, "summary.toml")[1] == signature,
             "BDD measurement changed during verification")
    return dict(kind="bdd_measurement", mode=mode, state=op["state"], step=op.get("step"),
                source_role=role, source_sha256=digest, summary_sha256=signature,
                physical_validation="pending", source_status=original["continuation"]["status"],
                checked_arrays=len(expected), result=result)


def verify_measurement(card: Path, source: Path, root: Path, *, cell_restart: Path | None = None) -> dict:
    """Сверить сводки, двоичные данные и измерение с указанной ролью."""
    try:
        return _verify(card, source, root, cell_restart=cell_restart)
    except (KeyError, TypeError, IndexError, AttributeError, ArithmeticError) as exc:
        raise ValueError(f"invalid BDD measurement {exc}") from exc
