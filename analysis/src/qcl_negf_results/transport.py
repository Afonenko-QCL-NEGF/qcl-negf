"""Cross-check native transport quantities independently of the Julia producer."""
from __future__ import annotations

import json
import math

import h5py
import numpy as np

from .native import _text


def quantity(handle, path, axes, units, shape=None):
    """Check declared storage order even when two axes have the same size."""
    value = handle.get(path)
    if not isinstance(value, h5py.Dataset) or value.is_virtual or value.external:
        raise ValueError(f"{path} requires a self-contained native dataset")
    if _text(value.attrs.get("logical_axis_order", "")) != axes:
        raise ValueError(f"{path} has missing or inconsistent logical axis annotation")
    if _text(value.attrs.get("units", "")) != units:
        raise ValueError(f"{path} must have units {units}")
    rank = 0 if axes == "scalar" else len(axes.split(","))
    declared = _text(value.attrs.get("logical_shape", ""))
    if (value.ndim != rank or (shape is not None and value.shape != shape)
            or (declared and declared != ",".join(map(str, value.shape)))):
        raise ValueError(f"{path} disagrees with its declared axes or shape")
    # Older standalone files may lack attached HDF5 coordinates. A run-plan
    # state carrying the operating point must have the complete annotations.
    attached = "axis_coordinate_paths_json" in value.attrs
    if attached or (rank > 0 and "metadata/operating_point_json" in handle):
        roots = ({"E": "/axes/energy_eV", "k": "/axes/k_per_nm", "z": "/axes/z_nm",
                  "state": "/axes/state_index"} if "axes" in handle else
                 {"E": "/grids_dimensionless/energy", "k": "/grids_dimensionless/k",
                  "z": "/grids_dimensionless/x", "state": "/grids_dimensionless/state_index"})
        roots.update(a=roots["state"], b=roots["state"], photon_energy="/optical/photon_energy_eV")
        if value.name in roots.values():
            if not value.is_scale or attached:
                raise ValueError(f"{path} must be a dimension scale")
            return value
        expected = [roots.get(name) for name in axes.split(",")]
        if not attached or json.loads(_text(value.attrs["axis_coordinate_paths_json"])) != expected:
            raise ValueError(f"{path} has inconsistent coordinate paths")
        for dim, target in zip(value.dims, expected, strict=True):
            if [item.name for item in dim.values()] != ([target] if target else []):
                raise ValueError(f"{path} references a different dimension scale")
    return value


def scalar(handle, path, units):
    value = quantity(handle, path, "scalar", units)[()]
    if not isinstance(value, (np.floating, np.integer)) or not math.isfinite(value):
        raise ValueError(f"{path} must be a finite scalar")
    return float(value)


def axis(values, name):
    if (values.ndim != 1 or len(values) == 0 or not np.isfinite(values).all()
            or np.any(np.diff(values) <= 0)):
        raise ValueError(f"{name} must be a finite increasing axis")
    return values


def compare_values(name, actual, expected, *, atol=0.0):
    # Same binary64 inputs, only unit conversion and evaluation order differ.
    if (np.shape(actual) != np.shape(expected) or not np.all(np.isfinite(actual))
            or not np.allclose(actual, expected, rtol=16*np.finfo(float).eps, atol=atol)):
        raise ValueError(f"{name} differs from its physical reference")


def thermal_occupation(quantum, temperature):
    if not (math.isfinite(quantum) and quantum > 0 and math.isfinite(temperature) and temperature > 0):
        raise ValueError("invalid LO quantum or temperature")
    argument = quantum * 1.602176634e-19 / (1.380649e-23 * temperature)
    if argument > 709:
        return math.exp(-argument)
    return 1/math.expm1(argument)


def check_analysis_quantities(handle, *, required=False):
    """Validate all published grid-dependent fields, without loading dense matrices."""
    axes = {}
    for key, name, unit in (("z", "z_nm", "nm"), ("E", "energy_eV", "eV"),
                            ("k", "k_per_nm", "nm^-1"), ("state", "state_index", "1")):
        path = f"axes/{name}"
        if required or path in handle:
            axes[key] = axis(quantity(handle, path, key, unit)[:], path)
    for name, dims, units in (
        ("observables/current_density_A_per_m2", "scalar", "A/m^2"),
        ("observables/sheet_density_per_m2", "scalar", "m^-2"),
        ("observables/spatial_energy_density", "E,z", "m^-3/eV"),
        ("observables/spectral", "E,k", "eV^-1"),
        ("observables/occupied_spectral", "E,k", "eV^-1"),
        ("observables/density_per_m3", "z", "m^-3"),
        *((f"observables/potential_{field}_eV", "z", "eV")
          for field in ("structure", "external", "hartree", "total")),
        *((f"basis/effective_wavefunctions/{component}", "z,state", "nm^-1/2")
          for component in ("real", "imag")),
        ("axes/spatial_weights", "z", "dimensionless"),
        ("axes/energy_weights", "E", "dimensionless"),
        ("axes/momentum_weights", "k", "dimensionless"),
        ("axes/trusted_energy", "E", "boolean"),
    ):
        if required or name in handle:
            if dims == "scalar":
                quantity(handle, name, dims, units)
            else:
                if any(dim not in axes for dim in dims.split(",")):
                    raise ValueError(f"{name} has no corresponding physical axis")
                quantity(handle, name, dims, units, tuple(len(axes[dim]) for dim in dims.split(",")))
    return axes


