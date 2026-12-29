"""Независимая сверка действующих осей и групп модульного расчёта."""
import math
from bisect import bisect_left, bisect_right
from itertools import accumulate, pairwise

from .equilibrium import _require
from .equilibrium_bdd_checkpoint import identical
from .modular_models import group_count, representation_modes, request_model


def _layers(p):
    cells, faces, edges = (p[k] for k in ("cells", "faces_nm", "required_faces_nm"))
    _require(cells and all(type(n) is int and n > 0 for n in cells)
             and len(edges) == len(cells)+1 and len(faces) == sum(cells)+1
             and all(math.isfinite(z) for z in [*faces, *edges])
             and all(b > a for a, b in pairwise(faces)), "modular discretization layers")
    tol = 16*math.ulp(1.)*edges[-1]
    stops = list(accumulate(cells, initial=0))
    for z, i in zip(edges, stops, strict=True):
        _require(bisect_left(faces, z-tol) == i == bisect_right(faces, z+tol)-1
                 and abs(faces[i]-z) <= tol, "modular discretization layer face")
    actual = [faces[i] for i in stops]
    widths = [b-a for a, b in pairwise(actual)]
    _require(0 < tol == p["tolerance_nm"] and abs(actual[0]) <= tol
             and all(abs(w-(b-a)) <= 2*tol for w, (a, b) in zip(widths, pairwise(edges), strict=True)),
             "modular discretization layer width")
    return dict(face_indices_zero_based=stops, faces_nm=actual, widths_nm=widths, tolerance_nm=tol)


def expected_discretization(t):
    c, p, a, op = (t[k] for k in ("configuration", "passport", "plan", "operator"))
    m = request_model(t["request"])
    nz, nk = sum(p["cells"]), len(p["k_nm_inv"])
    nw = representation_modes(m["representation"])
    phase = op["quadrature"] == "fixed_phases"
    sub = t["request"].get("offgrid", 1)
    ne = len(p["energy_meV"])*sub
    _require(identical(t["model"], m) and nw <= nz == len(p["faces_nm"])-1
             and c["rings"] == nk == len(p["radial_weights"])
             and op["periods"] == c["bdd_periods"]
             and identical([a[k] for k in ("nz", "nk", "ne", "modes", "periods")],
                           [nz, nk, ne, nw, c["bdd_periods"]]), "modular discretization axes")
    channels = ["acoustic"]
    if m["lo"] != "off":
        channels.append("LO")
    channels.extend(key for key in ("impurity", "IFR", "alloy") if m[key.lower()])
    groups = {}
    for channel in channels:
        count = group_count(m, channel, nk)
        _require(1 <= count <= nk, "modular discretization group count")
        # Конец j-го блока равен floor(j*nk/count), в том числе для нечётного nk.
        groups[channel] = [(i*count+nk-1)//nk for i in range(1, nk+1)]
    if not m["impurity"]:
        ii = dict(rule="off")
    elif "impurity_pair_order" in m:
        ii = dict(rule="cell_pair", order=m["impurity_pair_order"])
    elif "impurity_angular_order" in m:
        ii = dict(rule="gauss_angle", order=m["impurity_angular_order"])
    else:
        ii = dict(rule="node", order=c["angles"])
    warnings = []
    if p.get("device") == "dupont-v843":
        if p["cells"] == [1, 2, 1, 1, 1, 2, 1, 2]:
            warnings.append("V843_BDD_11")
        if nk == 4:
            warnings.append("V843_K_4")
    if ii["rule"] == "node":
        warnings.append("impurity_forward_node")
    if m["covariance"] == "D":
        warnings.append("diagonal_source_covariance")
    la = p["acoustic"]
    acoustic = dict(model=m["la"], order=la["order"], angles=la["nangle"],
                    cutoff_meV=la["cutoff_meV"], vertex=la["vertex"],
                    sampling=t["request"].get("la_sampling", "inherited"),
                    phase=("overlap" if "phase_la" in op["rule"] else "aligned") if phase else "none")
    return dict(schema="qcl-modular-discretization/v1", diagnostic_only=True, grid_convergence="unverified",
                warnings=warnings, model=m["id"], representation=m["representation"],
                coordinates=nz, wannier_modes=nw, states_per_period=nw or nz,
                bloch_phases=op["phases"] if nw else 0, tails=op["tails"],
                bdd_periods=c["bdd_periods"], cells=p["cells"], layers=_layers(p),
                rings=nk, kmax_nm_inv=c["kmax_nm_inv"],
                radial_method=p["radial_method"], radial_rule=op.get("radial_rule", "nodes"),
                energy_centres=ne, lo_steps=p["lo_steps"], subcentres=sub,
                fixed_phase_nodes=len(op["rule"]["nodes"]) if phase else 0, energy_rule=op["quadrature"],
                covariance=m["covariance"], groups=groups, acoustic=acoustic, impurity=ii,
                lo_longitudinal="off" if m["lo"] == "off" else p["lo_longitudinal"],
                roughness=p["roughness"] if m["ifr"] else "off",
                reference_window=dict(modes=c["modes"], periods=c["periods"], base_rank=c["rank"]),
                lo_qz_axis_active=False, free_steps=t["request"].get("free", 1))


def verify_discretization(t):
    try:
        version = t["execution_route"]["discretization_version"]
        _require(identical(version, 1) and identical(t["discretization"], expected_discretization(t)),
                 "modular discretization disagrees with route")
    except (KeyError, TypeError, IndexError) as exc:
        raise ValueError("missing or malformed modular discretization") from exc
