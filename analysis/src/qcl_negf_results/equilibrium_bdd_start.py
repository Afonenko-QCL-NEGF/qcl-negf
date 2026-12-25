"""Сверка первой подстановки поля до подгонки заряда, независимо от конечного X."""
from __future__ import annotations

import numpy as np

from .equilibrium import _read_modes, _require, _same, _values
from .equilibrium_bdd_chain import _fermi, _geometry, _live_pair, _minimum, _ring
from .equilibrium_bdd_checkpoint import _digest, _document, identical

_RULES = {"first-map-v1": "qcl-bdd-start/v1", "first-map-v2": "qcl-bdd-start/v2"}
_KEYS = set("rnphU")
_DENSITY = {"occupied", "empty", "upper"}
_CHARGE = {"profile", "by_ring", "thermal", "correction", "number", "direct_number", "direct_difference"}
_ERRORS = {"r_sigma", "r_width", "r_n", "r_p", "r_excess", "r_upper", "r_green", "r_l", "r_u"}
_LIMIT = 1e-10
START_FILES = frozenset("bdd_start_"+k for k in _KEYS | _DENSITY)


def start_keys(f, active):
    if "start_rule" not in f:
        return set()
    _require(f["start_rule"] in _RULES and "zero_rule" in f, "BDD start rule")
    keys = {"start_rule"}
    if active or f["resume"]:
        keys.add("start_origin_sha256")
        _require("start_origin_sha256" in f, "BDD start origin missing")
        _digest(f["start_origin_sha256"])
    if active:
        keys.add("start_sha256")
        _require("start_sha256" in f, "BDD start missing")
        _digest(f["start_sha256"])
        _require(f["resume"] or f["start_sha256"] == f["start_origin_sha256"], "BDD start origin")
    if f["start_rule"] == "first-map-v2" and "bridge" in f:
        keys.add("zero_transfer")
        _require("zero_transfer" in f, "BDD zero transfer missing")
        _transfer(f)
    return keys


def _hashes(values):
    _require(isinstance(values, dict) and values.keys() == _KEYS, "BDD initial state hashes")
    for value in values.values():
        _digest(value)


def _transfer(f):
    z, free = f["zero_transfer"], f["bridge"]["free_zero"]
    _require(set(z) == {"step", "used_sha256", "anchor_sha256", "fresh_sha256"}
             and type(z["step"]) is int and z["step"] in (0, 5)
             and z["step"] == len(free["history"]) and (not free["passed"] or z["step"] == 5)
             and (z["step"] or identical(z["used_sha256"], z["anchor_sha256"])),
             "BDD start zero transfer")
    for key in ("used_sha256", "anchor_sha256", "fresh_sha256"):
        _hashes(z[key])


def _header(t):
    f = t["matsubara"]["continuation"]
    free = f["bridge"]["free_zero"]
    source = "fresh" if free["passed"] else "anchor"
    _require(f["bridge"]["passed"] and free["field_start"] == source, "BDD start candidate")
    out = dict(schema=_RULES[f["start_rule"]], source="prepared" if f["resume"] else source,
               mode="replay" if f["resume"] else "prepare", step=1, resume=f["resume"],
               input_sha256=t["input_sha256"], source_identity=t["source_identity"],
               identities=t["identities"], frame_sha256=t["mode_files"]["bdd_frame"]["sha256"],
               endian=t["mode_endian"], order="F", axes="rank,rank,energy,ring",
               density_axes="cell,energy,ring", density_units="E0^-1", profile_units="N0",
               energy_eV=t["passport"]["E0_eV"], mu=f["mu"], rule=f["rule"], shift=f["shift"])
    if f["resume"]:
        out["restart_sha256"] = t["restart_sha256"]
    if f["start_rule"] == "first-map-v2":
        out["zero_transfer"] = f["zero_transfer"]
    return out


def _first_row(f, d):
    e, transfer = d["errors"], d["transfer"]
    row = f["history"][0]
    required = {"amount", "response", "before"}
    if "occupied_transfer" in row:
        required.add("thermal_response")
    _require(isinstance(e, dict) and e.keys() == _ERRORS
             and isinstance(transfer, dict) and transfer.keys() == required and "halving" not in row,
             "BDD first map details")
    if "occupied_transfer" in row:
        thermal, response = transfer["thermal_response"], transfer["response"]
        _require(type(thermal) is float and np.isfinite(thermal) and thermal >= -_LIMIT
                 and not f["resume"] and transfer["before"] > 1e-14
                 and (thermal <= 1e-12 or thermal < transfer["before"])
                 and identical(response, d["direct_number"])
                 and identical(row["occupied_transfer"], dict(thermal_response=thermal, response=response)),
                 "BDD initial occupied response")
    for key in ("step", "mode"):
        _require(identical(row[key], d[key]), "BDD first map "+key)
    for group, names in ((e, _ERRORS), (transfer, ("before", "amount"))):
        for key in names:
            _require(identical(row[key], group[key]), "BDD first map "+key)
    before, amount, response = (transfer[k] for k in ("before", "amount", "response"))
    _require(all(type(v) is float and np.isfinite(v) for v in (before, amount, response)),
             "BDD start linear response")
    if f["resume"] or abs(before) <= 1e-14:
        _require(amount == response == 0., "BDD unexpected initial transfer")
    else:
        _require(response > 1e-12 and 0 < abs(amount) <= 1 and abs(before+amount*response) <= 1e-11,
                 "BDD initial transfer")


