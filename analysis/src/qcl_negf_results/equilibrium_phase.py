"""Replay signed quarter-steps at fixed spectral width and Hartree potential."""
from __future__ import annotations

from collections import defaultdict
from functools import lru_cache
import math

import numpy as np

from . import equilibrium as eq
from .equilibrium_field import _balance, _fold
from .equilibrium_sources import _pack, _unpack, source_moments
from .field_probe import _hat
from .free_tail import _LIMITS


_FILES = {-.25: "field_phase_minus_fresh", .25: "field_phase_plus_fresh"}
_REASONS = {"singular_gamma", "invalid_fraction", "singular_normalizer", "gamma_closure"}
_BLOCK = 32


def check_sample(row, p, *, weighted=False):
    """Both the quarter-step and quadrature contracts reject partial evidence."""
    eq._require(float(eq._values(row["seconds"], ())) >= 0, "field phase time")
    if row["status"] == "ok":
        return True
    keys = {"status", "reason", "ring", "index", "phase", "seconds"}
    if weighted:
        keys.add("weight")
    eq._require(row["status"] == "unresolved" and row["reason"] in _REASONS and set(row) == keys and
                type(row["ring"]) is int and 1 <= row["ring"] <= len(p["k_nm_inv"]) and
                type(row["index"]) is int and 1 <= row["index"] <= len(p["energy_meV"]), "field phase failure")
    return False


def phase_files(t):
    """Check optional metadata and name exactly the arrays owned by this diagnostic."""
    field, cfg, p = t["field"], t["configuration"], t["passport"]
    budget = t["environment"]["field_storage"]
    sizes = [budget.get(key, 0) for key in ("phase_dump", "phase_memory")]
    eq._require(("phase_dump" in budget) == ("phase_memory" in budget) and
                all(type(x) is int and x >= 0 for x in sizes), "field phase storage")
    if not cfg.get("field_phase_check", False):
        eq._require("phase_check" not in field and not any(sizes), "unexpected field phase data")
        return set()
    ne, nk = len(p["energy_meV"]), len(p["k_nm_inv"])
    size = 16*cfg["rank"]**2*ne*nk
    dump = 2*size
    if "field_quadrature" in cfg:
        from .equilibrium_quadrature import RULES
        dump += sum(2*order*size + 16*cfg["rank"]**2*nk for order, _ in RULES)
    eq._require(sizes[0] == dump and sizes[1] >= 12*size, "field phase storage")
    eq._require("phase_check" in field, "missing field phase data")
    data = field["phase_check"]
    eq._require(data["input_sha256"] == field["history"][-1]["input_sha256"] and
                data["physical_validation"] == "pending" and data["measure"] == field["measure"] and
                data["rule"] == "quarter_steps" and data["transport"] == "cubic_fermi", "field phase input")
    eq._same(data["kT"], eq._KB*p["lattice_K"]/(eq._E*p["E0_eV"]), "field phase kT")
    samples = data["samples"]
    eq._require(isinstance(samples, list) and len(samples) == 2 and
                {row["phase"] for row in samples} == _FILES.keys(), "field phase pair")
    files = set()
    for row in samples:
        if check_sample(row, p):
            files.add(_FILES[row["phase"]])
    eq._require(isinstance(data.get("files"), dict) and set(data["files"]) == files, "field phase files")
    return files


class _Unresolved(Exception):
    def __init__(self, reason, index):
        self.reason, self.index = reason, int(index)
        super().__init__(f"{reason} at knot {index}")


def _check(mask, reason, indices):
    if np.any(mask):
        raise _Unresolved(reason, indices[np.flatnonzero(mask)[0]]+1)


def _adjoint(a):
    return a.conj().swapaxes(-2, -1)


def _positive_eig(a, reason, indices):
    w, q = np.linalg.eigh((a+_adjoint(a))*.5)
    _check((w[:, -1] <= 0) | (w[:, 0] <= 64*eq._EPS*a.shape[-1]*w[:, -1]), reason, indices)
    return w, q


def _spectral(q, w):
    return (q*w[..., None, :]) @ _adjoint(q)


