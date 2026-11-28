using QCLNEGFRunner
using TOML

function v843_spectrum_definition(; series=false)
    base = Dict{String,Any}(
        "spatial_nodes"=>144, "basis_states"=>7, "basis_periods"=>3,
        "energy_min"=>"-650 meV", "energy_max"=>"1000 meV", "energy_nodes"=>239,
        "energy_trust_margin"=>"390 meV",
        "momentum_max"=>"0.6 nm^-1", "momentum_nodes"=>17, "angular_nodes"=>32,
        "longitudinal_momentum_max"=>"10 nm^-1", "longitudinal_momentum_nodes"=>161,
        "seed_broadening"=>"0.5 meV",
    )
    definition = Dict{String,Any}(
        "schema"=>"qcl-negf-study-v2", "kind"=>"study",
        "id"=>series ? "dupont-v843-basis-admission" : "dupont-v843-b7",
        "name"=>series ? "V843 finite-window basis candidates" : "Dupont V843 B7 static spectrum",
        "purpose"=>"diagnostic", "operation"=>"structure_spectrum",
        "configuration"=>Dict(
            "catalog"=>"devices.yaml", "device"=>"dupont-v843",
            "overrides"=>Dict("numerical"=>base),
        ),
        "axes"=>Dict(
            "temperatures"=>Dict("values"=>[50], "unit"=>"K"),
            "voltages"=>Dict("values"=>[75.936], "unit"=>"mV"),
        ),
        "outputs"=>Dict("full_state"=>false,"optical"=>false,"projections"=>false,"intermediate_history"=>1),
    )
    if series
        admission = TOML.parsefile(joinpath(@__DIR__,"admission.toml"))
        definition["variants"] = scientific_variant_grid(
            Dict("numerical.basis_periods"=>base["basis_periods"],
                "numerical.basis_states"=>base["basis_states"]),
            "numerical.basis_periods"=>["b$w"=>((w-1)÷2) for w in admission["windows"]],
            "numerical.basis_states"=>["r$r"=>r for r in admission["ranks"]],
        )
    end
    return definition
end

if abspath(PROGRAM_FILE) == @__FILE__
    length(ARGS) <= 1 && (isempty(ARGS) || only(ARGS) == "series") ||
        throw(ArgumentError("author-study.jl accepts only the optional argument series"))
    plan = resolve_scientific_plan(v843_spectrum_definition(;series=!isempty(ARGS));base_directory=@__DIR__)
    write_scientific_plan(stdout,plan)
end
