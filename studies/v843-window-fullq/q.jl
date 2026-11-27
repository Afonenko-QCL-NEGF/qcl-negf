#!/usr/bin/env julia
include("q_rules.jl")

function fixtures(path)
    uniform = quadrature("uniform",128,0)
    near = quadrature("sector_midpoint",128,32)
    narrow = quadrature("sector_midpoint",128,64)
    tests = Dict{String,Bool}()
    tests["constant_integrand_and_normalization"] =
        all(isapprox(sum(rule.weights),1;atol=2eps(),rtol=0) for rule in (uniform,near,narrow))
    tests["positive_symmetric_sector_weights"] = all(
        all(>(0),r.weights) && r.angles == -reverse(r.angles) && r.weights==reverse(r.weights)
        for r in (near,narrow))
    for (r,divisor) in ((near,32),(narrow,64))
        f = r.sectors .== "forward"
        area = sum(r.weights[f])
        complement = sum(r.weights[.!f])
        tests["sector_partition_pi_$divisor"] = isapprox(area,1/divisor;atol=2eps(),rtol=0) &&
            isapprox(complement,1-1/divisor;atol=2eps(),rtol=0) &&
            isapprox(area+complement,1;atol=2eps(),rtol=0) &&
            all(abs.(r.angles[f]).<r.half_width) && all(abs.(r.angles[.!f]).>r.half_width)
    end
    # Coincident k=k′, f=1/(a+q²), analytic periodic mean 1/sqrt(a*(a+4k²)).
    a, k = 1e-4,0.6
    integral(r) = sum(r.weights ./ (a .+ 4k^2 .* sin.(r.angles ./ 2).^2))
    exact = inv(sqrt(a*(a+4k^2)))
    tests["coincident_ring_forward_peak"] = isfinite(integral(uniform)) && integral(uniform)>exact &&
        abs(integral(near)-exact)/exact<0.01 && abs(integral(narrow)-exact)/exact<0.05
    tests["concentration_beats_equal_budget_for_known_peak"] =
        max(abs(integral(near)-exact),abs(integral(narrow)-exact)) < abs(integral(uniform)-exact)
    exact4096 = quadrature("uniform",4096,0)
    tests["uniform_reference_resolves_analytic_result"] = abs(integral(exact4096)-exact)/exact<1e-12
    tests["acceptance_and_missing_are_distinct"] = decision(0.001,0.0001)=="pass" &&
        decision(0.015,0.0001)=="reject" && decision(0.0105,0.001)=="unresolved" &&
        decision(0.001,0.005)=="unresolved" && decision(NaN,0.0)=="not_measured"
    all(values(tests)) || error("Q fixtures failed: $tests")
    payload = Dict("schema"=>"v843-fullq-fixture-v1","status"=>"pass","tests"=>tests)
    write_toml(path,payload)
    TOML.parsefile(path)==payload || error("Q fixture serialization mismatch")
    println("Q fixture passed")
end

if abspath(PROGRAM_FILE) == @__FILE__
    if length(ARGS)==2 && ARGS[1]=="--fixtures"
        fixtures(ARGS[2])
    elseif length(ARGS)==3 && ARGS[1]=="--rule"
        c,rule = read_case(ARGS[2])
        write_toml(ARGS[3],rule_record(c,rule))
    else
        include("q_action.jl")
        include("q_measure.jl")
        BLAS.set_num_threads(1)
        if length(ARGS)==4 && ARGS[1]=="--references"
            _,plan,basis,output = ARGS
            mkpath(output)
            write_reference(output,plan,basis)
        elseif length(ARGS) in (4,5)
            case,plan,basis,output = ARGS[1:4]
            mkpath(output)
            measure(case,plan,basis,output,length(ARGS)==5 ? ARGS[5] : nothing)
        else
            error("Usage: q.jl [--fixtures PATH | --rule CASE PATH | --references PLAN BASIS OUTDIR | CASE PLAN BASIS OUTDIR [REFERENCE]]")
        end
    end
end
