"""Проверка карточки, меры, матриц и происхождения одной точки qcl-modular/v1."""
from __future__ import annotations

import hashlib
import math
from pathlib import Path
import re
import tomllib

import numpy as np

from .commits import safe_path
from .equilibrium import _E, _EPS, _HBAR, _KB, _card, _measure, _require, _same
from .equilibrium_bdd_charge import _document
from .equilibrium_bdd_checkpoint import _PACKAGES, _PASSPORT, _digest, identical, source_identity
from .equilibrium_bdd_measurement import _array
from .equilibrium_bdd_mesh import resolve_cells
from .equilibrium_matsubara import _bdd
from .modular_authors import author_chain
from .modular_cell_panels import candidate_option
from .modular_cells import verify_cells
from .modular_discretization import verify_discretization
from .modular_radial import verify_radial
from .modular_offgrid import offgrid_axis, offgrid_factor
from .modular_offgrid_replay import offgrid_replay
from .modular_resolved_la import _same_bits, paired_la, resolved_la
from .modular_exchange_start import verify_exchange_start
from .modular_fill_start import first_saved_input, verify_fill_start
from .modular_group_start import verify_group_start
from .modular_phase_transfer import verify_phase_transfer
from .modular_history import history
from .modular_history_window import verify_history_window, verify_history_link
from .modular_kernels import read_kernels
from .modular_models import (
    II_IDS, PAIR_IDS, PROFILE_IDS, S_IDS, representation_modes, request_model, verify_profile_record,
    model as _model,  # noqa: F401 — импортируется из modular читателем LA и тестами
)
from .modular_newton_score import verify_direct_input
from .modular_observables import metric_header, projector, replay
from .modular_scatter import scatter

_UNSEALED = {"seal_sha256", "elapsed_seconds", "maxrss_bytes"}
_MATRICES = ("used_n", "used_p", "fresh_n", "fresh_p", "G", "L", "P")


def _sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _summary(root):
    _require(root.is_dir() and not root.is_symlink(), "modular directory")
    t, digest = _document(root, "summary.toml")
    seal, sha = _document(root, "modular.toml")
    _require(t["seal_sha256"] == sha and identical(seal, {k: v for k, v in t.items() if k not in _UNSEALED}),
             "modular seal")
    _require(t["schema"] == "qcl-modular/v1" and t["process"] == "completed" and t["diagnostic_only"] is True
             and t["physical_validation"] == "pending" and t.get("mode_endian", "little") == "little",
             "modular process or format")
    if t["model"]["id"] in PROFILE_IDS:
        verify_profile_record(t)
        _require(not resolved_la(t) or paired_la(t), "modular "+t["model"]["id"]+" LA pair version")
    elapsed, memory = t.get("elapsed_seconds", 0.), t.get("maxrss_bytes", 0)
    _require(type(elapsed) in (float, int) and math.isfinite(elapsed) and elapsed >= 0
             and type(memory) is int and memory >= 0, "modular resource counters")
    for key in ("input_sha256", "base_sha256", "previous_sha256"):
        if key != "previous_sha256" or key in t:
            _digest(t[key])
    v = t["versions"]
    _require(v["tree_verified"] is True and v["runner"]["uuid"] == _PACKAGES["runner"]
             and all(isinstance(s, str) and s for s in (v["julia"], v["runner"]["version"]))
             and all(re.fullmatch("[0-9a-f]{40}", v[k]) for k in ("core_revision", "core_git_tree_sha1")),
             "modular versions")
    if "source_identity" in t:
        source_identity(t)
        _require(t["source_identity"]["runner"]["version"] == v["runner"]["version"],
                 "modular runner source version")
    a = t["axes"]
    _require(type(t["shift"]) is int and type(a["ne"]) is int and abs(t["shift"]) < a["ne"]
             and type(t["mu"]) is float and math.isfinite(t["mu"]) and type(a["step"]) is float
             and type(t["voltage"]) is float and t["voltage"] == t["shift"]*a["step"],
             "modular voltage, shift or mu")
    metric_header(t.get("metrics"))
    return t, digest


