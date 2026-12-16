length(ARGS) == 1 || error(
    "usage: julia --threads=auto --project=. examples/06_reference2019_production.jl CONFIG.yaml",
)

include("07_run_from_yaml.jl")
