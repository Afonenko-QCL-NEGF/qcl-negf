"""Independent local check of the spectral measure of one fixed retarded resolvent."""
from __future__ import annotations

from collections.abc import Callable
import re
from typing import NamedTuple

import numpy as np


class SpectralProbe(NamedTuple):
    """Unweighted-by-K cell integrals of A dE/(2π). Only a resolved refinement has a replacement."""

    report: dict
    original: np.ndarray
    replacement: np.ndarray | None


# Heights in units of one cell. Partial fractions of K(t) in η²/(t²+η²).
_HEIGHTS = np.arange(1, 7)/4
_COEFFICIENTS = np.array([12/7, -15/14, 10/21, -1/7, 2/77, -1/462])


def _kernel(t):
    return np.prod(1/(1+(np.asarray(t)[..., None]/_HEIGHTS)**2), axis=-1)


def _norm(matrix):
    size = np.max(abs(matrix))
    if not np.isfinite(size):
        raise ValueError("nonfinite spectral integral")
    if size == 0:
        return 0.
    result = float(size*(np.linalg.norm(matrix/size)/np.sqrt(len(matrix))))
    if not np.isfinite(result):
        raise ValueError("nonfinite spectral discrepancy")
    return result


def _positive(matrix):
    if not np.isfinite(matrix).all():
        raise ValueError("nonfinite spectral matrix")
    ev = np.linalg.eigvalsh(matrix)
    if not np.isfinite(ev).all() or np.any(ev[..., 0] < -1e-10*np.maximum(1., ev[..., -1])):
        raise ValueError("expected passive normalized retarded spectral measure")


def _evaluate(retarded, z, rank=None):
    if not np.isfinite(z).all() or np.unique(z).size != z.size:
        raise ValueError("unresolved spectral sample energies")
    values = np.asarray(retarded(z))
    if (values.dtype.kind not in "fci" or values.ndim != 3 or values.shape[0] != len(z)
            or not values.shape[1] or values.shape[1] != values.shape[2]
            or (rank is not None and values.shape[1] != rank) or not np.isfinite(values).all()):
        raise ValueError("expected finite equally sized square retarded matrices")
    return values.astype(complex, copy=False)


def _reference(retarded, center, width):
    eta = width*_HEIGHTS
    if min(eta) <= 0:
        raise ValueError("invalid imaginary heights")
    g = _evaluate(retarded, center + 1j*eta)
    rank = g.shape[1]
    # For dM=A dE/(2π) >= 0, ∫dM=I and G(z)=∫dM/(z-E), this is the
    # covariance of ηᵢ/(zᵢ-E) under dM. Its positivity is a necessary check.
    h = eta[:, None, None]*g
    dag = h.conj().transpose(0, 2, 1)
    imag = .5j*(h-dag)
    if not np.isfinite(imag).all() or np.linalg.eigvalsh(imag).min() <= 0:
        raise ValueError("expected strictly positive spectral weight off the real axis")
    ratio = _HEIGHTS[:, None]/(_HEIGHTS[:, None]+_HEIGHTS)
    cov = 1j*(ratio.T[..., None, None]*h[:, None] - ratio[..., None, None]*dag)
    cov -= h[:, None] @ dag
    _positive(cov.transpose(0, 2, 1, 3).reshape(len(eta)*rank, -1))
    # ∫η²/((E-x)²+η²) dM = −η Im G(x+iη), with matrix imaginary part.
    ref = np.einsum("i,ijk->jk", _COEFFICIENTS, imag)
    _positive(ref)
    _positive(np.eye(rank)-ref)
    # t K is odd. Its integral tests misplaced weight even if the mass agrees.
    moment = -np.einsum("i,ijk->jk", _COEFFICIENTS*_HEIGHTS, .5*(h+dag))
    return np.stack((ref, moment))


def _weighted(t, w):
    a = w*_kernel(t)
    return np.stack((a, t*a))


