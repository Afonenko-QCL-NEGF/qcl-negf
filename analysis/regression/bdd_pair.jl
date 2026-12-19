using Pkg, TOML, YAML
import QCLNEGFRunner as Runner

include("../../runner/test/support/equilibrium_pair.jl")

root, rule = ARGS
rule in ("fixed","adaptive") || error("expected fixed or adaptive")
settings = Dict{String,Any}(
    "rings"=>4, "kmax_nm_inv"=>0.4, "max_dress"=>300, "poisson_steps"=>40,
    "la_cutoff_meV"=>19.0, "bdd_periods"=>9, "field_steps"=>1050)
if rule == "adaptive"
    settings["bdd_quadrature"] = Dict{String,Any}(
        "atol"=>1e-6, "rtol"=>0.01, "max_depth"=>3,
        "controls"=>Dict("lo_qz"=>Dict("max_depth"=>5, "maximum"=>257)))
else
    settings["angles"] = 64
    settings["qz_nodes"] = 129
end
card = small_card(root; temperature=300, settings)
exit(Runner.main(["equilibrium-pair",card,joinpath(root,"result"),"--evidence","true"]))
