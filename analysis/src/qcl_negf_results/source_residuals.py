"""Locate packed scattering-source residuals before any collision contraction."""
from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np


@dataclass(frozen=True, slots=True, eq=False)
class SourceResidual:
    """Diagnostic for one source branch or the broadening of a single channel.

    The maps have axes (energy, ring). At each node, squared is the product
    of area and the squared Frobenius norm of the matrix difference. The
    fraction map divides that contribution by the sum over all nodes.
    indices is the shortest descending prefix reaching the requested
    fraction, as zero-based (energy, ring) pairs, breaking ties in grid order.
    """

    norm: float
    fresh_norm: float
    relative: float | None
    area: np.ndarray
    squared: np.ndarray
    fraction: np.ndarray
    indices: np.ndarray
    covered_fraction: float


def _vector(values, size, name):
    a = np.asarray(values)
    if a.shape != (size,) or a.dtype.kind not in "iuf" or np.ma.isMaskedArray(values):
        raise ValueError(f"expected a real vector of length {size} for {name}")
    a = a.astype(np.float64, copy=False)
    if not np.isfinite(a).all():
        raise ValueError(f"nonfinite {name}")
    return a


def _packing_weights(count, packing):
    if not isinstance(packing, str):
        raise ValueError("unknown source packing")
    if packing == "hermitian":
        diagonal = math.isqrt(count)
        if diagonal**2 != count:
            raise ValueError("expected d² coordinates of a packed Hermitian matrix")
    elif packing == "ifr_site":
        # 15 diagonals and 7 independent off-diagonal complex values.
        if count != 29:
            raise ValueError("expected 29 IFR site coordinates")
        diagonal = 15
    else:
        raise ValueError("unknown source packing")
    weights = np.ones(count)
    weights[diagonal:] = 2.
    return weights


def _sources(applied, fresh, packing):
    for a in (applied, fresh):
        if (not isinstance(a, np.ndarray) or np.ma.isMaskedArray(a) or a.dtype.kind != "f"
                or a.ndim != 4 or a.shape[1] != 2 or min(a.shape) < 1):
            raise ValueError("expected a real floating array (packed, 2, energy, ring)")
    if applied.shape != fresh.shape:
        raise ValueError("different applied and fresh source shapes")
    return _packing_weights(applied.shape[0], packing)


def _map(area, squared, reference, coverage):
    total = float(squared.sum())
    scale = float(reference.sum())
    if not math.isfinite(total) or not math.isfinite(scale):
        raise ValueError("nonfinite squared source norm")
    norm, fresh_norm = math.sqrt(total), math.sqrt(scale)
    if total == 0:
        fraction = np.zeros_like(squared)
        indices = np.empty((0, 2), dtype=np.intp)
        covered = relative = 0.
    else:
        relative = norm / fresh_norm if scale else None
        if relative is not None and not math.isfinite(relative):
            raise ValueError("nonfinite relative source residual")
        fraction = squared / total
        values = squared.ravel()
        positive = np.flatnonzero(values)
        order = positive[np.argsort(-values[positive], stable=True)]
        if coverage < 1:
            end = np.searchsorted(np.cumsum(values[order]), coverage * total)
            order = order[:end + 1]
        indices = np.column_stack(np.unravel_index(order, squared.shape))
        covered = 1. if len(order) == len(positive) else min(1., float(values[order].sum()) / total)
    for array in (squared, fraction, indices):
        array.flags.writeable = False
    return SourceResidual(norm, fresh_norm, relative, area, squared, fraction, indices, covered)


