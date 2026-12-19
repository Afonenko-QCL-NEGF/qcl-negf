"""Reconstruct the last kinetic step and both scattering balances from raw sources."""
from __future__ import annotations

import math

import numpy as np

from .equilibrium_pv import check_retarded_residuals, hat_pv
from .source_residuals import source_alignment, source_residuals


def _unpack(block, rank):
    """(...,r²) → (...,r,r). Julia enumerates upper entries by column."""
    out = np.empty((*block.shape[:-1], rank, rank), complex)
    diagonal = np.arange(rank)
    out[..., diagonal, diagonal] = block[..., :rank]
    col, row = np.tril_indices(rank, -1)
    upper = block[..., rank::2] + 1j*block[..., rank+1::2]
    out[..., row, col] = upper
    out[..., col, row] = upper.conj()
    return out


def _pack(matrix):
    rank = matrix.shape[-1]
    out = np.empty((*matrix.shape[:-2], rank**2))
    out[..., :rank] = matrix.diagonal(axis1=-2, axis2=-1).real
    col, row = np.tril_indices(rank, -1)
    upper = matrix[..., row, col]
    out[..., rank::2] = upper.real
    out[..., rank+1::2] = upper.imag
    return out


def source_moments(sources, occupation, *, weights, energy_e0, current_scale, energy_scale_eV):
    """Signed Tr(Sn U − Sp L) and its energy moment per channel, with spin in weights."""
    count, sides, ne, nk, channels = sources.shape
    rank = math.isqrt(count)
    w, energy = np.asarray(weights), np.asarray(energy_e0)
    if (rank**2 != count or sides != 2 or min(sources.shape) < 1
            or occupation.shape != sources.shape[:-1] or w.shape != (ne, nk) or energy.shape != (ne,)
            or sources.dtype.kind != "f" or occupation.dtype.kind != "f"
            or not np.all(np.isfinite(w) & (w > 0)) or not np.isfinite(energy).all()
            or not all(math.isfinite(x) and x > 0 for x in (current_scale, energy_scale_eV))):
        raise ValueError("invalid source moment axes, scale or measure")
    fro = np.where(np.arange(count) < rank, 1., 2.)
    sums = np.zeros((6, channels))
    for k in range(nk):
        for start in range(0, ne, 128):
            sl = slice(start, start+128)
            sx, occ = sources[:, :, sl, k, :], occupation[:, :, sl, k]
            scale = w[sl, k, None]*current_scale
            # Absolute products also bound cancellation inside each trace.
            products = np.einsum("ibec,ibe,i->bec", sx, occ[:, ::-1], fro)
            majorant = np.einsum("ibec,ibe,i->ec", abs(sx), abs(occ[:, ::-1]), fro)*scale
            flow = (products[0]-products[1])*scale
            voltage = energy[sl, None]*energy_scale_eV
            power = voltage*flow
            for dest, values in zip(sums, (flow, power, abs(flow), abs(power), majorant,
                                          abs(voltage)*majorant), strict=True):
                dest += values.sum(axis=0)
    if not np.isfinite(sums).all():
        raise ValueError("nonfinite collision moment")
    # Allow for differences in the projected occupation, the packed inner
    # products and the two reduction orders. This is a replay tolerance.
    eps = 32*np.finfo(float).eps*(ne*nk + count + 1)
    return {"collision_A_cm2": sums[0].tolist(), "power_to_electrons_W_cm2": sums[1].tolist(),
            "absolute_collision_integral_A_cm2": sums[2].tolist(),
            "absolute_power_integral_W_cm2": sums[3].tolist(),
            "roundoff_A_cm2": (eps*sums[4]).tolist(), "roundoff_W_cm2": (eps*sums[5]).tolist()}


def check_source_moments(measured, reported):
    for unit, names in (("A_cm2", ("collision", "absolute_collision_integral")),
                        ("W_cm2", ("power_to_electrons", "absolute_power_integral"))):
        bound = np.asarray(measured["roundoff_"+unit])
        for name in names:
            key = name+"_"+unit
            data = np.asarray(reported[key])
            if (data.shape != bound.shape or data.dtype.kind not in "iuf"
                    or not np.all(abs(data-measured[key]) <= bound)):
                raise ValueError("inconsistent source moment "+key)