def _phase_rule(order, grading):
    x, w = np.polynomial.legendre.leggauss(order)
    u = (1+x)/2
    t = u**grading/2
    return np.r_[-t, t], np.tile(grading*w*u**(grading-1)/4, 2)


def _refine(sample, budget, max_depth, report):
    rules = [np.polynomial.legendre.leggauss(order) for order in (6, 10)]
    accepted = []

    def panel(sign, lo, hi, depth):
        estimates = []
        for nodes, weights in rules:
            u = lo + (nodes+1)*(hi-lo)/2
            t = sign*u**2/2
            w = weights*(hi-lo)*u/2
            y = sample(t)
            estimates.append(np.einsum("ij,jkl->ikl", np.vstack((w, _weighted(t, w))), y))
        gap = max(map(_norm, estimates[0]-estimates[1]))
        report["max_depth_reached"] = max(report["max_depth_reached"], depth)
        if gap <= budget*(hi**2-lo**2)/2:
            report["estimated_error"] += gap
            accepted.append((t, w, estimates[1]))
            return True
        if depth == max_depth:
            report["failed_phase_limits"] = sorted([sign*lo**2/2, sign*hi**2/2])
            report["failed_panel_gap"] = gap
            return False
        mid = (lo+hi)/2
        return panel(sign, lo, mid, depth+1) and panel(sign, mid, hi, depth+1)

    if not all(panel(sign, j/4, (j+1)/4, 0) for sign in (-1, 1) for j in range(4)):
        report["estimated_error"] = None
        return None
    phases = np.concatenate([t for t, _, _ in accepted])
    weights = np.concatenate([w for _, w, _ in accepted])
    if min(weights) <= 0 or abs(weights.sum()-1) > 1e-13:
        raise ValueError("spectral refinement changed the cell measure")
    report["refined_phases"] = phases.tolist()
    report["refined_weights"] = weights.tolist()
    return sum(value for _, _, value in accepted)