def source_residuals(applied: np.ndarray, fresh: np.ndarray, *, energy_meV, k_nm_inv,
                     energy_weights, radial_weights, packing: str = "hermitian",
                     coverage: float = .9, block_size: int = 256) -> dict[str, SourceResidual]:
    """Resolve the Sn and Sp residuals of one channel on the same verified state.

    Pass two real floating arrays shaped (packed, 2, energy, ring), with Sn
    first. Hermitian packing stores d diagonal values followed by the real
    and imaginary parts of the independent off-diagonal entries. For the
    local IFR product pass its separate site and newsite arrays with
    packing="ifr_site". Other channels retain their own dense packing.

    Use positive quadrature weights for the two axes. The caller supplies
    the complete measure (including any constant factors) as their outer
    product. Absolute norms depend on this convention. The relative norm
    divides by the fresh norm separately on each side. A zero residual gives
    an empty selection and zero relative error. A nonzero residual against
    a zero fresh norm gives relative=None.

    Read-only memory maps are supported. Temporary matrix storage is bounded
    by one ring and block_size energies. Coverage is a fraction of squared
    error, with no inference about stationarity or physical acceptance.
    """
    return _residual_maps(applied, fresh, energy_meV, k_nm_inv, energy_weights, radial_weights,
                          packing, coverage, block_size, branches=("Sn", "Sp"))


def source_broadening(applied: np.ndarray, fresh: np.ndarray, *, energy_meV, k_nm_inv,
                      energy_weights, radial_weights, packing: str = "hermitian",
                      coverage: float = .9, block_size: int = 256) -> SourceResidual:
    """Map the broadening change ΔΓ = ΔSn + ΔSp for one channel.

    The arguments, packing, measure and zero conventions match source_residuals.
    Both branch differences are formed before summation. The reference is
    the fresh Γ = Sn + Sp. A separate map is needed because opposite branch
    changes can cancel at the largest Sn and Sp residuals. This quantity
    excludes the dispersive part of the retarded self-energy.
    """
    return _residual_maps(applied, fresh, energy_meV, k_nm_inv, energy_weights, radial_weights,
                          packing, coverage, block_size, branches=("Gamma",))["Gamma"]


def _residual_maps(applied, fresh, energy_meV, k_nm_inv, energy_weights, radial_weights,
                   packing, coverage, block_size, *, branches):
    fro = _sources(applied, fresh, packing)
    if type(block_size) is not int or block_size < 1:
        raise ValueError("expected a positive integer block_size")
    if (isinstance(coverage, bool) or not isinstance(coverage, (float, int, np.floating))
            or not 0 < coverage <= 1):
        raise ValueError("expected coverage in (0, 1]")
    ne, nk = applied.shape[2:]
    e = _vector(energy_meV, ne, "energy_meV")
    k = _vector(k_nm_inv, nk, "k_nm_inv")
    if (e[1:] <= e[:-1]).any() or (k[1:] <= k[:-1]).any() or k[0] < 0:
        raise ValueError("expected increasing energy and nonnegative increasing ring axes")
    we = _vector(energy_weights, ne, "energy_weights")
    wk = _vector(radial_weights, nk, "radial_weights")
    if (we <= 0).any() or (wk <= 0).any():
        raise ValueError("expected positive quadrature weights")
    result = {}
    try:
        with np.errstate(over="raise", invalid="raise", under="ignore"):
            area = np.outer(we, wk)
            if (area <= 0).any() or not math.isfinite(float(area.sum())):
                raise ValueError("invalid product measure")
            area.flags.writeable = False
            for name in branches:
                side = {"Sn": 0, "Sp": 1, "Gamma": slice(None)}[name]
                squared = np.empty_like(area)
                reference = np.empty_like(area)
                has_difference = has_fresh = False
                for ring in range(nk):
                    for start in range(0, ne, block_size):
                        sl = slice(start, start + block_size)
                        idx = (slice(None), side, sl, ring)
                        y = np.asarray(fresh[idx], dtype=np.float64)
                        x = np.asarray(applied[idx], dtype=np.float64)
                        if not np.isfinite(y).all() or not np.isfinite(x).all():
                            raise ValueError("nonfinite packed source")
                        delta = y - x
                        if name == "Gamma":
                            delta = delta.sum(axis=1)
                            y = y.sum(axis=1)
                        has_difference = has_difference or np.any(delta)
                        has_fresh = has_fresh or np.any(y)
                        root = np.sqrt(area[sl, ring])
                        for block, dest in ((delta, squared), (y, reference)):
                            weighted = block * root
                            dest[sl, ring] = np.einsum("i,ij,ij->j", fro, weighted, weighted)
                if (has_difference and not squared.any()) or (has_fresh and not reference.any()):
                    raise ValueError("squared source norm underflow")
                result[name] = _map(area, squared, reference, float(coverage))
    except FloatingPointError as error:
        raise ValueError("out-of-range measure or source residual") from error
    return result


