function small_card(directory; temperature=140, settings=Dict{String,Any}())
    source = normpath(joinpath(@__DIR__,"..","..","examples","config","reference-2019-70k.yaml"))
    study = joinpath(directory,"point.yaml")
    card = joinpath(directory,"field.toml")
    definition = Dict(
        "schema"=>"qcl-negf-study-v2","kind"=>"study","id"=>"thermal-test",
        "purpose"=>"diagnostic","operation"=>"stationary",
        "configuration"=>Dict("sources"=>[source],"overrides"=>Dict(
            "physical"=>Dict("alloy_potential"=>"0.6 eV","primitive_cell_volume"=>"0.045 nm^3",
                "lo_phonon_energy"=>"35 meV"),
            "physical_models"=>Dict("screening"=>"density_temperature",
                "screening_temperature_K"=>Float64(temperature),"screening_mass_ratio"=>0.067),
            "scattering"=>Dict("alloy_disorder"=>true))),
        "axes"=>Dict("temperatures"=>Dict("values"=>[temperature],"unit"=>"K"),
            "lo_thermostat"=>"lattice","voltages"=>Dict("values"=>[0],"unit"=>"mV")))
    YAML.write_file(study,definition)
    cfg = Dict{String,Any}(
        "schema"=>"qcl-negf-equilibrium/v1","study"=>"point.yaml",
        "donor_center_nm"=>23.0,"roughness"=>"exponential",
        "cells"=>[1,1,1,1,2,1],"periods"=>3,"modes"=>2,"rank"=>7,
        "rings"=>2,"angles"=>8,"qz_nodes"=>9,"kmax_nm_inv"=>0.2,"qmax_nm_inv"=>1.0,
        "energy_lo_min"=>-2,"energy_lo_max"=>4,"lo_steps"=>8,"phase"=>0.,
        "seed_meV"=>0.5,"eta_meV"=>0.0,"mix"=>0.5,"projection_limit"=>0.001,
        "max_dress"=>1,"tolerance"=>1e-12,"free_steps"=>8,"poisson_steps"=>8,
        "dump_modes"=>true,"poisson_mix"=>1., "acoustic_model"=>"inelastic",
        "la_cutoff_meV"=>5.0,"la_order"=>8,"la_nangle"=>8,
        "matsubara_grid"=>"standard","matsubara_contour"=>true,
        "bdd_periods"=>3,"interface_count"=>0,"field_stride"=>1,"field_steps"=>12)
    merge!(cfg,settings)
    open(io->TOML.print(io,cfg),card,"w")
    return card
end