def probe_spectral_cell(retarded: Callable[[np.ndarray], np.ndarray], *, state_sha256: str,
                        energies_meV, cell: int, tolerance: float, radius: int = 5, order: int = 18,
                        grading: int = 3, max_depth: int = 9, reference_error: float = 0.) -> SpectralProbe:
    """Check one zero-based cell of a uniform energy grid, refining its GL rule if needed.

    retarded(z) must return (len(z), r, r) retarded matrices in 1/meV at
    real energies or their causal continuation in the upper half-plane (meV).
    Use one frozen state and one orthonormal projection throughout. The caller
    verifies its digest and the positive measure with total mass I, including
    external poles. Finite tests of passivity cannot prove these assumptions.

    The probe integrates K A and t K A with dE/(2π), K=∏ⱼ 1/(1+(4t/j)²),
    j=1..6, t=(E-center)/width. The baseline uses t=±u^grading/2 in each cell.
    tolerance and reference_error apply to the dimensionless Frobenius norm
    divided by √r for both moments. Supply the complex-solve uncertainty in
    reference_error. Tail bounds use K and |t| K at the closer window edge.

    A replacement concerns only the central cell, without K. Match original
    to the archived cell and check the new integral independently before use.
    A small discrepancy cannot certify the unweighted integral, occupation,
    current, or stationarity. Every report has partial coverage.
    """
    if not callable(retarded) or not isinstance(state_sha256, str) or not re.fullmatch("[0-9a-f]{64}", state_sha256):
        raise ValueError("expected retarded callback and fixed-state digest")
    grid = np.asarray(energies_meV)
    if grid.dtype.kind not in "fiu" or grid.ndim != 1 or grid.size < 2 or not np.isfinite(grid).all():
        raise ValueError("expected finite real energy centers in meV")
    if (any(type(x) is not int for x in (cell, radius, order, grading, max_depth))
            or not 0 <= cell < len(grid) or radius < 0 or not 2 <= order <= 64
            or not 1 <= grading <= 4 or not 0 <= max_depth <= 16):
        raise ValueError("invalid spectral probe cell, window or GL rule")
    for x in (tolerance, reference_error):
        if np.asarray(x).dtype.kind not in "fiu" or np.ndim(x) or not np.isfinite(x) or x < 0:
            raise ValueError("invalid spectral probe error budget")
    if not 0 < tolerance < 1:
        raise ValueError("invalid spectral probe tolerance")
    grid = grid.astype(float)
    width = float((grid[-1]-grid[0])/(len(grid)-1))
    if (not np.isfinite(width) or not width > 0 or np.any(np.diff(grid) <= 0)
            or np.max(abs(np.diff(grid)-width)) > 64*np.finfo(float).eps*max(abs(grid))):
        raise ValueError("expected increasing uniform energy centers")
    center = float(grid[cell])
    lo, hi = max(0, cell-radius), min(len(grid)-1, cell+radius)
    offsets = np.arange(lo-cell, hi-cell+1)
    distance = min(cell-lo, hi-cell)+.5
    # Both K and |t| K decrease for |t| >= 1/2, by the first factor of K.
    tail = float(_kernel(distance))
    bounds = np.array([tail, distance*tail])
    phases, weights = _phase_rule(order, grading)
    if width*min(abs(phases)) <= np.spacing(max(abs(grid[lo]), abs(grid[hi]))):
        raise ValueError("GL phases not resolved at this energy scale")
    ref = _reference(retarded, center, width)
    report = dict(state_sha256=state_sha256, cell=cell, center_meV=center, width_meV=width,
                  window_cells=[lo, hi], rule=f"GL{order}p{grading}", tolerance=float(tolerance),
                  reference_error=float(reference_error), tail_bound=tail, moment_tail_bound=distance*tail,
                  coverage="partial",
                  physical_validation="pending", real_samples=0, complex_samples=len(_HEIGHTS),
                  estimated_error=None, max_depth=max_depth, max_depth_reached=0, direct_control_required=True)

    def sample(t):
        z = center + width*t
        if np.any((z == center) & (t != 0)):
            raise ValueError("GL phases not resolved at this energy scale")
        g = _evaluate(retarded, z, ref.shape[1])
        report["real_samples"] += len(z)
        a = .5j*(g-g.conj().transpose(0, 2, 1))*(width/np.pi)
        _positive(a)
        return a

    old = np.zeros_like(ref[0])
    local = np.zeros_like(ref)
    total = np.zeros_like(ref)
    for t, w in zip(phases, weights, strict=True):
        y = sample(offsets+t)
        old += w*y[cell-lo]
        local += _weighted(t, w)[:, None, None]*y[cell-lo]
        total += np.einsum("ij,jkl->ikl", _weighted(offsets+t, w), y)
    gap = np.array(list(map(_norm, total-ref)))
    report["gap"], report["moment_gap"] = gap.tolist()
    room = float(tolerance)-float(reference_error)-bounds
    replacement = None
    if min(room) <= 0:
        status, reason = "inconclusive", "tail_or_reference"
    elif np.all(gap < room):
        status, reason = "within_probe_margin", "sampled_window"
    else:
        report["estimated_error"] = 0.
        refined = _refine(sample, float(min(room))/4, max_depth, report)
        if refined is None:
            status, reason = "inconclusive", "depth_exhausted"
        else:
            after = np.array(list(map(_norm, total-local+refined[1:]-ref)))
            report["refined_gap"], report["refined_moment_gap"] = after.tolist()
            if np.any(after+report["estimated_error"] >= room):
                status, reason = "inconclusive", "window_unresolved"
            else:
                status, reason = "refined", "central_cell"
                replacement = refined[0]
    report.update(status=status, reason=reason)
    return SpectralProbe(report, old, replacement)
