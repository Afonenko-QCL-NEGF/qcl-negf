"""Bounded off-grid spectrum diagnostic for one verified step, including zero field."""
from __future__ import annotations

import numpy as np

from .equilibrium_sources import _unpack
from .spectral_probe import probe_spectral_cell


_RADIUS = 5
_MAX_SAMPLES = 768  # one anchor, six complex samples, 396 real, then local splits
_REFERENCE_RESERVE = 1e-10
_EPS = np.finfo(float).eps


class _Unavailable(Exception):
    """A local probe cannot decide. Leave the preceding field audit intact."""


def _hat(z):
    """Cauchy transform of (1−|x|)₊ dx/(2π), or its upper boundary value."""
    near = abs(z) < 3.5
    u = z[near]
    out = np.empty(z.shape, complex)
    if np.iscomplexobj(z):
        if np.any(z.imag <= 0):
            raise ValueError("expected upper half-plane")
        out[near] = (u+1)*np.log(u+1) + (u-1)*np.log(u-1) - 2*u*np.log(u)
    else:
        def primitive(v):
            return v*np.log(np.where(v == 0, 1., abs(v)))

        out[near] = (primitive(u+1) + primitive(u-1) - 2*primitive(u)
                     - 1j*np.pi*np.maximum(0., 1-abs(u)))
    # Avoid cancellation of the second difference at large separations.
    r = 1/z[~near]
    moments = [2/((2*j+1)*(2*j+2)) for j in range(18)]
    out[~near] = r*np.polynomial.polynomial.polyval(r*r, moments)
    return out/(2*np.pi)


def _projection(overlap, center, report):
    # M = B S⁻¹ B† = U diag(s²) U†. On its support, diag(1/s) U† B
    # equals V† L† for S=L L†. No inverse of the singular local M is needed.
    L = np.linalg.cholesky(overlap)
    _, s, vh = np.linalg.svd(np.linalg.solve(L, center.conj().T).conj().T, full_matrices=False)
    rank = int(np.count_nonzero(s > max(1., s[0])*np.sqrt(_EPS)))
    report.update(local_rank=len(center), metric_rank=rank, metric_nullity=len(center)-rank,
                  metric_scope="retained_support" if rank < len(center) else "full_local")
    if rank != len(s):
        raise _Unavailable("ill_conditioned_metric")
    projection = vh@L.conj().T
    test = projection@np.linalg.solve(overlap, projection.conj().T)
    if np.linalg.norm(test-np.eye(rank)) > 1e-10:
        raise _Unavailable("metric_normalization")
    return projection, L, s


