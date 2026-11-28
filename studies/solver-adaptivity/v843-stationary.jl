using QCLNEGFRunner
using YAML

function v843_stationary_plan()
    definition = YAML.load_file(joinpath(@__DIR__, "v843-cold.yaml"))
    definition["id"] = "dupont-v843-stationary-production"
    overrides = definition["configuration"]["overrides"]
    overrides["solver"] = Dict(
        "maximum_scba_iterations" => 2000,
        "maximum_poisson_iterations" => 100,
        "convergence" => Dict(
            "mode" => "strict_fail_fast",
            "required_consecutive_scba_passes" => 3,
            "required_consecutive_poisson_passes" => 2,
        ),
    )
    overrides["production"] = Dict("checkpoint_every_scba" => 25, "checkpoint_every_outer" => 1)
    overrides["output"] = Dict("intermediate_checkpoints" => true)
    return resolve_scientific_plan(definition; base_directory=@__DIR__, maximum_solver_runs=1)
end

if abspath(PROGRAM_FILE) == @__FILE__
    isempty(ARGS) || throw(ArgumentError("v843-stationary.jl takes no arguments"))
    write_scientific_plan(stdout, v843_stationary_plan())
end
