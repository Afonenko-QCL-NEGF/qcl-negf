"""Independent dense traces, both signs of energy and the packed Hermitian convention."""
import numpy as np
import pytest

from qcl_negf_results.equilibrium_sources import _pack, _unpack, check_source_moments, source_moments


def test_packed_coordinates_and_complex_sign():
    a = np.array([[1, 4+5j, 6+7j], [4-5j, 2, 8+9j], [6-7j, 8-9j, 3]])
    packed = np.arange(1., 10.)
    np.testing.assert_array_equal(_pack(a), packed)
    np.testing.assert_array_equal(_unpack(packed, 3), a)


def test_source_moments_match_dense_traces():
    # More than one chunk. The imaginary off-diagonals and widely differing
    # radial weights distinguish transpose, adjoint and factor-of-two errors.
    rng = np.random.default_rng(42)
    ne, nk, nc, r = 129, 2, 5, 3

    def positive(*shape):
        x = rng.normal(size=shape) + 1j*rng.normal(size=shape)
        return x @ x.conj().swapaxes(-2, -1)

    sn, sp = positive(2, ne, nk, nc, r, r)
    ell, hole = positive(2, ne, nk, r, r)
    energy = np.linspace(-1., 2., ne)
    w = rng.uniform(.1, 1., size=(ne, 1))*np.array([[.2, 3.]])
    collision = np.trace(sn @ hole[:, :, None] - sp @ ell[:, :, None], axis1=-2, axis2=-1).real
    current = 17*w[:, :, None]*collision
    power = .125*energy[:, None, None]*current
    dense = {"collision_A_cm2": current.sum((0, 1)),
             "power_to_electrons_W_cm2": power.sum((0, 1)),
             "absolute_collision_integral_A_cm2": abs(current).sum((0, 1)),
             "absolute_power_integral_W_cm2": abs(power).sum((0, 1))}
    inputs = _pack(np.stack([sn, sp])).transpose(4, 0, 1, 2, 3)
    occupation = _pack(np.stack([ell, hole])).transpose(3, 0, 1, 2)
    args = dict(weights=w, energy_e0=energy, current_scale=17., energy_scale_eV=.125)
    measured = source_moments(inputs, occupation, **args)
    check_source_moments(measured, dense)
    for key in dense:
        np.testing.assert_allclose(measured[key], dense[key], rtol=2e-13)
        with pytest.raises(ValueError, match=key):
            check_source_moments(measured, dense | {key: dense[key]+.001})
    for key, invalid in (("weights", -w), ("energy_e0", energy[:-1]), ("current_scale", 0.)):
        with pytest.raises(ValueError, match="axes, scale or measure"):
            source_moments(inputs, occupation, **(args | {key: invalid}))
