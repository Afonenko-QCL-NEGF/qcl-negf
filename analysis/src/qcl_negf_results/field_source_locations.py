"""Where the paired quadrature sees a source mismatch on the applied field input."""
from __future__ import annotations

import math

import numpy as np

from . import equilibrium as eq
from .free_tail import _LIMITS


class SourceLocations:
    """Keep scaled squares for the two halves of each energy cell and ring.

    The three columns are the difference, applied source and fresh source.
    No individual phase matrix survives the reduction. Use the same packed
    Frobenius metric, annular measure and branch scales as the integral.
    """

    def __init__(self, ne, nk):
        self.scale = np.zeros((3, 2, ne, nk))
        self.squares = np.zeros((*self.scale.shape, 3))

    def add(self, branch, phase, weight, ring, start, peak, squares):
        """Add one block. The radial, energy and spin weights are in squares."""
        eq._require(0 < abs(phase) < .5 and 0 < weight <= 1 and math.isfinite(peak) and peak > 0,
                    "field source location measure")
        ne, nk = self.scale.shape[2:]
        eq._require(0 <= branch < 3 and 0 <= ring < nk and 0 <= start < start+len(squares) <= ne,
                    "field source location indices")
        key = branch, int(phase > 0), slice(start, start+len(squares)), ring
        scale = self.scale[key]
        bins = self.squares[key]
        eq._require(squares.shape == bins.shape and np.all(squares >= 0) and np.isfinite(squares).all(),
                    "field source location squares")
        new = np.maximum(scale, peak)
        bins *= ((scale/new)**2)[:, None]
        bins += (weight*(peak/new)**2)[:, None]*squares
        scale[:] = new

    def report(self, passport, squares, scale):
        """Check closure against the whole rule before reporting local contributions."""
        energy = np.asarray(passport["energy_meV"])
        rings = np.asarray(passport["k_nm_inv"])
        ne, nk = self.scale.shape[2:]
        eq._require(energy.shape == (ne,) and rings.shape == (nk,) and ne >= 2,
                    "field source location axes")
        result = {}
        for b, name in enumerate(("Sn", "Sp", "Gamma")):
            divisor = scale[b] if scale[b] > 0 else 1.
            halves = self.squares[b]*((self.scale[b]/divisor)**2)[..., None]
            # A different order of addition is the only allowed discrepancy.
            eq._same(halves.sum(axis=(0, 1, 2)), squares[b], "field source location integral",
                     rtol=64*eq._EPS*(ne*nk+1))
            result[name] = _locate(halves, energy, rings, passport["lo_steps"])
        return result


def _locate(halves, energy, rings, lo_steps):
    """A negative shift at node i and a positive shift at i−1 share one interval."""
    ne = len(energy)
    centers = halves.sum(axis=0)
    intervals = np.zeros((ne+1, len(rings), 3))
    intervals[:-1] += halves[0]
    intervals[1:] += halves[1]
    diff, used, fresh = intervals.sum(axis=(0, 1))
    if diff == 0:
        return None
    den = max(used, fresh)
    eq._require(den > 0, "field source location denominator")
    h = float(energy[1]-energy[0])

    def describe(nodes, index, left, right):
        r, s, f = nodes.sum(axis=0)
        k = int(nodes[:, 0].argmax()) if r > 0 else None
        return {"index": index, "energy_bounds_meV": [float(left), float(right)],
                "ring_index": k, "k_nm_inv": float(rings[k]) if k is not None else None,
                "squared_fraction": float(r/diff), "r_contribution": math.sqrt(r/den),
                "r_local": math.sqrt(r/max(s, f)) if max(s, f) > 0 else None}

    def interval(j):
        # At either end only the half inside the integration window exists.
        left = energy[j] if j >= 0 else energy[0]-.5*h
        right = energy[j+1] if j+1 < ne else energy[-1]+.5*h
        return describe(intervals[j+1], j, left, right)

    total = intervals.sum(axis=1)
    local_den = total[:, 1:].max(axis=1)
    relative = np.divide(total[:, 0], local_den, out=np.zeros_like(local_den), where=local_den > 0)
    peak = int(total[:, 0].argmax())-1
    center = int(centers[..., 0].sum(axis=1).argmax())
    peers = [j for j in (peak-lo_steps, peak+lo_steps) if -1 <= j < ne]
    outside = np.ones(ne+1, dtype=bool)
    outside[np.array([peak, *peers])+1] = False
    # Sum small contributions first. Subtracting the large peak from the
    # total can lose an entire tail at the 1e-8 relative norm limit.
    tail = np.cumsum(np.sort(total[:, 0]))
    retained = np.searchsorted(tail, den*_LIMITS["r_Sigma"]**2, side="right")
    return {"peak_interval": interval(peak),
            "peak_relative_interval": interval(int(relative.argmax())-1),
            "lo_neighbors": [interval(j) for j in peers],
            "r_outside_peak_and_lo": math.sqrt(math.fsum(total[outside, 0])/den),
            "intervals_to_remove_at_fixed_norm": int(len(tail)-retained),
            "peak_center": describe(centers[center], center, energy[center]-.5*h, energy[center]+.5*h),
            "outer_half_fraction": float((total[0, 0]+total[-1, 0])/diff)}