def _fold_width(applied, k, bases, stride, pad):
    # Γ at local knot j enters the central operator at j−offset*stride.
    # Keep translated knots outside the observed band for the real PV tails.
    ne, rank, nm = applied.shape[2], bases.shape[1], bases.shape[2]
    folded = np.zeros((ne+2*pad, nm, nm), complex)
    for start in range(0, ne, 32):
        packed = applied[:, :, start:start+32, k, :].sum(axis=(1, 3)).T
        gamma = _unpack(packed, rank)
        eig = np.linalg.eigvalsh(gamma)
        if np.any(eig[:, 0] < -128*rank*_EPS*np.max(abs(eig), axis=1)):
            raise _Unavailable("nonpassive_width")
        for offset, basis in enumerate(bases, -(len(bases)//2)):
            left = start+pad-offset*stride
            folded[left:left+len(gamma)] += basis.conj().T@gamma@basis
    return folded.reshape(len(folded), -1)


def probe_field_spectrum(*, state_sha256, energies_meV, k_nm_inv, e0_eV, stride, overlap,
                         bases, hamiltonian, hartree, applied, saved_r, spectral_errors) -> dict:
    """Replay one suspect cell of one ring, keeping all reported observables unchanged.

    Called after verification of the mode files, fixed field, input hash, uniform
    grid, zero regulator, zero anchor and nodal Dyson equations. The diagnostic
    uses the applied source pair, both triangular tapers and every period shift.
    At equilibrium stride=0 places all periods on the same energy axis.
    The largest interior second difference of the mean complex trace selects
    the cell. Re G can vary even when an isolated pole leaves zero nodal A.
    Edges and all other centers remain unassessed. A structural null space
    is reported explicitly. Additional loss of rank stops the probe.
    """
    report = dict(state_sha256=state_sha256, status="inconclusive", coverage="partial",
                  physical_validation="pending", physical_totals_changed=False, direct_control_required=True,
                  selection="max_interior_retarded_trace_curvature", sample_limit=_MAX_SAMPLES,
                  samples=0, linear_residual=0.)
    try:
        grid = np.asarray(energies_meV, dtype=float)
        ne, nk = len(grid), len(k_nm_inv)
        periods, rank, nm = bases.shape
        unit = 1000.*e0_eV
        if (min(ne, nk, periods, rank, nm) < 1 or periods % 2 != 1
                or not np.isfinite(unit) or unit <= 0 or grid.shape != (ne,)
                or type(stride) is not int or abs(stride) >= ne
                or overlap.shape != hartree.shape or hartree.shape != (nm, nm)
                or hamiltonian.shape != (nm, nm, nk) or saved_r.shape != (nm, nm, ne, nk)
                or applied.shape != (rank*rank, 2, ne, nk, 5) or len(spectral_errors) != nk):
            raise _Unavailable("incompatible_field_axes")
        if ne < 2*_RADIUS+1:
            raise _Unavailable("insufficient_interior")
        pad = (periods//2)*abs(stride)
        # Bound both the extra dense table and the work of the one-ring replay.
        if (max(periods, rank, nm) > 64 or ne+2*pad > 8192 or (ne+2*pad)*nm**2 > 4_000_000
                or saved_r.size > 64_000_000 or ne*nk > 1_000_000
                or ne*(periods*rank*nm*(rank+nm)+rank**3) > 1_000_000_000):
            raise _Unavailable("matrix_budget")
        width = (grid[-1]-grid[0])/(ne-1)
        if (not np.isfinite(grid).all() or not np.isfinite(width) or width <= 0
                or np.any(np.diff(grid) <= 0)
                or np.max(abs(np.diff(grid)-width)) > 64*_EPS*np.max(abs(grid))):
            raise _Unavailable("nonuniform_energy")
        if not np.isfinite(k_nm_inv).all() or not np.isfinite(spectral_errors).all():
            raise _Unavailable("nonfinite_ring")
        T, L, s = _projection(overlap, bases[periods//2], report)
        trace = np.einsum("ij,jiek->ek", T.conj().T@T, saved_r)
        curvature = abs(np.diff(trace, n=2, axis=0))*(width/(unit*len(T)))
        interior = curvature[_RADIUS-1:ne-_RADIUS-1]
        if not np.isfinite(interior).all():
            raise _Unavailable("nonfinite_trace")
        i, k = map(int, np.unravel_index(np.argmax(interior), interior.shape))
        cell = i+_RADIUS
        report.update(cell=cell, center_meV=float(grid[cell]), ring=k, k_nm_inv=float(k_nm_inv[k]),
                      curvature=float(interior[i, k]), eligible_cells=int(interior.size),
                      total_cells=ne*nk, nodal_spectral_error=float(spectral_errors[k]))
        H = hamiltonian[:, :, k]+hartree
        if np.linalg.norm(H-H.conj().T) > 1e-10*max(1., np.linalg.norm(H)):
            raise _Unavailable("nonhermitian_hamiltonian")
        packed = _fold_width(applied, k, bases, stride, pad)
        knots = np.arange(-pad, ne+pad)-cell

        def solve(z, rhs):
            if report["samples"]+len(z) > _MAX_SAMPLES:
                raise _Unavailable("sample_budget")
            report["samples"] += len(z)
            x = (z-grid[cell])/width
            sigma = (_hat(x[:, None]-knots)@packed).reshape(len(x), nm, nm)
            D = (z[:, None, None]/unit)*overlap-H-sigma
            Y = np.linalg.solve(D, np.broadcast_to(rhs, (len(z), *rhs.shape)))
            defect = D@Y-rhs
            residual = float(np.max(np.linalg.matrix_norm(defect))/np.linalg.norm(rhs))
            if not np.isfinite(residual) or residual > 1e-8:
                raise _Unavailable("dyson_solve")
            report["linear_residual"] = max(report["linear_residual"], residual)
            if np.iscomplexobj(z):
                # Im D >= (Im z / unit) S. For exact D this bounds the error
                # in (Im z) T Y / unit by ||L⁻¹ defect||. Both partial fraction
                # coefficient sums in absolute value are < 4. Reserve extra
                # margin for arithmetic. This does not certify the input D.
                error = float(np.max(np.linalg.matrix_norm(np.linalg.solve(L, defect)))/np.sqrt(len(T)))
                if not np.isfinite(error) or 4*error > _REFERENCE_RESERVE:
                    raise _Unavailable("complex_solve_uncertainty")
                report["normalized_complex_residual"] = error
            return Y

        anchor = solve(grid[cell:cell+1], np.eye(nm))[0]
        gap = float(np.linalg.norm(anchor-saved_r[:, :, cell, k])/np.linalg.norm(anchor))
        if not np.isfinite(gap):
            raise _Unavailable("nonfinite_anchor")
        report["anchor_relative"] = gap
        if gap > 1e-8:
            raise _Unavailable("saved_retarded_mismatch")

        def retarded(z):
            return (T@solve(z, T.conj().T))/unit

        result = probe_spectral_cell(retarded, state_sha256=state_sha256, energies_meV=grid,
                                     cell=cell, radius=_RADIUS, tolerance=1e-8,
                                     reference_error=_REFERENCE_RESERVE, max_depth=3)
        if result.report["status"] != "inconclusive":
            # Compare the actual nodal rule to the unweighted GL cell. The
            # K-weighted checks above cannot certify this unweighted change.
            r = T@saved_r[:, :, cell, k]@T.conj().T
            node = .5j*(r-r.conj().T)*(width/(np.pi*unit))
            refined = result.replacement is not None
            change = (result.replacement if refined else result.original)-node
            size = float(np.linalg.norm(change)/np.sqrt(len(T)))
            mean = float(np.trace(change).real/len(T))
            # Undo whitening for comparison to the reported ring scale.
            # The unitary U drops out of both Frobenius norms.
            relative = float(np.linalg.norm(s[:, None]*change*s)/np.linalg.norm(s*s))
            if not np.isfinite([size, mean, relative]).all():
                raise _Unavailable("nonfinite_cell_change")
            report["unweighted_cell"] = dict(rule="refined" if refined else result.report["rule"],
                                            gl_minus_node_mean_trace=mean,
                                            gl_minus_node_frobenius_per_sqrt_rank=size,
                                            gl_minus_node_relative_to_metric=relative)
        report.update(result.report)
    except _Unavailable as error:
        report["reason"] = str(error)
    except (ValueError, FloatingPointError, np.linalg.LinAlgError) as error:
        report.update(reason="invalid_spectral_replay", detail=str(error))
    return report