def layer_faces(state, length):
    """Compare actual faces against layer widths and one row per nonzero Ec step."""
    grid = state["grids_dimensionless"]
    x, w = grid["x"][:], grid["wx"][:]
    widths = quantity(state, "inputs/layer_thickness_m", "dimension_1", "m")[:]
    interfaces = quantity(state, "inputs/interface_m", "dimension_1", "m")[:]
    ec = quantity(state, "inputs/layer_Ec_eV", "dimension_1", "eV", widths.shape)[:]
    if (widths.ndim != 1 or not widths.size or interfaces.ndim != 1
            or not np.all(widths > 0) or not np.all(w > 0) or x.ndim != 1
            or not x.size or x.shape != w.shape or not math.isfinite(length) or length <= 0
            or not all(np.isfinite(v).all() for v in (x, w, widths, interfaces, ec))):
        raise ValueError("invalid native layer geometry")
    layer_edges = np.r_[0., np.cumsum(widths)]
    period = layer_edges[-1]
    tol = 16*np.finfo(float).eps*period
    left, right = (x - w/2)*length, (x + w/2)*length
    actual = axis(np.r_[left, right[-1]], "spatial faces")
    if (abs(left[0]) > tol or abs(right[-1] - period) > tol
            or np.any(np.abs(left[1:] - right[:-1]) > tol)):
        raise ValueError("cell faces do not cover one contiguous physical period")
    first = np.searchsorted(actual, layer_edges - tol)
    last = np.searchsorted(actual, layer_edges + tol, side="right")
    if np.any(last - first != 1) or np.any(np.diff(first) <= 0):
        raise ValueError("a physical layer boundary has no unique cell face")
    jumps = layer_edges[:-1][ec != np.roll(ec, 1)]
    positions = np.sort(interfaces)
    if (positions.shape != jumps.shape or np.any(np.abs(positions - jumps) > tol)
            or jumps.size and jumps[0] == 0 and positions[0] != 0):
        raise ValueError("heterointerfaces must represent each nonzero layer step exactly once")
    layer_index = np.searchsorted(layer_edges, x*length, side="right")
    if np.any((layer_index < 1) | (layer_index > len(widths))):
        raise ValueError("cell centre outside physical layers")
    compare_values("cell layer index", state["profiles_dimensionless/layer_index"][:], layer_index)
    masses = state["inputs/layer_mz_relative"][:]
    if masses.shape != widths.shape:
        raise ValueError("layer masses do not match layer widths")
    compare_values("cell longitudinal mass", state["profiles_dimensionless/mz_relative"][:], masses[layer_index-1])
    return actual


def check_state_grid(state):
    """Check the small passport and matrix headers before touching any Green slabs."""
    metadata = state["metadata"].attrs
    if (_text(metadata.get("green_axis_order", "")) != "E,k,a,b"
            or _text(metadata.get("current_convention", "")) != "positive electron flow toward +z"):
        raise ValueError("invalid native Green axes or current convention")
    length = scalar(state, "scales/L0_m", "m")
    energy = scalar(state, "scales/E0_eV", "eV")
    faces = layer_faces(state, length)
    if energy <= 0:
        raise ValueError("invalid native energy scale")
    compare_values("current scale", scalar(state, "scales/J0_A_per_m2", "A/m^2"),
                   (1.602176634e-19)**2 * energy / (1.054571817e-34 * length**2))
    grid = state["grids_dimensionless"]
    for name in ("energy", "wE", "k", "wk", "x", "wx", "qz", "wqz", "trusted_energy", "state_index"):
        quantity(state, "grids_dimensionless/" + name, "dimension_1", "1")
    e, k = (axis(grid[name][:], name) for name in ("energy", "k"))
    n = state["numerical_inputs"]
    rank = int(n["Nb"][()])
    if (rank <= 0 or len(e) < 2 or len(k) < 1 or k[0] < 0
            or (len(e), len(k), len(faces)-1) != tuple(n[name][()] for name in ("NE", "Nk", "Nz"))):
        raise ValueError("native grid differs from declared dimensions")
    compare_values("state index", grid["state_index"][:], np.arange(rank))
    emin, emax = (scalar(state, "numerical_inputs/" + name, "eV") for name in ("E_min_eV", "E_max_eV"))
    reference = scalar(state, "inputs/E_ref_eV", "eV")
    compare_values("energy nodes", e, np.linspace((emin-reference)/energy, (emax-reference)/energy, len(e)),
                   atol=16*np.finfo(float).eps*max(abs(e[0]), abs(e[-1])))
    trapezoid = np.full(len(e), (e[-1] - e[0])/(len(e)-1))
    trapezoid[[0, -1]] /= 2
    compare_values("energy weights", grid["wE"][:], trapezoid)
    margin = scalar(state, "numerical_inputs/M_E_eV", "eV")/energy
    trusted = grid["trusted_energy"][:]
    if not np.array_equal(trusted, (e >= e[0] + margin) & (e <= e[-1] - margin)):
        raise ValueError("trusted energy mask differs from the declared margin")
    upper = scalar(state, "numerical_inputs/k_max_per_m", "m^-1")*length
    if k[-1] > upper*(1 + 16*np.finfo(float).eps):
        raise ValueError("momentum exceeds declared radial domain")
    boundaries = np.r_[0., (k[1:] + k[:-1])/2, upper]
    compare_values("annular weights", grid["wk"][:], np.diff(boundaries**2)/(4*np.pi))
    qmax = scalar(state, "numerical_inputs/qz_max_per_m", "m^-1")*length
    q = axis(grid["qz"][:], "qz")
    if len(q) < 2 or qmax <= 0 or len(q) != n["Nqz"][()]:
        raise ValueError("longitudinal grid differs from declared inputs")
    compare_values("qz nodes", q, np.linspace(-qmax, qmax, len(q)), atol=16*np.finfo(float).eps*qmax)
    weights = np.full(len(q), 2*qmax/(len(q)-1))
    weights[[0, -1]] /= 2
    compare_values("qz weights", grid["wqz"][:], weights)
    for component in ("real", "imag"):
        quantity(state, f"basis_dimensionless/Phi/{component}", "z,state", "1", (len(faces)-1, rank))
        for name in ("GR", "GL", "GG", "A"):
            quantity(state, f"state_dimensionless/{name}/{component}", "E,k,a,b", "1", (len(e), len(k), rank, rank))
        for side in ("minus", "plus"):
            for name in ("SL", "SG"):
                quantity(state, f"selfenergy_dimensionless/embedding_{side}/{name}/{component}",
                         "E,k,a,b", "1", (len(e), len(k), rank, rank))
    return faces