def check_source_residuals(applied, fresh, *, energy_meV, k_nm_inv, energy_weights,
                           radial_weights, labels, reported):
    """Verify both kinetic columns and locate independent broadening changes."""
    from .source_residuals import source_broadening

    reference = np.asarray(reported)
    if (applied.ndim != 5 or applied.shape != fresh.shape or applied.shape[-1] != len(labels)
            or reference.shape != (len(labels), 3) or reference.dtype.kind not in "iuf"
            or not np.isfinite(reference).all() or np.any(reference < 0)):
        raise ValueError("invalid source residual axes")
    axes = dict(energy_meV=energy_meV, k_nm_inv=k_nm_inv, energy_weights=energy_weights,
                radial_weights=radial_weights)
    results = {}
    for i, label in enumerate(labels):
        x, y = applied[..., i], fresh[..., i]
        parts = source_residuals(x, y, **axes)
        # Column 0 also includes dispersion and is checked separately.
        parts["Gamma"] = source_broadening(x, y, **axes)
        results[label] = {}
        for side, part in parts.items():
            if side in ("Sn", "Sp"):
                column = 1 if side == "Sn" else 2
                ratio = part.norm/max(part.fresh_norm, 1e-150)
                if not math.isclose(ratio, reference[i, column], rel_tol=2e-10, abs_tol=1e-14):
                    raise ValueError(f"inconsistent source residual {label} {side}")
            peak = None
            if len(part.indices):
                e, k = map(int, part.indices[0])
                peak = {"energy_index": e, "ring_index": k, "energy_meV": float(energy_meV[e]),
                        "k_nm_inv": float(k_nm_inv[k]), "fraction": float(part.fraction[e, k]),
                        "alignment": source_alignment(x, y, part.indices[:1])[0]}
            results[label][side] = {"relative": part.relative, "norm": part.norm, "peak": peak,
                                    "nodes_for_90_percent": len(part.indices),
                                    "covered_fraction": part.covered_fraction}
    return results


def _fold(source, bases, overlap, regulator):
    """Include the contribution from every period in the nonorthogonal mode basis."""
    result = regulator*overlap
    for b in bases:
        result = result + b.conj().T @ source @ b
    return result


def _ratios(squares):
    return np.sqrt(squares[:, 0]/np.maximum(squares[:, 1], np.finfo(float).tiny))