def _input(root, t, shape, nz, d):
    f = t["matsubara"]["continuation"]
    meta = d["files"]
    _require(meta.keys() == START_FILES
             and {p.stem for p in root.glob("bdd_start_*.bin")} == meta.keys(), "BDD start file set")
    _hashes(d["used_sha256"])
    _hashes(d["fresh_sha256"])
    spec = dict(mode_files=meta, mode_endian=t["mode_endian"])
    x = {}
    for key in sorted(_KEYS | _DENSITY):
        name = "bdd_start_"+key
        block = meta[name]
        dims = (nz,) if key == "U" else (nz, *shape[2:]) if key in _DENSITY else shape
        _require(set(block) == {"shape", "element", "sha256"} and identical(block["shape"], list(dims)),
                 "BDD start binary spec")
        x[key] = _read_modes(root, spec, name, dims, real=key in ("U", "occupied", "empty"))
        if key in _DENSITY:
            continue
        if key in "rhU" or not d["transfer"]["amount"]:
            _require(block["sha256"] == d["used_sha256"][key], "BDD initial used "+key)
        if f["resume"]:
            _require(block == t["mode_files"]["bdd_prepared_"+key], "BDD prepared start "+key)
        elif "zero_transfer" in d:
            _require(block["sha256"] == d["zero_transfer"][d["source"]+"_sha256"][key],
                     "BDD zero to field "+key)
        if len(f["history"]) == 1:
            for stage in ("used", "fresh"):
                _require(d[stage+"_sha256"][key] == t["mode_files"]["bdd_"+stage+"_"+key]["sha256"],
                         "BDD first output "+key)
    return x


def _start_potential(t, x, f, source):
    if source == "prepared":
        return
    u = np.asarray(f["potential"])
    if source == "fresh":
        from .equilibrium_bdd_free_zero import _measure

        z = f["bridge"]["free_zero"]
        for row in [z["initial"], *z["history"]]:
            _, u, _ = _measure(t, u, row["integrals"])
    _same(x["U"], u, "BDD zero to field potential", atol=_LIMIT, rtol=0.)


def _from_anchor(files, k, ring, fc, fv):
    s = files["bdd_lower"][:, :, :, k].transpose(2, 0, 1)
    adj = s.swapaxes(1, 2).conj()
    width = 1j*(s-adj)
    for key, value in (("r", .5*(s+adj)), ("n", width*fc[:, None, None]),
                       ("p", width*fv[:, None, None]),
                       ("h", files["contour_1_used"][:, :, :, k].transpose(2, 0, 1))):
        _same(ring[key], value, "BDD anchor source "+key, atol=1e-13, rtol=1e-12)


def _density(t, cfg, measure, files, x, shape, d):
    p, m = t["passport"], t["matsubara"]
    q, ends, radius, z, y, _, live = _geometry(m, cfg, measure, files, x)
    rule = d["rule"]
    mu, kt, shift, step = d["mu"], m["kT"], d["shift"], rule["step"]
    cut, tau, pad = rule["cut"], rule["tau"], rule["pad"]
    center = slice(pad, -pad)
    real = z[center].real
    fc, fv = (_fermi(sign*(real-mu)/kt) for sign in (1, -1))
    window = fc*_fermi((cut-real)/tau)
    complement = fv+fc*_fermi((real-cut)/tau)
    upper_weight = _fermi((y[center]-mu)/kt)*_fermi((cut-y[center])/tau)
    dose = p["sheet_cm2"]*1e4*p["L0_m"]**2
    charge = np.empty((3, len(live), len(q)))
    mass = np.empty((2, len(live), rule["length"]))
    out = {key: np.empty((len(z), *shape[:2]), complex) for key in ("Y", "L", "P", "G")}
    for k, h in enumerate(live):
        a = _ring(x, k, shape)
        if d["source"] == "anchor":
            _from_anchor(files, k, a, fc, fv)
        _require(min(_minimum(a["n"]), _minimum(a["p"])) >= -_LIMIT, "BDD start positivity")
        upper, _, diag, *_ = _live_pair(t, k, z, y, h, q, ends, radius, shift, step, a, a, out)
        l, v = diag[:, center]
        stored = [x[key][:, :, k].T for key in ("occupied", "empty", "upper")]
        for actual, expected in zip(stored, (l, v, upper[center]), strict=True):
            _same(actual, expected, "BDD initial densities", atol=_LIMIT, rtol=_LIMIT)
        u, w = stored[:2]
        _require(min(l.min(), v.min(), u.min(), w.min()) >= -_LIMIT, "BDD start density positivity")
        # На пустой спектральной ячейке заполнение не определено. Она не свидетельствует о старте.
        valid = np.minimum(u+w, l+v) > _LIMIT
        _same((u[valid]/(u+w)[valid]), l[valid]/(l+v)[valid], "BDD start occupation", atol=_LIMIT)
        weight = p["spin"]*measure[3][k]*step/(2*np.pi*dose)
        mass[:, k] = weight*np.array([u.sum(1), w.sum(1)])
        charge[0, k] = -2*weight*(upper_weight @ upper[center]).imag
        charge[1, k] = weight*(complement @ l-window @ v)
        charge[2, k] = weight*l.sum(0)
    by_ring = charge[0]+charge[1]
    expected = dict(by_ring=by_ring, profile=by_ring.sum(0), thermal=charge[0].sum(),
                    correction=charge[1].sum(), number=by_ring.sum(), direct_number=charge[2].sum(),
                    direct_difference=abs(by_ring-charge[2]).sum())
    for key, value in expected.items():
        delta = abs(_values(d[key], np.shape(value))-value)
        _require(delta.sum() <= _LIMIT, "BDD initial "+key)
    _same(d["transfer"]["before"], by_ring.sum()-1, "BDD charge before fit", atol=_LIMIT)
    return mass