def _inputs(card, t):
    raw = card.read_bytes()
    request = tomllib.loads(raw.decode())
    _require(hashlib.sha256(raw).hexdigest() == t["input_sha256"]
             and request["schema"] == "qcl-modular-input/v1" and type(request["shift"]) is int
             and identical(request["shift"]*offgrid_factor(t), t["shift"])
             and ("offgrid" not in request or "request" in t)
             and isinstance(request["base"], str) and request["base"], "modular input or SHA-256")
    _require(identical(t["model"], request_model(request)), "modular model")
    _require("start_fraction" not in request or "request" in t, "modular fill_start request")
    _require("start_exchange" not in request or "request" in t, "modular exchange_start request")
    _require("group_start" not in request or "request" in t, "modular group_start request")
    _require(not {"phase_start", "phase_power"}.intersection(request) or "request" in t, "modular phase request")
    _require("mass_near" not in request or "request" in t, "modular field mass near request")
    _require("newton_acceptance" not in request or "request" in t, "modular Newton direct request")
    _require("cell_support" not in request or "request" in t, "modular cell support request")
    if "cell_candidate_limit" in request:
        _require("request" in t, "modular cell candidate limit request")
        candidate_option(request)
    _require(request.get("cell_rule") != "resonance" or "request" in t, "modular cell resonance request")
    _require(not {"radial_rule", "radial_rank", "radial_order", "radial_nodes", "radial_inertia"} & request.keys()
             or "request" in t, "modular radial request")
    _require("request" not in t or identical(t["request"], request), "modular request")
    _require(("la_sampling" in request) == resolved_la(t), "modular LA sampling request")
    return _base_inputs(card, t, request)


def _check_discretization_sources(t, old):
    """Сверить точку с родителем рестарта или с источником конкретного шага повтора."""
    # Архивные карты без версии читаются на прежних условиях. Если хотя бы
    # один конец перехода содержит новый паспорт, он обязателен на обоих.
    records = (t,) if old is None else (t, old)
    if t.get("operator", {}).get("quadrature") == "fixed_phases":
        _require(all("centre_control" not in row for row in records), "unexpected phase centre_control")
    declared = any("discretization" in row or "discretization_version" in row.get("execution_route", {})
                   for row in records)
    if not declared:
        for row in records:
            req, spec = row.get("request", {}), row.get("model", {})
            rep = req.get("representation", spec.get("representation", "bdd_coordinates"))
            _require(req.get("model", spec.get("id")) not in II_IDS - S_IDS and representation_modes(rep) < 11,
                     "missing modular discretization")
    else:
        for row in records:
            verify_discretization(row)
    if declared and old is not None:
        # Источник шага может быть продолжением третьей точки. В этом
        # случае известен унаследованный множитель, но не сводка её старта.
        started = "restart_mode" in old
        _require(started == ("previous_sha256" in old), "modular parent execution route")
        factor = old["execution_route"].get("origin_seed_factor") if started else None
        _check_route_fields(old, started, factor, declared, "modular parent execution route")
    elif old is not None and "execution_route" in old:
        req, route = old["request"], old["execution_route"]
        model = request_model(req)
        expected = dict(model=model["id"], representation=model["representation"], groups=model["groups"],
                        periods=old["configuration"]["bdd_periods"], la=model["la"],
                        shift=req["shift"]*req.get("offgrid", 1))
        _require(identical(old.get("model", model), model)
                 and all(identical(route.get(key), value) for key, value in expected.items()),
                 "modular parent execution route")
    return declared


def _check_execution_route(t, old=None):
    """Отделить исходную карточку БДД от настроек фактического запуска."""
    declared = _check_discretization_sources(t, old)
    if "execution_route" not in t:
        # У серий с подписанной ролью описание маршрута обязательно.
        _require("series_stage" not in t.get("request", {}), "missing modular execution route")
        return
    inherited = None
    if old is not None:
        inherited = old.get("execution_route", {}).get("origin_seed_factor",
                                                       float(old["request"].get("seed_factor", 1.)))
    _check_route_fields(t, old is not None, inherited, declared, "modular execution route")