def _fractions(values, rank, indices):
    """Whiten both branches directly in the common orthonormal Γ frame."""
    branches = _unpack(values.transpose(2, 1, 0), rank)
    w, q = _positive_eig(branches.sum(axis=1), "singular_gamma", indices)
    t = q / np.sqrt(w[:, None, :])
    normed = _adjoint(t[:, None]) @ branches @ t[:, None]
    gap = np.linalg.matrix_norm(normed.sum(axis=1)-np.eye(rank))/math.sqrt(rank)
    f, v = np.linalg.eigh((normed+_adjoint(normed))*.5)
    _check((gap > 1e-10) | (f.min(axis=(1, 2)) < -1e-10) | (f.max(axis=(1, 2)) > 1+1e-10),
           "invalid_fraction", indices)
    return np.clip(f, 0., 1.), q[:, None] @ v, float(np.min(w[:, 0]/w[:, -1]))


def _shift_fraction(f, displacement):
    """Transport electrons and holes by opposite shifts of their log odds."""
    v = np.asarray([displacement, -displacement])[:, None]
    top = f*np.exp(np.minimum(0., -v))
    bottom = top + (1.-f)*np.exp(np.minimum(0., v))
    return np.divide(top, bottom, out=f.copy(), where=bottom != 0)


def _translated(values, rank, phase, de_over_kt, left):
    # left is the 0-based knot below the shifted energy. The outside
    # intervals have one nonzero contribution from a triangular taper.
    n = values.shape[2]
    offset = int(phase < 0)
    lo, hi = max(0, left[0]-1), min(n, left[-1]+3)
    f, v, ratio = _fractions(values[:, :, lo:hi], rank, np.arange(lo, hi))
    cubic = (left >= 1) & (left < n-2)
    indices = np.clip(left+int(phase < 0), 0, n-1)
    mix = np.zeros((len(left), 2, rank, rank), complex)
    gamma = np.zeros((len(left), rank**2))
    invalid = np.zeros(len(left), dtype=bool)
    nodes = (-1, 0, 1, 2)
    for z in nodes:
        inside = (left+z >= 0) & (left+z < n)
        linear = {0: (1-offset)-phase, 1: offset+phase}.get(z, 0.)
        lagrange = math.prod(((offset-j)+phase)/(z-j) for j in nodes if j != z)
        weights = np.where(cubic, lagrange, linear)*inside
        # A single outer contribution is normalized by its own sum.
        # Keep the taper in Γ but cancel its scalar from the fractions.
        weights = np.where(((left == -1) & (z == 1)) | ((left == n-1) & (z == 0)), 1., weights)
        knot = np.clip(left+z, lo, hi-1)
        if linear:
            gamma += (linear*inside[:, None])*values[:, :, knot].sum(axis=1).T
        prob = _shift_fraction(f[knot-lo], ((offset-z)+phase)*de_over_kt)
        basis = v[knot-lo]
        transported = _spectral(basis, prob)
        # A fraction rounded to 1 can lose its complement when the
        # opposite branch grows exponentially. Test before normalization.
        loss = np.linalg.matrix_norm(transported.sum(axis=1)-np.eye(rank))/math.sqrt(rank)
        invalid |= (weights != 0) & (loss > 1e-10)
        transported[cubic] = _spectral(basis[cubic], np.sqrt(prob[cubic]))
        mix += weights[:, None, None, None]*transported
    _check(invalid, "invalid_fraction", indices)
    mix[cubic] = mix[cubic] @ _adjoint(mix[cubic])
    width = _unpack(gamma, rank)
    a, q = _positive_eig(width, "singular_gamma", indices)
    b, u = _positive_eig(mix.sum(axis=1), "singular_normalizer", indices)
    y = _spectral(q, np.sqrt(a)) @ _spectral(u, 1/np.sqrt(b))
    result = y[:, None] @ mix @ _adjoint(y[:, None])
    loss = np.linalg.matrix_norm(result.sum(axis=1)-width)/np.linalg.matrix_norm(width)
    _check(loss > 1e-10, "gamma_closure", indices)
    return _pack(result).transpose(2, 1, 0), gamma.T, ratio, float(np.max(loss))