def replay_sources(applied, fresh, *, fields, modes, q, report, h0, weights_e, weights_k,
                   occupied, vacant, current_scale):
    """Use the archived retarded Green matrix and both independent source pairs.

    The applied pair must reproduce the archived L and U. The fresh pair
    yields a new local lesser matrix on that R, hence the reported r_K.
    No Fermi replacement is made for an occupation. Fermi factors are
    present only in the separate regulator reservoir when eta is nonzero.
    """
    cfg, p, row = report["configuration"], report["passport"], report["free"][-1]
    energy = np.array(p["energy_meV"])*1e-3/p["E0_eV"]
    eta = cfg["eta_meV"]*1e-3/p["E0_eV"]
    axes = dict(energy_weights=weights_e, radial_weights=weights_k, reported=row["r_sigma_R_L_U"])
    residuals = check_source_residuals(applied, fresh, energy_meV=p["energy_meV"],
                                       k_nm_inv=p["k_nm_inv"], labels=report["channels"], **axes)
    retarded = check_retarded_residuals(applied, fresh, **axes)
    rank = cfg["rank"]
    overlap = modes.conj().T @ modes
    bases = q.conj().T @ modes.reshape(cfg["periods"], len(q), -1)
    center = bases[len(bases)//2]
    nm = len(overlap)
    u = np.tile(np.asarray(report["hartree_meV"])*1e-3/p["E0_eV"], cfg["periods"])
    hartree = modes.conj().T @ (u[:, None]*modes)
    dyson = bound = 0.
    eps = np.finfo(float).eps
    accum = np.zeros((3, 2))
    totals = {"used": {}, "fresh": {}}
    for k, radial in enumerate(weights_k):
        # All five channels share the uniform measure, zero anchor and
        # triangular tapers. The regulator belongs to the metric term.
        gamma = applied[:, :, :, k, :].sum(axis=(1, 3))
        pv = hat_pv(gamma)
        h = h0[:, :, k]+hartree
        for start in range(0, len(energy), 32):
            sl = slice(start, start+32)
            l, u, _, r = (x[:, :, sl, k].transpose(2, 0, 1) for x in fields)
            radj = r.conj().transpose(0, 2, 1)
            sigma = _unpack(pv[:, sl].T, rank) - .5j*_unpack(gamma[:, sl].T, rank)
            folded = _fold(sigma, bases, overlap, 0.)
            operator = (energy[sl, None, None]+1j*eta)*overlap - h - folded
            residual = np.linalg.matrix_norm(operator @ r - np.eye(nm))/math.sqrt(nm)
            # Different PV reduction orders are amplified near a sharp pole.
            scale = np.linalg.matrix_norm(operator) + np.linalg.matrix_norm(folded) + 1
            dyson = max(dyson, float(np.max(residual)))
            bound = max(bound, float(np.max(scale*np.linalg.matrix_norm(r))))
            if not np.isfinite(residual).all() or not np.isfinite(bound):
                raise ValueError("nonfinite thermal Dyson reconstruction")
            used = applied[:, :, sl, k:k+1]
            new = fresh[:, :, sl, k:k+1]
            weights = radial*weights_e[sl]
            pairs = []
            for idx, (reference, factor) in enumerate(((l, occupied), (u, vacant))):
                source = _unpack(used[:, idx, :, 0].sum(-1).T, rank)
                induced = r @ _fold(source, bases, overlap, 2*eta*factor[sl]) @ radj
                local = center @ reference @ center.conj().T
                pairs.append(_pack(local))
                for j, v in enumerate((induced-reference, reference)):
                    accum[idx, j] += weights @ np.sum(abs(v)**2, axis=(-2, -1))
                if idx == 0:
                    replacement = _unpack(new[:, 0, :, 0].sum(-1).T, rank)
                    trial = r @ _fold(replacement, bases, overlap, 2*eta*factor[sl]) @ radj
                    for j, v in enumerate((center @ trial @ center.conj().T-local, local)):
                        accum[2, j] += weights @ np.sum(abs(v)**2, axis=(-2, -1))
            occurrence = np.stack(pairs, axis=1).transpose(2, 1, 0)[..., None]
            for name, stream in (("used", used), ("fresh", new)):
                data = source_moments(stream, occurrence, weights=weights[:, None], energy_e0=energy[sl],
                                      current_scale=current_scale, energy_scale_eV=p["E0_eV"])
                for key, value in data.items():
                    # The reduction over all chunks spans ne*nk energy-ring pairs.
                    if key.startswith("roundoff"):
                        value = np.asarray(value)*(1+rank**2+len(energy)*len(weights_k))/(1+rank**2+len(weights))
                    totals[name][key] = totals[name].get(key, 0.) + np.asarray(value)
    dl, du, rk = _ratios(accum)
    if not max(dl, du) <= 1e-10 or not np.isfinite(accum).all():
        raise ValueError("applied source does not reproduce L and U")
    if not math.isclose(rk, row["r_K"], abs_tol=1e-11, rel_tol=1e-10):
        raise ValueError("fresh source does not reproduce r_K")
    dyson_tol = 64*eps*(len(energy)+nm+rank*cfg["periods"])*bound
    if not math.isclose(dyson, row["r_dyson"], rel_tol=128*eps, abs_tol=dyson_tol):
        raise ValueError("thermal Dyson residual")
    for name, values in totals.items():
        check_source_moments(values, row[name])
    probe = None
    if eta == 0:
        from .field_probe import probe_field_spectrum
        probe = probe_field_spectrum(
            state_sha256=report["mode_files"]["source_used"]["sha256"],
            energies_meV=p["energy_meV"], k_nm_inv=p["k_nm_inv"], e0_eV=p["E0_eV"],
            stride=0, overlap=overlap, bases=bases, hamiltonian=h0, hartree=hartree,
            applied=applied, saved_r=fields[3], spectral_errors=row["spectral_error_by_ring"])
    return {"residuals": residuals, "retarded_residuals": retarded,
            "r_dyson": dyson, "dyson_replay_tolerance": dyson_tol, "spectral_probe": probe,
            "applied_relative": float(max(dl, du)), "r_K": float(rk),
            "moments": {name: {k: v.tolist() for k, v in x.items()} for name, x in totals.items()}}