def _check_route_fields(t, restarted, inherited, declared, label):
    """Восстановить весь маршрут как для собственного расчёта, так и для внешнего источника."""
    r = t["request"]
    model = request_model(r)
    phase = t["operator"].get("quadrature") == "fixed_phases"
    factor = float(r.get("seed_factor", 1.))
    if restarted:
        _require("seed_factor" not in r or factor == inherited, "modular restart seed_factor")
        factor = inherited
    _require(type(factor) is float and math.isfinite(factor) and factor > 0, "modular seed factor")
    route = dict(start=t["restart_mode"] if restarted else "seed", origin_seed_factor=factor,
                 model=model["id"], representation=model["representation"], la=model["la"],
                 groups=model["groups"], periods=t["configuration"]["bdd_periods"],
                 shift=r["shift"]*r.get("offgrid", 1), prepare=r.get("prepare", "none"),
                 steps=r.get("steps", 0), free=r.get("free", 1), check_pairs=r.get("check_pairs", True),
                 history=r.get("history", 0) if r.get("steps", 0) else 0,
                 accelerator="diagonal" if phase else r.get("accelerator", "none"))
    if not restarted:
        route["seed_meV"] = factor*t["configuration"]["seed_meV"]
    if phase:
        rule = t["operator"]["rule"]
        route.update(phase_la="overlap" if "phase_la" in rule else "aligned",
                     free_transfer=rule["transfer"], flux_steps=t.get("flux_steps", 0))
        if route["prepare"] == "transfer":
            route["charge_method"] = t.get("charge_method", "legacy")
        if "exchange" in t:
            route["exchange_fraction"] = t["exchange"]["fraction"]
    if declared:
        route["discretization_version"] = 1
        _require(type(r["shift"]) is int and identical(route["shift"], t.get("shift"))
                 and identical(route["shift"], t["plan"].get("shift"))
                 and identical(r.get("offgrid", 1), t["operator"].get("offgrid", 1))
                 and identical(r.get("la_sampling"), t["operator"].get("la_sampling"))
                 and all(identical(route[key], t.get("iteration", {}).get(key))
                         for key in ("free", "steps", "prepare", "check_pairs"))
                 and identical(route["free"], t["discretization"]["free_steps"])
                 and (not phase or identical(route["free"], len(t["checks"]))), label)
    _require(identical(t["execution_route"], route), label)


def _base_inputs(card, t, request):
    base = card.parent/request["base"]
    data, _, cfg = _card(base)
    cfg.setdefault("dump_sources", cfg["dump_modes"])
    cfg = resolve_cells(cfg, t)
    _require(hashlib.sha256(data).hexdigest() == t["base_sha256"] and cfg["schema"] == "qcl-negf-equilibrium/v1"
             and identical(cfg, t["configuration"]), "modular base card or SHA-256")
    _require(not {"bdd_kernel_groups", "bdd_kernel_reduced"}.intersection(cfg),
             "modular kernel groups belong to the model profile")
    p = t["passport"]
    study = base.parent/cfg["study"]
    _digest(p["device_sha256"])
    _require(p["device_sha256"] == p["author_inputs"][-1]["sha256"], "modular device SHA-256")
    sources, authors = author_chain(study, p)
    return ((card, t["input_sha256"]), (base, t["base_sha256"]), (study, p["study_sha256"]), *sources), authors


def _axes(t):
    p, cfg, a = t["passport"], t["configuration"], t["axes"]
    measure = _measure(cfg, p, planned=True)
    faces, _, step, weights = measure
    en, step = offgrid_axis(t, np.asarray(p["energy_meV"])/(1e3*p["E0_eV"]), step)
    nz, ne, nk = len(faces)-1, len(en), len(weights)
    _require(all(identical(a[k], n) for k, n in (("nz", nz), ("ne", ne), ("nk", nk)))
             and nz >= 3 and nk >= 2 and ne > 1, "modular dimensions")
    modes = representation_modes(t["model"]["representation"])
    _require(modes <= nz, "modular Wannier rank")
    ev, length = p["E0_eV"], p["L0_m"]
    factors = dict(step=step, kT=_KB*p["lattice_K"]/(_E*ev), spin=p["spin"], energy_scale_eV=ev,
                   current_scale=_E**2*ev/(_HBAR*length**2*1e4), target_dimless=p["sheet_cm2"]*1e4*length**2)
    for key, expected in factors.items():
        _require(type(a[key]) in (int, float) and a[key] > 0, "modular scale "+key)
        _same(a[key], expected, "modular scale "+key)
    for key in ("en", "wk", "faces_nm", "links"):
        _require(isinstance(a[key], list) and all(type(x) in (float, int) for x in a[key]), "modular "+key)
    tol = 64*_EPS*max(abs(en))
    _same(a["en"], en, "modular energy nodes", atol=tol)
    _same(np.diff(a["en"]), np.full(ne-1, step), "modular energy spacing", atol=tol)
    _same(a["wk"], weights, "modular radial weights", rtol=32*nk*_EPS)
    _same(a["faces_nm"], faces, "modular faces", rtol=0., atol=16*_EPS*faces[-1])
    _same(a["links"], _bdd(p, measure)[2], "modular links", rtol=16*nz*_EPS)


