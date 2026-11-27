include("q_rules.jl")

length(ARGS) == 1 || error("Usage: freeze_q_angles.jl OUTPUT.toml")
entries = Dict{String,Any}()
for path in sort(readdir(joinpath(@__DIR__, "q_cases"); join=true))
    case, rule = read_case(path)
    record = rule_record(case, rule)
    record["case_sha256"] = sha(path)
    entries[case["id"]] = record
end
for count in REFERENCE_COUNTS
    case = Dict("id"=>"Q_REF_U$count", "rule"=>"uniform", "sector_half_width_pi_divisor"=>0)
    entries[case["id"]] = rule_record(case, quadrature("uniform", count, 0))
end
write_toml(ARGS[1], Dict("schema"=>"v843-fullq-frozen-angular-rules/1", "rules"=>entries))