def _alignment(x, y, fro):
    def norm(a):
        scale = np.max(np.abs(a))
        return float(scale * np.sqrt(fro @ ((a / scale)**2))) if scale else 0.

    def trace_fraction(a):
        n, p = a[:diagonal].sum(axis=0)
        return float(n / (n+p)) if n >= 0 and p >= 0 and n+p > 0 else None

    if not np.isfinite(x).all() or not np.isfinite(y).all():
        raise ValueError("nonfinite packed source at selected node")
    dn, dp = (y-x).T
    dg = dn + dp
    n, p, g = norm(dn), norm(dp), norm(dg)
    fresh_g = norm(y[:, 0] + y[:, 1])
    relative = g / fresh_g if fresh_g else None
    if relative is not None and not math.isfinite(relative):
        raise ValueError("nonfinite relative broadening residual")
    cosine = transverse = None
    if n and p:
        cosine = float(np.clip((fro * (dn/n)) @ (dp/p), -1., 1.))
    if n and g:
        u, v = dn/n, dg/g
        transverse = norm(u - ((fro*u) @ v)*v)
    diagonal = np.count_nonzero(fro == 1.)
    before, after = trace_fraction(x), trace_fraction(y)
    return dict(cosine=cosine, gamma_relative=relative, transverse_fraction=transverse,
                trace_fraction_applied=before, trace_fraction_fresh=after,
                trace_fraction_change=None if before is None or after is None else after-before)


def source_alignment(applied: np.ndarray, fresh: np.ndarray, indices, *,
                     packing: str = "hermitian") -> list[dict]:
    """Measure common broadening changes at selected zero-based (energy, ring) pairs.

    Pass one channel as in source_residuals. Only selected nodes are read.
    cosine compares ΔSn and ΔSp in the Frobenius metric. gamma_relative is
    ||ΔΓ|| / ||Γfresh|| with Γ = Sn + Sp. transverse_fraction is the norm
    fraction of ΔSn perpendicular to ΔΓ. Trace fractions Tr(Sn) / Tr(Γ)
    require nonnegative branch traces and do not determine occupation.
    Undefined ratios and angles are None. Results preserve the input order.
    """
    fro = _sources(applied, fresh, packing)
    pairs = np.asarray(indices, dtype=object)
    if pairs.shape == (0,):
        return []
    if pairs.ndim != 2 or pairs.shape[1] != 2 or np.ma.isMaskedArray(indices):
        raise ValueError("expected pairs of energy and ring indices")
    result = []
    for pair in pairs:
        if any(isinstance(i, bool) or not isinstance(i, (int, np.integer)) or not 0 <= i < n
               for i, n in zip(pair, applied.shape[2:], strict=True)):
            raise ValueError("invalid energy or ring index")
        energy, ring = map(int, pair)
        try:
            with np.errstate(over="raise", invalid="raise", under="ignore"):
                x = np.asarray(applied[:, :, energy, ring], dtype=np.float64)
                y = np.asarray(fresh[:, :, energy, ring], dtype=np.float64)
                info = _alignment(x, y, fro)
        except FloatingPointError as error:
            raise ValueError("out-of-range source change at selected node") from error
        result.append(dict(energy_index=energy, ring_index=ring, **info))
    return result