def _arrays(root, t):
    a = t["axes"]
    z, e, k = a["nz"], a["ne"], a["nk"]
    shapes = {key: (z, z, e, k) for key in _MATRICES}
    shapes.update(used_U=(z,), fresh_U=(z,), face_current=(z+1, e, k), profile=(z,), current=(z+1,))
    records = t["mode_files"]
    _require(set(records) == set(shapes) == {path.stem for path in root.glob("*.bin")}, "modular file set")
    files = {}
    for key, shape in shapes.items():
        record = records[key]
        element = "ComplexF64" if key in _MATRICES else "Float64"
        _require(identical(record["shape"], list(shape)) and record["element"] == element,
                 "modular binary shape or type "+key)
        files[key] = _array(root, key, record, "little")
    _fresh_rings(t.get("model", {}).get("id"), files, k)
    return files


def _fresh_rings(name, files, nk):
    """Проверить и знаки нулей. Для M6II с общей примесью остаются два блока LO."""
    if name not in PROFILE_IDS or name in PAIR_IDS:
        return
    bounds = (0, nk) if name in S_IDS else (0, nk//2, nk)
    for lo, hi in zip(bounds, bounds[1:]):
        for key in ("fresh_n", "fresh_p"):
            first, others = files[key][..., lo:lo+1], files[key][..., lo+1:hi]
            _require(_same_bits(others, np.broadcast_to(first, others.shape)), f"modular {name[0]} rings "+key)


def _saved_free(root, t, *, parent=False, kernels=None, green=False):
    """По одному предшествующему шагу. Последний хранится в самом каталоге точки."""
    rows = t.get("free_files", [])
    expected = {f"free_{i}" for i in range(1, len(rows)+1)}
    _require(expected == {p.name for p in root.glob("free_*")}, "modular free directories")
    results = []
    for i, records in enumerate(rows):
        area = root/f"free_{i+1}"
        _require(area.is_dir() and not area.is_symlink(), "modular free directory")
        after = rows[i+1] if i+1 < len(rows) else t["mode_files"]
        for key in ("n", "p", "U"):
            _require(identical(records["fresh_"+key], after["used_"+key]), "modular free chain "+key)
        row = t["checks"][i]
        point = dict(t, mode_files=records, metrics=row["metrics"])
        files = _arrays(area, point)
        _require(all(np.array_equal(row[k], files[k]) for k in ("current", "profile")),
                 "modular free recorded output")
        cells = verify_cells(area, point, files, i+1, _arrays, kernels=kernels, green=green, parent=parent)
        first_direct = i == 0 and "newton_acceptance" in t.get("request", {})
        if not parent or first_direct:
            result = replay(point, files, final=False)
            tested = None
            if cells is not None:
                result["cell_replay"] = cells
                result["diagnostic_failures"].extend(cells["gates"])
                if "support" in cells and not cells["support"]["verification"]:
                    result["diagnostic_failures"].append("support_rounding")
                if "refinement" in cells and not cells["refinement"]["verification"]:
                    result["diagnostic_failures"].append("pilot_rounding")
            if kernels is not None:
                tested = scatter(point, files, kernels, final=False)
                result["fresh_relative"] = tested["fresh_relative"]
                result["diagnostic_failures"].extend(tested["pair_failures"])
            if first_direct:
                result["direct_input"] = verify_direct_input(point, files, kernels, result)
                if green:
                    from .modular_green import verify_green

                    result["green_samples"] = verify_green(point, files)
            if green and cells is None and ("phase_power" in t or resolved_la(t)):
                from .modular_green import _selection, verify_green

                # Для последнего шага подцентры дополнительно проверяет
                # offgrid_replay. Здесь у ранней пробы нет отдельной опоры.
                s = offgrid_factor(t)
                samples = _selection(point, files, None)
                if all(e % s == s//2 for e, _ in samples):
                    e, k = samples[-1]
                    samples.append((e+1, k))
                result["green_samples"] = verify_green(point, files, samples)
            radial = verify_radial(area, point, files, i+1, _arrays, kernels=kernels, green=green,
                                   inputs=(result, tested))
            if radial is not None:
                result["radial_replay"] = radial
                result["diagnostic_failures"].extend(radial["gates"])
            results.append(dict(result, step=row["step"]))
        else:
            verify_radial(area, point, files, i+1, _arrays)
            if cells is not None:
                # У предка с аудитом здесь уже сверены все четыре массива
                # на собственных осях и шагах, включая смену поля.
                results.append(cells)
        del files
    return results


def _mass(root, t, files):
    request = t.get("request", {})
    order = request.get("mass_order", 0)
    _require(type(order) is int and (order == 0 or 2 <= order <= 64)
             and (order > 0) == ("mass" in t), "modular mass order")
    near = "mass_near" in request
    _require(near == ("mass_near" in t.get("plan", {})) and "mass_near" not in t
             and (not near or (request["mass_near"] is True and order and t["shift"])),
             "modular field mass near option")
    if order:
        if t["shift"]:
            from .modular_field_mass import verify_field_mass

            return verify_field_mass(root, t, files)
        from .modular_mass import verify_mass

        return verify_mass(root, t, files)
    _require(not (root / "mass").exists() and not (root / "mass").is_symlink(), "unexpected modular mass")
    return None


def _centre_control(t):
    """Посчитанная точка на центрах не является опорой V843, включая старые возвраты."""
    p = t["passport"]
    applies = (p.get("device") == "dupont-v843" and p["lattice_K"] == p["lo_K"] == 140
               and t["model"]["id"] in II_IDS | {"S3", "M6"}
               and t.get("operator", {}).get("quadrature") == "centres")
    if "centre_control" in t:
        expected = dict(explicit=True, reference=False)
        _require(applies and identical(t["centre_control"], expected), "modular centre_control")
        return dict(centre_control=expected)
    if applies:
        # Отсутствие отметки в архиве не доказывает явного выбора пользователем.
        return dict(centre_control=dict(explicit=None, reference=False, archived=True))
    return {}


def _restart(root, prior, t, *, files=None, kernels=None):
    _require(("previous_sha256" in t) == (prior is not None), "modular restart presence")
    if kernels is None and "phase_power" in t and "kernel_witness" in t:
        kernels = read_kernels(root, t)
    if prior is None:
        _check_execution_route(t)
        verify_exchange_start(root, t)
        verify_fill_start(root, t)
        verify_group_start(root, t, kernels, saved=files)
        verify_phase_transfer(root, t, saved=files, kernels=kernels)
        return None
    _require(root.resolve() != prior.resolve(), "modular restart directory")
    old, digest = _summary(prior)
    _require(digest == t["previous_sha256"], "modular restart SHA-256")
    control = _centre_control(old)
    _check_execution_route(t, old)
    _require(old["input_sha256"] != t["input_sha256"] or old["shift"] == t["shift"],
             "modular restart inconsistent shift")
    for key in ("base_sha256", "configuration", "versions", "model", "axes", "source_identity", "operator"):
        _require(identical(old.get(key), t.get(key)), "modular restart "+key)
    for key in (*_PASSPORT, "author_inputs"):
        _require(identical(old["passport"][key], t["passport"][key]), "modular restart passport "+key)
    _require(identical(old["passport"].get("device"), t["passport"].get("device")),
             "modular restart passport device")
    if "request" in old:
        req = old["request"]
        _require(identical(old["model"], request_model(req))
                 and type(req["shift"]) is int and identical(old["shift"], req["shift"]*offgrid_factor(old)),
                 "modular restart request")
        _require(identical(old["passport"], t["passport"]), "modular restart passport")
    _axes(old)
    parent_files = _arrays(prior, old)
    parent_history = history(old, parent_files)
    parent_window = verify_history_window(prior, old, parent_files)
    link = verify_history_link(t, old, root=root, prior=prior)
    parent_cell = verify_cells(prior, old, parent_files, parent_history.get("free", 1), _arrays, parent=True)
    verify_radial(prior, old, parent_files, parent_history.get("free", 1), _arrays)
    parent_kernels = read_kernels(prior, old) if "kernel_witness" in old else None
    if old["model"]["id"] in PROFILE_IDS:
        from .modular_groups import verify_groups

        _require(verify_groups(old, parent_files, parent_kernels)["status"] == "checked",
                 "modular "+old["model"]["id"]+" restart groups")
    if resolved_la(t):
        _require(identical(old["inherited_kernels"], t["inherited_kernels"]),
                 "modular restart LA kernels")
        _require(paired_la(t) == paired_la(old) and identical(old.get("la_pairs"), t.get("la_pairs")),
                 "modular restart LA pair kernels or version")
    parent_anchors = offgrid_replay(prior, old, parent_files, _arrays, kernels=parent_kernels, parent=True)
    _mass(prior, old, parent_files)
    parent_fill = verify_fill_start(prior, old)
    fill = verify_fill_start(root, t, source=(old, parent_files))
    if parent_kernels is not None and "kernel_witness" in t:
        _require(identical(old["kernel_witness"], t["kernel_witness"]), "modular restart kernels")
    parent_group = verify_group_start(prior, old, parent_kernels, saved=parent_files)
    group = verify_group_start(root, t, kernels, source=(old, parent_files), saved=files)
    parent_phase = verify_phase_transfer(prior, old, saved=parent_files, kernels=parent_kernels)
    phase = verify_phase_transfer(root, t, source=(old, parent_files), saved=files, kernels=kernels)
    parent_exchange = verify_exchange_start(prior, old, saved=parent_files)
    exchange = verify_exchange_start(root, t, source=(prior, old), saved=files)
    if "phase_power" in old:
        from .modular_phase_power import verify_phase_power_schema

        verify_phase_power_schema(old)
    del parent_files
    repeat_first = "newton_acceptance" in old.get("request", {})
    parent_steps = _saved_free(prior, old, parent=True, kernels=parent_kernels if repeat_first else None)
    del parent_kernels
    projector(old)
    # Без подготовки и изменения заполнения три входных файла совпадают с выбранной стороной предка.
    mode = t.get("restart_mode")
    first, direct = first_saved_input(t)
    if direct and fill is None and group is None and phase is None and exchange is None:
        _require(identical(old["mu"], t["mu"]), "modular restart mu")
        for key in ("n", "p", "U"):
            _require(identical(old["mode_files"][mode+"_"+key], first["used_"+key]),
                     "modular restart "+mode+" "+key)
    matches = {key: identical(old["mode_files"]["fresh_"+key], first["used_"+key])
               for key in ("n", "p", "U")}
    report = dict(summary_sha256=digest, seal_sha256=old["seal_sha256"],
                  previous_shift=old["shift"], same_bias=old["shift"] == t["shift"],
                  mode=mode, input_verified=direct or fill is not None or group is not None, fresh_matches_input=matches,
                  kernel_files_checked="kernel_witness" in old, **control)
    if parent_window is not None:
        report["parent_window"] = parent_window
    if parent_cell is not None:
        report["parent_support"] = [*parent_steps, parent_cell]
    elif parent_steps:
        report["parent_direct_input"] = parent_steps[0]["direct_input"]
    if link is not None:
        report["history_link"] = link
        report["input_verified"] = link["input_verified"]
    if fill is not None:
        report["fill_start"] = fill
    if parent_fill is not None:
        report["parent_fill_start"] = parent_fill
    if group is not None:
        report["group_start"] = group
    if parent_group is not None:
        report["parent_group_start"] = parent_group
    if phase is not None:
        report["phase_start"] = phase
    if parent_phase is not None:
        report["parent_phase_start"] = parent_phase
    if exchange is not None:
        report["exchange_start"] = exchange
    if parent_exchange is not None:
        report["parent_exchange_start"] = parent_exchange
    if "phase_power" in old:
        report["parent_phase_power_unverified"] = True
    if parent_anchors is not None and {"la_sampling", "within"} & parent_anchors.keys():
        report["parent_offgrid_replay"] = parent_anchors
    return report


def _read(card, root, prior, *, green=False, offset=False):
    t, digest = _summary(root)
    control = _centre_control(t)
    inputs, authors = _inputs(card, t)
    _axes(t)
    files = _arrays(root, t)
    steps = history(t, files)
    window = verify_history_window(root, t, files)
    if window is not None:
        steps["history_window"] = window
    kernels = read_kernels(root, t) if "kernel_witness" in t else None
    restart = _restart(root, prior, t, files=files, kernels=kernels)
    earlier = _saved_free(root, t, kernels=kernels, green=green)
    result = replay(t, files)
    result["independent_passed"] = False
    if t["model"]["id"] in S_IDS - PAIR_IDS:
        result["fresh_identical_by_ring"] = True
    if t["model"]["id"] in II_IDS:
        from .modular_impurity import impurity_report

        result["impurity_replay"] = impurity_report(t, files, kernels["impurity"])
    measured = scatter(t, files, kernels) if paired_la(t) else None
    cells = verify_cells(root, t, files, steps.get("free", 1), _arrays, kernels=kernels, green=green)
    direct = offgrid_replay(root, t, files, _arrays, kernels=kernels, green=green,
                            final_scatter=measured, cells=cells, measured_power=result["metrics"]["fresh"])
    if direct is not None:
        result["offgrid_replay"] = direct
        result["unverified"].append("offgrid_subcell_resolution")
        if "within" in direct:
            result["unverified"].append("intra_subcell_injections")
            if not t["shift"]:
                result["unverified"].append("intra_subcell_fermi")
        if "la_sampling" in direct:
            result["diagnostic_failures"].extend(direct["la_sampling"]["diagnostic_failures"])
            result["unverified"].append("la_material_reconstruction")
    if cells is not None:
        result["cell_replay"] = cells
        result["diagnostic_failures"].extend(cells["gates"])
        result["unverified"].extend(("quadrature_coverage", "contour_construction", "phase_scatter_matrices"))
        if "moments" in cells:
            result["unverified"].extend("moment_"+key for key in cells["moments"]["unverified"])
        if "candidates" in cells:
            result["unverified"].extend(("panel_candidate_completeness", "panel_shifted_values"))
            if not cells["candidates"]["verification"]:
                result["unverified"].append("panel_candidate_reproduction")
        if "support" in cells:
            result["unverified"].extend(cells["support"]["unverified"])
            if not cells["support"]["verification"] or any(
                    not item["cell_replay"]["support"]["verification"] for item in earlier):
                result["diagnostic_failures"].append("support_rounding")
        if "refinement" in cells:
            result["unverified"].append("pilot_phase_responses")
            if t["preparation"] or len(t["cell_files"]) < steps["free"]:
                result["unverified"].append("pilot_selection_unsaved")
            if not cells["refinement"]["verification"] or any(
                    not item["cell_replay"]["refinement"]["verification"] for item in earlier):
                result["diagnostic_failures"].append("pilot_rounding")
    if "external_used" in t:
        external = t["external_used"]
        _require(prior is None and not steps["prepared"] and steps["free"] == 1
                 and all(identical(external["files"][k], t["mode_files"][k])
                         for k in ("used_n", "used_p", "used_U")) and identical(t["mu"], external["mu"]),
                 "modular external input")
        _digest(external["summary_sha256"])
        result["external_used"] = external
        result["unverified"].append("original_external_state")
    result["diagnostic_failures"].extend(steps.get("newton", {}).get("diagnostic_failures", []))
    mass = _mass(root, t, files)
    if mass is not None:
        result["mass_replay"] = mass
        result["diagnostic_failures"].extend(mass["diagnostic_failures"])
        result["unverified"].extend(mass["unverified"])
    if green and "radial_files" not in t:
        from .modular_green import verify_green
        # Выборочные срезы дополняют интегралы. Не объявляем все узлы проверенными.
        result["green_samples"] = verify_green(t, files) if cells is None else cells["samples"]
    if kernels is not None:
        from .modular_groups import verify_groups

        if measured is None:
            measured = scatter(t, files, kernels)
        if "phase_power" in t:
            from .modular_phase_power import verify_phase_power

            result["phase_power"] = verify_phase_power(t, files, kernels)
        radial = verify_radial(root, t, files, steps.get("free", 1), _arrays, kernels=kernels,
                               green=green, inputs=(result, measured))
        if radial is not None:
            result["radial_replay"] = radial
            result["diagnostic_failures"].extend(radial["gates"])
            result["unverified"].extend(("radial_pole_completeness", "radial_coverage"))
            if green:
                result["green_samples"] = radial["samples"]
        result["kernel_replay"] = measured
        result["diagnostic_failures"].extend(measured["pair_failures"])
        result["unverified"].remove("fresh_injections")
        result["unverified"].append("kernel_construction")
        groups = verify_groups(t, files, kernels)
        result["group_replay"] = groups
        result["diagnostic_failures"].extend(groups["diagnostic_failures"])
        result["unverified"].extend(groups["unverified"])
    if offset:
        from .modular_offset import verify_offset

        moved = verify_offset(t, files, kernels)
        result["offset_replay"] = moved
        result["diagnostic_failures"].extend(moved["diagnostic_failures"])
        result["unverified"].extend(moved["unverified"])
    elif "offset" in t:
        result["unverified"].append("offset_replay")
    if authors["status"] != "checked":
        result["unverified"].append("author_chain")
    if restart is not None:
        if not restart["input_verified"]:
            result["unverified"].append("initial_restart_state")
        if restart.get("parent_phase_power_unverified"):
            result["unverified"].append("parent_phase_power_unverified")
        for key in ("exchange_start", "parent_exchange_start"):
            comparison = restart.get(key)
            if comparison is not None:
                result["diagnostic_failures"].extend(key+"_"+name for name in comparison["diagnostic_failures"])
                if not comparison["source_verified"]:
                    result["unverified"].extend((key+"_source", key+"_centres"))
        if any(not item["verification"] for item in restart.get("parent_support", ())):
            result["diagnostic_failures"].append("parent_support_rounding")
        if any(not item.get("pilot_verified", True) for item in restart.get("parent_support", ())):
            result["unverified"].append("parent_pilot_reproduction")
        for key in ("parent_fill_start", "parent_group_start", "parent_phase_start"):
            if key in restart:
                result["unverified"].append(key+"_source")
        for key in ("fill_start", "parent_fill_start", "group_start", "parent_group_start"):
            fill = restart.get(key)
            if fill and not fill["first_free_verified"] and not fill["first_free_after_preparation"]:
                result["unverified"].append(key+"_first_free")
    if steps["status"] == "checked":
        result["unverified"].remove("free_tail")
        # Для промежуточных шагов без сохранённых матриц остаётся только журнал Solver.
        points = [*earlier, result]
        for point, failures in zip(points, steps["solver_failures"][-len(points):], strict=True):
            point["unchecked_failures"] = [k for k in failures if k in point["unverified_metrics"]]
            point["independent_passed"] = not (point["unverified_metrics"] or point["direct_failures"] or failures)
        if "free_files" in t:
            steps.update(matrix_steps_checked=1+len(earlier), earlier_free=earlier)
        if "newton_acceptance" in t["request"]:
            steps["newton"]["first_free_replay"] = earlier[0]["direct_input"]
            if earlier[0]["direct_input"]["threshold_changes"]:
                result["diagnostic_failures"].append("newton_first_free_threshold")
            result["unverified"].extend(("newton_trial_matrices", "newton_jacobian_actions"))
        if steps["free"] > steps["matrix_steps_checked"] or steps["prepared"]:
            result["unverified"].append("intermediate_step_matrices")
    _require(all(_sha(path) == signature for path, signature in inputs)
             and _sha(safe_path(root, "summary.toml")) == digest
             and _sha(safe_path(root, "modular.toml")) == t["seal_sha256"]
             and (prior is None or (_sha(safe_path(prior, "summary.toml")) == t["previous_sha256"]
                                    and _sha(safe_path(prior, "modular.toml")) == restart["seal_sha256"])),
             "modular input or summary changed")
    a = t["axes"]
    grid = dict(nz=a["nz"], ne=a["ne"], nk=a["nk"], first_E0=a["en"][0], step_E0=a["step"],
                E0_eV=a["energy_scale_eV"], kT_E0=a["kT"])
    return dict(kind="modular_point", diagnostic_only=True, physical_validation="pending", process=t["process"],
                summary_sha256=digest, seal_sha256=t["seal_sha256"], input_sha256=t["input_sha256"],
                base_sha256=t["base_sha256"], versions=t["versions"], model=t["model"], shift=t["shift"],
                bias_mV=t["voltage"]*a["energy_scale_eV"]*1e3, mu_E0=t["mu"], restart=restart, grid=grid,
                checked_arrays=len(files), author_chain=authors, history=steps, **control, **result)


def verify_modular(card: Path, result: Path, *, restart: Path | None = None,
                   green: bool = False, offset: bool = False) -> dict:
    """Проверить диагностическую точку независимо от Runner, в том числе при смене поля."""
    try:
        with np.errstate(over="raise", divide="raise", invalid="raise"):
            return _read(card, result, restart, green=green, offset=offset)
    except (KeyError, IndexError, TypeError, AttributeError, ArithmeticError, np.linalg.LinAlgError) as exc:
        raise ValueError(f"invalid modular result {exc}") from exc
