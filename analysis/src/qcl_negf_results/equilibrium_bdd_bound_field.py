"""Связь фиксированной пары с карточкой, планом и первичными матрицами."""
from __future__ import annotations

import hashlib
import re

from .equilibrium import _read_modes, _require
from .equilibrium_bdd_bounds import zero_array_bounds
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_current_grid import cut_integrals
from .equilibrium_bdd_free import _index
from .equilibrium_bdd_integral import direct_diagonal, projected
from .equilibrium_bdd_layout import verify_bdd_plan
from .equilibrium_bdd_zero_arrays import digest, record

_SCHEMA = "qcl-bdd-field-sources/v1"


def _identity(p, t, pair, replay):
    _require(t["process"] == "completed" and t["physical_validation"] == "pending"
             and t["mode_endian"] == "little"
             and identical(t["source_identity"], pair["source_identity"])
             and identical(t["input_sha256"], pair["input_sha256"]), "BDD field origin")
    for key in ("configuration", "discrete_residual_limit", "bdd_layout", "identities", "channels",
                "measure", "axis_convention", "energy_origin", "dimensions", "execution_options",
                "toolchain", "source_identity", "input_sha256", "poisson_enabled"):
        _require(identical(t[key], p[key]), "BDD field plan "+key)
    for name in ("julia_threads", "blas_threads", "fftw_threads", "required_memory_bytes", "required_disk_bytes"):
        _require(identical(p["environment"][name], t["environment"][name]), "BDD field resources")
    for key, value in p["passport"].items():
        if key == "acoustic":
            _require(all(identical(t["passport"][key][k], v) for k, v in value.items()), "BDD acoustic source")
        else:
            _require(identical(t["passport"][key], value), "BDD field passport "+key)
    f = t["matsubara"]["continuation"]
    _require(f["resume"] is replay and f["checkpoint_sha256"] == digest(pair["checkpoint_sha256"])
             and f["start_rule"] == "first-map-v2" and f["checkpoint"] is True,
             "BDD field checkpoint or start")
    _require(t.get("restart_sha256") == (pair["primary"]["summary_sha256"] if replay else None),
             "BDD field restart lineage")
    return f


def _segment(pair, frozen, role, root, free, expected):
    replay = role == "replay"
    t, sha = record(root/"summary.toml", pair[role]["summary_sha256"])
    f = _identity(frozen, t, pair, replay)
    record(root/"bdd_checkpoint.toml", f["checkpoint_sha256"])
    start, _ = record(root/"bdd_start.toml", f["start_sha256"])
    _require(start["source"] in (("prepared",) if replay else ("anchor", "fresh"))
             and start["input_sha256"] == t["input_sha256"]
             and identical(start["source_identity"], t["source_identity"])
             and start["frame_sha256"] == t["mode_files"]["bdd_frame"]["sha256"]
             and start["schema"] == "qcl-bdd-start/v2", "BDD field first source")
    names = {name+".bin" for name in t["mode_files"].keys() | start["files"].keys()}
    names.update(("summary.toml", "bdd_checkpoint.toml", "bdd_start.toml"))
    _require({file.name for file in root.iterdir()} == names, "BDD field file inventory")
    steps = [v["step"] for v in f["history"] if v["mode"] == "free"]
    record(free/"index.toml", expected)
    files, index_sha = _index(free, t, sha, steps)
    _require(files["schema"] == "qcl-bdd-free/v2" and index_sha == expected
             and {file.name for file in free.iterdir()} == {"index.toml"} |
             {name+".bin" for name in files["mode_files"]}, "BDD bound field index")
    return t, start, files, steps


