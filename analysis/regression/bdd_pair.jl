using Pkg, TOML, YAML
import QCLNEGFRunner as Runner

include("../../runner/test/support/equilibrium_pair.jl")

root, rule = ARGS
rule in ("fixed","adaptive","midpoint","radial") || error("unknown BDD rule")
settings = Dict{String,Any}(
    "rings"=>4, "kmax_nm_inv"=>0.4, "max_dress"=>300, "poisson_steps"=>40,
    "la_cutoff_meV"=>19.0, "bdd_periods"=>9, "field_steps"=>1050)
if rule in ("fixed","midpoint","radial")
    settings["bdd_start"] = "first-map-v2"
end
if rule == "adaptive"
    settings["bdd_quadrature"] = Dict{String,Any}(
        "atol"=>1e-6, "rtol"=>0.01, "max_depth"=>3,
        "controls"=>Dict("lo_qz"=>Dict("max_depth"=>5, "maximum"=>257)))
else
    settings["angles"] = 64
    settings["qz_nodes"] = 129
    if rule in ("midpoint","radial")
        settings["gauss_edges"] = [0.,1/36,1/4,25/36,1.]
        settings["gauss_orders"] = ones(Int,4)
    end
end
rule=="radial" && (settings["bdd_radial_order"] = 2)
card = small_card(root; temperature=300, settings)
out = joinpath(root,"result")
rc = Runner.main(["equilibrium-pair",card,out,"--evidence","true"])
iszero(rc) || exit(rc)
replay = ["equilibrium-replay",card,joinpath(out,"primary"),joinpath(root,"measurement")]
controls = joinpath(root,"control.toml")
if rule == "radial"
    append!(replay,["--state","used"])
elseif rule == "fixed"
    write(controls,"""
        max_bytes = 1073741824
        max_nodes = 1024
        k_prime_subdivisions = 2
        k_prime = [[6.0, 2]]
        """)
    append!(replay,["--mode","tails","--control",controls])
else
    src = TOML.parsefile(joinpath(out,"primary","summary.toml"))["matsubara"]["continuation"]
    grid = src["rule"]
    j = argmin(1:grid["length"]) do i
        abs((grid["first"]+i-1+grid["phase"])*grid["step"]-src["mu"])
    end
    write(controls,"""
        compare_update = true
        [[probe]]
        axis = "k2"
        ring = [1, 2]
        j = $j
        order = 8
        scan = 4
        method = "direct"
        max_evaluations = 512
        """)
    append!(replay,["--state","used","--probes",controls])
end
rc = Runner.main(replay)
iszero(rc) || exit(rc)
if rule == "radial"
    include("bdd_causal.jl")
    check_causal(card,joinpath(out,"primary"),root)
end
exit(0)