def verify_start(root, t, cfg, measure, files):
    f = t["matsubara"]["continuation"]
    d = _document(root, "bdd_start.toml", f["start_sha256"])
    header = _header(t)
    _require(d.keys() == header.keys() | _CHARGE | {"used_sha256", "fresh_sha256", "errors",
                                                      "files", "transfer"}
             and all(identical(d[k], v) for k, v in header.items()), "BDD start metadata")
    _first_row(f, d)
    r = cfg["rank"]
    shape = r, r, f["rule"]["length"], cfg["rings"]
    x = _input(root, t, shape, len(measure[1]), d)
    _start_potential(t, x, f, d["source"])
    mass = _density(t, cfg, measure, files, x, shape, d)
    hashes = {k: d["files"]["bdd_start_"+k]["sha256"] for k in sorted(_KEYS)}
    return dict(rule=f["start_rule"], index_sha256=f["start_sha256"], origin_sha256=f["start_origin_sha256"],
                source=d["source"], input_sha256=t["input_sha256"], frame_sha256=d["frame_sha256"],
                states=hashes, profile=d["profile"], occupied=mass[0].tolist(), empty=mass[1].tolist())


def _start_summary(a):
    s = a["field_input"]
    for key in ("index_sha256", "origin_sha256", "frame_sha256", "input_sha256"):
        _digest(s[key])
    _hashes(s["states"])
    _require(s["rule"] in _RULES and s["source"] in ("fresh", "anchor", "prepared")
             and s["frame_sha256"] == a["frame_sha256"] and s["input_sha256"] == a["input_sha256"]
             and (s["source"] == "prepared") == bool(a["restart_sha256"])
             and (a["restart_sha256"] or s["origin_sha256"] == s["index_sha256"]),
             "BDD start record identities")
    shape = a["cfg"]["rings"], a["axes"]["rule"]["length"]
    n, p = (_values(s[k], shape) for k in ("occupied", "empty"))
    profile = _values(s["profile"], (len(a["axes"]["faces_nm"])-1,))
    _require(min(n.min(), p.min()) >= -_LIMIT, "BDD initial populations")
    return profile, n, p


def compare_starts(a, b):
    """Расстояние заполнений в общей спектральной массе на каждой паре E,k."""
    if not all("field_input" in r and not r["restart_sha256"] for r in (a, b)):
        return None
    if not all(identical(a["axes"][key], b["axes"][key])
               for key in ("rule", "k", "wk", "faces_nm", "E0_eV")):
        return None
    x, y = a["field_input"], b["field_input"]
    if (x["rule"] != y["rule"] or a["frame_sha256"] != b["frame_sha256"]
            or x["index_sha256"] == y["index_sha256"] or a["checkpoint_sha256"] == b["checkpoint_sha256"]
            or all(x["states"][k] == y["states"][k] for k in ("n", "p"))):
        return None
    if any(s["source"] == "fresh" and s["rule"] != "first-map-v2" for s in (x, y)):
        return None
    h, n, p = _start_summary(a)
    k, m, q = _start_summary(b)
    l, r = n+p, m+q
    support = (np.minimum(l, r) > _LIMIT) & (np.minimum.reduce([n, p, m, q]) >= 0.)
    delta = abs(n[support]/l[support]-m[support]/r[support])
    occupancy = float(np.sum(delta*np.minimum(l[support], r[support])))
    profile = float(np.sum(abs(h-k)))
    _require(np.isfinite(occupancy) and np.isfinite(profile), "BDD start difference")
    return dict(profile_L1_N0=profile, occupation_L1_N0=occupancy,
                distinct=profile > 2*_LIMIT and occupancy > 2*_LIMIT)