@lru_cache(maxsize=2)
def _pv_kernel(n, phase, pad):
    m = n+2*pad
    lag = np.r_[np.arange(m), np.arange(-n, 0)] - pad + phase
    return np.fft.rfft(_hat(lag).real)


def _dispersion(gamma, phase, pad):
    """Rectangular Toeplitz PV for unchanged source widths, also beyond both tapers."""
    n = gamma.shape[1]
    m = n+2*pad
    transform = _pv_kernel(n, phase, pad)
    return np.fft.irfft(transform*np.fft.rfft(gamma, m+n), m+n)[:, :m]


def _ring_table(values, phase, pad, de_over_kt):
    """Hold only one ring of translated packed matrices and short dense strips."""
    count, _, n = values.shape
    rank = math.isqrt(count)
    table = np.zeros((count, 4, n+2*pad))
    for start in range(0, count, _BLOCK):
        sl = slice(start, start+_BLOCK)
        table[sl, 3] = _dispersion(values[sl].sum(axis=1), phase, pad)
    ratio, gap = 1., 0.
    for start in range(-1, n, _BLOCK):
        left = np.arange(start, min(n, start+_BLOCK))
        pair, gamma, floor, loss = _translated(values, rank, phase, de_over_kt, left)
        ratio, gap = min(ratio, floor), max(gap, loss)
        indices = left + int(phase < 0) + pad
        valid = (indices >= 0) & (indices < n+2*pad)
        table[:, :2, indices[valid]] = pair[:, :, valid]
        table[:, 2, indices[valid]] = gamma[:, valid]
    return table, ratio, gap


def _sources(stats, used, fresh, occ, weight, energy, scale, unit, *, locations=None,
             sample=None, ring=None, start=None):
    """Accumulate the two moments, traces and symmetric weighted residuals."""
    count, _, n = used.shape
    rank = math.isqrt(count)
    fro = np.where(np.arange(count) < rank, 1., 2.)
    for i, a in enumerate((used, fresh)):
        moments = source_moments(a[..., None, None], occ[..., None], weights=np.full((n, 1), weight),
                                 energy_e0=energy, current_scale=scale, energy_scale_eV=unit)
        for key, value in moments.items():
            if key.startswith("roundoff_"):
                # Recover the uncancelled majorant from this block. A common
                # bound below accounts for the independent off-grid solves.
                stats[i][key] += value[0]/(32*eq._EPS*(count+n+1))
            else:
                stats[i][key] += value[0]
        stats[i]["trace"][:2] += weight*a[:rank].sum(axis=(0, 2))
    for j in range(3):
        x, y = (a[:, j] if j < 2 else a.sum(axis=1) for a in (used, fresh))
        # A hole or electron branch can be small enough to underflow if
        # squared before normalization. Rescale prior blocks as needed.
        prior = stats[3][j]
        peak = max(prior, float(np.max(abs(x))), float(np.max(abs(y))))
        if peak == 0:
            continue
        if peak > prior:
            stats[2][j] *= (prior/peak)**2
            stats[3][j] = peak
        pieces = np.empty((n, 3)) if locations is not None else None
        for i, diff in enumerate((x-y, x, y)):
            scaled = diff/peak
            stats[2][j, i] += weight*np.einsum("ie,ie,i->", scaled, scaled, fro)
            if pieces is not None:
                pieces[:, i] = weight*np.einsum("ie,ie,i->e", scaled, scaled, fro)
        if locations is not None:
            locations.add(j, sample["phase"], sample["weight"], ring, start, peak, pieces)


