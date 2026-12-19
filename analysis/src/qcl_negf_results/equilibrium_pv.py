"""Independent principal-value checks for linear hats on a uniform grid."""
from __future__ import annotations

from functools import lru_cache
import math

import numpy as np


@lru_cache(maxsize=4)
def _kernel(n):
    # For q−E_j = m h, integrate the two linear pieces separately.
    # Their constant terms cancel. The odd PV is independent of h.
    m = np.arange(1, n, dtype=float)
    values = (m+1)*np.log1p(1/m)
    values[1:] += (m[1:]-1)*np.log1p(-1/m[1:])
    a = values/(2*np.pi)
    # Opposite end lags have separate bins. No periodic energy wrapping.
    return np.fft.rfft(np.r_[0., a, 0., -a[::-1]])


def hat_pv(gamma):
    """PV of zero-extended nodal widths, evaluated on the last (energy) axis."""
    n = gamma.shape[-1]
    return np.fft.irfft(np.fft.rfft(gamma, 2*n)*_kernel(n), 2*n)[..., :n]


def check_retarded_residuals(applied, fresh, *, energy_weights, radial_weights, reported):
    """Check R of the (R,L,U) residuals with a zero causal anchor.

    Use the same positive quadrature measure as for the two kinetic sources.
    The caller checks uniform node spacing, both tapers and the zero anchor.
    Only a strip of packed coordinates from one ring and one channel is held.
    """
    ew, rw, table = map(np.asarray, (energy_weights, radial_weights, reported))
    if (applied.ndim != 5 or fresh.shape != applied.shape or min(applied.shape) < 1
            or applied.dtype.kind != "f" or fresh.dtype.kind != "f"):
        raise ValueError("invalid retarded source axes")
    count, sides, ne, nk, nc = applied.shape
    rank = math.isqrt(count)
    if (rank**2 != count or sides != 2 or ew.shape != (ne,) or rw.shape != (nk,)
            or table.shape != (nc, 3) or table.dtype.kind not in "iuf"
            or not np.isfinite(table).all() or np.any(table < 0)
            or any(w.dtype.kind not in "iuf" or not np.all(np.isfinite(w) & (w > 0)) for w in (ew, rw))):
        raise ValueError("invalid retarded source measure or residuals")
    fro = np.where(np.arange(count) < rank, 1., 2.)
    sums = np.zeros((nc, 2))
    with np.errstate(over="raise", invalid="raise"):
        for channel in range(nc):
            for k in range(nk):
                for start in range(0, count, 32):
                    sl = slice(start, start+32)
                    w = fro[sl, None]*(ew*rw[k])
                    old = applied[sl, :, :, k, channel].sum(axis=1)
                    new = fresh[sl, :, :, k, channel].sum(axis=1)
                    # Hermitian PV and anti-Hermitian −i Γ/2 are orthogonal
                    # in the real Frobenius inner product.
                    for col, gamma in enumerate((new-old, new)):
                        sums[channel, col] += np.sum(w*(hat_pv(gamma)**2 + .25*gamma**2))
    residual = np.sqrt(sums[:, 0]/np.maximum(sums[:, 1], 1e-300))
    if not np.isfinite(sums).all() or not np.allclose(residual, table[:, 0], rtol=2e-10, atol=1e-14):
        raise ValueError("inconsistent retarded source residual")
    return residual.tolist()
