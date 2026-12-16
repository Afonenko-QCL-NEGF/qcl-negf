"""Small independent probes of spatial and optical acceptance."""
from __future__ import annotations

import h5py
import numpy as np
import pytest

from qcl_negf_results.linked_restart import _check_axis_units
from qcl_negf_results.transport import layer_faces, quantity
from qcl_negf_results.verify import _implementation, _optical_peak


def test_native_dimension_scales_survive_equal_axis_lengths(tmp_path):
    with h5py.File(tmp_path / "scales.h5", "w") as h:
        h["metadata/operating_point_json"] = "{}"
        h["axes/energy_eV"] = [.01, .02]
        h["axes/k_per_nm"] = [0., .1]
        h["observables/spectral"] = np.eye(2)
        a = h["observables/spectral"]
        a.attrs.update(logical_axis_order="E,k", units="eV^-1")
        energy, momentum = h["axes/energy_eV"], h["axes/k_per_nm"]
        energy.make_scale("energy_eV")
        momentum.make_scale("k_per_nm")
        a.dims[0].attach_scale(energy)
        a.dims[1].attach_scale(momentum)
        with pytest.raises(ValueError, match="coordinate paths"):
            quantity(h, a.name, "E,k", "eV^-1")
        a.attrs["axis_coordinate_paths_json"] = '["/axes/energy_eV","/axes/k_per_nm"]'
        assert quantity(h, a.name, "E,k", "eV^-1") == a
        a.dims[1].detach_scale(momentum)
        a.dims[1].attach_scale(energy)
        with pytest.raises(ValueError, match="different dimension scale"):
            quantity(h, a.name, "E,k", "eV^-1")


def test_layer_passport_requires_unique_seam_and_actual_physical_faces(tmp_path):
    with h5py.File(tmp_path / "geometry.h5", "w") as state:
        state["grids_dimensionless/x"] = [.15, .55, .90]
        state["grids_dimensionless/wx"] = [.3, .5, .2]
        state["profiles_dimensionless/layer_index"] = [1, 2, 2]
        state["profiles_dimensionless/mz_relative"] = [1., 2., 2.]
        state["inputs/layer_mz_relative"] = [1., 2.]
        for field, values, units in (("layer_thickness_m", [3e-9, 7e-9], "m"),
                                     ("interface_m", [0., 3e-9], "m"),
                                     ("layer_Ec_eV", [0.2, 0.], "eV")):
            state[f"inputs/{field}"] = values
            state[f"inputs/{field}"].attrs.update(logical_axis_order="dimension_1", units=units)
        np.testing.assert_allclose(layer_faces(state, 1e-8), [0., 3e-9, 8e-9, 1e-8], atol=1e-23)
        for invalid in ([0., 1e-8], [3e-9, 1e-8], [3e-9, 3e-9]):
            state["inputs/interface_m"][:] = invalid
            with pytest.raises(ValueError, match="exactly once"):
                layer_faces(state, 1e-8)
        state["inputs/interface_m"][:] = [0., 3e-9]
        # Consecutive positive cells alone cannot detect this error.
        state["grids_dimensionless/x"][:] = [.2, .6, .9]
        state["grids_dimensionless/wx"][:] = [.4, .4, .2]
        with pytest.raises(ValueError, match="unique cell face"):
            layer_faces(state, 1e-8)


def test_optical_peak_uses_only_trusted_frequencies_and_converts_units(tmp_path):
    energies = np.array([.01, .02, .03])
    frequencies = energies * 1.602176634e-19/(2*np.pi*1.054571817e-34)
    with h5py.File(tmp_path / "optics.h5", "w") as record:
        for field, values, units in (("photon_energy_eV", energies, "eV"),
                                     ("frequency_Hz", frequencies, "Hz"),
                                     ("trusted", [1, 0, 0], "boolean"),
                                     ("edge_loss", [0., .1, 0.], "dimensionless"),
                                     ("gain_per_m", [500., 2000., 3000.], "m^-1")):
            record[f"optical/{field}"] = values
            record[f"optical/{field}"].attrs.update(logical_axis_order="photon_energy", units=units)
        row = {"observables": {"gain_peak_per_cm": 5., "gain_peak_energy_eV": .01,
                               "gain_peak_frequency_Hz": frequencies[0]}}
        assert _optical_peak(record, row, .02, .01)["gain_peak_per_cm"] == 5.
        for mask in ([1, 1, 0], [1, 0, 1], [0, 0, 0]):
            record["optical/trusted"][:] = mask
            with pytest.raises(ValueError, match="mask"):
                _optical_peak(record, row, .02, .01)


def test_restart_checks_both_lo_shifts_and_thermal_population():
    units = {"lo_temperature_K": 90., "energy_scale_eV": .2, "lo_enabled": True,
             "lo_phonon_energy_eV": .0367, "lo_displacement": .1835,
             "lo_bose": 1 / np.expm1(.0367 / (8.617333262145179e-5 * 90))}
    recipe = {"lo_displacement": .1835, "direct_lo_displacement": .1835}
    _check_axis_units({"physical_model_id": "synthetic", "axis_units": {"energy_scale_eV": .2},
                       "recipe": recipe})
    with pytest.raises(ValueError, match="missing linked LO"):
        _check_axis_units({"axis_units": {k: v for k, v in units.items() if k != "lo_enabled"}, "recipe": recipe})
    _check_axis_units({"axis_units": units, "recipe": recipe})
    for key in recipe:
        with pytest.raises(ValueError, match="LO displacement"):
            _check_axis_units({"axis_units": units, "recipe": {**recipe, key: .367}})
    with pytest.raises(ValueError, match="thermal LO"):
        _check_axis_units({"axis_units": {**units, "lo_temperature_K": 70.}, "recipe": recipe})
    for changed in ({"lo_enabled": False}, {"lo_bose": 0.}):
        with pytest.raises(ValueError, match="thermal LO"):
            _check_axis_units({"axis_units": {**units, **changed}, "recipe": recipe})
    _check_axis_units({"axis_units": {**units, "lo_enabled": False, "lo_bose": 0.}, "recipe": recipe})


def test_source_comparison_distinguishes_an_unrecorded_build_from_a_mismatch():
    planned = {"runner": {"uuid": "runner", "source_tree_sha256": "a" * 64}, "core": {"uuid": "core"}}
    actual = {**planned, "runner": {**planned["runner"], "source_tree_sha256": "b" * 64}}
    series = {"executing_implementation": actual}
    source = _implementation({"implementation": planned}, series)
    assert source["runner"]["same_source"] is False
    assert source["core"]["same_source"] is None
    with pytest.raises(ValueError, match="strict frozen build"):
        _implementation({"implementation": {**planned, "toolchain": {}}}, series)