def _moments(stats, row, tol):
    result = {}
    for i, name in enumerate(("used", "fresh")):
        sums = stats[i]
        sums["trace"][2] = sums["trace"][:2].sum()
        key = name+"_trace_n_p_gamma"
        eq._same(row[key], sums["trace"], "field phase "+key, rtol=tol)
        result[key] = sums["trace"].tolist()
        for unit, kind in (("A_cm2", "collision"), ("W_cm2", "power")):
            signed = ("collision" if kind == "collision" else "power_to_electrons")+"_"+unit
            absolute = "absolute_"+kind+"_integral_"+unit
            eps = tol*sums["roundoff_"+unit]
            eq._same(math.fsum(row[name][signed]), sums[signed], "field phase "+name+" "+signed, atol=eps)
            norm = math.fsum(row[name][absolute])
            # Only the total fresh pair is exported. Its L1 integral may
            # be smaller than the sum over the five separate channels.
            eq._require(norm+eps >= sums[absolute] and (i == 1 or abs(norm-sums[absolute]) <= eps),
                        "field phase "+name+" "+absolute)
            result[name+"_"+unit] = float(sums[signed])
    diff, used, fresh = stats[2].T
    den = np.maximum(used, fresh)
    residual = np.sqrt(np.divide(diff, den, out=np.zeros_like(diff), where=den > 0))
    eq._same(row["r_source_n_p_gamma"], residual, "field phase source residual", atol=tol)
    result["r_source_n_p_gamma"] = residual.tolist()
    return result


def _contrast(p, node, profile, current, signed, balance):
    """Signed change on a fixed input. Two shifted sums do not bound an integral."""
    donor = p["sheet_cm2"]*p["L0_m"]**2*1e4
    mean = eq._current_profile({"current_A_cm2": current}, p["faces_nm"])["mean_current_A_cm2"]
    base = eq._current_profile(node, p["faces_nm"])["mean_current_A_cm2"]
    diff = profile-node["profile"]
    return {"entry_current_A_cm2": float(current[0]), "mean_current_A_cm2": mean,
            "signed_charge_fraction": signed, "delta_from_node": {
                "charge_fraction": math.fsum(diff)/donor, "profile_L1_fraction": math.fsum(abs(diff))/donor,
                "mean_current_A_cm2": mean-base,
                "max_abs_current_change_A_cm2": float(max(abs(current-node["current_A_cm2"]))),
                "fresh_balance_W_cm2": balance["fresh_balance_W_cm2"]-node["balance"]["field_plus_fresh_W_cm2"]}}