def check_series_observables(analysis, point):
    """Compare summary fields only to a committed record of the same generation."""
    from qcl_negf_contracts.messages import ContractError
    try:
        for name, units in (("current_density_A_per_m2", "A/m^2"), ("sheet_density_per_m2", "m^-2")):
            path = f"observables/{name}"
            if name in point or path in analysis:
                if type(point.get(name)) not in (float, int):
                    raise ValueError(f"missing series {name}")
                compare_values(name, point[name], scalar(analysis, path, units))
        for name, units in (("temperature_K", "K"), ("lo_temperature_K", "K"),
                            ("voltage_per_period_V", "V")):
            coordinates = point.get("coordinates", {})
            if name in coordinates:
                compare_values(name, coordinates[name], scalar(analysis, f"metadata/{name}", units))
    except (ValueError, TypeError) as error:
        raise ContractError(f"series and analysis disagree: {error}", "corrupt_result") from error


def check_paired_measure(analysis, state, mesh):
    """A smaller analysis must have the same nodes, weights and scales as its source."""
    axes = check_analysis_quantities(analysis, required=True)
    metadata = analysis["metadata"].attrs
    if _text(metadata.get("current_convention", "")) != "positive electron flow toward +z":
        raise ValueError("invalid native current convention")
    length = scalar(analysis, "scales/L0_m", "m")
    energy = scalar(analysis, "scales/E0_eV", "eV")
    compare_values("L0", length, scalar(state, "scales/L0_m", "m"))
    compare_values("E0", energy, scalar(state, "scales/E0_eV", "eV"))
    grid = state["grids_dimensionless"]
    compare_values("z", axes["z"], grid["x"][:] * length * 1e9)
    compare_values("state index", axes["state"], grid["state_index"][:])
    compare_values("absolute E", axes["E"], grid["energy"][:] * energy + scalar(state, "inputs/E_ref_eV", "eV"))
    compare_values("k", axes["k"], grid["k"][:] / length * 1e-9)
    trusted = analysis["axes/trusted_energy"][:]
    if not np.isin(trusted, [0, 1]).all() or not np.array_equal(trusted, grid["trusted_energy"][:]):
        raise ValueError("inconsistent trusted energy mask")
    for name, source, factor, units in (("spatial_weights", "wx", length, "m"),
                                         ("energy_weights", "wE", energy, "eV"),
                                         ("momentum_weights", "wk", 1/length**2, "m^-2")):
        values = analysis[f"axes/{name}"]
        compare_values(name, values[:], grid[source][:])
        compare_values(name + " physical factor", float(values.attrs.get("physical_measure_multiplier", math.nan)), factor)
        if _text(values.attrs.get("physical_measure_units", "")) != units:
            raise ValueError(f"incorrect measure units for {name}")
    faces = layer_faces(state, length) * 1e9
    tol = 16*np.finfo(float).eps*faces[-1]
    expected = np.asarray(mesh["faces_nm"], dtype=float)
    if expected.shape != faces.shape or not np.all(np.abs(expected - faces) <= tol):
        raise ValueError("actual cell faces differ from the frozen spatial mesh")
    return faces