def preflight(card, plan, device, pair_path, pins, roots, banks):
    _require(set(pins) == {"schema", "pair_sha256", "plan_sha256", "free_sha256"}
             and pins["schema"] == _SCHEMA and len(pins["free_sha256"]) == 2, "BDD field source schema")
    _require(all(folder is not None and folder.is_dir() and not folder.is_symlink()
                 and not any(p.is_symlink() for p in folder.iterdir()) for folder in (*roots, *banks))
             and len({folder.resolve() for folder in (*roots, *banks)}) == 4, "BDD field folders")
    frozen, _ = record(plan, pins["plan_sha256"])
    pair, _ = record(pair_path, pins["pair_sha256"])
    version = frozen["versions"]
    _require(pair["schema"] == "qcl-negf-equilibrium-pair/v1" and pair["process"] == "completed"
             and pair["physical_validation"] == "pending" and identical(version, pair["versions"])
             and version["tree_verified"] is True and frozen["free_evidence"] is True
             and "field_steps" in frozen["configuration"], "BDD field pair header")
    _require(pair["primary"]["summary_sha256"] != pair["replay"]["summary_sha256"]
             and pins["free_sha256"][0] != pins["free_sha256"][1], "BDD repeated segment as restart")
    for key in ("core_revision", "core_git_tree_sha1"):
        _require(re.fullmatch("[0-9a-f]{40}", version[key]), "BDD field Solver revision")
    for k in ("runner", "core"):
        digest(pair["source_identity"][k]["source_tree_sha256"])
    passport = frozen["passport"]
    _require(device.name == passport["author_inputs"][-1]["name"], "BDD field device name")
    with device.open("rb") as stream:
        _require(hashlib.file_digest(stream, "sha256").hexdigest() == passport["device_sha256"],
                 "BDD field device source")
    verify_bdd_plan(card, plan)
    data = [_segment(pair, frozen, role, root, folder, expected)
            for role, root, folder, expected in zip(("primary", "replay"), roots, banks, pins["free_sha256"],
                                                     strict=True)]
    a, b = (s[0] for s in data)
    x, y = (t["matsubara"]["continuation"] for t in (a, b))
    _require(x["start_origin_sha256"] == x["start_sha256"] == y["start_origin_sha256"]
             and data[1][1]["restart_sha256"] == b["restart_sha256"]
             and identical(a["passport"], b["passport"]) and identical(x["rule"], y["rule"])
             and identical(x["voltage_mV"], y["voltage_mV"])
             and identical(a["mode_files"]["bdd_frame"], b["mode_files"]["bdd_frame"]),
             "BDD field prepared replay")
    return data, pair


def _read_segment(root, free, t, start, index, steps, row):
    field, chain = t["matsubara"]["continuation"], row["free_chain"]
    cfg = t["configuration"]
    z, r, k, e = sum(cfg["cells"]), cfg["rank"], cfg["rings"], field["rule"]["length"]
    _require(chain["target"] == cfg["free_steps"]
             and steps == [v["step"] for v in chain["rows"]], "BDD bound free measurement")
    frame = _read_modes(root, t, "bdd_frame", (z, r), real=True)
    metadata = dict(mode_endian=start["endian"], mode_files=start["files"])
    occ = _read_modes(root, metadata, "bdd_start_occupied", (z, e, k), real=True)
    wk = t["bdd_layout"]["axes"]["k"]["weights"]
    m = {key: t["passport"][key] for key in ("sheet_cm2", "L0_m", "spin")}
    m.update(rank=r, cells=z, length=e, step=field["rule"]["step"])
    initial = direct_diagonal(occ, wk, m, start["direct_number"])
    records = []
    for step, segment in zip(steps, chain["rows"], strict=True):
        g, l = [_read_modes(free, index, f"bdd_free_{step}_{key}", (r, r, e, k)) for key in ("G", "L")]
        integrals = None
        if r == z:
            integrals = projected([(1., g, l)], wk, m, frame, segment["charge"]["direct_number"],
                                  direct=segment["profile_terms"]["direct"], spectral=segment["spectral_rings"])
        records.append(dict(step=step, recorded_integrals=integrals, cuts=cut_integrals(segment)))
    return dict(role=row["role"], summary_sha256=row["summary_sha256"], index_sha256=chain["index_sha256"],
                frame_sha256=start["frame_sha256"], checkpoint_sha256=field["checkpoint_sha256"],
                start_sha256=field["start_sha256"], origin_sha256=field["start_origin_sha256"],
                first_source=start["source"], first_integrals=initial, field=records,
                zero_rounded_contributions=zero_array_bounds(t))


def read_steps(report, roots, banks, measurements, pair, pins):
    _require(report["free_pair"]["status"] == "compared" and report["free_pair"]["files_per_step"] == 14,
             "BDD free comparison required")
    segments = []
    for i, (row, root, free, data) in enumerate(zip(report["readings"], roots, banks, measurements, strict=True)):
        role = ("primary", "replay")[i]
        _require(row["summary_sha256"] == pair[role]["summary_sha256"]
                 and row["input_sha256"] == pair["input_sha256"]
                 and row["free_chain"]["index_sha256"] == pins["free_sha256"][i]
                 and row["field_input"]["index_sha256"] == data[0]["matsubara"]["continuation"]["start_sha256"],
                 "BDD report and source differ")
        segments.append(_read_segment(root, free, *data, row))
    return segments