def _replay(row, p, field, applied, fresh, *, de, wk, overlap, bases, phi, hops, h, hartree, scale,
            integral=None):
    phase = row["phase"]
    unit, stride = p["E0_eV"], field["stride"]
    energy = eq._values(p["energy_meV"])*1e-3/unit + phase*de
    ne, nk, nz = len(energy), len(wk), len(phi)-2
    periods, rank, nm = bases.shape
    pad = (periods//2)*abs(stride)
    eq._require(type(row["voltage_cells"]) is int and row["voltage_cells"] == stride and
                type(row["lo_cells"]) is int and row["lo_cells"] == p["lo_steps"], "field phase shifts")
    eq._same(row["energy"], energy, "field phase energies", atol=64*eq._EPS*max(abs(energy)))
    shifted = {**p, "energy_meV": energy*unit*1e3}
    balance = _balance(row, shifted, field["voltage_V"], stride, phase=True)
    center = bases[periods//2]
    metric = center @ np.linalg.solve(overlap, _adjoint(center))
    stats = (defaultdict(float, trace=np.zeros(3)), defaultdict(float, trace=np.zeros(3)),
             np.zeros((3, 3)), np.zeros(3))
    profile, current, flux = np.zeros(nz), np.zeros(nz+1), np.zeros(nz+1)
    seam = np.zeros((2, ne))
    j_scale, f_scale = np.zeros(nz+1), np.zeros(nz+1)
    identity, floor = np.zeros(2), np.full(3, np.inf)
    spectral = np.zeros(nk)
    gap = dyson = condition = projected = 0.
    ratio = 1.
    for k in range(nk):
        table, minimum, loss = _ring_table(applied[:, :, :, k].sum(axis=-1), phase, pad,
                                            de/field["phase_check"]["kT"])
        ratio, gap = min(minimum, ratio), max(loss, gap)
        spectral_mass = np.zeros_like(metric, dtype=complex)
        weight = p["spin"]*de*wk[k]/(2*np.pi)
        for start in range(0, ne, _BLOCK):
            stop = min(start+_BLOCK, ne)
            sl = slice(start, stop)
            sn, sp, gamma, pv = _fold(table, bases, stride, start, stop)
            d = energy[sl, None, None]*overlap - (h[:, :, k]+hartree) - pv + .5j*gamma
            r = np.linalg.inv(d)
            condition = max(condition, float(np.max(np.linalg.matrix_norm(r)*np.linalg.matrix_norm(d))))
            dyson = max(dyson, float(np.max(np.linalg.matrix_norm(d@r-np.eye(nm))))/math.sqrt(nm))
            ell, hole = (r @ x @ _adjoint(r) for x in (sn, sp))
            product = phi @ ell
            profile += weight*np.einsum("eij,ij->i", product[:, 1:-1], phi[1:-1].conj()).real
            bond = np.einsum("eij,ij->ei", product[:, 1:], phi[:-1].conj()).imag
            j = (-2*weight*scale*hops[:, k])*bond
            current += j.sum(axis=0)
            flux += (energy[sl]*unit) @ j
            seam[:, sl] += j[:, [0, -1]].T
            outer = np.einsum("eij,ij->ei", abs(phi[1:]) @ abs(ell), abs(phi[:-1]))
            outer *= 2*weight*scale*abs(hops[:, k])
            j_scale += outer.sum(axis=0)
            f_scale += abs(energy[sl]*unit) @ outer
            # Integrate A from the unmodified linear width, independently
            # of the transported electron and hole fractions.
            response = center @ r
            local = (center @ ell @ _adjoint(center), center @ hole @ _adjoint(center),
                     response @ gamma @ _adjoint(response))
            projected += weight*np.trace(local[0], axis1=-2, axis2=-1).real.sum()
            for i, a in enumerate(local):
                w = np.linalg.eigvalsh(a, UPLO="U")
                radius = np.max(abs(w), axis=1)
                rel = np.divide(w[:, 0], radius, out=np.zeros_like(radius), where=radius > 0)
                floor[i] = min(floor[i], float(min(rel)))
            spectral_mass += local[2].sum(axis=0)*de/(2*np.pi)
            jump = center @ (1j*(r-_adjoint(r))) @ _adjoint(center)
            identity += weight*np.array([np.sum(abs(local[0]+local[1]-jump)**2), np.sum(abs(jump)**2)])
            occ = _pack(np.stack(local[:2], axis=1)).transpose(2, 1, 0)
            _sources(stats, table[:, :2, pad+start:pad+stop], eq._values(fresh[:, :, sl, k]),
                     occ, weight, energy[sl], scale, unit,
                     locations=integral.locations if integral is not None else None,
                     sample=row, ring=k, start=start)
        spectral[k] = np.linalg.norm(spectral_mass-metric)/np.linalg.norm(metric)
        if integral is not None:
            integral.spectrum[k] += row["weight"]*spectral_mass
        del table
    # Numerical consistency only. The physical limits on charge, powers
    # and residuals are not relaxation parameters for this independent replay.
    tol = 64*eq._EPS*(ne*nk + nm + rank/np.sqrt(ratio) + condition)
    r_identity = math.sqrt(identity[0]/max(identity[1], np.finfo(float).tiny))
    sheet = math.fsum(profile)/(p["L0_m"]**2 * 1e4)
    signed = sheet/p["sheet_cm2"]-1
    eq._same(row["profile"], profile, "field phase profile", atol=tol*max(abs(profile)))
    eq._same(row["raw_sheet_cm2"], sheet, "field phase sheet", rtol=tol)
    eq._same(row["projected_sheet_cm2"], projected/(p["L0_m"]**2 * 1e4), "field phase projection", rtol=tol)
    eq._same(row["r_number"], abs(signed), "field phase charge", atol=tol, rtol=tol)
    eq._same(row["current_A_cm2"], current, "field phase currents", atol=tol*j_scale)
    eq._same(row["energy_flux_W_cm2"], flux, "field phase flux", atol=tol*f_scale)
    eq._same(row["seam_bins_A_cm2"], seam, "field phase seams", atol=tol*j_scale[[0, -1], None])
    eq._same(row["min_psd_relative_L_U_A"], floor, "field phase PSD", atol=tol)
    eq._same(row["spectral_error_by_ring"], spectral, "field phase spectrum", atol=tol, rtol=tol)
    eq._same(row["min_gamma_ratio"], ratio, "field phase width condition", atol=64*rank*eq._EPS)
    eq._require(0 <= float(eq._values(row["max_gamma_error"], ())) <= 1e-10, "field phase width closure")
    for name, value in (("r_dyson", dyson), ("r_identity", r_identity)):
        eq._require(float(eq._values(row[name], ())) >= 0, "field phase "+name)
        eq._same(row[name], value, "field phase "+name, atol=tol)
    moments = _moments(stats, row, tol)
    if integral is not None:
        integral.add_sources(row["weight"], stats[2], stats[3])
    gauss = eq._gauss_flux(p, field["hartree_meV"], profile)
    comparison = _contrast(p, field["history"][-1], profile, current, signed, balance)
    return {"phase": phase, "status": "ok", "seconds": row["seconds"], "raw_sheet_cm2": sheet,
            "projected_sheet_cm2": float(projected/(p["L0_m"]**2 * 1e4)),
            "r_number": abs(signed), "r_P": gauss["r_P"], "profile": profile.tolist(),
            "current_A_cm2": current.tolist(), "energy_flux_W_cm2": flux.tolist(),
            "r_dyson": dyson, "r_identity": r_identity, "min_psd_relative_L_U_A": floor.tolist(),
            "spectral_error_by_ring": spectral.tolist(), "min_gamma_ratio": ratio, "max_gamma_error": gap,
            "producer_max_gamma_error": row["max_gamma_error"],
            "balance": balance, "replay_tolerance": float(tol), **moments, **comparison}


def verify_sample(root, t, data, row, name, applied, geometry, *, integral=None):
    """Release the memory map for one shifted source before reading the next."""
    field, p = t["field"], t["passport"]
    if row["status"] == "unresolved":
        # A failed producer probe is never silently replaced by a
        # successful replay from a differently conditioned decomposition.
        k = row["ring"]-1
        pad = (len(geometry["bases"])//2)*abs(field["stride"])
        reproduced = False
        try:
            _ring_table(applied[:, :, :, k].sum(axis=-1), row["phase"], pad, geometry["de"]/data["kT"])
        except _Unresolved as error:
            reproduced = (error.reason, error.index) == (row["reason"], row["index"])
        return {**row, "failure_reproduced": reproduced}
    meta = {"mode_files": data["files"], "mode_endian": t["mode_endian"]}
    fresh = eq._read_modes(root, meta, name, applied.shape[:-1], real=True)
    try:
        result = _replay(row, p, field, applied, fresh, integral=integral, **geometry)
        return {**result, "fresh_sha256": meta["mode_files"][name]["sha256"]}
    except _Unresolved as error:
        raise ValueError(f"unresolved field phase replay {error}") from error


def source_screen(samples):
    """Apply the same kinetic tolerance to either two probes or two integrated rules."""
    ok = [s for s in samples if s["status"] == "ok"]
    maximum = max((max(s["r_source_n_p_gamma"]) for s in ok), default=None)
    limit = _LIMITS["r_Sigma"]
    status = ("unresolved" if len(ok) != 2 else
              "mismatch" if maximum > limit else "within_limit")
    return {"source_status": status, "source_limit": limit, "max_source_residual": maximum}


def verify_phase_check(root, t, applied, **geometry):
    """Audit the diagnostic separately from the free trajectory. No shifted source becomes a new input."""
    data = t["field"]["phase_check"]
    samples = [verify_sample(root, t, data, row, _FILES[row["phase"]], applied, geometry)
               for row in data["samples"]]
    return {"rule": data["rule"], "transport": data["transport"], "input_sha256": data["input_sha256"],
            **source_screen(samples),
            "measure": data["measure"], "kT": data["kT"], "samples": samples,
            "physical_validation": "pending", "coverage": "partial",
            "unverified": ["individual_fresh_channels", "fresh_collision_kernel_replay",
                           "continuous_integrals", "phase_convergence"]}
