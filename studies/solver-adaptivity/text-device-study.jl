using QCLNEGFRunner
using TOML

# These are new static diagnostic studies, not reconstructions of historical
# transport states. The shared reference supplies solver defaults and scales.
const REFERENCE = "../../runner/examples/config/reference-2019-70k.yaml"
const FATH_PASSPORT = joinpath(@__DIR__, "..", "fath-v843", "fath-device.toml")

quantity(x, unit) = "$(x) $(unit)"

function fath_physical()
    d = TOML.parsefile(FATH_PASSPORT)
    layers = map(eachindex(d["material_order"])) do i
        material = d["material_order"][i]
        barrier = material == "AlGaAs"
        prefix = barrier ? "barrier" : "well"
        mass = d[prefix * "_mass_over_me"]
        Dict(
            "thickness" => quantity(d["thickness_nm"][i], "nm"),
            "material" => material,
            "aluminium_fraction" => barrier ? d["barrier_x_Al"] : 0.0,
            "conduction_band_edge" => quantity(barrier ? d["CBO_meV"] : 0.0, "meV"),
            "longitudinal_relative_mass" => mass,
            "transverse_relative_mass" => mass,
            "relative_permittivity" => d[prefix * "_permittivity"],
            "doped" => i == d["doped_segment_index"],
        )
    end
    Dict(
        "layers" => layers,
        "interfaces" => [quantity(z, "nm") for z in d["interface_positions_nm"]],
        "donor_sheet_density" => quantity(d["sheet_donors_m_minus_2"], "m^-2"),
        "ionization_fraction" => d["ionized_fraction"],
        "voltage_per_period" => "54 mV", "field_bias" => nothing,
        "position_origin" => quantity(d["z_reference_nm"], "nm"),
        "reference_energy" => quantity(d["energy_reference_eV"], "eV"),
        "lattice_temperature" => quantity(d["lattice_temperature_K"], "K"),
        "lo_temperature" => quantity(d["LO_temperature_K"], "K"),
        "static_relative_permittivity" => d["epsilon_static"],
        "high_frequency_relative_permittivity" => d["epsilon_optical"],
        "lo_phonon_energy" => quantity(d["LO_energy_meV"], "meV"),
        "impurity_screening_wavenumber" => quantity(d["q_impurity_nm_inverse"], "nm^-1"),
        "lo_screening_wavenumber" => quantity(d["q_LO_nm_inverse"], "nm^-1"),
        "interface_roughness_height" => quantity(d["IFR_height_nm"], "nm"),
        "interface_correlation_length" => quantity(d["IFR_correlation_length_nm"], "nm"),
        "acoustic_deformation_potential" => quantity(d["acoustic_deformation_eV"], "eV"),
        "mass_density" => quantity(d["mass_density_kg_m3"], "kg/m^3"),
        "sound_velocity" => quantity(d["sound_speed_m_s"], "m/s"),
        "alloy_potential" => quantity(d["alloy_disorder_eV"], "eV"),
        "primitive_cell_volume" => quantity(d["alloy_volume_m3"], "m^3"),
        "spin_degeneracy" => d["spin_degeneracy"],
    )
end

function static_study(id, overrides, temperature_K, voltage_mV)
    Dict(
        "schema" => "qcl-negf-study-v2", "kind" => "study", "id" => id,
        "name" => id * " static spectrum", "purpose" => "diagnostic",
        "operation" => "structure_spectrum",
        "configuration" => Dict("sources" => [REFERENCE], "overrides" => overrides),
        "axes" => Dict(
            "temperatures" => Dict("values" => [temperature_K], "unit" => "K"),
            "lo_temperatures" => Dict("values" => [temperature_K], "unit" => "K"),
            "voltages" => Dict("values" => [voltage_mV], "unit" => "mV"),
        ),
        "outputs" => Dict("full_state" => false, "optical" => false,
                          "projections" => false, "intermediate_history" => 1),
    )
end

function fath_study()
    static_study("fath-54mv-text-static", Dict(
        "physical" => fath_physical(),
        "numerical" => Dict("spatial_nodes" => 144, "basis_states" => 7,
            "basis_periods" => 3, "energy_min" => "-400 meV", "energy_max" => "560 meV",
            "energy_nodes" => 481, "energy_trust_margin" => "80 meV",
            "momentum_max" => "0.6 nm^-1", "momentum_nodes" => 13,
            "angular_nodes" => 32, "longitudinal_momentum_nodes" => 161),
        "scattering" => Dict("alloy_disorder" => true),
    ), 10, 54)
end

function bosco_study()
    # The reference layers retain Bosco's own doped 2.90 nm segment and sheet charge.
    static_study("bosco-200k-56mv-text-static", Dict(
        "run" => Dict("classification" => "controlled_numerical"),
        "physical" => Dict("lattice_temperature" => "200 K", "lo_temperature" => "200 K",
            "alloy_potential" => "0.60 eV", "primitive_cell_volume" => "4.5168e-29 m^3"),
        "numerical" => Dict("spatial_nodes" => 98, "basis_states" => 5,
            "basis_periods" => 3, "energy_min" => "-0.4 eV", "energy_max" => "0.56 eV",
            "energy_nodes" => 481, "momentum_nodes" => 31, "angular_nodes" => 32,
            "longitudinal_momentum_nodes" => 641),
        "scattering" => Dict("alloy_disorder" => true),
        "algorithms" => Dict("energy_shift" => "conservative_pair", "hilbert" => "fft"),
    ), 200, 56)
end

function text_device_plan(device::AbstractString; cold_transport=false)
    definition = device == "fath" ? fath_study() :
                 device == "bosco" ? bosco_study() :
                 throw(ArgumentError("device must be fath or bosco"))
    if cold_transport
        definition["id"] = replace(definition["id"],"-static"=>"-cold")
        definition["name"] = definition["id"]
        definition["operation"] = "stationary"
        definition["configuration"]["overrides"]["solver"] = Dict(
            "maximum_scba_iterations"=>2,"maximum_poisson_iterations"=>1,
        )
        definition["policies"] = Dict("scba_to_poisson"=>"strict_fail_fast")
        definition["outputs"]["full_state"] = true
    end
    resolve_scientific_plan(definition; base_directory=@__DIR__)
end

if abspath(PROGRAM_FILE) == @__FILE__
    length(ARGS) in (1,2) && (length(ARGS)==1 || ARGS[2]=="cold") ||
        throw(ArgumentError("text-device-study.jl expects fath|bosco [cold]"))
    write_scientific_plan(stdout, text_device_plan(first(ARGS);cold_transport=length(ARGS)==2))
end
